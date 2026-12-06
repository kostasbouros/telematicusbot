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
STAFF_PASSWORD = _env("STAFF_PASSWORD", "")  # used only when STAFF_AUTH=password (local development)
# S4 staff sign-in: "oidc" (st.login against the company identity provider, configured in the [auth] section of
# .streamlit/secrets.toml) or "password" (dev only: STAFF_PASSWORD, read-only, no actor recorded).
STAFF_AUTH = _env("STAFF_AUTH", "oidc").lower()
STAFF_EDITORS = {e.strip().lower() for e in _env("STAFF_EDITORS", "").split(",") if e.strip()}
STAFF_VIEWERS = {e.strip().lower() for e in _env("STAFF_VIEWERS", "").split(",") if e.strip()}
STAFF_IDLE_MINUTES = float(_env("STAFF_IDLE_MINUTES", "30"))  # [CONFIRM] docs/OPEN_ITEMS.md
# C4: tickets the model may open in one conversation (code-triggered safety tickets are not limited). [CONFIRM]
MAX_TICKETS_PER_CONVERSATION = int(_env("MAX_TICKETS_PER_CONVERSATION", "3"))

# --- Model registry: routing.rank() picks the cheapest enabled model that is capable enough (tier) and whose
# context fits the prompt. Prices are USD per million tokens; each call's cost is frozen into usage_log.
GEMINI_MODEL = _env("GEMINI_MODEL", "gemini-3.5-flash-lite")  # gemini-2.5-flash is closed to new users
# Unpaid Gemini terms let Google use content to improve products, and EEA users may use paid services only.
# Gemini stays off, whatever key is set (GEMINI_API_KEY or GOOGLE_API_KEY), until this is true.
GEMINI_PAID_TIER_CONFIRMED = _bool("GEMINI_PAID_TIER_CONFIRMED", False)
OLLAMA_HOST = _env("OLLAMA_HOST", "")  # e.g. http://localhost:11434; empty = Ollama disabled
OLLAMA_MODEL = _env("OLLAMA_MODEL", "qwen3:8b")  # must support tool calling
OLLAMA_NUM_CTX = int(_env("OLLAMA_NUM_CTX", "32768"))
EXPECTED_OUTPUT_TOKENS = int(_env("EXPECTED_OUTPUT_TOKENS", "500"))  # reply length assumed when ranking models

# --- O2/O5 resilience. Every number here is a judgement from BEST_PRACTICES, not a source: [CONFIRM] docs/OPEN_ITEMS.md
TURN_DEADLINE_S = float(_env("TURN_DEADLINE_S", "25"))  # no new reply attempt starts after this; a person is waiting
MAX_ATTEMPTS_PER_MODEL = int(_env("MAX_ATTEMPTS_PER_MODEL", "3"))  # first try + retries of retryable errors
BACKOFF_BASE_S = float(_env("BACKOFF_BASE_S", "0.5"))  # full jitter: uniform(0, min(cap, base * 2^n))
BACKOFF_CAP_S = float(_env("BACKOFF_CAP_S", "4"))
BREAKER_FAILURES = int(_env("BREAKER_FAILURES", "5"))  # per (provider, model), within BREAKER_WINDOW_S
BREAKER_WINDOW_S = float(_env("BREAKER_WINDOW_S", "60"))
BREAKER_COOLDOWN_S = float(_env("BREAKER_COOLDOWN_S", "45"))  # then one half-open probe
PROVIDER_DISABLE_S = float(_env("PROVIDER_DISABLE_S", "3600"))  # after a spend-cap or billing error
MAX_CONCURRENT_MODEL_CALLS = int(_env("MAX_CONCURRENT_MODEL_CALLS", "6"))  # per process; the notes suggest 4 to 8
# Provider error codes (Anthropic error.details.error_code) that mean a spend cap or billing stop, so retrying is
# pointless. [CONFIRM] the real values from the providers' error docs; until then only HTTP 402 and the
# "billing_error" type disable a provider, and a spend-cap 429 is retried like any 429.
SPEND_CAP_CODES = {c.strip() for c in _env("SPEND_CAP_CODES", "").split(",") if c.strip()}

