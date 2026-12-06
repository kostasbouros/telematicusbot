"""O3: budgets, conversation caps, the loop guard and rate limits. Every model client is a mock; a refused turn must
not touch it (FakeClient.calls stays as it was)."""
import json
import logging
from types import SimpleNamespace

import pytest

import config
import db
import limits
from chatbot import TOOL_LIMIT_REPLY, ChatBot
from fakes import FakeClient, message, session, text, tool_use
from i18n import TEXT


def _spend(usd, conversation_id=None, model="claude-haiku-5-5"):
    db.record_usage([{"conversation_id": conversation_id, "provider": "anthropic", "model": model,
                      "purpose": "reply", "input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0,
                      "cache_write_tokens": 0, "cost_usd": usd, "status": "ok"}])


def _screen(verdict):
    """A Haiku screen response (client.messages.create)."""
    return SimpleNamespace(content=[text(verdict)])


# --- global budget: 80% alert, 100% degraded --------------------------------------------------------------------

def test_80_percent_of_the_daily_cap_raises_one_alert(monkeypatch, caplog):
    monkeypatch.setattr(config, "DAILY_BUDGET_USD", 10.0)
    _spend(7.99)
    assert limits.budget_state()["level"] == limits.OK and db.list_budget_alerts() == []
    _spend(0.01)
    with caplog.at_level(logging.WARNING, logger="limits"):
        state = limits.budget_state()
        limits.budget_state()  # checked again on the next turn: no second alert
    assert state["level"] == limits.ALERT
    assert state["periods"][0]["spend"] == pytest.approx(8.0) and state["periods"][0]["cap"] == 10.0
    alerts = db.list_budget_alerts()
    assert [(a["level"], a["period"].split(":")[0]) for a in alerts] == [("alert", "day")]
    assert [r.getMessage() for r in caplog.records] == ["budget_alert"]


def test_80_percent_still_answers(monkeypatch):
    monkeypatch.setattr(config, "DAILY_BUDGET_USD", 10.0)
    _spend(9.0)
    client = FakeClient(message(text("Hello!")))
    assert ChatBot(session(), client).process_user_input("hi") == "Hello!" and len(client.calls) == 1


def test_100_percent_of_the_daily_cap_is_degraded_mode_without_any_model_call(monkeypatch):
    monkeypatch.setattr(config, "DAILY_BUDGET_USD", 10.0)
    monkeypatch.setattr(config, "SCREEN_INPUTS", True)  # not even the Haiku screen runs
    _spend(10.0)
    ss, client = session(), FakeClient()
    bot = ChatBot(ss, client)
    assert bot.gate("my tracker 6912345678 is offline") == "degraded"
    assert client.calls == []
    assert bot.last_reply.startswith(TEXT[ss.lang]["degraded"])
    rows = db.load_messages(ss.conversation_id)
    assert [(r["role"], r["hidden"]) for r in rows] == [("user", True), ("assistant", True)]
    assert "6912345678" not in json.dumps([r["content"] for r in rows])  # redacted before it is stored
    ticket = db.list_tickets(ss.conversation_id)[0]
    assert ticket["reason"] == "ai_unavailable" and ticket["contact_phone"] == "6912345678"
    assert json.loads(ticket["payload"])["customer_words"] == [rows[0]["content"]]
    assert [a["level"] for a in db.list_budget_alerts()] == ["degraded"]
    # A second message in degraded mode: still no model call and still one ticket for the chat.
    bot.process_user_input("hello?")
    assert client.calls == [] and len(db.list_tickets(ss.conversation_id)) == 1


def test_monthly_cap_alone_also_degrades(monkeypatch):
    monkeypatch.setattr(config, "MONTHLY_BUDGET_USD", 50.0)
    _spend(50.0)
    state = limits.budget_state()
    assert state["level"] == limits.DEGRADED and [p["period"][:6] for p in state["periods"]] == ["month:"]
    client = FakeClient()
    ChatBot(session(), client).process_user_input("hi")
    assert client.calls == []


def test_budget_periods_are_utc_day_and_calendar_month():
    import datetime
    now = datetime.datetime(2026, 12, 31, 23, 0, tzinfo=datetime.timezone.utc)
    (day, _, day_start, day_end), (month, _, month_start, month_end) = limits._periods(now)
    assert (day, day_start, day_end) == ("day:2026-12-31", "2026-12-31", "2027-01-01")
    assert (month, month_start, month_end) == ("month:2026-12", "2026-12-01", "2027-01-01")


