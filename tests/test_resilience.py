"""O2/O5: error classification, retries under a deadline, circuit breaker, failover, partial replies,
persist-first and the model-call semaphore. Every model client is a fake; the clock and sleep are injected."""
import copy
import hashlib
import json
import sqlite3
import threading
from types import SimpleNamespace

import anthropic
import httpx
import httpx2
import ollama
import pytest
from google.genai import errors as genai_errors
from google.genai import types

import chatbot
import config
import db
import providers
import routing
from chatbot import ChatBot, PartialReply, ReplyFailed
from fakes import FakeClient, _Stream, message, session, text, thinking, tool_use

_REQUEST = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


def _anthropic(cls, status, error_type, headers=None, error_code=None):
    error = {"type": error_type, "message": "m"} | ({"details": {"error_code": error_code}} if error_code else {})
    return cls("x", response=httpx2.Response(status, headers=headers or {}, request=_REQUEST),
               body={"type": "error", "error": error})


def _gemini(code, status):
    cls = genai_errors.ServerError if code >= 500 else genai_errors.ClientError
    return cls(code, {"error": {"code": code, "status": status, "message": "m"}})


class Clock:
    """A fake monotonic clock that sleep() advances."""

    def __init__(self):
        self.now, self.sleeps = 0.0, []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def _bot(client=None, clock=None):
    clock = clock or Clock()
    return ChatBot(session(), client or FakeClient(), clock=clock, sleep=clock.sleep, rand=lambda: 0.5), clock


def _rows():
    return db.usage_rows("2000-01-01", "2999-12-31")


class _Broken:
    """A stream that yields `chunks`, then raises `error`."""

    def __init__(self, chunks, error):
        self.chunks, self.error = chunks, error

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    @property
    def text_stream(self):
        yield from self.chunks
        raise self.error


class ScriptClient(FakeClient):
    """Each call takes the next script item: an exception (raised before any text), a _Broken stream, or a message."""

    def stream(self, **params):
        self.calls.append(params | {"messages": copy.deepcopy(params["messages"])})
        item = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]  # the last item repeats
        if isinstance(item, BaseException):
            raise item
        return item if isinstance(item, _Broken) else _Stream(item)


# --- 1. classification, per provider, through ChatBot ------------------------------------------------------------

def _gemini_raises(error):
    def generate_content_stream(**kw):
        raise error
        yield  # pragma: no cover
    return SimpleNamespace(models=SimpleNamespace(generate_content_stream=generate_content_stream))


def _gemini_empty():
    empty = SimpleNamespace(candidates=[], usage_metadata=None)  # a prompt blocked before any candidate
    return SimpleNamespace(models=SimpleNamespace(generate_content_stream=lambda **kw: iter([empty])))


def _ollama_raises(error):
    def chat(**kw):
        raise error
    return SimpleNamespace(chat=chat)


