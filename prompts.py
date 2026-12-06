"""Prompt assembly. The system prompt is IDENTITY only; all knowledge goes in the first user turn.

Knowledge is staff-managed content in the database (pages/admin.py). knowledge/*.md are only the
defaults imported into a fresh database.
"""
from html import escape
from pathlib import Path

import db
from guardrails import strip_confirm

KNOWLEDGE_DIR = Path(__file__).parent / "knowledge"
# Bump on any change to how seed_messages renders content. Recorded on eval runs (V1); K2 will also freeze it
# per conversation. [CONFIRM] docs/OPEN_ITEMS.md: owner until K2.
SEED_RENDERER_VERSION = 1
LANGUAGES = ("el", "en")

_IDENTITY = (
    "You are Eva, the virtual support assistant of a vehicle telematics company. You help customers with "
    "their tracking devices, the tracking platform and app, alerts, installations, and account or billing "
    "requests, and you open support requests for a person to follow up. "
)
_REPLY_IN = {"el": "Always reply in Greek only, whatever language the customer writes in.",
             "en": "Always reply in English only, whatever language the customer writes in."}

BUSINESS_HOURS = "Business hours"  # the item the handoff banner reads (business_hours_line)
SAFETY_KEYWORDS = "Safety keywords"  # C1 pre-check list: read by code, never rendered into the seed
CONFIRM_ITEMS = "Unverified [CONFIRM] items"  # C3 setting (exclude | mark): read by code, never rendered
_NOT_RENDERED = (SAFETY_KEYWORDS, CONFIRM_ITEMS)
PROTECTED_CATEGORIES = ("Guardrails", "Escalation policy")  # S3: replies must not repeat these items verbatim
# (category, [(item title, default file)]): the first-run content, in prompt order.
DEFAULT_CONTENT = [
    ("General", [("Company & greetings", "greetings_general.md")]),
    ("FAQ", [("FAQ", "faq.md")]),
    ("Manuals", [("Platform user manual (3Dtracking, used with permission)", "platform_manual.md")]),
    ("Products", []),
    ("Examples", [("Example interactions", "examples.md"), ("Example: I don't know (Greek)", "example_dont_know.md"),
                  ("Example: handoff to a person (English)", "example_handoff.md"),
                  ("Example: support request with confirmation (Greek)", "example_ticket.md"),
                  ("Example: how-to from the manual (English)", "example_how_to.md")]),
    ("Guardrails", [("Guardrails", "guardrails.md"), ("AI identity", "ai_identity.md"),
                    (SAFETY_KEYWORDS, "safety_keywords.md"), ("Grounding", "grounding.md"),
                    (CONFIRM_ITEMS, "confirm_items.md"), ("Reference data and tools", "reference_data.md")]),
    ("Escalation policy", [("Tools & escalation", "tools_and_escalation.md"),
                           (BUSINESS_HOURS, "business_hours.md")]),
]


def identity(lang="el"):
    return _IDENTITY + _REPLY_IN[lang if lang in _REPLY_IN else "el"]


def _default_body(filename):
    return (KNOWLEDGE_DIR / filename).read_text(encoding="utf-8").strip()


def ensure_default_content():
    """Import knowledge/*.md once, into an empty database. In an existing one, add only default items whose title
    is missing from their category (archived items count as present, so staff archiving is never undone).
    New items reach new conversations only: old ones keep their frozen revision ids."""
    if db.content_is_empty():
        db.import_content([(category, [(title, _default_body(filename)) for title, filename in items])
                           for category, items in DEFAULT_CONTENT])
        return
    categories = {c["name"]: c["id"] for c in db.list_categories()}
    for category, items in DEFAULT_CONTENT:
        if category not in categories:  # renamed or never created by staff: leave their structure alone
            continue
        titles = {item["title"] for item in db.list_items(categories[category])}
        for title, filename in items:
            if title not in titles:
                db.create_item(categories[category], title, _default_body(filename))


def business_hours_line(lang):
    """The staff-managed hours line for the customer's language, or None while it is missing or unconfirmed."""
    item = next((c for c in db.current_content() if c["title"] == BUSINESS_HOURS), None)
    prefix = f"{lang.upper()}:"
    lines = [ln.strip() for ln in (item["body"] if item else "").splitlines()]
    line = next((ln[len(prefix):].strip() for ln in lines if ln.upper().startswith(prefix)), "")
    return line if line and "[CONFIRM" not in line else None


def safety_keywords():
    """The staff-managed C1 keyword list, or the default file while the item is missing or archived (never empty)."""
    item = next((c for c in db.current_content() if c["title"] == SAFETY_KEYWORDS), None)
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
    identical. Deterministic: the same content always renders the same bytes."""
    mode = confirm_mode(content)
    blocks = ((c, _rendered_body(c["body"], mode)) for c in content if c["title"] not in _NOT_RENDERED)
    return "\n".join(
        f'<knowledge category="{escape(c["category"])}" title="{escape(c["title"])}">\n{body}\n</knowledge>'
        for c, body in blocks if body
    )


def seed_messages(content, lessons=()):
    """Content and lessons are frozen per conversation so a resumed conversation gets a byte-identical
    seed (replayed thinking blocks depend on it). Lessons are staff-approved corrections from feedback."""
    text = task_instructions(content) or "<knowledge>No knowledge has been provided.</knowledge>"
    if lessons:
        text += "\n<approved_lessons>\n" + "\n".join(f"- {lesson}" for lesson in lessons) + "\n</approved_lessons>"
    return [
        {"role": "user", "content": text},
        # Cache breakpoint at the end of the seed: every conversation reuses the cached knowledge and manual.
        {"role": "assistant", "content": [{"type": "text", "text": "Understood", "cache_control": {"type": "ephemeral"}}]},
    ]