# O1: frozen on every usage_log row. Bump it whenever any price below changes. [CONFIRM] docs/OPEN_ITEMS.md
PRICE_VERSION = "2026-12-06"
# (input, output, cache read). A Claude id missing here is priced as Sonnet.
_CLAUDE_PRICES = {"claude-haiku-5-5": (0.10, 0.50, 0.01), "claude-sonnet-5-5": (2.0, 10.0, 0.10),
                  "claude-opus-5-5": (4.0, 20.0, 0.20), "claude-sonnet-5": (2.0, 10.0, 0.20),
                  "claude-sonnet-4-6": (3.0, 15.0, 0.30), "claude-haiku-4-5": (1.0, 5.0, 0.10)}
# Long-prompt step: (prompt tokens above which every category is billed at the long rates, input, output).
# [CONFIRM] docs/OPEN_ITEMS.md: whether cache tokens count toward the threshold and how cache rates scale.
_CLAUDE_LONG = {"claude-haiku-5-5": (100_000, 0.50, 2.50)}


def _model(provider, tier, prices, context, enabled=True, long=None):
    price_in, price_out, price_cache_read = prices
    m = {"provider": provider, "tier": tier, "price_in": price_in, "price_out": price_out,
         "price_cache_read": price_cache_read, "context": context, "enabled": enabled}
    if long:
        m["long_above"], m["price_in_long"], m["price_out_long"] = long
    return m


CONFIRM = "[CONFIRM]"  # unverified: listed in docs/OPEN_ITEMS.md
# model id -> (retire_after "YYYY-MM-DD" or None if no retirement is announced, replacement model id).
# Check the providers' deprecation pages before changing a date; run the golden set before switching models.
_LIFECYCLE = {
    "claude-haiku-5-5": (None, f"{CONFIRM} claude-sonnet-5-5"),
    "claude-sonnet-5-5": (None, f"{CONFIRM} claude-opus-5-5"),
    "claude-opus-5-5": (None, CONFIRM),
    "claude-sonnet-5": (None, "claude-sonnet-5-5"),
    "claude-sonnet-4-6": (None, "claude-sonnet-5-5"),
    "claude-haiku-4-5": (None, "claude-haiku-5-5"),  # the deprecations table row is unreliable: OPEN_ITEMS
    "gemini-3.5-flash-lite": (None, CONFIRM),
    "qwen3:8b": (None, CONFIRM),  # local model: no provider retirement
}


def _with_lifecycle(models):
    """Adds retire_after and replacement to every entry; ids not in _LIFECYCLE get no date and [CONFIRM]."""
    return {mid: m | dict(zip(("retire_after", "replacement"), _LIFECYCLE.get(mid, (None, CONFIRM))))
            for mid, m in models.items()}


_gemini_in = float(_env("GEMINI_PRICE_IN", "0.30"))  # check Google's pricing page; these are defaults
MODELS = _with_lifecycle({
    # Tier 1 answers simple turns; tier 2 also takes the turns the screen marks complex.
    FAST_MODEL: _model("anthropic", 1, _CLAUDE_PRICES.get(FAST_MODEL, _CLAUDE_PRICES["claude-sonnet-5-5"]), 1_000_000,
                       long=_CLAUDE_LONG.get(FAST_MODEL)),
    MODEL: _model("anthropic", 2, _CLAUDE_PRICES.get(MODEL, _CLAUDE_PRICES["claude-sonnet-5-5"]), 1_000_000,
                  long=_CLAUDE_LONG.get(MODEL)),
    GEMINI_MODEL: _model("gemini", int(_env("GEMINI_TIER", "2")),
                         (_gemini_in, float(_env("GEMINI_PRICE_OUT", "2.50")), _gemini_in / 4), 1_000_000,
                         enabled=bool(os.getenv("GEMINI_API_KEY"))),  # presence only; the SDK reads the key
    OLLAMA_MODEL: _model("ollama", int(_env("OLLAMA_TIER", "1")), (0.0, 0.0, 0.0), OLLAMA_NUM_CTX,
                         enabled=bool(OLLAMA_HOST)),
})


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
# S4: longest value accepted per tool argument (tools.validate_args); the schema's strict mode is Anthropic-only.
TOOL_MAX_LEN = {"summary": 500, "reason": 300, "contact_name": 100, "preferred_contact_time": 100,
                "contact_phone": 40, "plate": 20}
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
