"""All model calls go through ChatBot.

History rule: customer text is redacted before the model sees it, and the stored history is exactly what
was sent, thinking blocks included. History is append-only, so a resumed conversation replays the same
bytes and the thinking blocks stay valid. Competitor filtering and [CONFIRM] stripping touch only what is
displayed.
"""
import functools
import hashlib
import json
import logging
import re
import time
import uuid

import anthropic

import config
import db
import escalation
import logs
import providers
import routing
import tools
from guardrails import (_norm, filter_competitors, handoff_category, is_unresolved, known_tokens, output_flags,
                        parse_safety_keywords, redact_pii, safety_category, screen_input, strip_confirm,
                        strip_confirm_stream, ungrounded_figures, unmask)
from i18n import TEXT
from prompts import LANGUAGES, PROTECTED_CATEGORIES, identity, safety_keywords, seed_messages

# Lets the API drop (not reject) a replayed thinking block whose history changed, e.g. after a
# knowledge edit or MAX_HISTORY trimming; the turn then runs without that reasoning.
BINDING_BETA = "thinking-binding-controls-2026-08-01"
# Shown in the conversation's language only (the customer picks Greek or English).
FALLBACK_REPLY = {
    "el": "Συγγνώμη, δεν μπορώ να βοηθήσω με αυτό εδώ. Μπορώ να καταχωρήσω ένα αίτημα για να σας καλέσει συνάδελφος.",
    "en": "Sorry, I can't help with that here. I can open a request so a colleague calls you back.",
}
TOOL_LIMIT_REPLY = {
    "el": "Συγγνώμη, δεν μπόρεσα να ολοκληρώσω το αίτημα. Δοκιμάστε ξανά ή ζητήστε να σας καλέσει συνάδελφος.",
    "en": "Sorry, I couldn't finish that request. Please try again or ask for a colleague to call you.",
}


# C2: after this many unresolved turns in a row a ticket is created; one turn earlier the UI offers a person.
UNRESOLVED_LIMIT = 3
_REQUEST_TYPE = {"billing_dispute": "billing", "cancellation_refund": "cancellation_or_transfer"}
# C1: the canned reply (i18n key) and ticket urgency per safety category; any other category gets the police-first reply.
_SAFETY_REPLY = {"self_harm": "self_harm_reply", "abuse": "abuse_reply"}
_SAFETY_URGENCY = {"abuse": "high"}
# Abusive messages in a chat before the boundary reply replaces the model ([CONFIRM] docs/OPEN_ITEMS.md).
# shortcut: counted in session state, so reopening a chat restarts the count; store it if that matters.
ABUSE_LIMIT = 2


# A token whose real value this session does not know (typed before a restart, or a generic token).
UNRESOLVED = re.compile(r"\[(?:PHONE|PLATE)(?:_\d+)?\]")
# A tool error for the model, which relays it in the conversation's language.
FORGOTTEN_DETAIL = "The customer's phone number or plate from earlier is no longer available. Ask them to type it again."
# C4 / S4 tool results for the model, which relays them in the conversation's language.
NOT_FROM_CUSTOMER = ("The {field} must be exactly what the customer typed in this chat (or its token, such as "
                     "[PHONE_1]). Ask the customer for it.")
TICKET_MESSAGE = "Give the customer this request number. A person will follow up."
TICKET_CAP = ("This chat already has the most requests allowed ({numbers}). Do not open another. Tell the customer "
              "a colleague will follow up on the open request, and that they can also use the Talk to a person button.")
CONFIRM_FIRST = ("Not submitted yet. Read back the request type, plate, short summary and contact phone to the "
                 "customer and ask them to reply yes to submit. Call the tool again after they confirm.")


log = logging.getLogger(__name__)
# A failed attempt's row (O1). shortcut: a stream that failed after the provider billed some tokens is logged as 0
# tokens; read the stream's partial usage snapshot if those costs ever matter.
_NO_USAGE = {"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0, "cache_write_tokens": 0,
             "estimated": False}


