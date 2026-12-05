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
import tools
from guardrails import (filter_competitors, known_tokens, redact_pii, screen_input, strip_confirm,
                        strip_confirm_stream, unmask)
from prompts import LANGUAGES, identity, seed_messages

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
        self._title = ""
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

    def _conversation_id(self, title):
        if self.ss.conversation_id is None:
            self.ss.conversation_id = db.create_conversation(
                title[:60], self.ss.lesson_ids, self.ss.content_revision_ids, self.ss.lang)
            self.ss.session_conversation_ids.append(self.ss.conversation_id)
        return self.ss.conversation_id

    def _prepare(self, user_input):
        """What the model (and the database) gets: capped and, with REDACT_STORED, PII-redacted."""
        text = user_input[: config.MAX_INPUT_CHARS]
        return redact_pii(text, self.ss.pii) if config.REDACT_STORED else text

    def _display(self, text):
        """What the customer sees: competitor names and [CONFIRM] markers removed, their own details shown."""
        return unmask(strip_confirm(filter_competitors(text)), self.ss.pii)

    def _save(self, title, messages, hidden=False, model=None):
        self.last_message_id = db.append_messages(self._conversation_id(title), messages, hidden=hidden, model=model)

    def save_hidden_turn(self, user_input, reply):
        """Record a screened-out exchange. It is stored but never sent to the model."""
        text = self._prepare(user_input)
        self._save(text, [{"role": "user", "content": text}, {"role": "assistant", "content": reply}], hidden=True)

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
        """The model for this turn, or None if the Haiku screen blocked the message."""
        if not config.SCREEN_INPUTS:
            return config.FAST_MODEL
        verdict = screen_input(self.client, self._prepare(user_input))
        return {"block": None, "simple": config.FAST_MODEL}.get(verdict, config.MODEL)

    def stream_reply(self, user_input, model=None):
        """Yield reply text as it streams, running tools between rounds. Rolls history back on error."""
        model = model or config.FAST_MODEL
        self.last_model = model
        text = self._prepare(user_input)
        self._title = text
        start = len(self.ss.messages)
        self.ss.messages.append({"role": "user", "content": text})
        try:
            for chunk in strip_confirm_stream(self._run_turn(start, model)):
                yield unmask(chunk, self.ss.pii)
        except BaseException:
            del self.ss.messages[start:]
            raise
        turn = self.ss.messages[start:]
        for message in turn:
            if message["role"] == "assistant":
                message["content"] = [_block_dict(b) for b in message["content"]]
        self.last_reply = self._display(
            "\n\n".join(_text_of(m["content"]) for m in turn if m["role"] == "assistant").strip())
        self._save(text, turn, model=model)

    def _run_turn(self, start, model):
        # Trim once per turn: a window that shifted between tool rounds would change the prefix
        # this turn's thinking blocks are bound to.
        history = self._trimmed()
        for round_number in range(config.MAX_TOOL_ROUNDS + 1):
            messages = history + self.ss.messages[start + 1:]
            with self.client.beta.messages.stream(**self._params(messages, config.MAX_TOKENS, model)) as stream:
                yield from stream.text_stream
                final = stream.get_final_message()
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

    def _run_tools(self, content):
        results = []
        for block in content:
            if block.type != "tool_use":
                continue
            try:
                output = self.handle_tool_use(block.name, block.input)
            except Exception as exc:
                output = {"error": f"Tool failed: {exc}"}
            results.append({"type": "tool_result", "tool_use_id": block.id,
                            "content": json.dumps(output), "is_error": "error" in output})
        return results

    def process_user_input(self, user_input, model=None):
        """Non-UI callers: run a turn and return the full reply text."""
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
        ticket = escalation.create_handoff(self._conversation_id(self._title), kind, params, contact)
        self.ss.handoff_ticket = ticket
        return {"request_number": f"REQ-{ticket}",
                "message": "Give the customer this request number. A person will follow up."}
