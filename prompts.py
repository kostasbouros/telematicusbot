"""Prompt assembly. The system prompt is IDENTITY only; all knowledge goes in the first user turn.

Knowledge is staff-managed content in the database (pages/admin.py). knowledge/*.md are only the
defaults imported into a fresh database.
"""
import re
from html import escape
from pathlib import Path

import products
import routing
import store as db
from guardrails import strip_confirm

KNOWLEDGE_DIR = Path(__file__).parent / "knowledge"
# Any change to how the seed renders = a new _render_vN registered in _RENDERERS and a bump here. Never edit an old
# renderer: each conversation freezes the version it started with (conversations.seed_renderer_version), and eval
# runs record it (V1). [CONFIRM] docs/OPEN_ITEMS.md: owner.
SEED_RENDERER_VERSION = 4

_IDENTITY = (
    "You are MatiX, the virtual support assistant of a vehicle telematics company. You help customers with "
    "their tracking devices, the tracking platform and app, alerts, installations, and account or billing "
    "requests, and you open support requests for a person to follow up. "
)
_REPLY_IN = "Always reply in {} only, whatever language the customer writes in."
_BUILT_IN = {"el": "Greek", "en": "English"}  # no database read: el/en stay byte-identical (caches, eval hashes)

BUSINESS_HOURS = "Business hours"  # the item the handoff banner reads (business_hours_line)
SAFETY_KEYWORDS = "Safety keywords"  # C1 pre-check list: read by code, never rendered into the seed
CONFIRM_ITEMS = "Unverified [CONFIRM] items"  # C3 setting (exclude | mark): read by code, never rendered
_NOT_RENDERED = (SAFETY_KEYWORDS, CONFIRM_ITEMS)
PROTECTED_CATEGORIES = ("Guardrails", "Escalation policy")  # S3: replies must not repeat these items verbatim
# (category, [(item title, default file)]): the first-run content, in prompt order.
DEFAULT_CONTENT = [
    ("General", [("Company & greetings", "greetings_general.md"), ("Glossary (EL/EN)", "glossary.md")]),
    ("FAQ", [("FAQ", "faq.md")]),
    ("Manuals", [("Platform user manual (3Dtracking, used with permission)", "platform_manual.md")]),
    ("Products", []),
    ("Examples", [("Example interactions", "examples.md"), ("Example: I don't know (Greek)", "example_dont_know.md"),
                  ("Example: handoff to a person (English)", "example_handoff.md"),
                  ("Example: support request with confirmation (Greek)", "example_ticket.md"),
                  ("Example: how-to from the manual (English)", "example_how_to.md"),
                  ("Example: false alert while parked (Greek)", "example_false_alert_parked.md"),  # evals L4
                  ("Example: unit not updating (English)", "example_not_updating.md")]),  # evals 8, N16
    ("Guardrails", [("Guardrails", "guardrails.md"), ("AI identity", "ai_identity.md"),
                    (SAFETY_KEYWORDS, "safety_keywords.md"), ("Grounding", "grounding.md"),
                    (CONFIRM_ITEMS, "confirm_items.md"), ("Reference data and tools", "reference_data.md"),
                    ("Language, Greeklish and mixed input", "language_rule.md"), ("Register", "register.md"),
                    ("Buttons without a name", "manual_buttons.md")]),  # audit F10: icons lost in the manual's text
    ("Escalation policy", [("Tools & escalation", "tools_and_escalation.md"),
                           ("Pending requests", "pending_requests.md"),  # audit F8: one mention, then drop it
                           (BUSINESS_HOURS, "business_hours.md")]),
]


_PRODUCT_LINE = (" This chat covers the product {current}; the other products are {others}. If the customer clearly asks "
                 "about one of the others, call suggest_product_switch and do not answer that question from this chat.")