CASES = [
    # id, provider, error, kind, attempts, retry_after_ms, sleeps (rand = 0.5)
    ("429 retry-after", "anthropic", lambda: _anthropic(anthropic.RateLimitError, 429, "rate_limit_error",
                                                        {"retry-after": "2"}), "retryable", 3, 2000, [2.0, 2.0]),
    ("429 no retry-after", "anthropic", lambda: _anthropic(anthropic.RateLimitError, 429, "rate_limit_error"),
     "retryable", 3, None, [0.25, 0.5]),
    ("529 overloaded", "anthropic", lambda: _anthropic(anthropic.InternalServerError, 529, "overloaded_error"),
     "retryable", 3, None, [0.25, 0.5]),
    ("400", "anthropic", lambda: _anthropic(anthropic.BadRequestError, 400, "invalid_request_error"),
     "non_retryable", 1, None, []),
    ("spend-cap 429", "anthropic", lambda: _anthropic(anthropic.RateLimitError, 429, "rate_limit_error",
                                                      error_code="spend_cap_placeholder"),
     "provider_disabled", 1, None, []),
    ("402 billing", "anthropic", lambda: _anthropic(anthropic.APIStatusError, 402, "billing_error"),
     "provider_disabled", 1, None, []),
    ("connection reset", "anthropic", lambda: ConnectionResetError(10054, "reset"), "retryable", 3, None,
     [0.25, 0.5]),
    ("SDK connection error", "anthropic", lambda: anthropic.APIConnectionError(request=_REQUEST), "retryable", 3,
     None, [0.25, 0.5]),
    ("gemini 429", "gemini", lambda: _gemini(429, "RESOURCE_EXHAUSTED"), "retryable", 3, None, [0.25, 0.5]),
    ("gemini 503", "gemini", lambda: _gemini(503, "UNAVAILABLE"), "retryable", 3, None, [0.25, 0.5]),
    ("gemini 400", "gemini", lambda: _gemini(400, "INVALID_ARGUMENT"), "non_retryable", 1, None, []),
    ("gemini empty block", "gemini", None, "non_retryable", 1, None, []),
    ("ollama 500", "ollama", lambda: ollama.ResponseError("boom", 500), "retryable", 3, None, [0.25, 0.5]),
    ("ollama 404", "ollama", lambda: ollama.ResponseError("no model", 404), "non_retryable", 1, None, []),
    ("ollama connect", "ollama", lambda: httpx.ConnectError("refused"), "retryable", 3, None, [0.25, 0.5]),
]


@pytest.mark.parametrize("name, provider, make, kind, attempts, retry_after_ms, sleeps", CASES,
                         ids=[c[0] for c in CASES])
def test_errors_are_classified_retried_and_logged(monkeypatch, name, provider, make, kind, attempts,
                                                  retry_after_ms, sleeps):
    monkeypatch.setattr(config, "SPEND_CAP_CODES", {"spend_cap_placeholder"})  # [CONFIRM] real codes unknown
    monkeypatch.setattr(config, "GEMINI_PAID_TIER_CONFIRMED", True)
    model = {"anthropic": config.FAST_MODEL, "gemini": "gemini-test", "ollama": "ollama-test"}[provider]
    client = ScriptClient(make() if provider == "anthropic" else message(text("unused")))
    if provider == "gemini":
        monkeypatch.setattr(providers, "_gemini", _gemini_empty if make is None else lambda: _gemini_raises(make()))
    if provider == "ollama":
        monkeypatch.setattr(providers, "_ollama", lambda: _ollama_raises(make()))
    if make is not None:
        assert providers.classify(make())[0] == kind
    bot, clock = _bot(client)
    with pytest.raises(ReplyFailed):
        bot.process_user_input("hello", model)
    rows = [r for r in _rows() if r["purpose"] == "reply"]
    assert len(rows) == attempts  # one usage_log row per attempt: retried or not
    assert {(r["status"], r["error_kind"], r["retry_after_ms"]) for r in rows} == {("error", kind, retry_after_ms)}
    assert clock.sleeps == sleeps
    assert providers.BREAKER.disabled(provider) == (kind == "provider_disabled")
    assert [r["content"] for r in db.load_messages(bot.ss.conversation_id)] == ["hello"]  # never lost


def test_retry_after_longer_than_the_deadline_is_not_waited_for():
    client = ScriptClient(_anthropic(anthropic.RateLimitError, 429, "rate_limit_error", {"retry-after": "60"}))
    bot, clock = _bot(client)
    with pytest.raises(ReplyFailed):
        bot.process_user_input("hello")
    assert len(client.calls) == 1 and clock.sleeps == []


# --- 2. mid-stream failure: keep the words, no switch, manual retry -------------------------------------------