def test_unset_caps_are_reported_at_startup(monkeypatch):
    assert len(limits.unset_budget_warnings()) == 2
    monkeypatch.setattr(config, "DAILY_BUDGET_USD", 1.0)
    monkeypatch.setattr(config, "MONTHLY_BUDGET_USD", 20.0)
    assert limits.unset_budget_warnings() == []


# --- per-conversation caps ---------------------------------------------------------------------------------------

def _chat_with_history(client):
    ss = session()
    bot = ChatBot(ss, client)
    bot.process_user_input("first question")
    return ss, bot


def test_the_conversation_soft_cap_changes_the_routed_tier(monkeypatch):
    monkeypatch.setattr(config, "SCREEN_INPUTS", True)
    monkeypatch.setattr(config, "CONVERSATION_SOFT_CAP_USD", 0.50)
    ss, bot = _chat_with_history(FakeClient(message(text("answer one")), _screen("C"), _screen("C")))
    assert bot.route("why does my battery drain?") == "claude-sonnet-5-5"  # complex, under the cap: tier 2
    assert not ss.soft_capped
    _spend(0.50, ss.conversation_id)
    assert bot.route("why does my battery drain?") == "claude-haiku-5-5"  # over the soft cap: tier 1 only
    assert ss.soft_capped and "Conversation soft cap: tier 1 at most." in bot.reason
    assert bot.fallbacks == []  # no failover to a tier-2 model either


def test_the_conversation_hard_cap_answers_without_a_model(monkeypatch):
    monkeypatch.setattr(config, "CONVERSATION_SOFT_CAP_USD", 0.50)
    monkeypatch.setattr(config, "CONVERSATION_HARD_CAP_USD", 1.00)
    client = FakeClient(message(text("answer one")))
    ss, bot = _chat_with_history(client)
    _spend(1.00, ss.conversation_id)
    _spend(5.00)  # another chat's spend does not count against this one
    assert bot.process_user_input("and another thing") == TEXT[ss.lang]["conversation_cap"]
    assert len(client.calls) == 1  # only the first turn's call
    assert db.load_messages(ss.conversation_id)[-1]["hidden"] and not db.list_tickets(ss.conversation_id)
    # A new conversation in the same session starts from zero.
    bot.new_conversation()
    assert limits.conversation_level(ss.conversation_id) == limits.OK


# --- loop guard ---------------------------------------------------------------------------------------------------

def test_a_model_that_repeats_the_same_tool_call_is_stopped_by_the_guard():
    request = {"request_type": "how_to", "plate": "", "summary": "How to export a report", "contact_name": "Nikos",
               "contact_phone": "", "preferred_contact_time": "mornings", "language": "en", "urgency": "medium"}
    client = FakeClient(*[message(tool_use("create_support_request", request, id=f"toolu_{n}")) for n in range(4)])
    ss = session()
    reply = ChatBot(ss, client).process_user_input("open a ticket")
    assert len(client.calls) == 2  # the repeat is not run and the model is not called again
    assert reply == TOOL_LIMIT_REPLY[ss.lang]
    audit = db.list_tool_calls(ss.conversation_id)
    # The first call is rejected (no phone); the model sends it again unchanged: the classic loop.
    assert [a["status"] for a in audit] == ["invalid", "loop_guard"]
    assert audit[0]["args_hash"] == audit[1]["args_hash"]
    with db.connect() as conn:
        statuses = [r[0] for r in conn.execute("SELECT status FROM usage_log WHERE purpose = 'reply' ORDER BY id")]
    assert statuses == ["ok", "loop_guard"]
    # Stored history stays valid: every tool_use has its tool_result, and the turn ends on the canned text.
    rows = db.load_messages(ss.conversation_id)
    uses = [b["id"] for r in rows if isinstance(r["content"], list) for b in r["content"] if b["type"] == "tool_use"]
    results = [b["tool_use_id"] for r in rows if isinstance(r["content"], list) for b in r["content"]
               if b["type"] == "tool_result"]
    assert uses == results == ["toolu_0"]
    assert rows[-1]["content"] == [{"type": "text", "text": TOOL_LIMIT_REPLY[ss.lang]}]


def test_the_guard_counts_per_turn_and_by_arguments(monkeypatch):
    monkeypatch.setattr(config, "LOOP_GUARD_REPEATS", 2)
    request = {"reason": "angry", "summary": "wants a person", "urgency": "high", "contact_phone": ""}
    calls = [message(tool_use("escalate_to_human", request | {"summary": s}, id=f"t{n}"))
             for n, s in enumerate(["a", "a", "b", "a"])] + [message(text("done"))]
    client = FakeClient(*calls)
    ss = session()
    ChatBot(ss, client).process_user_input("person please")
    assert len(client.calls) == 4  # "a" twice is allowed at 2, "b" is new, the third "a" stops the turn
    assert db.list_tool_calls(ss.conversation_id)[-1]["status"] == "loop_guard"