def identity(lang="el", product=None):
    """The language of the reply: Greek, English, or a language staff added (ui_languages.name_en, letters only). With
    product scoping on and a real product picked, one more sentence names it and the others (ids only, no database
    read): the model can only tell a question about another product apart if it knows the chat's product."""
    name = _BUILT_IN.get(lang) or next((r["name_en"] for r in db.ui_languages() if r["code"] == lang), "Greek")
    line = ""
    if products.enabled() and product in products.ids():
        line = _PRODUCT_LINE.format(current=product, others=", ".join(p for p in products.ids() if p != product) or "none")
    return _IDENTITY + _REPLY_IN.format(name) + line


def _default_body(filename):
    return (KNOWLEDGE_DIR / filename).read_text(encoding="utf-8").strip()


def ensure_default_content():
    """Import knowledge/*.md once, into an empty database. In an existing one, add only default items whose title
    is missing from their category (archived items count as present, so staff archiving is never undone).
    Added items are approved but reach customers only after staff publish (K1); old conversations keep their ids."""
    if db.content_is_empty():
        db.import_content([(category, [(title, _default_body(filename)) for title, filename in items])
                           for category, items in DEFAULT_CONTENT])
        return
    categories = {c["name"]: c["id"] for c in db.list_categories()}
    for category, items in DEFAULT_CONTENT:
        if category not in categories:  # renamed or never created by staff: leave their structure alone
            continue
        db.ensure_default_items(categories[category], [(title, _default_body(filename)) for title, filename in items])


def business_hours_line(lang):
    """The staff-managed hours line for the customer's language, or None while it is missing or unconfirmed."""
    item = next((c for c in db.current_content() if c["title"] == BUSINESS_HOURS), None)
    prefix = f"{lang.upper()}:"
    lines = [ln.strip() for ln in (item["body"] if item else "").splitlines()]
    line = next((ln[len(prefix):].strip() for ln in lines if ln.upper().startswith(prefix)), "")
    return line if line and "[CONFIRM" not in line else None


_safety_keywords_item_id = None

def safety_keywords():
    """The staff-managed C1 keyword list (by item_id, immune to rename), or the default file (never empty)."""
    global _safety_keywords_item_id
    if _safety_keywords_item_id is None:
        content = db.current_content()
        item = next((c for c in content if c["title"] == SAFETY_KEYWORDS), None)
        if item:
            _safety_keywords_item_id = item.get("item_id")
    item = next((c for c in db.current_content() if c.get("item_id") == _safety_keywords_item_id), None) if _safety_keywords_item_id else None
    return item["body"] if item else _default_body("safety_keywords.md")


def confirm_mode(content):
    """The C3 setting frozen in this content: 'exclude' or 'mark'. None when the content has no setting item (older
    conversations), which renders exactly as before. An unrecognised value means 'exclude'."""
    item = next((c for c in content if c["title"] == CONFIRM_ITEMS), None)
    if item is None:
        return None
    words = strip_confirm(item["body"]).split()
    return "mark" if words and words[0].lower() == "mark" else "exclude"


def _rendered_body(body, mode):
    body = body.strip()
    if mode == "exclude":  # whole lines: a marker can sit inside a sentence that is otherwise stated as fact
        body = "\n".join(line for line in body.splitlines() if "[CONFIRM" not in line).strip()
    return body


def task_instructions(content):
    """content: [{category, title, body}] in order -> the knowledge part of the first user turn. The safety keyword
    list (C1) and the [CONFIRM] setting (C3) are read by code and skipped; older seeds never held them, so they stay
    identical. Deterministic: the same content always renders the same bytes. Part of renderer v1 (with confirm_mode
    and _rendered_body): a change here needs a new renderer version instead."""
    mode = confirm_mode(content)
    blocks = ((c, _rendered_body(c["body"], mode)) for c in content if c["title"] not in _NOT_RENDERED)
    return "\n".join(
        f'<knowledge category="{escape(c["category"])}" title="{escape(c["title"])}">\n{body}\n</knowledge>'
        for c, body in blocks if body
    )