def test_mid_stream_failure_stores_a_partial_reply_and_never_switches_model():
    client = ScriptClient(_Broken(["Hello ", "there"], ConnectionResetError("reset")), message(text("Full answer.")))
    bot, _ = _bot(client)
    bot.fallbacks = [config.MODEL]
    shown = []
    with pytest.raises(PartialReply):
        for chunk in bot.stream_reply("hi", config.FAST_MODEL):
            shown.append(chunk)
    assert shown == ["Hello ", "there"]
    assert [c["model"] for c in client.calls] == [config.FAST_MODEL]  # no retry, no silent switch
    rows = db.load_messages(bot.ss.conversation_id)
    assert [(r["role"], r["content"], r["status"], r["model"]) for r in rows] == [
        ("user", "hi", None, None),
        ("assistant", [{"type": "text", "text": "Hello there"}], "partial", config.FAST_MODEL)]
    assert bot.last_reply == "Hello there"
    assert bot.ss.messages[2:] == [{"role": "user", "content": "hi"}]  # the partial is never replayed
    assert [r["status"] for r in _rows()] == ["partial"]
    assert bot.ss.retry_pending == {"model": None, "tier": None}

    reply = "".join(bot.retry_turn())
    assert reply == "Full answer." and bot.ss.retry_pending is None
    sent = client.calls[-1]["messages"]
    assert sent[-1] == {"role": "user", "content": "hi"} and sum(m == sent[-1] for m in sent) == 1
    rows = db.load_messages(bot.ss.conversation_id)
    assert [(r["role"], r["status"]) for r in rows] == [("user", None), ("assistant", "partial"), ("assistant", None)]
    retried = _rows()[-1]  # pages/audit.py counts "Manual retries" by this prefix, on a new turn_id
    assert retried["reason"].startswith("Manual retry") and retried["turn_id"] != _rows()[0]["turn_id"]

    reopened = ChatBot(session(), FakeClient())
    reopened.load_conversation(bot.ss.conversation_id)
    assert [e.get("partial", False) for e in reopened.ss.display] == [False, True, False]
    assert reopened.ss.messages[2:] == bot.ss.messages[2:] and reopened.ss.retry_pending is None


def test_failure_after_a_tool_round_keeps_the_round_and_retries_on_the_same_model():
    args = {"reason": "device fault", "summary": "light blinking", "urgency": "high", "contact_phone": ""}
    client = ScriptClient(message(tool_use("escalate_to_human", args)),
                          _Broken(["Your request is "], ConnectionResetError("reset")), message(text("Done.")))
    bot, _ = _bot(client)
    bot.fallbacks = [config.MODEL]
    with pytest.raises(PartialReply):
        bot.process_user_input("the device light keeps blinking", config.FAST_MODEL)
    rows = db.load_messages(bot.ss.conversation_id)
    assert [(r["role"], r["status"]) for r in rows] == [("user", None), ("assistant", None), ("user", None),
                                                        ("assistant", "partial")]
    assert bot.ss.retry_pending["model"] == config.FAST_MODEL
    assert "".join(bot.retry_turn(config.MODEL)) == "Done."  # the pin wins over any other model
    assert {c["model"] for c in client.calls} == {config.FAST_MODEL}
    assert len(db.list_tool_calls()) == 1  # the tool did not run again (one tool_audit row)
    assert client.calls[-1]["messages"][-1]["content"][0]["type"] == "tool_result"


# --- 3. persist first, no transaction across the stream ---------------------------------------------------------

def test_user_message_is_stored_before_the_model_is_called_and_no_transaction_is_open():
    seen = {}

    class Checking(FakeClient):
        def stream(self, **params):
            cid = max(c["id"] for c in db.list_conversations())
            seen["rows"] = [r["content"] for r in db.load_messages(cid)]
            conn = sqlite3.connect(config.DB_PATH, timeout=0, isolation_level=None)
            try:
                conn.execute("BEGIN IMMEDIATE")  # fails at once if anyone holds a write transaction
                conn.execute("ROLLBACK")
                seen["free"] = True
            finally:
                conn.close()
            return super().stream(**params)

    bot, _ = _bot(Checking(message(text("Hi!"))))
    bot.process_user_input("hello")
    assert seen == {"rows": ["hello"], "free": True}