def _ms(started):
    return int((time.monotonic() - started) * 1000)


def _request_id(stream):
    try:
        return getattr(stream, "request_id", None)  # Anthropic streams only; provider streams have none
    except Exception:  # the property reads the HTTP response, which may not exist after a failure
        return None


@functools.cache
def _default_client():
    # shortcut: the SDK retries 429/5xx twice on its own and those retries get no usage_log row; set max_retries=0
    # and retry in ChatBot when O2 adds retry classification. [CONFIRM] docs/OPEN_ITEMS.md
    return anthropic.Anthropic()  # credentials from the environment; never passed in code


def _block_dict(block):
    """SDK content block -> the JSON we store and replay. Thinking blocks are kept verbatim."""
    if block.type == "text":
        return {"type": "text", "text": block.text}
    if block.type == "thinking":
        return {"type": "thinking", "thinking": block.thinking, "signature": block.signature}
    if block.type == "redacted_thinking":
        return {"type": "redacted_thinking", "data": block.data}
    if block.type == "tool_use":
        return {"type": "tool_use", "id": block.id, "name": block.name, "input": block.input}
    return block.model_dump(mode="json", exclude_none=True)


def _is_plain_user(message):
    if message["role"] != "user":
        return False
    content = message["content"]
    return isinstance(content, str) or not any(b.get("type") == "tool_result" for b in content)


def _text_of(content):
    if isinstance(content, str):
        return content
    return "".join(b["text"] for b in content if b.get("type") == "text")


class _TextBlock:
    type = "text"

    def __init__(self, text):
        self.text = text


