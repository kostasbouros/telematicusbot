"""Prompt assembly. The system prompt is IDENTITY only; all knowledge goes in the first user turn.

Knowledge is staff-managed content in the database (pages/admin.py). knowledge/*.md are only the
defaults imported into a fresh database.
"""
from html import escape
from pathlib import Path

import db

KNOWLEDGE_DIR = Path(__file__).parent / "knowledge"
LANGUAGES = ("el", "en")

_IDENTITY = (
    "You are Eva, the virtual support assistant of a vehicle telematics company. You help customers with "
    "their tracking devices, the tracking platform and app, alerts, installations, and account or billing "
    "requests, and you open support requests for a person to follow up. "
)
_REPLY_IN = {"el": "Always reply in Greek only, whatever language the customer writes in.",
             "en": "Always reply in English only, whatever language the customer writes in."}

# (category, [(item title, default file)]): the first-run content, in prompt order.
DEFAULT_CONTENT = [
    ("General", [("Company & greetings", "greetings_general.md")]),
    ("FAQ", [("FAQ", "faq.md")]),
    ("Manuals", [("Platform user manual (3Dtracking, used with permission)", "platform_manual.md")]),
    ("Products", []),
    ("Examples", [("Example interactions", "examples.md")]),
    ("Guardrails", [("Guardrails", "guardrails.md")]),
    ("Escalation policy", [("Tools & escalation", "tools_and_escalation.md")]),
]


def identity(lang="el"):
    return _IDENTITY + _REPLY_IN[lang if lang in _REPLY_IN else "el"]


def ensure_default_content():
    """Import knowledge/*.md once, into an empty database."""
    if db.content_is_empty():
        db.import_content([
            (category, [(title, (KNOWLEDGE_DIR / filename).read_text(encoding="utf-8").strip())
                        for title, filename in items])
            for category, items in DEFAULT_CONTENT
        ])


def task_instructions(content):
    """content: [{category, title, body}] in order -> the knowledge part of the first user turn."""
    return "\n".join(
        f'<knowledge category="{escape(c["category"])}" title="{escape(c["title"])}">\n{c["body"].strip()}\n</knowledge>'
        for c in content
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