# --- 4. circuit breaker under a fake clock -------------------------------------------------------------------

def test_breaker_opens_after_five_failures_in_a_minute_and_half_opens_for_one_probe():
    clock = Clock()
    breaker, key = providers.Breaker(clock), ("anthropic", "m")
    for _ in range(4):
        breaker.failure(key)
        clock.now += 10
    assert breaker.state(key) == "closed" and breaker.allow(key)
    breaker.failure(key)  # the fifth within 60 s
    assert breaker.state(key) == "open" and not breaker.allow(key)
    clock.now += config.BREAKER_COOLDOWN_S
    assert breaker.state(key) == "half_open"
    assert breaker.allow(key) and not breaker.allow(key)  # exactly one probe
    breaker.failure(key)  # the probe failed: open again for a full cooldown
    assert breaker.state(key) == "open"
    clock.now += config.BREAKER_COOLDOWN_S
    assert breaker.allow(key)
    breaker.success(key)
    assert breaker.state(key) == "closed" and breaker.allow(key)


def test_failures_spread_over_more_than_a_minute_do_not_open_the_breaker():
    clock = Clock()
    breaker, key = providers.Breaker(clock), ("anthropic", "m")
    for _ in range(10):
        breaker.failure(key)
        clock.now += 16  # never 5 within 60 s
    assert breaker.state(key) == "closed"


