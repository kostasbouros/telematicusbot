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
import random
import re
import secrets
import threading
import time
import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import anthropic

import config
import store as db  # the data API: the app has no other way to its data (docs/api/DESIGN.md 9.1)
import escalation
import limits
import logs
import products
import providers
import routing
import tools
from guardrails import (ECHOED, _norm, filter_competitors, handoff_category, is_unresolved, known_tokens, output_flags,
                        parse_safety_keywords, redact_pii, safety_category, screen_input, source_ids,
                        strip_confirm_stream, strip_language_note, strip_markers, defuse_language_note, ungrounded_figures, unmask,
                        wrong_language,
                        GREEK_MAX_EN, GREEK_MIN_EL, LANGUAGE_MIN_LETTERS, greek_share)
import i18n
import language
from prompts import (PROTECTED_CATEGORIES, SEED_RENDERER_VERSION, business_hours_line, identity,
                     knowledge_tokens, safety_keywords, seed_messages, seed_text)

NO_SOURCE = "no source cited"  # K4: grounding flag for a v2+ reply that named no knowledge entry
WRONG_LANGUAGE = "reply not in the chat's language"  # audit F6: the toggle sets the language (C5)
# Lets the API drop (not reject) a replayed thinking block whose history changed, e.g. after a
# knowledge edit or MAX_HISTORY trimming; the turn then runs without that reasoning.
BINDING_BETA = "thinking-binding-controls-2026-08-01"


# C2: after this many unresolved turns in a row a ticket is created; one turn earlier the UI offers a person.
UNRESOLVED_LIMIT = 3
_REQUEST_TYPE = {"billing_dispute": "billing", "cancellation_refund": "cancellation_or_transfer"}
# C1: the canned reply (i18n key) and ticket urgency per safety category; any other category gets the police-first reply.
_SAFETY_REPLY = {"self_harm": "self_harm_reply", "abuse": "abuse_reply"}
_SAFETY_URGENCY = {"abuse": "medium"}  # evaluation 2026-12-18 #14: an insult alone does not raise urgency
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
TICKET_MESSAGE = ("Give the customer this request number and say a colleague will call them back. Do not say "
                  "you are connecting, transferring or handing over the chat, and do not promise a time.")
PRIVACY_MESSAGE = ("Give the customer this request number. Tell them the privacy team verifies their identity before it "
                   "acts and answers within one month. Do not say or hint whether any data about them exists, and do not "
                   "promise access or deletion. Do not say a colleague will call back at a time.")
TICKET_HOURS = " Colleagues call back during these hours: {hours}."
USE_UPDATE = ("This chat already has an open request for this vehicle ({number}). Do not open another: call "
              "update_request with what the customer added. If it is a different vehicle, ask for its plate first.")
NO_OPEN_REQUEST = "This chat has no open request to add to. Collect the details and call create_support_request."
DIFFERENT_VEHICLE = ("That plate belongs to another vehicle than this chat's open request. Call create_support_request "
                     "for it, after reading the details back.")
TICKET_CAP = ("This chat already has the most requests allowed ({numbers}). Do not open another. Tell the customer "
              "a colleague will follow up on the open request, and that they can also use the Talk to a person button.")
CONFIRM_FIRST = ("Not submitted yet. Read back the request type, plate, device ID (if the customer gave one), short "
                 "summary and contact phone to the customer and ask them to reply yes to submit. Call the tool again "
                 "after they confirm.")


log = logging.getLogger(__name__)
# A failed attempt's row (O1). shortcut: a stream that failed after the provider billed some tokens is logged as 0
# tokens; read the stream's partial usage snapshot if those costs ever matter.
_NO_USAGE = {"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0, "cache_write_tokens": 0,
             "estimated": False}


# O5: model calls in flight at once in this process (screen and reply attempts). Beyond it a call waits, queued.
_SLOTS = threading.BoundedSemaphore(config.MAX_CONCURRENT_MODEL_CALLS)
_sleep = time.sleep  # tests swap this for a no-op


class ReplyFailed(Exception):
    """No model answered this turn. The customer's message is stored and a manual retry is offered.
    The message is the exception's type name only, never its text."""


class PartialReply(ReplyFailed):
    """The reply broke off after its first words; they are stored with status 'partial' (O2)."""


class ModelBusy(Exception):
    """Every model slot stayed taken until the turn deadline (O5)."""


def _replayed(rows):
    """Stored rows -> the history a model sees: hidden turns and partial replies were never part of a request."""
    return [{"role": r["role"], "content": r["content"]} for r in rows if not r["hidden"] and r["status"] != "partial"]


def _ms(started):
    return int((time.monotonic() - started) * 1000)


def _request_id(stream):
    try:
        return getattr(stream, "request_id", None)  # Anthropic streams only; provider streams have none
    except Exception:  # the property reads the HTTP response, which may not exist after a failure
        return None


@functools.cache
def _default_client():
    # Credentials from the environment; never passed in code. No SDK retries: ChatBot retries (O2), so every
    # attempt gets its own usage_log row.
    return anthropic.Anthropic(max_retries=0)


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