class ChatBot:
    def __init__(self, session_state, client=None):
        self.ss = session_state
        self.client = client or _default_client()
        self.last_reply = ""
        self.last_model = None
        self.last_message_id = None
        self.fallbacks = []  # the rest of route()'s ranking, tried if the chosen model fails before replying
        self._usage = []  # this turn's API attempts, logged to usage_log once the turn is saved
        self._turn_id = None  # O1: shared by this turn's usage rows and log lines (logs.request_id)
        self._escalated_from = None  # the model that failed before the current fallback candidate
        self.reason = None  # why this turn's model was chosen (routing.explain), logged on reply rows
        self._title = ""
        self._tool_failed = False  # a tool raised during this turn (a C2 handoff trigger)
        self._turn_start = 0  # index in ss.messages where this turn's customer message sits (C4 confirmation)
        if getattr(self.ss, "lang", None) not in LANGUAGES:
            self.ss.lang = LANGUAGES[0]
        if not hasattr(self.ss, "session_conversation_ids"):  # the sidebar history: this session's chats only
            self.ss.session_conversation_ids = []
        if not hasattr(self.ss, "messages"):
            self.new_conversation()
        if not hasattr(self.ss, "pii"):  # sessions started before phones and plates were numbered
            self.ss.pii = {}

    # --- conversation state -------------------------------------------------------------

    def new_conversation(self):
        lessons = db.active_lessons()
        content = db.current_content()
        self.ss.lesson_ids = [lesson["id"] for lesson in lessons]
        self.ss.content_revision_ids = [c["revision_id"] for c in content]
        self.ss.messages = seed_messages(content, [lesson["text"] for lesson in lessons])
        self.ss.display = []
        self.ss.conversation_id = None
        self.ss.handoff_ticket = None
        self.ss.handoff_urgency = None
        # shortcut: kept in session state only, so reopening a chat restarts the count; store it if that matters.
        self.ss.unresolved_turns = 0
        self.ss.abuse_turns = 0
        self.ss.confirm_pending_turn = None  # C4: turn in which a create_support_request readback was asked for
        self.ss.last_model = None  # for routing: a warm Claude cache makes staying on that model cheaper
        # token -> real phone or plate, for this browser session only: never stored, never sent to the model.
        self.ss.pii = {}

    def load_conversation(self, conversation_id):
        conversation = db.get_conversation(conversation_id)
        if conversation is None:
            return self.new_conversation()
        rows = db.load_messages(conversation_id)
        self.ss.lesson_ids = conversation["lesson_ids"]
        # Conversations from before staff-managed content froze nothing: they get today's content.
        self.ss.content_revision_ids = conversation["content_revision_ids"] or [
            c["revision_id"] for c in db.current_content()]
        content = db.content_by_revision_ids(self.ss.content_revision_ids)
        self.ss.messages = seed_messages(content, db.lessons_by_ids(self.ss.lesson_ids)) + [
            {"role": r["role"], "content": r["content"]} for r in rows if not r["hidden"]
        ]
        # Real values from an earlier session are gone; reserve their tokens so new numbers never collide.
        self.ss.pii = dict.fromkeys(known_tokens(json.dumps([r["content"] for r in rows])))
        self.ss.display = []
        for r in rows:
            text = _text_of(r["content"])
            if r["role"] == "user" and _is_plain_user(r) and text:
                self.ss.display.append({"role": "user", "content": text})
            elif r["role"] == "assistant" and text:
                # S3: a withheld reply stays withheld on reload; the stored text is unchanged.
                shown = FALLBACK_REPLY.get(conversation["language"], FALLBACK_REPLY["el"]) if r["output_flags"] \
                    else self._display(text)
                self.ss.display.append({"role": "assistant", "content": shown,
                                        "message_id": None if r["hidden"] else r["id"], "model": r["model"]})
        self.ss.conversation_id = conversation_id
        self.ss.lang = conversation["language"] if conversation["language"] in LANGUAGES else LANGUAGES[0]
        tickets = db.list_tickets(conversation_id)
        self.ss.handoff_ticket = tickets[0]["id"] if tickets else None
        self.ss.handoff_urgency = tickets[0]["urgency"] if tickets else None
        self.ss.unresolved_turns = 0
        self.ss.abuse_turns = 0
        self.ss.confirm_pending_turn = None
        self.ss.last_model = next((r["model"] for r in reversed(rows) if r["model"]), None)

    def _conversation_id(self, title):
        if self.ss.conversation_id is None:
            self.ss.conversation_id = db.create_conversation(  # IP and browser: staff audit only, never sent
                title[:60], self.ss.lesson_ids, self.ss.content_revision_ids, self.ss.lang,
                getattr(self.ss, "client_ip", None), getattr(self.ss, "user_agent", None),
                getattr(self.ss, "disclosure_shown_at", None))  # set by app.py when the AI notice renders
            self.ss.session_conversation_ids.append(self.ss.conversation_id)
        return self.ss.conversation_id

    def _prepare(self, user_input):
        """What the model (and the database) gets: capped and, with REDACT_STORED, PII-redacted."""
        text = user_input[: config.MAX_INPUT_CHARS]
        return redact_pii(text, self.ss.pii) if config.REDACT_STORED else text

    def _display(self, text):
        """What the customer sees: competitor names and [CONFIRM] markers removed, their own details shown."""
        return unmask(strip_confirm(filter_competitors(text)), self.ss.pii)

    def _save(self, title, messages, hidden=False, model=None, safety_category=None, grounding_flags=None,
              output_flags=None):
        self.last_message_id = db.append_messages(self._conversation_id(title), messages, hidden=hidden, model=model,
                                                  safety_category=safety_category, grounding_flags=grounding_flags,
                                                  output_flags=output_flags)

    def _protected_texts(self):
        """S3: what a reply must not repeat: the system prompt and this conversation's frozen guardrail items."""
        content = db.content_by_revision_ids(getattr(self.ss, "content_revision_ids", []))
        return [identity(self.ss.lang)] + [c["body"] for c in content if c["category"] in PROTECTED_CATEGORIES]

    def _withheld(self, reply, protected):
        """S3 output check: the reasons to withhold this reply from display ([] = show it). Read-only."""
        cid = self.ss.conversation_id
        tickets = [t["id"] for t in db.list_tickets(cid)] if cid and "REQ-" in reply else []
        return output_flags(reply, protected, [self.ss.messages[0]["content"], self._customer_text()], tickets)

    def save_hidden_turn(self, user_input, reply):
        """Record a screened-out exchange. It is stored but never sent to the model."""
        text = self._prepare(user_input)
        self._save(text, [{"role": "user", "content": text}, {"role": "assistant", "content": reply}], hidden=True)
        self._flush_usage(self.ss.conversation_id, self.last_message_id)

    def safety_turn(self, user_input):
        """C1 pre-check, before any model call (the Haiku screen included). On a theft, danger or abuse keyword:
        store the turn as ordinary history with a fixed reply, open an escalation ticket, and return the reply.
        Returns None when nothing matched. The raw text is checked locally; only redacted text is stored."""
        category = safety_category(user_input[: config.MAX_INPUT_CHARS], parse_safety_keywords(safety_keywords()))
        if category == "abuse":  # S5: the first insult still gets an answer; frustration often hides a real problem
            self.ss.abuse_turns = getattr(self.ss, "abuse_turns", 0) + 1
            if self.ss.abuse_turns < ABUSE_LIMIT:
                return None
        if category is None:
            return None
        text = self._prepare(user_input)
        reply = TEXT[self.ss.lang][_SAFETY_REPLY.get(category, "safety_reply")]
        turn = [{"role": "user", "content": text}, {"role": "assistant", "content": [{"type": "text", "text": reply}]}]
        self.ss.messages.extend(turn)
        self._save(text, turn, safety_category=category)
        self.last_reply, self.last_model = reply, None
        self.request_human(category, category=category, urgency=_SAFETY_URGENCY.get(category, "urgent"))
        return reply

    # --- usage audit ------------------------------------------------------------------------

    def _log_usage(self, model, purpose, usage, **trace):
        """One row per API attempt (O1). trace: status, error_class, timings, request id, stop reason, ...
        Cost is computed here, once, from the frozen prices of config.PRICE_VERSION."""
        if not self._usage:
            self._turn_id = uuid.uuid4().hex
            logs.request_id.set(self._turn_id)
        row = {"provider": config.MODELS.get(model, {}).get("provider", "anthropic"), "model": model,
               "purpose": purpose, "status": "ok", **usage, **trace, "cost_usd": routing.cost(model, usage),
               "reason": self.reason if purpose == "reply" else None, "turn_id": self._turn_id,
               "attempt_no": len(self._usage) + 1, "price_version": config.PRICE_VERSION,
               "escalated_from": self._escalated_from if purpose == "reply" else None}
        self._usage.append(row)
        log.info("model_attempt", extra={k: row[k] for k in logs.FIELDS if k in row})

    def _flush_usage(self, conversation_id, message_id):
        if self._usage:
            db.record_usage([r | {"conversation_id": conversation_id, "message_id": message_id} for r in self._usage])
        self._usage, self._turn_id, self._escalated_from = [], None, None

    # --- model calls ----------------------------------------------------------------------

    def _params(self, messages, max_tokens, model):
        params = {
            "model": model, "max_tokens": max_tokens, "system": identity(self.ss.lang), "tools": config.TOOLS,
            "messages": messages, "betas": [BINDING_BETA],
            "thinking": {"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "drop_block"}},
            "cache_control": {"type": "ephemeral"},  # caches the conversation so far; the seed has its own breakpoint
        }
        if config.EFFORT:
            params["output_config"] = {"effort": config.EFFORT}
        return params

    def _trimmed(self):
        """Seed + the last MAX_HISTORY messages, never starting the tail with a tool_result or assistant turn."""
        seed, tail = self.ss.messages[:2], self.ss.messages[2:][-config.MAX_HISTORY:]
        while tail and not _is_plain_user(tail[0]):
            tail = tail[1:]
        return seed + tail

    def generate_message(self, messages, max_tokens, model=None):
        try:
            return self.client.beta.messages.create(**self._params(messages, max_tokens, model or config.FAST_MODEL))
        except anthropic.APIError as exc:
            return {"error": str(exc)}

    def route(self, user_input):
        """The cheapest capable model for this turn (routing.rank), or None if the Haiku screen blocked it.
        The rest of the ranking becomes self.fallbacks."""
        tier, verdict = 1, "screen off"
        if config.SCREEN_INPUTS:
            verdict, usage = screen_input(self.client, self._prepare(user_input))
            if usage:
                self._log_usage(config.FAST_MODEL, "screen", usage)
            if verdict == "block":
                if self._usage:
                    self._usage[-1]["reason"] = "Blocked by the Haiku screen; no model answered."
                return None
            tier = 1 if verdict == "simple" else 2
        history = self._trimmed()
        tail = history[2:] + [{"role": "user", "content": self._prepare(user_input)}]
        seed_tokens, tail_tokens = routing.estimate_tokens(history[:2]), routing.estimate_tokens(tail)
        last_model = getattr(self.ss, "last_model", None)
        ranked = routing.rank(tier, seed_tokens, tail_tokens, last_model)
        self.reason = routing.explain(verdict, tier, seed_tokens, tail_tokens, last_model, ranked)
        self.fallbacks = ranked[1:]
        return ranked[0]

    def stream_reply(self, user_input, model=None):
        """Yield reply text as it streams, running tools between rounds. Rolls history back on error.
        If the model fails before any text or tool call, the next model in self.fallbacks takes the turn."""
        model = model or config.FAST_MODEL
        candidates = [model] + [m for m in self.fallbacks if m != model]
        self.fallbacks = []
        self.reason = self.reason or f"No routing for this call; {model} was requested directly."
        text = self._prepare(user_input)
        self._title = text
        self._tool_failed = False
        start = self._turn_start = len(self.ss.messages)
        self.ss.messages.append({"role": "user", "content": text})
        protected = self._protected_texts()
        try:
            for number, candidate in enumerate(candidates, start=1):
                self.last_model, shown, streamed = candidate, False, ""
                try:
                    for chunk in strip_confirm_stream(self._run_turn(start, candidate)):
                        shown, streamed = True, streamed + chunk
                        # S3: stop showing the reply as soon as the output check trips; it is still stored as sent.
                        # shortcut: text before the tripping chunk was already shown; buffer the reply to avoid that.
                        if not self._withheld(streamed, protected):
                            yield unmask(chunk, self.ss.pii)
                    break
                except Exception as exc:
                    # Retry only if nothing reached the customer and no tool ran (a retry must not repeat a ticket).
                    if shown or len(self.ss.messages) > start + 1 or number == len(candidates):
                        raise
                    self.reason += (f" {candidate} failed before replying ({type(exc).__name__}); "
                                    f"fell back to {candidates[number]}.")
                    self._escalated_from = candidate
        except BaseException:
            del self.ss.messages[start:]
            self._flush_usage(self.ss.conversation_id, None)  # failed turns still cost tokens
            self.reason = None
            raise
        turn = self.ss.messages[start:]
        for message in turn:
            if message["role"] == "assistant":
                message["content"] = [_block_dict(b) for b in message["content"]]
        reply = "\n\n".join(_text_of(m["content"]) for m in turn if m["role"] == "assistant").strip()
        withheld = self._withheld(reply, protected)
        self.last_reply = FALLBACK_REPLY[self.ss.lang] if withheld else self._display(reply)
        # C3: figures with no source are flagged next to the message for staff review; the stored text is unchanged.
        tool_results = [b["content"] for m in turn if isinstance(m["content"], list) for b in m["content"]
                        if isinstance(b, dict) and b.get("type") == "tool_result"]
        flags = ungrounded_figures(reply, [self.ss.messages[0]["content"], *tool_results])
        self._save(text, turn, model=self.last_model, grounding_flags=flags, output_flags=withheld)
        self._flush_usage(self.ss.conversation_id, self.last_message_id)
        self.ss.last_model = self.last_model
        self.reason = None
        self._after_turn(text, self.last_reply)

    # --- human handoff (C2): no model call ------------------------------------------------

    def _after_turn(self, customer_text, reply):
        """Code-level handoff triggers, checked after every saved turn. The first that fires opens a ticket."""
        unresolved = is_unresolved(reply) or any(r[self.ss.lang] in reply for r in (FALLBACK_REPLY, TOOL_LIMIT_REPLY))
        self.ss.unresolved_turns = getattr(self.ss, "unresolved_turns", 0) + 1 if unresolved else 0
        if self.ss.handoff_ticket:
            return
        trigger = (handoff_category(customer_text) or ("tool_failure" if self._tool_failed else None)
                   or ("unresolved" if self.ss.unresolved_turns >= UNRESOLVED_LIMIT else None))
        if trigger:
            self.request_human(trigger)

    def request_human(self, trigger, category=None, urgency="high"):
        """Open an escalation ticket for a person, without any model call: the "Talk to a person" button, the
        code triggers and the C1 safety pre-check all end here. Returns the ticket id (the existing one if this
        chat already has a ticket, unless this one is urgent and the existing one is not)."""
        if self.ss.handoff_ticket and (urgency != "urgent" or getattr(self.ss, "handoff_urgency", None) == "urgent"):
            return self.ss.handoff_ticket
        history = self.ss.messages[2:]  # stored history: customer text is already redacted
        words = [_text_of(m["content"]) for m in history if _is_plain_user(m) and _text_of(m["content"])]
        blocks = [(m["role"], b) for m in history if isinstance(m["content"], list) for b in m["content"]]
        category = category or (handoff_category(words[-1]) if words else None)
        cid = self._conversation_id(words[-1] if words else TEXT[self.ss.lang]["talk_to_person"])
        payload = {
            "trigger": trigger, "category": category or "general", "language": self.ss.lang,
            "session_conversation_ids": list(self.ss.session_conversation_ids),  # no login: the session is the id
            "customer_words": words,
            "bot_said": [_text_of(m["content"]) for m in history if m["role"] == "assistant" and _text_of(m["content"])],
            "bot_tried": [b["name"] for role, b in blocks if b.get("type") == "tool_use"],
            "tool_errors": [b["content"] for role, b in blocks if b.get("type") == "tool_result" and b.get("is_error")],
        }
        fields = {"reason": trigger, "summary": (words[-1] if words else trigger)[:300], "urgency": urgency,
                  "request_type": _REQUEST_TYPE.get(category, "other"), "language": self.ss.lang,
                  "payload": json.dumps(payload, ensure_ascii=False)}
        ticket = escalation.create_handoff(cid, "escalation", fields, self._session_contact())
        db.set_handoff_reason(cid, trigger)
        self.ss.handoff_ticket, self.ss.handoff_urgency = ticket, urgency
        return ticket

    def _session_contact(self):
        """The latest real phone, plate and name the customer typed in this session (identity from session state)."""
        def latest(kind):
            return next((v for k, v in reversed(list(self.ss.pii.items())) if k.startswith(f"[{kind}_") and v), None)
        return {"contact_phone": latest("PHONE"), "plate": latest("PLATE"), "contact_name": latest("NAME")}

    def _run_turn(self, start, model):
        # Trim once per turn: a window that shifted between tool rounds would change the prefix
        # this turn's thinking blocks are bound to.
        history = self._trimmed()
        for round_number in range(config.MAX_TOOL_ROUNDS + 1):
            messages = history + self.ss.messages[start + 1:]
            started, ttft, stream = time.monotonic(), None, None
            try:
                with self._stream(messages, model) as stream:
                    for chunk in stream.text_stream:
                        ttft = _ms(started) if ttft is None else ttft
                        yield chunk
                    final = stream.get_final_message()
            except BaseException as exc:  # O1: a failed attempt still gets its row; only the type name, never str(exc)
                status = ("cancelled" if isinstance(exc, (GeneratorExit, KeyboardInterrupt))
                          else "partial" if ttft is not None else "error")
                self._log_usage(model, "reply", _NO_USAGE, status=status, error_class=type(exc).__name__,
                                http_status=getattr(exc, "status_code", None), ttft_ms=ttft, total_ms=_ms(started),
                                provider_request_id=_request_id(stream))
                raise
            looped = final.stop_reason == "tool_use" and round_number >= config.MAX_TOOL_ROUNDS
            self._log_usage(model, "reply", self._usage_of(final, messages), status="loop_guard" if looped else "ok",
                            ttft_ms=ttft, total_ms=_ms(started), provider_request_id=_request_id(stream),
                            response_model=getattr(final, "model", None), stop_reason=final.stop_reason,
                            tool_calls_count=sum(b.type == "tool_use" for b in final.content))
            if final.stop_reason == "tool_use" and round_number < config.MAX_TOOL_ROUNDS:
                self.ss.messages.append({"role": "assistant", "content": final.content})
                self.ss.messages.append({"role": "user", "content": self._run_tools(final.content)})
                if any(b.type == "text" for b in final.content):
                    yield "\n\n"
                continue
            texts = [b for b in final.content if b.type == "text"]
            if final.stop_reason == "tool_use":
                content, extra = [], TOOL_LIMIT_REPLY[self.ss.lang]
            elif final.stop_reason == "refusal" or not texts:
                content, extra = texts, FALLBACK_REPLY[self.ss.lang]
            else:  # keep thinking + text; drop a tool_use cut off by max_tokens (it has no result)
                content, extra = [b for b in final.content if b.type != "tool_use"], None
            if extra:
                yield ("\n\n" if texts else "") + extra
                content = content + [_TextBlock(extra)]
            self.ss.messages.append({"role": "assistant", "content": content})
            return

    def _stream(self, messages, model):
        provider = config.MODELS.get(model, {}).get("provider", "anthropic")
        if provider == "anthropic":
            return self.client.beta.messages.stream(**self._params(messages, config.MAX_TOKENS, model))
        return providers.stream(provider, model, identity(self.ss.lang), messages, config.MAX_TOKENS)

    @staticmethod
    def _usage_of(final, messages):
        usage = getattr(final, "usage", None)
        if isinstance(usage, dict):  # Gemini / Ollama, already in our shape
            return usage
        if isinstance(getattr(usage, "input_tokens", None), int):
            return routing.anthropic_usage(usage)
        # The provider reported nothing: estimate, and flag the row as estimated.
        reply = [getattr(b, "text", "") for b in final.content]
        return {"input_tokens": routing.estimate_tokens(messages), "output_tokens": routing.estimate_tokens(reply),
                "cache_read_tokens": 0, "cache_write_tokens": 0, "estimated": True}

    def _run_tools(self, content):
        results = []
        for block in content:
            if block.type != "tool_use":
                continue
            try:
                output = self.handle_tool_use(block.name, block.input)
            except Exception as exc:
                self._tool_failed = True  # a real failure, not a validation error the model can fix
                output = {"error": f"Tool failed: {exc}"}
            results.append({"type": "tool_result", "tool_use_id": block.id,
                            "content": json.dumps(output), "is_error": "error" in output})
        return results

    def process_user_input(self, user_input, model=None):
        """Non-UI callers: run a turn and return the full reply text."""
        if self.safety_turn(user_input):
            return self.last_reply
        for _ in self.stream_reply(user_input, model):
            pass
        return self.last_reply

    def handle_tool_use(self, func_name, func_params):
        """S4: every tool call writes exactly one tool_audit row, whatever the outcome (a raised error included)."""
        cid = self._conversation_id(self._title)
        args = json.dumps(func_params, sort_keys=True, ensure_ascii=False, default=str)
        audit = functools.partial(db.record_tool_call, cid, str(func_name)[:100],
                                  hashlib.sha256(args.encode()).hexdigest(), model=self.last_model)
        try:
            status, output = self._dispatch(cid, func_name, func_params)
        except Exception:
            audit(status="error")
            raise
        audit(status=status)
        return output

    def _customer_text(self):
        """Everything the customer typed in this chat, as stored (redacted): the model saw exactly this, so a raw
        phone or plate it writes that is not in here was not given by the customer."""
        return "\n".join(_text_of(m["content"]) for m in self.ss.messages[2:] if _is_plain_user(m))

    def _dispatch(self, cid, func_name, func_params):
        """(audit status, tool output). Order: validate, identity, duplicate, cap, confirmation, create."""
        error = tools.validate_args(func_name, func_params)
        if error:
            return ("unknown_tool" if func_name not in tools.SCHEMAS else "invalid"), {"error": error}
        error = tools.validate_request(func_params)
        if error:
            return "invalid", {"error": error}
        contact, said = {}, self._customer_text()
        for field in ("contact_phone", "plate"):
            value = func_params[field] if field in func_params else ""
            if UNRESOLVED.search(unmask(value, self.ss.pii)):
                return "invalid", {"error": FORGOTTEN_DETAIL}
            if value.strip() and value.strip() not in said and value.strip() not in self.ss.pii:  # identity comes from the session, never the model
                return "invalid", {"error": NOT_FROM_CUSTOMER.format(field=field)}
            contact[field] = unmask(value, self.ss.pii)
        if "contact_name" in func_params:  # a name is not identity: no "from the customer" check, only its token
            contact["contact_name"] = unmask(func_params["contact_name"], self.ss.pii)
        key =hashlib.sha256(" ".join(_norm(func_params["summary"]).split()).encode()).hexdigest()
        if existing := db.ticket_by_key(cid, key):
            return "duplicate", {"request_number": f"REQ-{existing}", "message": TICKET_MESSAGE}
        tickets = db.list_tickets(cid)
        if len(tickets) >= config.MAX_TICKETS_PER_CONVERSATION:
            numbers = ", ".join(f"REQ-{t['id']}" for t in sorted(tickets, key=lambda t: t["id"]))
            return "capped", {"error": TICKET_CAP.format(numbers=numbers)}
        if func_name == "create_support_request" and not self._confirmed():
            self.ss.confirm_pending_turn = self._turn_start
            return "needs_confirmation", {"status": "needs_confirmation", "message": CONFIRM_FIRST}
        kind = "request" if func_name == "create_support_request" else "escalation"
        params = func_params | {"language": self.ss.lang}  # from the session, not the model
        params |= {f: tools.AI_MARK + params[f] for f in ("summary", "reason") if f in params}
        # shortcut: a code-triggered ticket earlier in the chat does not stop this one, so staff may see two
        # tickets on one conversation (the cap above bounds it).
        ticket = escalation.create_handoff(cid, kind, params, contact, idempotency_key=key)
        db.set_handoff_reason(cid, f"model_{kind}")
        self.ss.handoff_ticket, self.ss.handoff_urgency = ticket, params.get("urgency")
        self.ss.confirm_pending_turn = None
        return "ok", {"request_number": f"REQ-{ticket}", "message": TICKET_MESSAGE}

    def _confirmed(self):
        """C4: the customer said yes, in this turn, to a readback asked for in an earlier turn. Never model input."""
        pending = getattr(self.ss, "confirm_pending_turn", None)
        return pending is not None and pending < self._turn_start and tools.is_yes(self._title)