# --- rate limits -------------------------------------------------------------------------------------------------

def test_the_n_plus_first_request_in_a_window_is_refused_without_touching_the_model(monkeypatch):
    monkeypatch.setattr(config, "RATE_SESSION_BURST", 3.0)
    monkeypatch.setattr(config, "RATE_SESSION_PER_MIN", 0.001)  # no meaningful refill during the test
    client = FakeClient(*[message(text(f"answer {n}")) for n in range(3)])
    ss = session()
    bot = ChatBot(ss, client)
    for n in range(3):
        assert bot.process_user_input(f"question {n}") == f"answer {n}"
    stored = len(db.load_messages(ss.conversation_id))
    assert bot.process_user_input("question 3") == TEXT[ss.lang]["rate_limited"]
    assert len(client.calls) == 3
    assert len(db.load_messages(ss.conversation_id)) == stored  # a refused message is not stored


def test_buckets_refill_and_the_ip_bucket_is_shared_across_sessions(monkeypatch):
    monkeypatch.setattr(config, "RATE_SESSION_BURST", 5.0)
    monkeypatch.setattr(config, "RATE_IP_BURST", 2.0)
    monkeypatch.setattr(config, "RATE_IP_PER_MIN", 60.0)  # one token a second
    assert limits.admit("s1", "203.0.113.7", now=1000.0)
    assert limits.admit("s2", "203.0.113.7", now=1000.0)
    assert not limits.admit("s3", "203.0.113.7", now=1000.0)  # a fresh session, same IP: refused
    assert limits.admit("s4", "198.51.100.1", now=1000.0)  # another IP is unaffected
    assert limits.admit("s3", "203.0.113.7", now=1001.0)  # a second later the IP bucket has one token again


def test_rate_buckets_never_hold_a_raw_ip():
    limits.admit("s1", "203.0.113.7", now=1.0)
    with db.connect() as conn:
        keys = [r[0] for r in conn.execute("SELECT key FROM rate_buckets")]
    assert "203.0.113.7" not in json.dumps(keys) and any(k.startswith("ip:") for k in keys)


def test_idle_rate_buckets_are_pruned_with_the_retention_purge():
    limits.admit("old", None, now=1.0)  # epoch 1970: long idle
    limits.admit("new", None)
    db.purge_older_than(90)
    with db.connect() as conn:
        assert [r[0] for r in conn.execute("SELECT key FROM rate_buckets")] == ["session:new"]


@pytest.mark.parametrize("hops, forwarded, expected", [
    (0, "6.6.6.6", "10.0.0.2"),                          # no trusted proxy: a browser-sent header is ignored
    (1, "6.6.6.6, 198.51.100.4", "198.51.100.4"),        # one proxy: the entry it appended, not the forged one
    (2, "6.6.6.6, 198.51.100.4, 10.0.0.9", "198.51.100.4"),
    (1, "", "10.0.0.2"),                                 # header missing: the direct peer
    (3, "198.51.100.4", "198.51.100.4"),                 # fewer entries than hops: the leftmost there is
])
def test_client_ip_trusts_only_proxy_set_entries(hops, forwarded, expected):
    assert limits.client_ip({"X-Forwarded-For": forwarded}, "10.0.0.2", hops) == expected


def test_client_ip_without_a_direct_peer():
    assert limits.client_ip({}, None, 0) is None


@pytest.mark.parametrize("env, expected", [(None, (0.25, 1.0)), ("", (0.25, 1.0)), ("0", (None, None)),
                                           ("0.40", (0.40, 0.40))])
def test_conversation_cap_defaults_and_zero_switches_off(monkeypatch, env, expected):
    """Decided 2026-12-06: $0.25 soft / $1.00 hard unless .env says otherwise; empty = default, 0 = off."""
    for name in ("CONVERSATION_SOFT_CAP_USD", "CONVERSATION_HARD_CAP_USD"):
        monkeypatch.delenv(name, raising=False) if env is None else monkeypatch.setenv(name, env)
    caps = (config._usd("CONVERSATION_SOFT_CAP_USD", "0.25"), config._usd("CONVERSATION_HARD_CAP_USD", "1.00"))
    assert caps == expected