def seed_messages(content, lessons=(), renderer_version=None):
    """Content, lessons and the renderer version are frozen per conversation so a resumed conversation gets a
    byte-identical seed (replayed thinking blocks depend on it). Lessons are staff-approved corrections from feedback.
    A pure renderer: what to include is decided when the chat starts (db.current_content), never here."""
    version = SEED_RENDERER_VERSION if renderer_version is None else renderer_version
    if version not in _RENDERERS:  # never rebuild a chat with a renderer it did not start with
        raise ValueError(f"Unknown seed renderer version {version}")
    return _RENDERERS[version](content, lessons)


def _render_v1(content, lessons):
    """Frozen: conversations with seed_renderer_version 1 are rebuilt with exactly this. Do not edit."""
    text = task_instructions(content) or "<knowledge>No knowledge has been provided.</knowledge>"
    if lessons:
        text += "\n<approved_lessons>\n" + "\n".join(f"- {lesson}" for lesson in lessons) + "\n</approved_lessons>"
    return [
        {"role": "user", "content": text},
        # Cache breakpoint at the end of the seed: every conversation reuses the cached knowledge and manual.
        {"role": "assistant", "content": [{"type": "text", "text": "Understood", "cache_control": {"type": "ephemeral"}}]},
    ]


# K4 first step. Part of renderer v2: the parser is guardrails.source_ids, so the wording lives in code, not content.
# [CONFIRM] docs/OPEN_ITEMS.md: wording and marker format.
SOURCES_RULE = (
    "<sources_rule>Each knowledge entry above has an id such as r12. End every answer with the ids of the entries "
    "you used, in exactly this form: [sources: r12, r40]. If you used none, end with [sources: none].</sources_rule>"
)


def _render_v2(content, lessons):
    """Frozen once shipped. K2 order: knowledge (stable, breakpoint 1) then lessons then "Understood", so a lesson
    change does not invalidate the cached knowledge. Entry ids are frozen revision ids, never dates or request ids."""
    mode = confirm_mode(content)
    blocks = ((c, _rendered_body(c["body"], mode)) for c in content if c["title"] not in _NOT_RENDERED)
    knowledge = "\n".join(
        f'<knowledge id="r{c["revision_id"]}" category="{escape(c["category"])}" title="{escape(c["title"])}">'
        f'\n{body}\n</knowledge>' for c, body in blocks if body
    ) or "<knowledge>No knowledge has been provided.</knowledge>"
    user = [{"type": "text", "text": knowledge + "\n" + SOURCES_RULE, "cache_control": {"type": "ephemeral"}}]
    if lessons:
        user.append({"type": "text",
                     "text": "\n<approved_lessons>\n" + "\n".join(f"- {x}" for x in lessons) + "\n</approved_lessons>"})
    return [
        {"role": "user", "content": user},
        {"role": "assistant", "content": [{"type": "text", "text": "Understood", "cache_control": {"type": "ephemeral"}}]},
    ]


# V3: knowledge wins over a lesson. Part of renderer v3, so the wording is code, not content.
# [CONFIRM] docs/OPEN_ITEMS.md: wording.
LESSONS_PRECEDENCE = "If a lesson below conflicts with the knowledge above, follow the knowledge."


def _render_v3(content, lessons):
    """Frozen once shipped. v2 byte-for-byte, plus LESSONS_PRECEDENCE at the top of the lessons block (only when
    there are lessons). The knowledge block and breakpoint 1 are the same bytes as v2, so its cache is shared."""
    seed = _render_v2(content, ())
    if lessons:
        seed[0]["content"].append({"type": "text", "text": "\n<approved_lessons>\n" + LESSONS_PRECEDENCE + "\n"
                                   + "\n".join(f"- {x}" for x in lessons) + "\n</approved_lessons>"})
    return seed