def test_an_open_breaker_stops_retries_and_skips_the_model(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(providers, "BREAKER", providers.Breaker(clock))
    monkeypatch.setattr(config, "MAX_ATTEMPTS_PER_MODEL", 10)
    client = ScriptClient(_anthropic(anthropic.InternalServerError, 529, "overloaded_error"))
    bot, _ = _bot(client, clock)
    with pytest.raises(ReplyFailed):
        bot.process_user_input("hello")
    assert len(client.calls) == config.BREAKER_FAILURES  # opened after the fifth, so no sixth attempt
    with pytest.raises(ReplyFailed):
        bot.process_user_input("hello again")
    assert len(client.calls) == config.BREAKER_FAILURES  # still open: skipped without a call


# --- 5. the turn deadline ----------------------------------------------------------------------------------

def test_the_deadline_stops_retries_and_no_wait_runs_past_it(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(providers, "BREAKER", providers.Breaker(clock))
    monkeypatch.setattr(config, "BREAKER_FAILURES", 1000)
    monkeypatch.setattr(config, "MAX_ATTEMPTS_PER_MODEL", 1000)
    client = ScriptClient(_anthropic(anthropic.InternalServerError, 529, "overloaded_error"))
    bot = ChatBot(session(), client, clock=clock, sleep=clock.sleep, rand=lambda: 1.0)
    with pytest.raises(ReplyFailed):
        bot.process_user_input("hello")
    assert clock.now < config.TURN_DEADLINE_S
    assert clock.sleeps == [0.5, 1, 2, 4, 4, 4, 4, 4]  # the next 4 s wait would end at 27.5 s
    assert len(client.calls) == len(clock.sleeps) + 1


# --- 6. failover by tier --------------------------------------------------------------------------------------

def _models(monkeypatch):
    monkeypatch.setattr(config, "GEMINI_PAID_TIER_CONFIRMED", True)
    monkeypatch.setattr(config, "MODELS", config._with_lifecycle({
        "claude-haiku-5-5": config._model("anthropic", 1, (0.10, 0.50, 0.01), 1_000_000),
        "claude-sonnet-5-5": config._model("anthropic", 2, (2.0, 10.0, 0.10), 1_000_000),
        "claude-opus-5-5": config._model("anthropic", 3, (4.0, 20.0, 0.20), 1_000_000),
        "gemini-test": config._model("gemini", 1, (0.30, 2.50, 0.075), 1_000_000),
        "ollama-test": config._model("ollama", 1, (0.0, 0.0, 0.0), 32768),
    }))


def test_failover_order_is_same_tier_elsewhere_then_one_tier_up_then_local(monkeypatch):
    _models(monkeypatch)
    assert routing.failover_order("claude-haiku-5-5", 1, 1000, 100) == [
        "gemini-test", "claude-sonnet-5-5", "ollama-test"]
    assert routing.failover_order("claude-sonnet-5-5", 2, 1000, 100) == ["claude-opus-5-5", "ollama-test"]
    assert routing.failover_order("claude-haiku-5-5", 1, 40_000, 100) == ["gemini-test", "claude-sonnet-5-5"]


def _ollama_answers(reply):
    done = SimpleNamespace(message=SimpleNamespace(content="", tool_calls=None), done=True, done_reason="stop",
                           prompt_eval_count=10, eval_count=2)
    first = SimpleNamespace(message=SimpleNamespace(content=reply, tool_calls=None), done=False)
    return SimpleNamespace(chat=lambda **kw: iter([first, done]))


def test_a_spend_cap_disables_the_provider_and_the_turn_fails_over_invisibly(monkeypatch):
    _models(monkeypatch)
    monkeypatch.setattr(config, "SPEND_CAP_CODES", {"spend_cap_placeholder"})
    monkeypatch.setattr(providers, "_ollama", lambda: _ollama_answers("Local answer."))
    client = ScriptClient(_anthropic(anthropic.RateLimitError, 429, "rate_limit_error",
                                     error_code="spend_cap_placeholder"))
    bot, _ = _bot(client)
    bot.fallbacks = ["claude-sonnet-5-5", "ollama-test"]
    assert bot.process_user_input("hello", "claude-haiku-5-5") == "Local answer."
    assert [c["model"] for c in client.calls] == ["claude-haiku-5-5"]  # Sonnet skipped: Anthropic is disabled
    assert bot.last_model == "ollama-test" and providers.BREAKER.disabled("anthropic")
    reply = _rows()[-1]
    # Sonnet was skipped, never called: the fallback is from Haiku, the model that failed
    assert (reply["model"], reply["status"], reply["escalated_from"]) == ("ollama-test", "ok", "claude-haiku-5-5")
    assert "claude-sonnet-5-5 skipped" in reply["reason"]


# --- 7. history round-trips between providers ------------------------------------------------------------------

CLAUDE_TURN = [
    {"role": "user", "content": "battery alert on [PLATE_1]"},
    {"role": "assistant", "content": [
        {"type": "thinking", "thinking": "", "signature": "sig"},
        {"type": "text", "text": "Opening a request."},
        {"type": "tool_use", "id": "toolu_1", "name": "escalate_to_human", "input": {"urgency": "high"}}]},
    {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_1",
                                  "content": '{"request_number": "REQ-1"}', "is_error": False}]},
    {"role": "assistant", "content": [{"type": "text", "text": "Done: REQ-1."}]},
]


def test_claude_history_converts_for_gemini_and_ollama_with_pairs_intact_and_storage_untouched():
    stored = copy.deepcopy(CLAUDE_TURN)
    contents = providers.to_gemini(stored)
    calls = [p.function_call.name for c in contents for p in c.parts if p.function_call]
    answers = [p.function_response.name for c in contents for p in c.parts if p.function_response]
    assert calls == answers == ["escalate_to_human"]
    assert not any(p.thought_signature for c in contents for p in c.parts)  # thinking dropped here only
    out = providers.to_ollama(stored, "You are Eva")
    assert [m.get("tool_calls", [{}])[0].get("function", {}).get("name") for m in out if m["role"] == "assistant"] \
        == ["escalate_to_human", None]
    assert [m["tool_name"] for m in out if m["role"] == "tool"] == ["escalate_to_human"]
    assert stored == CLAUDE_TURN  # conversion never edits stored history