def _args_hash(arguments):
    """SHA-256 of the canonical JSON arguments: the tool_audit hash and the O3 loop-guard key."""
    return hashlib.sha256(json.dumps(arguments, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def _is_plain_user(message):
    if message["role"] != "user":
        return False
    content = message["content"]
    return isinstance(content, str) or not any(b.get("type") == "tool_result" for b in content)


def _has_image(content):
    return not isinstance(content, str) and any(b.get("type") == "image" for b in content)


def _user_content(text, image):
    """C08: a plain string as before, or [image block, text block] (the image first; no empty text block, which the
    API refuses). `image` is guardrails.clean_image's (media_type, base64)."""
    if not image:
        return text
    block = {"type": "image", "source": {"type": "base64", "media_type": image[0], "data": image[1]}}
    return [block] + ([{"type": "text", "text": text}] if text else [])


# Audit F6: when the customer writes in the other script than the chat's language, the sent user turn ends with this
# note. The system prompt already says it, but a note next to the message is what the model follows (live evals
# 2026-12-09: L1 answered in Greek in an English chat). Stored as sent; _text_of strips it from everything shown.
LANGUAGE_NOTE = {
    "en": "The customer wrote in Greek, but this chat's language is English. Reply in English only.",
    "el": "This chat's language is Greek. Reply in Greek only, in Greek letters, even if the customer wrote in "
          "English or Greeklish.",
}
LANGUAGE_NOTE_TOGGLE = {  # the language rule's "offer once": only on the chat's first note
    "en": " Offer once, in one short sentence, that they can switch to Greek with the language toggle at the top.",
    "el": " If the message is in English (not Greeklish), offer once, in one short sentence, that they can switch "
          "to English with the language toggle at the top.",
}


def language_note(text, lang, offered):
    """F6: the note for a message written in the other script ("" otherwise, and for short messages and languages
    other than el/en). Greeklish in an English chat is Latin script, so it is not detected."""
    if lang not in LANGUAGE_NOTE or sum(ch.isalpha() for ch in text) < LANGUAGE_MIN_LETTERS:
        return ""
    share = greek_share(text)
    if (lang == "en" and share < GREEK_MIN_EL) or (lang == "el" and share > GREEK_MAX_EN):
        return ""
    return f"\n\n<language_note>{LANGUAGE_NOTE[lang]}{'' if offered else LANGUAGE_NOTE_TOGGLE[lang]}</language_note>"


# Evaluation 2026-12-18 #5: a reply that stops at the output limit is continued once. Sent to the model only, never stored.
CONTINUE_PROMPT = ("Continue your previous reply exactly where it stopped, in the same language and format. "
                   "Do not repeat anything and do not add an introduction.")
_SENTENCE_END = re.compile(r"[.!?…;·](?=\s|$)|\n")  # ; is the Greek question mark


def _complete_sentences(text):
    """A reply cut by the output limit, ended at its last complete sentence or line; unchanged when it has no end."""
    ends = [m.start() if m.group() == "\n" else m.end() for m in _SENTENCE_END.finditer(text)]
    return text[:max((e for e in ends if e > 0), default=len(text))].rstrip()


def _text_of(content, user=False):
    """The words of a message as people see them: text blocks joined. A customer turn (user=True) loses its F6
    language note; a reply never does, so a note the model writes stays visible to the output check and to staff."""
    strip = strip_language_note if user else (lambda t: t)
    if isinstance(content, str):
        return strip(content)
    return "".join(strip(b["text"]) for b in content if b.get("type") == "text")


class _TextBlock:
    type = "text"

    def __init__(self, text):
        self.text = text


_DEVICE_SHAPE = re.compile(r"[A-Za-z0-9_-]{43}")  # F12: exactly what secrets.token_urlsafe(32) returns
DEVICE_COOKIE = "eva_device"  # F12 over plain HTTP (local development)
# Over HTTPS the browser accepts this name only from a Secure, Path=/, Domain-less cookie set by the page itself, so a
# sibling subdomain or a plain-HTTP response cannot plant a device token in a customer's browser (fixation).
DEVICE_COOKIE_HTTPS = "__Host-eva_device"


def device_cookie_name(url):
    """F12: the device cookie to read for a page at url (st.context.url). Over HTTPS only the __Host- cookie counts:
    a plain eva_device cookie there may have been planted, so it is never adopted."""
    return DEVICE_COOKIE_HTTPS if (url or "").lower().startswith("https://") else DEVICE_COOKIE


def _resume_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


class ChatBot:
    def __init__(self, session_state, client=None, clock=time.monotonic, sleep=None, rand=random.random):
        self.ss = session_state
        self.client = client or _default_client()
        self.clock, self.sleep, self.rand = clock, sleep or _sleep, rand  # injectable for the O2 tests
        self.on_queued = None  # O5: called once when a model call has to wait for a slot (the UI shows "queued")
        self._tier = None  # the tier route() asked for this turn
        self._turn_started = None  # clock() when this turn began (route or stream_reply); the deadline counts from it
        self._partial = ""  # raw text streamed so far in the current model round (O2 partial replies)
        self._stored = 0  # ss.messages up to this index are in SQLite
        self._shown = ""  # what this turn has streamed to the customer (S3 output check, O2 no-switch rule)
        self.last_reply = ""
        self.last_model = None
        self.last_message_id = None
        self.fallbacks = []  # the rest of route()'s ranking, tried if the chosen model fails before replying
        self.screened_text = "screened"  # the i18n text to show when route() returns None (set by the screen)
        self._usage = []  # this turn's API attempts, logged to usage_log once the turn is saved
        self._turn_id = None  # O1: shared by this turn's usage rows and log lines (logs.request_id)
        self._escalated_from = None  # the model that failed before the current fallback candidate
        self.reason = None  # why this turn's model was chosen (routing.explain), logged on reply rows
        self._title = ""
        self._tool_failed = False  # a tool raised during this turn (a C2 handoff trigger)
        self._turn_start = 0  # index in ss.messages where this turn's customer message sits (C4 confirmation)
        if getattr(self.ss, "lang", None) not in i18n.languages():
            self.ss.lang = i18n.DEFAULT_LANGUAGE
        if not hasattr(self.ss, "session_conversation_ids"):  # the sidebar history: this session's chats, plus a
            self.ss.session_conversation_ids = []  # remembered device's (F12, opt-in); never anyone else's
        if not hasattr(self.ss, "device_token"):  # F12: the raw cookie token while "remember this device" is on
            self.ss.device_token, self.ss.device_ids = None, []
        if not hasattr(self.ss, "started_ids"):  # F12: chats this session began (not reopened by a ?chat= link)
            self.ss.started_ids = []
        if not hasattr(self.ss, "resume_tokens"):  # C06: cid -> the raw ?chat= token, this browser session only
            self.ss.resume_tokens = {}
        if not hasattr(self.ss, "messages"):
            self.new_conversation()
        if not hasattr(self.ss, "pii"):  # sessions started before phones and plates were numbered
            self.ss.pii = {}
        if not getattr(self.ss, "session_key", None):  # O3: this browser session's rate-limit bucket
            self.ss.session_key = uuid.uuid4().hex
        self._executed = {}  # O3 loop guard: (tool, arguments hash) -> times run in this turn
        self._bind_proofs()

    def _bind_proofs(self, extra=()):
        """The chat may open only the chats this browser session can prove it holds: the hashes of its resume tokens and its
        device token go with every call that names a chat (DESIGN 3.3)."""
        tokens = list(self.ss.resume_tokens.values()) + ([self.ss.device_token] if self.ss.device_token else [])
        db.client.bind_proofs([_resume_hash(t) for t in tokens] + list(extra))

    # --- conversation state -------------------------------------------------------------

    def new_conversation(self, product=None, continued_from=None):
        """A fresh chat. With product scoping on (config.PRODUCTS), `product` is the customer's pick (products.UNSURE =
        shared content only); None = not picked yet (app.py shows the picker and re-seeds once it is). A product given
        while scoping is off, or one no longer listed, is ignored: the chat gets all content, as before."""
        self.ss.product = product if products.enabled() and product is not None and products.valid(product) else None
        self.ss.continued_from = continued_from if self.ss.product is not None else None
        self.ss.switch_offer = self.ss.moved_question = None
        lessons = db.active_lessons() if self.ss.product is None else db.product_lessons(self.ss.product)
        if self.ss.product is None:
            self.ss.publication_id, content = db.published_snapshot()  # K1: frozen with the revision ids
        else:  # the shared items plus that product's (none of its own for UNSURE)
            self.ss.publication_id, content = db.product_snapshot(self.ss.product)
        self.ss.lesson_ids = [lesson["id"] for lesson in lessons]
        self.ss.content_revision_ids = [c["revision_id"] for c in content]
        self.ss.seed_renderer_version = SEED_RENDERER_VERSION
        self.ss.messages = seed_messages(content, [lesson["text"] for lesson in lessons], SEED_RENDERER_VERSION)
        self.ss.knowledge_tokens = knowledge_tokens(self.ss.messages)  # K3, stored when the chat row is created
        self.ss.display = []
        self.ss.conversation_id = None
        self.ss.handoff_ticket = None
        self.ss.handoff_urgency = None
        # shortcut: kept in session state only, so reopening a chat restarts the count; store it if that matters.
        self.ss.unresolved_turns = 0
        self.ss.abuse_turns = 0
        self.ss.confirm_pending_turn = None  # C4: turn in which a create_support_request readback was asked for
        self.ss.retry_pending = None  # O2: the last turn got no full reply; {"model": pinned model or None, "tier"}
        self.ss.last_model = None  # for routing: a warm Claude cache makes staying on that model cheaper
        # token -> real phone or plate, for this browser session only: never stored, never sent to the model.
        self.ss.pii = {}
        self.ss.reply_lang = None  # resolved per message (resolve_language); None = the toggle's language

    def load_conversation(self, conversation_id):
        conversation = db.get_conversation(conversation_id)
        if conversation is None:
            return self.new_conversation()
        rows = db.load_messages(conversation_id)
        self.ss.product = conversation.get("product")  # the frozen content below already is that product's
        self.ss.continued_from = conversation.get("continued_from")
        self.ss.lesson_ids = conversation["lesson_ids"]
        # Conversations from before staff-managed content froze nothing: they get today's content.
        self.ss.content_revision_ids = conversation["content_revision_ids"] or [
            c["revision_id"] for c in db.current_content()]
        content = db.content_by_revision_ids(self.ss.content_revision_ids)
        self.ss.publication_id = conversation["publication_id"]
        self.ss.seed_renderer_version = conversation["seed_renderer_version"]  # K2: the renderer it started with
        self.ss.messages = seed_messages(content, db.lessons_by_ids(self.ss.lesson_ids),
                                         self.ss.seed_renderer_version) + _replayed(rows)
        # Real values from an earlier session are gone; reserve their tokens so new numbers never collide.
        self.ss.pii = dict.fromkeys(known_tokens(json.dumps([r["content"] for r in rows])))
        self.ss.display = []
        t = self._t()  # F7: the interface language is the customer's setting; the chat takes it below
        for r in rows:
            text = _text_of(r["content"], r["role"] == "user")
            if r["role"] == "user" and _has_image(r["content"]):  # C08: a marker, never the image itself
                text = " ".join(filter(None, [text, t["image_attached"]]))
            if r["role"] == "user" and _is_plain_user(r) and text:
                self.ss.display.append({"role": "user", "content": text})
            elif r["role"] == "assistant" and text:
                # S3: a withheld reply stays withheld on reload; the stored text is unchanged.
                shown = t["fallback_reply"] if r["output_flags"] \
                    else self._display(text)
                partial = r["status"] == "partial"  # O2: shown with a "reply interrupted" note, no feedback widget
                self.ss.display.append({"role": "assistant", "content": shown,
                                        "message_id": None if r["hidden"] or partial or r["staff"] else r["id"],
                                        "model": r["model"]} | ({"partial": True} if partial else {})
                                       | ({"staff": True} if r["staff"] else {}))
        self.ss.staff_seen = max((r["id"] for r in rows if r["staff"]), default=0)
        self.ss.conversation_id = conversation_id
        self.ss.reply_lang = None
        if conversation["language"] != self.ss.lang:  # as the language toggle does (app._change_language)
            db.set_conversation_language(conversation_id, self.ss.lang)
        tickets = db.list_tickets(conversation_id)
        self.ss.handoff_ticket = tickets[0]["id"] if tickets else None
        self.ss.handoff_urgency = tickets[0]["urgency"] if tickets else None
        self.ss.unresolved_turns = 0
        self.ss.abuse_turns = 0
        self.ss.confirm_pending_turn = None
        self.ss.retry_pending = self._pending_from(rows)
        self.ss.last_model = next((r["model"] for r in reversed(rows) if r["model"] and r["status"] != "partial"), None)

    @staticmethod
    def _pending_from(rows):
        """O2: a chat whose last turn got no full reply (it ends on the customer's message, a tool result or a
        partial reply) offers a retry on reload. Pinned to the model of a tool chain, if one ran."""
        shown = [r for r in rows if not r["hidden"]]
        if not shown or (shown[-1]["role"] == "assistant" and shown[-1]["status"] != "partial"):
            return None
        turn = shown[max((i for i, r in enumerate(shown) if _is_plain_user(r)), default=0):]
        tools = [r["model"] for r in turn if r["role"] == "assistant" and r["status"] != "partial"]
        return {"model": tools[-1] if tools else None, "tier": None}

    def _conversation_id(self, title):
        if self.ss.conversation_id is None:
            token = secrets.token_urlsafe(16)
            self.ss.conversation_id = db.create_conversation(  # IP and browser: staff audit only, never sent
                title[:60], self.ss.lesson_ids, self.ss.content_revision_ids, self.lang,
                getattr(self.ss, "client_ip", None), getattr(self.ss, "user_agent", None),
                getattr(self.ss, "disclosure_shown_at", None),  # set by app.py when the AI notice renders
                getattr(self.ss, "publication_id", None), getattr(self.ss, "seed_renderer_version", 1),
                getattr(self.ss, "knowledge_tokens", None), _resume_hash(token),
                product=getattr(self.ss, "product", None), continued_from=getattr(self.ss, "continued_from", None))
            self.ss.resume_tokens[self.ss.conversation_id] = token
            self._bind_proofs()
            log.info("knowledge block", extra={"knowledge_tokens": getattr(self.ss, "knowledge_tokens", None)})
            self.ss.session_conversation_ids.append(self.ss.conversation_id)
            self.ss.started_ids.append(self.ss.conversation_id)
            if self.ss.device_token:  # F12: a remembered device keeps its new chats too
                db.remember_device([self.ss.conversation_id], _resume_hash(self.ss.device_token))
        return self.ss.conversation_id

    def restore(self, token):
        """C06: reopen the chat whose token this browser presented after a refresh. False if none qualifies."""
        if not config.RESUME_MINUTES or not isinstance(token, str) or not 0 < len(token) <= 64:
            return False
        cid = db.resumable_conversation(_resume_hash(token), config.RESUME_MINUTES)
        if cid is None:
            return False
        self._bind_proofs([_resume_hash(token)])  # this link is the proof for the chat it opens
        # A refresh is a new session with the default language, not a choice: the chat keeps its own (F7 is for
        # opening a chat from History, where the customer's current setting wins).
        language = db.get_conversation(cid)["language"]
        if language in i18n.languages():
            self.ss.lang = language
        self.load_conversation(cid)
        self.ss.resume_tokens[cid] = token
        self._bind_proofs()
        if cid not in self.ss.session_conversation_ids:
            self.ss.session_conversation_ids.append(cid)
        return True

    def remember_device(self):
        """F12, opt-in: a new random token for this browser's cookie; the chats this session began are linked to its
        hash. A chat reopened by a ?chat= link is not: that link lasts RESUME_MINUTES and must not become device access
        for whoever holds it. Returns the token (app.py writes the cookie; only the hash is stored)."""
        self.ss.device_token = secrets.token_urlsafe(32)
        self._bind_proofs()
        db.remember_device(self.ss.started_ids, _resume_hash(self.ss.device_token))
        return self.ss.device_token

    def restore_device(self, token):
        """F12: a new tab presents the device cookie; that device's chats join this session's history list (none is
        opened by itself). False for a missing or malformed token (app.py writes the token back into the page, so a
        planted cookie must not carry markup). The shape check cannot tell an issued token from a planted one: over
        HTTPS app.py reads only the __Host- cookie (device_cookie_name), which another origin cannot set."""
        if not isinstance(token, str) or not _DEVICE_SHAPE.fullmatch(token):
            return False
        self.ss.device_token = token
        self._bind_proofs()
        self.ss.device_ids = [cid for cid in db.device_conversations(_resume_hash(token))
                              if cid not in self.ss.session_conversation_ids]
        self.ss.session_conversation_ids.extend(self.ss.device_ids)
        return True

    def forget_device(self):
        """F12: unlink this device's chats and drop the older ones from this session's list (its own chats stay)."""
        if self.ss.device_token:
            db.forget_device(_resume_hash(self.ss.device_token))
        keep = self.ss.conversation_id
        self.ss.session_conversation_ids[:] = [cid for cid in self.ss.session_conversation_ids
                                               if cid not in self.ss.device_ids or cid == keep]
        self.ss.device_token, self.ss.device_ids = None, []
        self._bind_proofs()

    def _prepare(self, user_input):
        """What the model (and the database) gets: capped, no typed <language_note> tag (F6) and, with REDACT_STORED,
        PII-redacted."""
        text = defuse_language_note(user_input[: config.MAX_INPUT_CHARS])
        return redact_pii(text, self.ss.pii) if config.REDACT_STORED else text

    def _display(self, text):
        """What the customer sees: competitor names and [CONFIRM] markers removed, their own details shown."""
        return unmask(strip_markers(filter_competitors(text)), self.ss.pii)

    def _save(self, title, messages, hidden=False, model=None, safety_category=None, grounding_flags=None,
              output_flags=None, status=None, fallback=None, source_ids=None):
        self.last_message_id = db.append_messages(self._conversation_id(title), messages, hidden=hidden, model=model,
                                                  safety_category=safety_category, grounding_flags=grounding_flags,
                                                  output_flags=output_flags, status=status, fallback=fallback,
                                                  source_ids=source_ids)

    def _protected_texts(self):
        """S3: what a reply must not repeat: the system prompt and this conversation's frozen guardrail items."""
        content = db.content_by_revision_ids(getattr(self.ss, "content_revision_ids", []))
        return [identity(self.lang, getattr(self.ss, "product", None))] + [c["body"] for c in content if c["category"] in PROTECTED_CATEGORIES]

    def _withheld(self, reply, protected):
        """S3 output check: the reasons to withhold this reply from display ([] = show it). Read-only."""
        cid = self.ss.conversation_id
        tickets = [t["ref"] for t in db.list_tickets(cid)] if cid and "REQ-" in reply else []
        return output_flags(reply, protected, [seed_text(self.ss.messages[0]), self._customer_text()], tickets)

    def save_hidden_turn(self, user_input, reply):
        """Record a screened-out or refused exchange. It is stored but never sent to the model.
        Returns the stored (redacted) customer text."""
        text = self._prepare(user_input)
        self._turn_started = None  # this turn ends here; the next one starts its own deadline
        self._save(text, [{"role": "user", "content": text}, {"role": "assistant", "content": reply}], hidden=True)
        self._flush_usage(self.ss.conversation_id, self.last_message_id)
        return text

    def save_held_turn(self, user_input):
        """C02: while a person holds the chat the AI does not answer. The (redacted) customer text is stored as
        ordinary history, so the model sees it after hand-back. No model call. Returns the stored text."""
        text = self._prepare(user_input)
        self._save(text, [{"role": "user", "content": text}])
        self.ss.messages.append({"role": "user", "content": text})
        return text

    def sync_staff_replies(self):
        """C02: show staff replies that arrived since this session last looked; True if any. ss.messages is rebuilt
        from the stored rows (seed kept), so it stays in stored order; ss.pii is kept, unlike load_conversation."""
        rows = db.load_messages(self.ss.conversation_id)
        new = [r for r in rows if r["staff"] and r["id"] > getattr(self.ss, "staff_seen", 0)]
        if not new:
            return False
        self.ss.messages = self.ss.messages[:2] + _replayed(rows)
        self.ss.display += [{"role": "assistant", "content": self._display(_text_of(r["content"])), "staff": True}
                            for r in new]
        self.ss.staff_seen = new[-1]["id"]
        return True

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
        reply = self._t()[_SAFETY_REPLY.get(category, "safety_reply")]
        turn = [{"role": "user", "content": text}, {"role": "assistant", "content": [{"type": "text", "text": reply}]}]
        self.ss.messages.extend(turn)
        self._save(text, turn, safety_category=category)
        self.last_reply, self.last_model = reply, None
        self.request_human(category, category=category, urgency=_SAFETY_URGENCY.get(category, "urgent"))
        return reply

    def gate(self, user_input, now=None):
        """O3, after the C1 safety pre-check and before any model call (the Haiku screen included). Returns None when
        the turn may go on, else the reason, with the customer's reply in self.last_reply:
        - "rate_limited": this session or IP is over its token bucket. Nothing is stored (a flood fills no table).
        - "degraded": a global daily or monthly cap is reached. The message is stored as a hidden turn (never sent
          to a model) and one ticket per chat is opened, so a person answers instead.
        - "conversation_cap": this chat's hard cap is reached. Stored as a hidden turn; the person button stays."""
        if not limits.admit(self.ss.session_key, getattr(self.ss, "client_ip", None), now):
            reason, reply = "rate_limited", self._t()["rate_limited"]
        elif limits.budget_state()["level"] == limits.DEGRADED:
            reason, reply = "degraded", self._degraded_text()
        elif limits.conversation_level(self.ss.conversation_id) == "hard":
            reason, reply = "conversation_cap", self._t()["conversation_cap"]
        else:
            return None
        log.info("turn_refused_%s", reason)  # no text, no ids beyond the logger's request id
        if reason != "rate_limited":
            stored = self.save_hidden_turn(user_input, reply)
            if reason == "degraded":  # the hidden turn is not in ss.messages, so the ticket gets its words here
                self.request_human("ai_unavailable", words=[stored])
        self.last_reply, self.last_model, self.last_message_id = reply, None, None
        return reason

    @property
    def lang(self):
        """The language of this turn's replies, canned texts, ticket and hand-off: the customer's own (resolve_language),
        else the toggle's (ss.lang). ss.lang is only what the customer chose, and the page's language."""
        return getattr(self.ss, "reply_lang", None) or self.ss.lang

    def resolve_language(self, text):
        """Evaluation 2026-12-18 #4, called once per customer message before anything is answered. Priority: 1) a choice
        the customer made (toggle, ?lang=, or "answer in Greek please") sticks until they change it; 2) else the
        message's language when clear (language.detect, code only); 3) else the previous language."""
        asked = language.requested(text)
        if asked in i18n.languages():
            return self.choose_language(asked)
        if getattr(self.ss, "lang_explicit", False):
            return self._set_reply_language(self.ss.lang)
        seen = language.detect(text)
        self._set_reply_language(seen if seen in i18n.languages() else self.lang)

    def choose_language(self, code):
        """The customer's own choice: the toggle, the host page's ?lang=, or a request in words."""
        if code in i18n.languages():
            self.ss.lang, self.ss.lang_explicit = code, True
            self._set_reply_language(code)

    def _set_reply_language(self, code):
        changed = code != self.lang
        self.ss.reply_lang = code
        if changed and self.ss.conversation_id:  # staff and tickets see the language the chat is really in
            db.set_conversation_language(self.ss.conversation_id, code)

    def _t(self):
        """The customer screen's texts in this chat's language (approved only, English for the rest)."""
        return i18n.texts(self.lang)

    def screened_reply(self):
        """The fixed reply when route() returned None: the generic refusal, or (privacy screen) why MatiX cannot share
        another vehicle's location or details."""
        return self._t()[self.screened_text]

    def _degraded_text(self):
        """Static degraded-mode reply: fixed text plus the staff-managed hours and contact line (hidden if unconfirmed)."""
        hours = business_hours_line(self.lang)
        return self._t()["degraded"] + (f"\n\n{hours}" if hours else "")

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
            "model": model, "max_tokens": max_tokens, "system": identity(self.lang, getattr(self.ss, "product", None)), "tools": tools.active(),
            "messages": messages, "betas": [BINDING_BETA],
            "thinking": {"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "drop_block"}},
            "cache_control": {"type": "ephemeral"},  # caches the conversation so far; the seed has its own breakpoint
        }
        effort = routing.effort(model)  # O3: set per tier on purpose; the API defaults differ by model
        if effort:
            params["output_config"] = {"effort": effort}
        return params

    def _trimmed(self):
        """Seed + the last MAX_HISTORY messages, never starting the tail with a tool_result or assistant turn."""
        seed, tail = self.ss.messages[:2], self.ss.messages[2:][-config.MAX_HISTORY:]
        # The API refuses empty user text; drop blank turns stored before blank input was rejected (sent only, never edited).
        tail = [m for m in tail if not (m["role"] == "user" and isinstance(m["content"], str) and not m["content"].strip())]
        while tail and not _is_plain_user(tail[0]):
            tail = tail[1:]
        return seed + tail

    def judge(self, prompt, max_tokens):
        """(text, usage) from config.EVAL_JUDGE_MODEL for one grading prompt (A07). No identity, tools or
        thinking: the judge is not MatiX. Raises if the judge is one of the reply models; API errors propagate."""
        if config.EVAL_JUDGE_MODEL in (config.MODEL, config.FAST_MODEL):
            raise ValueError("EVAL_JUDGE_MODEL must differ from the models that answer (FAST_MODEL, MODEL).")
        response = self.client.messages.create(model=config.EVAL_JUDGE_MODEL, max_tokens=max_tokens,
                                               messages=[{"role": "user", "content": prompt}])
        return "".join(b.text for b in response.content if b.type == "text"), getattr(response, "usage", None)

    def route(self, user_input, image=None):
        """The cheapest capable model for this turn (routing.rank), or None if the Haiku screen blocked it.
        The O2 failover order for that model (routing.failover_order) becomes self.fallbacks. C08: with an image
        only vision models qualify; the screen still sees the text only."""
        self._turn_started = self.clock()
        tier, verdict = 1, "screen off"
        if config.SCREEN_INPUTS:
            try:
                with self._slot(self._turn_started + config.TURN_DEADLINE_S):
                    verdict, usage = screen_input(self.client, self._prepare(user_input))
            except ModelBusy:  # fails open like any screen failure: the reply call waits or fails on its own
                verdict, usage = "screen failed", None
            if usage:
                self._log_usage(config.FAST_MODEL, "screen", usage)
            if verdict in ("block", "privacy"):
                self.screened_text = "third_party" if verdict == "privacy" else "screened"
                if self._usage:
                    self._usage[-1]["reason"] = ("Privacy screen: asked about a vehicle or person that is not theirs; "
                                                 "fixed reply." if verdict == "privacy"
                                                 else "Blocked by the Haiku screen; no model answered.")
                return None
            tier = 1 if verdict == "simple" else 2
        history = self._trimmed()
        new = [{"role": "user", "content": _user_content(self._prepare(user_input), image)}]
        seed_tokens, tail_tokens = routing.estimate_tokens(history[:2]), routing.estimate_tokens(history[2:] + new)
        last_model = getattr(self.ss, "last_model", None)
        # O3 conversation soft cap: only tier-1 models answer from here on (the UI also offers a person).
        self.ss.soft_capped = limits.conversation_level(self.ss.conversation_id) == "soft"
        cap = {"max_tier": 1 if self.ss.soft_capped else None, "new_tokens": routing.estimate_tokens(new),
               "vision": bool(image)}
        ranked = routing.rank(tier, seed_tokens, tail_tokens, last_model, **cap)
        self.reason = routing.explain(verdict, tier, seed_tokens, tail_tokens, last_model, ranked, **cap)
        self.fallbacks = routing.failover_order(ranked[0], tier, seed_tokens, tail_tokens, last_model, **cap)
        self._tier = min(tier, cap["max_tier"] or tier)
        return ranked[0]

    def stream_reply(self, user_input, model=None, image=None):
        """Yield reply text as it streams, running tools between rounds.
        O5: the customer's (redacted) message is stored before any reply attempt, so no failure loses it.
        O2: see _attempts. On failure raises ReplyFailed (PartialReply if words were already shown); the message,
        any tool rounds and a partial reply stay stored, and ss.retry_pending offers a manual retry."""
        model = model or config.FAST_MODEL
        candidates = [model] + [m for m in self.fallbacks if m != model]
        self.fallbacks = []
        self.reason = self.reason or f"No routing for this call; {model} was requested directly."
        text = self._prepare(user_input)
        self._title = text
        self._offer_switch(text)
        self.ss.retry_pending = None  # typing a new message instead of retrying drops the offer
        start = len(self.ss.messages)
        offered = any(LANGUAGE_NOTE_TOGGLE.get(self.lang, "\0") in json.dumps(m["content"])
                      for m in self.ss.messages[2:] if m["role"] == "user")
        sent = text + language_note(text, self.lang, offered)  # F6; the title and display keep `text`
        self.ss.messages.append({"role": "user", "content": _user_content(sent, image)})
        self._save(text, [self.ss.messages[start]])
        yield from self._answer(start, candidates)

    def retry_turn(self, model=None):
        """O2 manual retry of the last turn, from the stored history: no new user row. A turn whose tool chain ran
        stays on that chain's model; otherwise it is routed again (breakers and disabled providers apply)."""
        pending = getattr(self.ss, "retry_pending", None)
        if not pending:
            return
        self.ss.retry_pending = None
        self._turn_started = self.clock()
        start = max(i for i, m in enumerate(self.ss.messages) if i >= 2 and _is_plain_user(m))
        self._title = _text_of(self.ss.messages[start]["content"], user=True)
        if pending["model"]:
            candidates = [pending["model"]]
            self.reason = f"Manual retry, kept on {pending['model']} because a tool chain ran in this turn."
        else:
            tier = pending.get("tier") or 1
            history = self._trimmed()
            seed_tokens, tail_tokens = routing.estimate_tokens(history[:2]), routing.estimate_tokens(history[2:])
            last = getattr(self.ss, "last_model", None)
            max_tier = 1 if limits.conversation_level(self.ss.conversation_id) == "soft" else None
            vision = _has_image(self.ss.messages[start]["content"])
            ranked = routing.rank(tier, seed_tokens, tail_tokens, last, max_tier=max_tier, vision=vision)
            candidates = [model or ranked[0]] + routing.failover_order(model or ranked[0], tier, seed_tokens,
                                                                       tail_tokens, last, max_tier=max_tier,
                                                                       vision=vision)
            self.reason = "Manual retry. " + routing.explain("retry", tier, seed_tokens, tail_tokens, last, ranked,
                                                             max_tier=max_tier, vision=vision)
        yield from self._answer(start, candidates)

    def _answer(self, start, candidates):
        """Run the turn whose customer message is ss.messages[start] (already stored), then save the reply."""
        self._tool_failed = False
        self._executed = {}  # O3 loop guard counts per turn
        self._turn_start = start  # C4: the turn a confirmation belongs to
        self._stored = len(self.ss.messages)
        self._partial = self._shown = ""
        self._turn_started = self._turn_started or self.clock()
        protected = self._protected_texts()
        try:
            yield from self._attempts(start, candidates, self._turn_started + config.TURN_DEADLINE_S, protected)
        except Exception as exc:
            log.error("reply failed: %s", type(exc).__name__, extra={
                "error_code": "reply_failed", "source": "model", "error_class": type(exc).__name__,
                "conversation_id": getattr(self.ss, "conversation_id", None)})
            partial = self._fail(start, protected)  # no words: no ticket (audit F2); the app offers Try again
            if isinstance(exc, ReplyFailed) and not partial:
                raise
            raise (PartialReply if partial else ReplyFailed)(type(exc).__name__) from exc
        except BaseException:  # cancelled (the customer left, Streamlit stopped the run): keep what was said
            self._fail(start, protected)
            raise
        self._finish(start, protected)

    def _attempts(self, start, candidates, deadline, protected):
        """O2: the first candidate that answers takes the turn.
        - Retryable errors are retried on the same model with full-jitter backoff (or the provider's retry-after),
          at most MAX_ATTEMPTS_PER_MODEL times, never past the turn deadline.
        - Before the first word and before any tool ran, a failure fails over to the next candidate, invisibly.
          Once a tool ran, the turn stays on that model (a retry continues from the stored tool results).
        - After the first word of a round, nothing is retried or switched: the caller stores the partial reply.
        - Candidates whose circuit is open or whose provider is disabled are skipped."""
        error, tried = None, None  # tried: the last candidate actually called (skipped ones are not a fallback source)
        for number, candidate in enumerate(candidates):
            provider = config.MODELS.get(candidate, {}).get("provider", "anthropic")
            key = (provider, candidate)
            if number and (len(self.ss.messages) > start + 1 or self._shown):
                break  # a tool ran or words were shown: no switch
            for attempt in range(config.MAX_ATTEMPTS_PER_MODEL):
                if self.clock() >= deadline:
                    self.reason += f" Turn deadline ({config.TURN_DEADLINE_S:g}s) reached; no new attempt."
                    raise error or ReplyFailed("deadline")
                if self._breaker.disabled(provider) or not self._breaker.allow(key):
                    self.reason += f" {candidate} skipped (circuit open or {provider} disabled)."
                    break
                if attempt == 0 and tried:
                    self._escalated_from = tried
                    self.reason += f" Fell back to {candidate}."
                tried = candidate
                self.last_model = candidate
                try:
                    yield from self._shown_stream(self._run_turn(candidate, deadline), protected)
                    self._breaker.success(key)
                    return
                except ModelBusy:
                    self.reason += " Every model slot stayed busy until the deadline."
                    raise
                except Exception as exc:
                    error = exc
                    kind, retry_after = providers.classify(exc)
                    self._record(key, kind)
                    if self._partial:
                        raise
                    delay = retry_after if retry_after is not None else providers.backoff(attempt, self.rand)
                    last_try = attempt + 1 == config.MAX_ATTEMPTS_PER_MODEL
                    if kind != providers.RETRYABLE or last_try or self.clock() + delay >= deadline:
                        self.reason += f" {candidate} failed before replying ({type(exc).__name__}, {kind})."
                        break
                    self.sleep(delay)
                except BaseException:
                    self._breaker.release(key)
                    raise
        raise error or ReplyFailed("no model available")

    def _shown_stream(self, chunks, protected):
        """What reaches the customer: [CONFIRM] stripped, their own details shown, and the S3 output check."""
        for chunk in strip_confirm_stream(chunks, strip_markers):
            self._shown += chunk
            # S3: stop showing the reply as soon as the output check trips; it is still stored as sent.
            # shortcut: text before the tripping chunk was already shown; buffer the reply to avoid that.
            if not self._withheld(self._shown, protected):
                yield unmask(chunk, self.ss.pii)

    @property
    def _breaker(self):
        return providers.BREAKER

    def _record(self, key, kind):
        """Breaker bookkeeping for a failed attempt. A non-retryable error means the provider answered."""
        if kind == providers.DISABLED:
            self._breaker.disable(key[0])
        if kind == providers.NON_RETRYABLE:
            self._breaker.success(key)
        else:
            self._breaker.failure(key)

    def _fail(self, start, protected):
        """After a failed turn: store a partial reply if words were streamed in the failing round, offer a retry,
        log the attempts, and rebuild ss.messages from SQLite (the durable record). Returns True if partial."""
        partial = self._partial
        self.last_reply = ""
        if partial:
            withheld = self._withheld(partial, protected)
            self._save(self._title, [{"role": "assistant", "content": [{"type": "text", "text": partial}]}],
                       model=self.last_model, output_flags=withheld, status="partial")
            self.last_reply = self._t()["fallback_reply"] if withheld else self._display(partial)
        tool_ran = self._stored > start + 1
        self.ss.retry_pending = {"model": self.last_model if tool_ran else None, "tier": self._tier}
        self._flush_usage(self.ss.conversation_id, self.last_message_id)
        self._restore_messages()
        self._partial, self._shown, self.reason, self._turn_started = "", "", None, None
        return bool(partial)

    def _restore_messages(self):
        """O5: session state is a cache. The seed is rebuilt from frozen ids and never stored, so it is kept;
        the rest comes back from SQLite by conversation id."""
        cid = self.ss.conversation_id
        self.ss.messages = self.ss.messages[:2] + (_replayed(db.load_messages(cid)) if cid else [])

    def _finish(self, start, protected):
        turn = self.ss.messages[start:]
        for message in turn:
            if message["role"] == "assistant":  # rows restored from SQLite are dicts already
                message["content"] = [b if isinstance(b, dict) else _block_dict(b) for b in message["content"]]
        reply = "\n\n".join(_text_of(m["content"]) for m in turn if m["role"] == "assistant").strip()
        withheld = self._withheld(reply, protected)
        self.last_reply = self._t()["fallback_reply"] if withheld else self._display(reply)
        # C3: figures with no source are flagged next to the message for staff review; the stored text is unchanged.
        tool_results = [b["content"] for m in turn if isinstance(m["content"], list) for b in m["content"]
                        if isinstance(b, dict) and b.get("type") == "tool_result"]
        sources = [seed_text(self.ss.messages[0]), *tool_results]
        flags = ungrounded_figures(reply, sources)
        # A figure the customer said in this chat is still flagged ("my plan includes 2 years" -> "yes, 2 years" is
        # the risk), but labelled ECHOED so staff can tell "you paid €50" noise from an invented figure.
        customer = [_text_of(m["content"], user=True) for m in self.ss.messages[1:] if m["role"] == "user"]
        said = set(flags) - set(ungrounded_figures(reply, sources + customer))
        flags = [ECHOED + f if f in said else f for f in flags]
        # K4: the frozen revision ids the reply named; an unknown id is dropped. v2+ replies with none go to review.
        frozen = set(getattr(self.ss, "content_revision_ids", []))
        sources = [i for i in dict.fromkeys(source_ids(reply)) if i in frozen]
        if not sources and getattr(self.ss, "seed_renderer_version", 1) >= 2:
            flags = flags + [NO_SOURCE]
        if wrong_language(reply, self.lang):  # F6: flagged for staff review; stored and shown as sent
            flags = flags + [WRONG_LANGUAGE]
        # V2: whether this turn was a fallback, stored next to the reply for the KPI dashboard (content unchanged).
        self._save(self._title, self.ss.messages[self._stored:], model=self.last_model, grounding_flags=flags,
                   output_flags=withheld, fallback=self._is_fallback(self.last_reply), source_ids=sources)
        self._flush_usage(self.ss.conversation_id, self.last_message_id)
        self.ss.last_model = self.last_model
        self.reason, self._shown, self._turn_started = None, "", None
        self._after_turn(self._title, self.last_reply)

    # --- human handoff (C2): no model call ------------------------------------------------

    def _after_turn(self, customer_text, reply):
        """Code-level handoff triggers, checked after every saved turn. The first that fires opens a ticket."""
        unresolved = self._is_fallback(reply)
        self.ss.unresolved_turns = getattr(self.ss, "unresolved_turns", 0) + 1 if unresolved else 0
        if self.ss.handoff_ticket:
            return
        trigger = (handoff_category(customer_text) or ("tool_failure" if self._tool_failed else None)
                   or ("unresolved" if self.ss.unresolved_turns >= UNRESOLVED_LIMIT else None))
        if trigger:
            self.request_human(trigger)

    def _is_fallback(self, reply):
        """MatiX said it does not know, or the reply is the fixed fallback or tool-limit text (C2 and V2)."""
        return is_unresolved(reply) or any(self._t()[k] in reply for k in ("fallback_reply", "tool_limit_reply"))

    def request_human(self, trigger, category=None, urgency="high", words=None, contact=None):
        """Open an escalation ticket for a person, without any model call: the "Talk to a person" button, the
        code triggers and the C1 safety pre-check all end here. Returns the ticket id (the existing one if this
        chat already has a ticket, unless this one is urgent and the existing one is not).
        words: stored (redacted) customer text that is not in ss.messages, such as an O3 degraded-mode turn.
        contact: phone, plate and name typed into the support form; they win over what the chat gave us."""
        if self.ss.handoff_ticket and (urgency != "urgent" or getattr(self.ss, "handoff_urgency", None) == "urgent"):
            return self.ss.handoff_ticket
        history = self.ss.messages[2:]  # stored history: customer text is already redacted
        extra_words = list(words or [])
        words = [_text_of(m["content"], user=True) for m in history if _is_plain_user(m) and _text_of(m["content"], user=True)] + (words or [])
        blocks = [(m["role"], b) for m in history if isinstance(m["content"], list) for b in m["content"]]
        category = category or (handoff_category(words[-1]) if words else None)
        cid = self._conversation_id(words[-1] if words else self._t()["talk_to_person"])
        from guardrails import redact_pii
        payload = {
            "trigger": trigger, "category": category or "general", "language": self.lang,
            "session_conversation_ids": list(self.ss.session_conversation_ids),  # no login: the session is the id
            "customer_words": [redact_pii(w) for w in words],  # redact before JSON encoding to prevent corruption
            "bot_said": [_text_of(m["content"]) for m in history if m["role"] == "assistant" and _text_of(m["content"])],
            "bot_tried": [b["name"] for role, b in blocks if b.get("type") == "tool_use"],
            "tool_errors": [redact_pii(b["content"]) for role, b in blocks if b.get("type") == "tool_result" and b.get("is_error")],
        }
        fields = {"reason": redact_pii(trigger), "summary": redact_pii((words[-1] if words else trigger)[:300]), "urgency": urgency,
                  "request_type": _REQUEST_TYPE.get(category, "other"), "language": self.lang,
                  "payload": json.dumps(payload, ensure_ascii=False)}
        ticket = escalation.create_handoff(cid, "escalation", fields,
                                           self._session_contact() | {k: v for k, v in (contact or {}).items() if v},
                                           product=getattr(self.ss, "product", None),
                                           transcript=self._transcript(extra_words), pii=self.ss.pii)
        db.set_handoff_reason(cid, trigger)
        self.ss.handoff_ticket, self.ss.handoff_urgency = ticket, urgency
        return ticket

    def _transcript(self, extra_words=()):
        """The whole discussion for staff, oldest first: [(who, text)] of customer and reply text only. No seed turn,
        thinking, tool traffic or [sources] marker. Tokens are resolved to the real values from this chat (decided
        2026-12-18: the agent gets the full conversation, as the Desk ticket already carries the contact details).
        extra_words: stored text not in ss.messages (O3)."""
        from guardrails import redact_pii
        rows = []
        for m in self.ss.messages[2:]:
            if _is_plain_user(m):
                who, text = "Customer", _text_of(m["content"], user=True)
            elif m["role"] == "assistant":  # this turn's reply may still hold SDK blocks, not stored dicts
                content = m["content"] if isinstance(m["content"], str) else [
                    {"type": getattr(b, "type", None), "text": getattr(b, "text", "")} if not isinstance(b, dict) else b
                    for b in m["content"]]
                who, text = "MatiX", strip_markers(filter_competitors(_text_of(content)))
            else:
                continue
            if text := unmask(redact_pii(text), self.ss.pii).strip():
                rows.append((who, text))
        return rows + [("Customer", unmask(redact_pii(w), self.ss.pii)) for w in extra_words if w]

    def _session_contact(self):
        """The latest real phone, plate and name the customer typed in this session (identity from session state)."""
        def latest(kind):
            return next((v for k, v in reversed(list(self.ss.pii.items())) if k.startswith(f"[{kind}_") and v), None)
        return {"contact_phone": latest("PHONE"), "plate": latest("PLATE"), "contact_name": latest("NAME")}

    @contextmanager
    def _slot(self, deadline):
        """O5: hold one of _SLOTS for a model call; if none is free, report "queued" and wait until the deadline."""
        if not _SLOTS.acquire(blocking=False):
            if self.on_queued:
                self.on_queued()
            if not _SLOTS.acquire(timeout=max(0.0, deadline - self.clock())):
                raise ModelBusy("no model slot before the deadline")
        try:
            yield
        finally:
            _SLOTS.release()

    def _run_turn(self, model, deadline):
        # Trim once per turn: a window that shifted between tool rounds would change the prefix
        # this turn's thinking blocks are bound to. History up to `stored` is what this call starts from.
        stored = len(self.ss.messages)
        history = self._trimmed()
        for round_number in range(config.MAX_TOOL_ROUNDS + 1):
            messages = history + self.ss.messages[stored:]
            started, ttft, stream = time.monotonic(), None, None
            self._partial = ""
            with self._slot(deadline):
                try:
                    with self._stream(messages, model, deadline) as stream:
                        for chunk in stream.text_stream:
                            ttft = _ms(started) if ttft is None else ttft
                            self._partial += chunk
                            yield chunk
                        final = stream.get_final_message()
                except BaseException as exc:  # O1: every failed attempt gets its row; type name only, never str(exc)
                    self._log_failure(model, exc, ttft, started, stream)
                    raise
            repeated = self._repeated_calls(final.content) if final.stop_reason == "tool_use" else []
            looped = final.stop_reason == "tool_use" and (round_number >= config.MAX_TOOL_ROUNDS or bool(repeated))
            self._log_usage(model, "reply", self._usage_of(final, messages), status="loop_guard" if looped else "ok",
                            ttft_ms=ttft, total_ms=_ms(started), provider_request_id=_request_id(stream),
                            response_model=getattr(final, "model", None), stop_reason=final.stop_reason,
                            tool_calls_count=sum(b.type == "tool_use" for b in final.content),
                            **self._thinking_usage(final))
            for block in repeated:  # S4: a call the guard stopped is still audited, never run
                db.record_tool_call(self._conversation_id(self._title), str(block.name)[:100],
                                    _args_hash(block.input), status="loop_guard", model=model)
            if final.stop_reason == "max_tokens" and any(b.type == "text" for b in final.content) \
                    and not any(b.type == "tool_use" for b in final.content):
                final = yield from self._continue_cut_reply(model, messages, final, deadline)
            if final.stop_reason == "tool_use" and not looped:
                self.ss.messages.append({"role": "assistant", "content": final.content})
                self.ss.messages.append({"role": "user", "content": self._run_tools(final.content)})
                # O5: a tool round is stored as soon as it ran, so a later failure cannot repeat the tool.
                # In memory the blocks stay as returned (a Gemini call keeps its thought signature for this turn).
                self._save(self._title, [{"role": "assistant", "content": [_block_dict(b) for b in final.content]},
                                         self.ss.messages[-1]], model=model)
                self._stored, self._partial = len(self.ss.messages), ""
                if any(b.type == "text" for b in final.content):
                    yield "\n\n"
                continue
            texts = [b for b in final.content if b.type == "text"]
            if final.stop_reason == "tool_use":
                content, extra = [], self._t()["tool_limit_reply"]
            elif final.stop_reason == "refusal" or not texts:
                content, extra = texts, self._t()["fallback_reply"]
            else:  # keep thinking + text; drop a tool_use cut off by max_tokens (it has no result)
                content, extra = [b for b in final.content if b.type != "tool_use"], None
            if extra:
                yield ("\n\n" if texts else "") + extra
                content = content + [_TextBlock(extra)]
            self.ss.messages.append({"role": "assistant", "content": content})
            self._partial = ""
            return

    def _continue_cut_reply(self, model, messages, cut, deadline):
        """Evaluation 2026-12-18 #5: the reply stopped at the output limit. Ask once for the rest (the extra user turn is
        sent, never stored), stream it on, and return the whole reply as one message. If the rest is cut too, or its call
        fails, the reply ends at its last complete sentence: the first part is good and is never thrown away."""
        kept = [b for b in cut.content if b.type != "text"]  # the thinking blocks stay, bound to the same history
        text = "".join(b.text for b in cut.content if b.type == "text")
        asked = messages + [{"role": "assistant", "content": cut.content}, {"role": "user", "content": CONTINUE_PROMPT}]
        started, ttft, stream, more, done = time.monotonic(), None, None, "", None
        try:
            with self._slot(deadline):
                with self._stream(asked, model, deadline) as stream:
                    for chunk in stream.text_stream:
                        ttft = _ms(started) if ttft is None else ttft
                        self._partial += chunk
                        more += chunk
                        yield chunk
                    done = stream.get_final_message()
        except BaseException as exc:  # O1: a failed attempt gets its row; a cancelled turn still stops
            self._log_failure(model, exc, ttft, started, stream)
            if not isinstance(exc, Exception):
                raise
        if done is not None:
            self._log_usage(model, "reply", self._usage_of(done, asked), status="ok", ttft_ms=ttft, total_ms=_ms(started),
                            provider_request_id=_request_id(stream), response_model=getattr(done, "model", None),
                            stop_reason=done.stop_reason, tool_calls_count=0, **self._thinking_usage(done))
        whole = text + more
        if done is None or done.stop_reason == "max_tokens":
            whole = _complete_sentences(whole)
        return SimpleNamespace(content=kept + [_TextBlock(whole)], stop_reason="end_turn")

    def _repeated_calls(self, content):
        """O3 loop guard: tool_use blocks whose (tool, arguments hash) already ran LOOP_GUARD_REPEATS times this turn.
        If any is found, no tool of that response runs and the turn ends like the round cap (status loop_guard)."""
        return [b for b in content if b.type == "tool_use"
                and self._executed.get((b.name, _args_hash(b.input)), 0) >= config.LOOP_GUARD_REPEATS]

    @staticmethod
    def _thinking_usage(final):
        """O3 (e): what is needed to measure whether thinking bills as output (db.thinking_billing_stats)."""
        blocks = [b for b in final.content if b.type in ("thinking", "redacted_thinking")]
        visible = [getattr(b, "text", None) if b.type == "text" else {"name": b.name, "input": b.input}
                   for b in final.content if b.type in ("text", "tool_use")]
        usage = getattr(final, "usage", None)
        reported = usage.get("thinking_tokens") if isinstance(usage, dict) else None
        return {"thinking_blocks": len(blocks), "visible_output_est": routing.estimate_tokens(visible) if visible else 0,
                "thinking_tokens": reported}

    def _log_failure(self, model, exc, ttft, started, stream):
        status = ("cancelled" if isinstance(exc, (GeneratorExit, KeyboardInterrupt))
                  else "partial" if ttft is not None else "error")
        kind, retry_after = providers.classify(exc) if status != "cancelled" else (None, None)
        self._log_usage(model, "reply", _NO_USAGE, status=status, error_class=type(exc).__name__,
                        http_status=providers.status_of(exc), ttft_ms=ttft, total_ms=_ms(started),
                        provider_request_id=_request_id(stream), error_kind=kind,
                        retry_after_ms=None if retry_after is None else int(retry_after * 1000))

    def _stream(self, messages, model, deadline):
        provider = config.MODELS.get(model, {}).get("provider", "anthropic")
        if provider == "anthropic":
            # Per-read timeout bounded by the time left (an answer already streaming is not cut). Minimum 5 s.
            timeout = max(5.0, deadline - self.clock())
            return self.client.beta.messages.stream(**self._params(messages, routing.max_tokens(model), model),
                                                    timeout=timeout)
        return providers.stream(provider, model, identity(self.lang, getattr(self.ss, "product", None)), messages, routing.max_tokens(model))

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
                log.error("tool failed: %s", type(exc).__name__, extra={
                    "error_code": "tool_failed", "source": "tool", "error_class": type(exc).__name__})
                output = {"error": "Tool failed: [ERROR]"}  # don't send exception text to model (may contain PII)
            results.append({"type": "tool_result", "tool_use_id": block.id,
                            "content": json.dumps(output), "is_error": "error" in output})
        return results

    def process_user_input(self, user_input, model=None):
        """Non-UI callers: run a turn and return the full reply text."""
        if self.safety_turn(user_input) or self.gate(user_input):
            return self.last_reply
        for _ in self.stream_reply(user_input, model):
            pass
        return self.last_reply

    def handle_tool_use(self, func_name, func_params):
        """S4: every tool call writes exactly one tool_audit row, whatever the outcome (a raised error included)."""
        cid = self._conversation_id(self._title)
        digest = _args_hash(func_params)
        self._executed[(func_name, digest)] = self._executed.get((func_name, digest), 0) + 1  # O3 loop guard
        audit = functools.partial(db.record_tool_call, cid, str(func_name)[:100], digest, model=self.last_model)
        try:
            status, output = self._dispatch(cid, func_name, func_params)
        except Exception:
            audit(status="error")
            raise
        audit(status=status)
        return output

    def _offer_switch(self, text):
        """Evaluation 2026-12-18: once a product is picked, nothing else watched the customer's words, so a question about
        another product was answered from this chat's knowledge. In code (the keyword match that already guesses before
        the pick; no model call): when the message names exactly one product and it is not this chat's, offer the
        "Continue with <product>" button. Two products named (a comparison) or none: the model decides. Never moves the chat."""
        current = getattr(self.ss, "product", None)
        if not products.enabled() or current not in products.ids():
            return
        found = products.match(text)
        if len(found) == 1 and found[0] != current:
            self.ss.switch_offer = found[0]

    def _suggest_switch(self, product):
        """The model saw a question about another product: remember it so app.py offers "Continue with <product>". The
        model cannot move the chat itself, and the id must be one staff listed."""
        if not products.enabled() or product not in products.ids():
            return "invalid", {"error": f"Unknown product. Use one of: {', '.join(products.ids()) or '(none)'}."}
        if product == getattr(self.ss, "product", None):
            return "invalid", {"error": "This chat already covers that product: answer it."}
        self.ss.switch_offer = product
        return "ok", {"status": "ok", "message": f"The customer is shown a button to continue with {product}. Tell them "
                      "briefly that this chat covers a different product and they can use the button; do not answer "
                      "that question here."}

    def last_customer_text(self):
        """The customer's latest message as stored (already redacted): what "Continue with <product>" carries over."""
        texts = [_text_of(m["content"], user=True) for m in self.ss.messages[2:] if _is_plain_user(m)]
        return texts[-1] if texts else ""

    def _customer_text(self):
        """Everything the customer typed in this chat, as stored (redacted): the model saw exactly this, so a raw
        phone or plate it writes that is not in here was not given by the customer."""
        return "\n".join(_text_of(m["content"], user=True) for m in self.ss.messages[2:] if _is_plain_user(m))

    def _dispatch(self, cid, func_name, func_params):
        """(audit status, tool output). Order: validate, identity, duplicate, cap, confirmation, create."""
        error = tools.validate_args(func_name, func_params)
        if error:
            return ("unknown_tool" if func_name not in tools.SCHEMAS else "invalid"), {"error": error}
        if func_name == "suggest_product_switch":
            return self._suggest_switch(func_params["product"].strip())
        if func_name == "update_request":
            return self._update_request(cid, func_params)
        func_params = self._reuse_contact(cid, func_name, func_params)
        error = tools.validate_request(func_params)
        if error:
            return "invalid", {"error": error}
        contact, said = {}, self._customer_text()
        for field in ("contact_phone", "plate"):
            value = func_params[field] if field in func_params else ""
            if UNRESOLVED.search(unmask(value, self.ss.pii)):
                return "invalid", {"error": FORGOTTEN_DETAIL}
            value_clean = value.strip()
            if value_clean and value_clean not in self.ss.pii:  # identity comes from the session, never the model
                # Check with word boundaries to prevent "6" matching "0691234567"
                if not re.search(rf"\b{re.escape(value_clean)}\b", said):
                    return "invalid", {"error": NOT_FROM_CUSTOMER.format(field=field)}
            contact[field] = unmask(value, self.ss.pii)
        if "contact_name" in func_params:  # a name is not identity: no "from the customer" check, only its token
            contact["contact_name"] = unmask(func_params["contact_name"], self.ss.pii)
        # Include func_name in the key so support_request and handoff_to_human with the same summary are not duplicates
        summary_text = " ".join(_norm(func_params["summary"]).split())
        key = hashlib.sha256(f"{func_name}:{summary_text}".encode()).hexdigest()
        if existing := db.ticket_by_key(cid, key):
            return "duplicate", {"request_number": db.request_number(existing), "message": self._ticket_message(func_params.get("request_type"))}
        if open_ticket := self._open_ticket(cid, contact.get("plate")):  # one fault, one ticket
            return "use_update", {"error": USE_UPDATE.format(number=db.request_number(open_ticket["id"]))}
        if len(db.list_tickets(cid)) >= config.MAX_TICKETS_PER_CONVERSATION:
            return self._capped(cid)
        if func_name == "create_support_request" and not (self._confirmed() or self._yes_to_readback(func_params)):
            self.ss.confirm_pending_turn = self._turn_start
            return "needs_confirmation", {"status": "needs_confirmation", "message": CONFIRM_FIRST}
        kind = "request" if func_name == "create_support_request" else "escalation"
        params = func_params | {"language": self.lang}  # from the session, not the model
        params |= {f: tools.AI_MARK + params[f] for f in ("summary", "reason") if f in params}
        # shortcut: a code-triggered ticket earlier in the chat does not stop this one, so staff may see two
        # tickets on one conversation (the cap above bounds it).
        try:  # O1: re-checked under the conversation lock, so two parallel turns cannot both pass the cap above
            ticket = escalation.create_handoff(cid, kind, params, contact, idempotency_key=key,
                                               max_tickets=config.MAX_TICKETS_PER_CONVERSATION,
                                               product=getattr(self.ss, "product", None),
                                               transcript=self._transcript(), pii=self.ss.pii)
        except ValueError as exc:
            if str(exc) != db.TICKETS_FULL:
                raise
            return self._capped(cid)
        db.set_handoff_reason(cid, f"model_{kind}")
        self.ss.handoff_ticket, self.ss.handoff_urgency = ticket, params.get("urgency")
        self.ss.confirm_pending_turn = None
        return "ok", {"request_number": db.request_number(ticket), "message": self._ticket_message(func_params.get("request_type"))}

    def _ticket_message(self, request_type=None):
        """The tool result text for a filed request: a callback promise, plus the staff-set hours when there are any. A
        privacy request gets the privacy rules instead (evaluation #11)."""
        if request_type == "privacy_request":
            return PRIVACY_MESSAGE
        hours = business_hours_line(self.lang)
        return TICKET_MESSAGE + (TICKET_HOURS.format(hours=hours) if hours else "")

    def _reuse_contact(self, cid, func_name, params):
        """Evaluation #8: a phone or name this chat already holds (an earlier ticket) is not asked for again. It enters as
        a token of this session's own map, so the identity checks that follow run as for any other value."""
        known = next((t for t in db.list_tickets(cid) if t.get("contact_phone")), None)
        if known is None or func_name not in ("create_support_request", "escalate_to_human"):
            return params
        out = dict(params)
        for field, kind in (("contact_phone", "PHONE"), ("contact_name", "NAME")):
            if field in out and not out[field].strip() and known.get(field):
                out[field] = next((t for t, v in self.ss.pii.items() if v == known[field]), None) or self._new_token(kind, known[field])
        return out

    def _new_token(self, kind, value):
        n = 1 + sum(t.startswith(f"[{kind}_") for t in self.ss.pii)
        while f"[{kind}_{n}]" in self.ss.pii:
            n += 1
        self.ss.pii[f"[{kind}_{n}]"] = value
        return f"[{kind}_{n}]"

    @staticmethod
    def _same_plate(a, b):
        return re.sub(r"[\W_]", "", a or "").upper() == re.sub(r"[\W_]", "", b or "").upper() != ""

    def _open_ticket(self, cid, plate):
        """The ticket in this chat that a request for `plate` belongs to, else None (a different plate = a new request).
        Only tickets that already hold a phone count: a code-made ticket without one must not swallow the number the
        customer gives now. shortcut: same chat only; matching a returning customer across chats is a separate decision."""
        tickets = [t for t in db.list_tickets(cid) if t.get("contact_phone")]
        if not plate:
            return tickets[0] if tickets else None
        return next((t for t in tickets if self._same_plate(t.get("plate"), plate)),
                    next((t for t in tickets if not t.get("plate")), None))

    def _update_request(self, cid, params):
        """update_request: a dated note on this chat's open request (identity from the session, never a model-given id)."""
        tickets = db.list_tickets(cid)
        if not tickets:
            return "invalid", {"error": NO_OPEN_REQUEST}
        plate = params["plate"].strip()
        if plate:
            if UNRESOLVED.search(unmask(plate, self.ss.pii)):
                return "invalid", {"error": FORGOTTEN_DETAIL}
            if plate not in self.ss.pii and not re.search(rf"\b{re.escape(plate)}\b", self._customer_text()):
                return "invalid", {"error": NOT_FROM_CUSTOMER.format(field="plate")}
        real = unmask(plate, self.ss.pii)
        target = self._open_ticket(cid, real) or (tickets[0] if not real else None)
        if target is None:
            return "invalid", {"error": DIFFERENT_VEHICLE}
        urgency = None if params["urgency"] == "unchanged" else params["urgency"]
        escalation.update_handoff(cid, target["id"], params["note"], plate=real or None, urgency=urgency,
                                  pii=self.ss.pii, product=getattr(self.ss, "product", None))
        return "ok", {"request_number": db.request_number(target["id"]),
                      "message": "Added to the open request. Tell the customer a colleague will see it when they call back."}

    def _capped(self, cid):
        numbers = ", ".join(f"REQ-{t['ref']}" for t in sorted(db.list_tickets(cid), key=lambda t: t["id"]))
        return "capped", {"error": TICKET_CAP.format(numbers=numbers)}

    def _yes_to_readback(self, params):
        """C4: also confirmed when the customer's short yes follows a reply that already showed THIS request's contact
        phone (and plate, when it has one) in words. The model sometimes reads the details back before calling the
        tool, so no readback turn was recorded; asking again made customers confirm twice. Code-checked, never a
        model flag: a yes after a reply that did not show these details confirms nothing."""
        if not tools.is_yes(self._title):
            return False
        prior = next((m for m in reversed(self.ss.messages[:self._turn_start]) if m["role"] == "assistant"), None)
        if prior is None:
            return False
        shown = unmask(_text_of(prior["content"]), self.ss.pii).casefold()
        values = [unmask(params.get(field, ""), self.ss.pii).strip().casefold() for field in ("contact_phone", "plate")]
        return all(not value or value in shown for value in values)

    def _confirmed(self):
        """C4: the customer said yes, in this turn, to a readback asked for in an earlier turn. Never model input."""
        pending = getattr(self.ss, "confirm_pending_turn", None)
        return pending is not None and pending < self._turn_start and tools.is_yes(self._title)
