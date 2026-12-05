"""Settings. Every value can be overridden from .env (or the environment)."""
import os

from dotenv import load_dotenv

load_dotenv()


def _env(name, default):
    # .env.example puts comments after values; an empty value means "use the default".
    value = os.getenv(name, "").split("#")[0].strip()
    return value or default


def _bool(name, default):
    return _env(name, str(default)).lower() in ("1", "true", "yes", "on")


# Two conversational models: Haiku answers by default; the Haiku screen routes harder turns to Sonnet.
MODEL = _env("MODEL", "claude-sonnet-5-5")
FAST_MODEL = _env("FAST_MODEL", "claude-haiku-5-5")
MAX_TOKENS = int(_env("MAX_TOKENS", "2048"))
EFFORT = _env("EFFORT", "")  # low | medium | high | xhigh | max; empty = API default
MAX_TOOL_ROUNDS = int(_env("MAX_TOOL_ROUNDS", "5"))
# Trimming edits history and makes the API drop replayed thinking from the cut on; keep it a rare safety net.
MAX_HISTORY = int(_env("MAX_HISTORY", "100"))
MAX_INPUT_CHARS = int(_env("MAX_INPUT_CHARS", "2000"))
SCREEN_INPUTS = _bool("SCREEN_INPUTS", True)
COMPETITORS = [c.strip() for c in _env("COMPETITORS", "").split(",") if c.strip()]
DB_PATH = _env("DB_PATH", "data/eva.db")
REDACT_STORED = _bool("REDACT_STORED", True)
RETENTION_DAYS = int(_env("RETENTION_DAYS", "90"))
STAFF_PASSWORD = _env("STAFF_PASSWORD", "")  # empty = feedback review page disabled


def _tool(name, description, properties, required=None):
    return {
        "name": name,
        "description": description,
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": properties,
            "required": required or list(properties),
            "additionalProperties": False,
        },
    }


REQUEST_TYPES = [
    "login_help", "account_change", "driver_id", "false_alert", "battery", "no_communication", "device_fault",
    "install", "deinstall", "cancellation_or_transfer", "billing", "new_service", "report", "how_to",
    "platform_error", "other",
]
# Requests about one vehicle: a plate (as a token like [PLATE_1]) is required; an install may give a VIN instead.
PLATE_REQUIRED = {"driver_id", "false_alert", "battery", "no_communication", "device_fault", "install",
                  "deinstall", "cancellation_or_transfer"}
_URGENCY = {"type": "string", "enum": ["low", "medium", "high"]}
_PHONE = {"type": "string", "description": "Contact phone. Pass it exactly as it appears in the chat, "
                                           "including a redaction token such as [PHONE_1]."}

TOOLS = [
    _tool(
        "create_support_request",
        "Open a support request for a person to follow up. Call once you have every field; ask for any that "
        "are missing. One vehicle per request. Customer details may appear as tokens like [PLATE_1], [PHONE_1] or "
        "[VIN]: pass them through unchanged, they count as provided. Returns the request number.",
        {
            "request_type": {"type": "string", "enum": REQUEST_TYPES},
            "plate": {"type": "string", "description": "Vehicle registration plate as given (a token like [PLATE_1]); "
                                                       "empty if the request is not about one vehicle"},
            "summary": {"type": "string", "description": "Short summary of the problem or request, in English"},
            "contact_name": {"type": "string"},
            "contact_phone": _PHONE,
            "preferred_contact_time": {"type": "string", "description": "When the customer prefers to be called"},
            "language": {"type": "string", "enum": ["el", "en"], "description": "The customer's language"},
            "urgency": _URGENCY,
        },
    ),
    _tool(
        "escalate_to_human",
        "Hand the conversation to a person urgently. Call when the customer asks for a person, reports a theft "
        "or security risk, has a repeating false alert, is angry or distressed, or several vehicles or users "
        "are affected. Returns the request number.",
        {
            "reason": {"type": "string", "description": "Why the handoff is needed"},
            "summary": {"type": "string", "description": "Short summary of the conversation so far"},
            "urgency": _URGENCY,
            "contact_phone": _PHONE,
        },
    ),
]