def test_a_turn_made_on_ollama_replays_to_claude_with_matching_tool_ids(monkeypatch):
    monkeypatch.setattr(config, "MODELS", config.MODELS | {
        "ollama-test": config._model("ollama", 1, (0.0, 0.0, 0.0), 32768)})
    call = SimpleNamespace(function=SimpleNamespace(name="escalate_to_human", arguments={
        "reason": "device fault", "summary": "light blinking", "urgency": "high", "contact_phone": ""}))
    rounds = iter([
        [SimpleNamespace(message=SimpleNamespace(content="", tool_calls=[call]), done=True, done_reason="stop",
                         prompt_eval_count=10, eval_count=2)],
        [SimpleNamespace(message=SimpleNamespace(content="Opened.", tool_calls=None), done=True, done_reason="stop",
                         prompt_eval_count=10, eval_count=2)]])
    monkeypatch.setattr(providers, "_ollama", lambda: SimpleNamespace(chat=lambda **kw: iter(next(rounds))))
    client = FakeClient(message(text("Anything else?")))
    bot, _ = _bot(client)
    bot.process_user_input("the device light keeps blinking", "ollama-test")
    bot.process_user_input("thanks", config.FAST_MODEL)
    sent = client.calls[0]["messages"]
    uses = [b["id"] for m in sent if isinstance(m["content"], list) for b in m["content"] if b["type"] == "tool_use"]
    results = [b["tool_use_id"] for m in sent if isinstance(m["content"], list) for b in m["content"]
               if b["type"] == "tool_result"]
    assert uses == results and uses[0].startswith("toolu_")
    assert "gemini_part" not in json.dumps(sent)
    assert sent[2:] == bot.ss.messages[2:-1]  # Claude got exactly the stored history
    contents = providers.to_gemini(bot.ss.messages)  # and the same history goes on to Gemini
    assert [p.function_response.name for c in contents for p in c.parts if p.function_response] == [
        "escalate_to_human"]


def test_gemini_blocked_stream_raises_empty_response(monkeypatch):
    monkeypatch.setattr(config, "GEMINI_PAID_TIER_CONFIRMED", True)
    monkeypatch.setattr(providers, "_gemini", _gemini_empty)
    with pytest.raises(providers.EmptyResponse):
        with providers.stream("gemini", "gemini-x", "You are Eva", CLAUDE_TURN[:1], 512) as s:
            list(s.text_stream)
    assert types  # the SDK types module imports (used by the converters)


# --- 9. the semaphore and the queued state -------------------------------------------------------------------

def test_a_busy_slot_reports_queued_and_waits(monkeypatch):
    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(chatbot, "_SLOTS", slots)
    slots.acquire()  # another conversation holds the only slot
    bot, _ = _bot(FakeClient(message(text("Hi!"))))
    queued = []
    bot.on_queued = lambda: (queued.append(True), threading.Timer(0.05, slots.release).start())
    assert bot.process_user_input("hello") == "Hi!"
    assert queued == [True]


def test_no_slot_before_the_deadline_fails_the_turn_but_keeps_the_message(monkeypatch):
    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(chatbot, "_SLOTS", slots)
    monkeypatch.setattr(config, "TURN_DEADLINE_S", 0.1)
    slots.acquire()
    client = FakeClient(message(text("Hi!")))
    bot, _ = _bot(client)
    with pytest.raises(ReplyFailed):
        bot.process_user_input("hello")
    assert client.calls == [] and _rows() == []  # no API attempt, so no usage row
    assert [r["content"] for r in db.load_messages(bot.ss.conversation_id)] == ["hello"]


# --- 10. restore from SQLite ----------------------------------------------------------------------------------

