"""Prompt assembly. The system prompt is IDENTITY only; all knowledge goes in the first user turn."""
from pathlib import Path

KNOWLEDGE_DIR = Path(__file__).parent / "knowledge"

IDENTITY = (
    "You are Eva, the virtual support assistant of a vehicle telematics company. You help customers with "
    "their tracking devices, the tracking platform and app, alerts, installations, and account or billing "
    "requests, and you open support requests for a person to follow up. Always reply in the customer's "
    "language: Greek if they write in Greek, English if they write in English."
)


def _load(filename, tag):
    text = (KNOWLEDGE_DIR / filename).read_text(encoding="utf-8").strip()
    return f"<{tag}>\n{text}\n</{tag}>"


STATIC_GREETINGS_AND_GENERAL = _load("greetings_general.md", "static_context")
STATIC_FAQ = _load("faq.md", "faq")
EXAMPLES = _load("examples.md", "example_interactions")
ADDITIONAL_GUARDRAILS = _load("guardrails.md", "guardrails")
TOOL_AND_ESCALATION_POLICY = _load("tools_and_escalation.md", "tool_and_escalation_policy")
# The 3Dtracking platform user manual (used with permission), for how-to questions.
STATIC_PLATFORM_MANUAL = _load("platform_manual.md", "platform_manual")

TASK_SPECIFIC_INSTRUCTIONS = " ".join([
    STATIC_GREETINGS_AND_GENERAL,
    STATIC_FAQ,
    STATIC_PLATFORM_MANUAL,
    EXAMPLES,
    ADDITIONAL_GUARDRAILS,
    TOOL_AND_ESCALATION_POLICY,
])


def seed_messages(lessons=()):
    """Lessons are staff-approved corrections from customer feedback, frozen per conversation so a
    resumed conversation gets a byte-identical seed (replayed thinking blocks depend on it)."""
    content = TASK_SPECIFIC_INSTRUCTIONS
    if lessons:
        content += " <approved_lessons>\n" + "\n".join(f"- {text}" for text in lessons) + "\n</approved_lessons>"
    return [
        {"role": "user", "content": content},
        # Cache breakpoint at the end of the seed: every conversation reuses the cached knowledge and manual.
        {"role": "assistant", "content": [{"type": "text", "text": "Understood", "cache_control": {"type": "ephemeral"}}]},
    ]