_CONFIRM_NOTE = re.compile(r"\s*\**\[CONFIRM:[^\]]*\]\**")  # "**[CONFIRM: question]**": only the note is unverified
_PLACEHOLDER_NOTE = re.compile(r"\[CONFIRM:\s*(?:\.\.\.|…)?\s*\]")  # text about the marker itself, not a note
_LABEL = re.compile(r"^\s*[-*|]?\s*(?:\*\*[^*]*\*\*|[^:\s][^:]{0,40}:)?")  # "- **Answer:**" or "Contact:"


def rendered_body_v4(body, mode):
    """Part of renderer v4 (audit F9). 'exclude' removes each [CONFIRM: ...] note and keeps the verified rest of the
    line (v1-v3 dropped the whole line, so 15 of 17 FAQ answers never reached MatiX). A line with a bare [CONFIRM]
    (wholly unverified, such as the business-hours line), a placeholder "[CONFIRM: ...]" (text about the marker), an
    unclosed marker, a table row with a note (the note qualifies the cell: unconfirmed glossary terms stay out), or
    nothing left but a label is still left out. 'mark' (and no setting) sends the text as written."""
    body = body.strip()
    if mode != "exclude":
        return body
    kept = []
    for line in body.splitlines():
        stripped = "" if _PLACEHOLDER_NOTE.search(line) else _CONFIRM_NOTE.sub("", line)
        noted = stripped != line  # lines without a note stay byte-for-byte as written
        stripped = stripped.rstrip() if noted else line
        rest = _LABEL.sub("", stripped, count=1)
        table_row = line.lstrip().startswith("|")  # a note in a cell qualifies that cell (glossary terms)
        if (not stripped and line.strip()) or "[CONFIRM" in stripped or (noted and (table_row or not any(
                ch.isalnum() for ch in rest))):
            continue
        kept.append(stripped)
    return "\n".join(kept).strip()


def _render_v4(content, lessons):
    """Frozen once shipped. v3 with rendered_body_v4 for the knowledge bodies; the lessons block, ids, SOURCES_RULE
    and breakpoints are the same as v3."""
    mode = confirm_mode(content)
    blocks = ((c, rendered_body_v4(c["body"], mode)) for c in content if c["title"] not in _NOT_RENDERED)
    knowledge = "\n".join(
        f'<knowledge id="r{c["revision_id"]}" category="{escape(c["category"])}" title="{escape(c["title"])}">'
        f'\n{body}\n</knowledge>' for c, body in blocks if body
    ) or "<knowledge>No knowledge has been provided.</knowledge>"
    user = [{"type": "text", "text": knowledge + "\n" + SOURCES_RULE, "cache_control": {"type": "ephemeral"}}]
    if lessons:
        user.append({"type": "text", "text": "\n<approved_lessons>\n" + LESSONS_PRECEDENCE + "\n"
                     + "\n".join(f"- {x}" for x in lessons) + "\n</approved_lessons>"})
    return [
        {"role": "user", "content": user},
        {"role": "assistant", "content": [{"type": "text", "text": "Understood", "cache_control": {"type": "ephemeral"}}]},
    ]


def seed_text(message):
    """The seed's user turn as plain text: a string (v1) or text blocks (v2)."""
    content = message["content"]
    return content if isinstance(content, str) else "".join(b["text"] for b in content if b.get("type") == "text")


def knowledge_tokens(seed):
    """K3: estimated tokens of the seed's knowledge block (v2/v3: the first text block, knowledge + SOURCES_RULE, cache
    breakpoint 1; v1: the whole user string, lessons included). Reads a rendered seed; renders nothing."""
    content = seed[0]["content"]
    return routing.estimate_tokens(content if isinstance(content, str) else content[0]["text"])


_RENDERERS = {1: _render_v1, 2: _render_v2, 3: _render_v3, 4: _render_v4}