def test_after_a_failure_session_state_mirrors_sqlite_and_a_new_session_gets_the_same_seed():
    client = ScriptClient(message(text("First answer.")), ConnectionResetError("reset"))
    bot, _ = _bot(client)
    bot.process_user_input("one")
    with pytest.raises(ReplyFailed):
        bot.process_user_input("two")
    cid = bot.ss.conversation_id
    assert bot.ss.messages[2:] == chatbot._replayed(db.load_messages(cid))
    assert bot.ss.session_conversation_ids == [cid]  # the sidebar rule is unchanged
    fresh = ChatBot(session(), FakeClient())
    fresh.load_conversation(cid)

    def digest(messages):
        return hashlib.sha256(json.dumps(messages[:2], sort_keys=True).encode()).hexdigest()

    assert digest(fresh.ss.messages) == digest(bot.ss.messages) and fresh.ss.messages == bot.ss.messages
    assert fresh.ss.session_conversation_ids == []  # reopening by id does not add it to another session's list
    assert fresh.ss.retry_pending == {"model": None, "tier": None}  # the chat ends on the customer's message


def test_thinking_blocks_stay_in_storage_after_a_claude_turn():
    client = FakeClient(message(thinking(), text("Hi!")))
    bot, _ = _bot(client)
    bot.process_user_input("hello")
    stored = db.load_messages(bot.ss.conversation_id)[-1]["content"]
    assert [b["type"] for b in stored] == ["thinking", "text"]


def test_migration_13_adds_partial_status_and_error_kind_with_checks():
    with db.connect(write=True) as conn:
        cid = conn.execute("INSERT INTO conversations (title) VALUES ('t')").lastrowid
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO messages (conversation_id, role, content_json, status) VALUES (?, ?, ?, ?)",
                         (cid, "assistant", "[]", "done"))
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO usage_log (provider, model, purpose, error_kind) VALUES (?, ?, ?, ?)",
                         ("anthropic", "m", "reply", "maybe"))


# --- 11. degraded mode when every provider fails (O5) ----------------------------------------------------------

def test_every_provider_failing_opens_one_ai_unavailable_ticket_and_shows_the_static_text():
    from i18n import TEXT
    client = ScriptClient(_anthropic(anthropic.InternalServerError, 500, "api_error"))
    bot, _ = _bot(client)
    bot.fallbacks = [config.MODEL]
    with pytest.raises(ReplyFailed) as failed:
        bot.process_user_input("my tracker 6912345678 is offline")
    assert not isinstance(failed.value, PartialReply)
    assert {c["model"] for c in client.calls} == {config.FAST_MODEL, config.MODEL}  # both providers were tried
    cid = bot.ss.conversation_id
    assert [r["content"] for r in db.load_messages(cid)] == ["my tracker [PHONE_1] is offline"]  # stored, redacted
    [ticket] = db.list_tickets(cid)
    assert ticket["reason"] == "ai_unavailable" and ticket["contact_phone"] == "6912345678"
    assert "my tracker [PHONE_1] is offline" in json.loads(ticket["payload"])["customer_words"]
    assert bot.last_reply == TEXT[bot.ss.lang]["degraded"]  # hours line hidden while it holds [CONFIRM]
    assert bot.ss.retry_pending is not None  # Retry still offered
    with pytest.raises(ReplyFailed):  # a second failing turn: still one ticket for the chat
        bot.process_user_input("hello?")
    assert len(db.list_tickets(cid)) == 1


def test_a_partial_reply_opens_no_degraded_ticket():
    client = ScriptClient(_Broken(["Hello "], ConnectionResetError("reset")))
    bot, _ = _bot(client)
    with pytest.raises(PartialReply):
        bot.process_user_input("hello")
    assert db.list_tickets(bot.ss.conversation_id) == []


def test_documented_spend_cap_code_is_the_default():
    """Anthropic's errors page: a usage-tier spend cap is a 429 with details.error_code enforced_spend_limit_reached,
    no retry-after, and it keeps failing; it must disable the provider, not be retried. Any other 429 is retried."""
    assert "enforced_spend_limit_reached" in config._codes("")
    capped = _anthropic(anthropic.RateLimitError, 429, "rate_limit_error", error_code="enforced_spend_limit_reached")
    assert providers.classify(capped)[0] == providers.DISABLED
    assert providers.classify(_anthropic(anthropic.RateLimitError, 429, "rate_limit_error"))[0] == providers.RETRYABLE
