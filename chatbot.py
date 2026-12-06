"""All model calls go through ChatBot.

History rule: customer text is redacted before the model sees it, and the stored history is exactly what
was sent, thinking blocks included. History is append-only, so a resumed conversation replays the same
bytes and the thinking blocks stay valid. Competitor filtering and [CONFIRM] stripping touch only what is
displayed.
"""
import functools
import json
import re

import anthropic

import config
import db
import escalation
import providers
import routing
import tools
from guardrails import (filter_competitors, handoff_category, is_unresolved, known_tokens, parse_safety_keywords,
                        redact_pii, safety_category, screen_input, strip_confirm, strip_confirm_stream,
                        ungrounded_figures, unmask)
from i18n import TEXT
from prompts import LANGUAGES, identity, safety_keywords, seed_messages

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


@functools.cache
def _default_client():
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
        self._usage = []  # this turn's API calls, logged to usage_log once the turn is saved
        self.reason = None  # why this turn's model was chosen (routing.explain), logged on reply rows
        self._title = ""
        self._tool_failed = False  # a tool raised during this turn (a C2 handoff trigger)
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
                self.ss.display.append({"role": "assistant", "content": self._display(text),
                                        "message_id": None if r["hidden"] else r["id"], "model": r["model"]})
        self.ss.conversation_id = conversation_id
        self.ss.lang = conversation["language"] if conversation["language"] in LANGUAGES else LANGUAGES[0]
        tickets = db.list_tickets(conversation_id)
        self.ss.handoff_ticket = tickets[0]["id"] if tickets else None
        self.ss.handoff_urgency = tickets[0]["urgency"] if tickets else None
        self.ss.unresolved_turns = 0
        self.ss.abuse_turns = 0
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

    def _save(self, title, messages, hidden=False, model=None, safety_category=None, grounding_flags=None):
        self.last_message_id = db.append_messages(self._conversation_id(title), messages, hidden=hidden, model=model,
                                                  safety_category=safety_category, grounding_flags=grounding_flags)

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

    def _log_usage(self, model, purpose, usage):
        self._usage.append({"provider": config.MODELS.get(model, {}).get("provider", "anthropic"), "model": model,
                            "purpose": purpose, **usage, "cost_usd": routing.cost(model, usage),
                            "reason": self.reason if purpose == "reply" else None})

    def _flush_usage(self, conversation_id, message_id):
        if self._usage:
            db.record_usage([r | {"conversation_id": conversation_id, "message_id": message_id} for r in self._usage])
        self._usage = []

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
        start = len(self.ss.messages)
        self.ss.messages.append({"role": "user", "content": text})
        try:
            for number, candidate in enumerate(candidates, start=1):
                self.last_model, shown = candidate, False
                try:
                    for chunk in strip_confirm_stream(self._run_turn(start, candidate)):
                        shown = True
                        yield unmask(chunk, self.ss.pii)
                    break
                except Exception as exc:
                    # Retry only if nothing reached the customer and no tool ran (a retry must not repeat a ticket).
                    if shown or len(self.ss.messages) > start + 1 or number == len(candidates):
                        raise
                    self.reason += (f" {candidate} failed before replying ({type(exc).__name__}); "
                                    f"fell back to {candidates[number]}.")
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
        self.last_reply = self._display(reply)
        # C3: figures with no source are flagged next to the message for staff review; the stored text is unchanged.
        tool_results = [b["content"] for m in turn if isinstance(m["content"], list) for b in m["content"]
                        if isinstance(b, dict) and b.get("type") == "tool_result"]
        flags = ungrounded_figures(reply, [self.ss.messages[0]["content"], *tool_results])
        self._save(text, turn, model=self.last_model, grounding_flags=flags)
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
        """The latest real phone and plate the customer typed in this session (identity from session state)."""
        def latest(kind):
            return next((v for k, v in reversed(list(self.ss.pii.items())) if k.startswith(f"[{kind}_") and v), None)
        return {"contact_phone": latest("PHONE"), "plate": latest("PLATE")}

    def _run_turn(self, start, model):
        # Trim once per turn: a window that shifted between tool rounds would change the prefix
        # this turn's thinking blocks are bound to.
        history = self._trimmed()
        for round_number in range(config.MAX_TOOL_ROUNDS + 1):
            messages = history + self.ss.messages[start + 1:]
            with self._stream(messages, model) as stream:
                yield from stream.text_stream
                final = stream.get_final_message()
            self._log_usage(model, "reply", self._usage_of(final, messages))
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
        if func_name not in ("create_support_request", "escalate_to_human"):
            return {"error": f"Unknown tool: {func_name}"}
        error = tools.validate_request(func_params)
        if error:
            return {"error": error}
        contact = {}
        for field in ("contact_phone", "plate"):
            value = func_params.get(field, "")
            if UNRESOLVED.search(unmask(value, self.ss.pii)):
                return {"error": FORGOTTEN_DETAIL}
            contact[field] = unmask(value, self.ss.pii)
        kind = "request" if func_name == "create_support_request" else "escalation"
        params = func_params | {"language": self.ss.lang}  # from the session, not the model
        cid = self._conversation_id(self._title)
        # shortcut: a code-triggered ticket earlier in the chat does not stop this one, so staff may see two
        # tickets on one conversation; dedupe here if that becomes a problem.
        ticket = escalation.create_handoff(cid, kind, params, contact)
        db.set_handoff_reason(cid, f"model_{kind}")
        self.ss.handoff_ticket, self.ss.handoff_urgency = ticket, params.get("urgency")
        return {"request_number": f"REQ-{ticket}",
                "message": "Give the customer this request number. A person will follow up."}
