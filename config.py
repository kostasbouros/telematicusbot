"""Settings. Every value can be overridden from .env (or the environment)."""
import os

from dotenv import load_dotenv

# EVA_ENV_FILE picks the file (API prompt 8): the app and the data API run from one folder with separate files, because the
# app may hold no database variable (boot_guard). Unset = the usual .env search.
load_dotenv(os.getenv("EVA_ENV_FILE") or None)


def _env(name, default):
    # Empty value means "use the default". Comments should be on separate lines in .env, not after values
    # (which breaks passwords/API keys containing "#").
    value = os.getenv(name, "").strip()
    return value or default


def _bool(name, default):
    return _env(name, str(default)).lower() in ("1", "true", "yes", "on")


# Two conversational models: Haiku answers by default; the Haiku screen routes harder turns to Sonnet.
MODEL = _env("MODEL", "claude-sonnet-5-5")
FAST_MODEL = _env("FAST_MODEL", "claude-haiku-5-5")
MAX_TOKENS = int(_env("MAX_TOKENS", "2048"))  # a model whose tier is not in MAX_TOKENS_BY_TIER
# O3 per-request caps by model tier: judgements, not sources; accepted as defaults 2026-12-06.
MAX_TOKENS_BY_TIER = {1: int(_env("MAX_TOKENS_TIER1", "1024")), 2: int(_env("MAX_TOKENS_TIER2", "2048"))}
# Effort is sent explicitly per tier because the API defaults differ (Haiku 5.5 medium, Sonnet 5.5 high).
# Thinking stays adaptive: Sonnet 5.5 rejects "disabled", and its only off mode cannot carry block_binding.
# [CONFIRM] docs/OPEN_ITEMS.md: low / medium until a golden-set run says otherwise.
EFFORT_BY_TIER = {1: _env("EFFORT_TIER1", "low"), 2: _env("EFFORT_TIER2", "medium")}
EFFORT = _env("EFFORT", "")  # if set, overrides EFFORT_BY_TIER for every model (the pre-O3 setting)
MAX_TOOL_ROUNDS = int(_env("MAX_TOOL_ROUNDS", "5"))
# O3 loop guard: a (tool, arguments hash) already run this many times in a turn stops the turn. Accepted default 2026-12-06.
LOOP_GUARD_REPEATS = int(_env("LOOP_GUARD_REPEATS", "1"))
# Trimming edits history and makes the API drop replayed thinking from the cut on; keep it a rare safety net.
MAX_HISTORY = int(_env("MAX_HISTORY", "100"))
MAX_INPUT_CHARS = int(_env("MAX_INPUT_CHARS", "2000"))
SCREEN_INPUTS = _bool("SCREEN_INPUTS", True)
# C08: one image per customer message. Sent unredacted ([COUNSEL] docs/OPEN_ITEMS.md); stored in the message, purged with it.
IMAGE_UPLOADS = _bool("IMAGE_UPLOADS", False)
IMAGE_TYPES = [t.strip().lower() for t in _env("IMAGE_TYPES", "png,jpeg").split(",") if t.strip()]
IMAGE_MAX_BYTES = int(_env("IMAGE_MAX_BYTES", "2000000"))
COMPETITORS = [c.strip() for c in _env("COMPETITORS", "").split(",") if c.strip()]
# Product-scoped chat (MVP, products.py): product ids, in picker order. Set but empty (PRODUCTS= or an empty value in
# Admin > Settings) = no picker, every chat gets all content; unlike other settings, empty does not mean the default.
PRODUCTS = [p.strip() for p in os.environ.get("PRODUCTS", "product-a,product-b").split(",") if p.strip()]
# Words that point to a product, "id: word, two words; id2: word" (products.keywords). A question typed before the
# customer picks a product that matches exactly one product gets a "Is this about X?" confirmation. No model call.
PRODUCT_KEYWORDS = os.environ.get("PRODUCT_KEYWORDS", "")
DB_PATH = _env("DB_PATH", "data/eva.db")  # SQLite only; ignored when DATABASE_URL is set
# PostgreSQL (docs/postgres/DESIGN.md 1.3, 1.4). Empty DATABASE_URL = SQLite at DB_PATH. Secrets: never logged.
DATABASE_URL = _env("DATABASE_URL", "")  # the app role, eva_app
DATABASE_MIGRATOR_URL = _env("DATABASE_MIGRATOR_URL", "")  # eva_migrator; empty = the app only checks the version
DB_POOL_MAX = int(_env("DB_POOL_MAX", "10"))
DB_STATEMENT_TIMEOUT_MS = int(_env("DB_STATEMENT_TIMEOUT_MS", "15000"))
DB_LOCK_TIMEOUT_MS = int(_env("DB_LOCK_TIMEOUT_MS", "3000"))
DB_SSLMODE = _env("DB_SSLMODE", "")  # empty = from the URL
DB_SSLROOTCERT = _env("DB_SSLROOTCERT", "")
# Prompt 7 (DESIGN 4, 6.2, 8). "production" makes the app refuse a database connection that is not TLS verify-full.
ENVIRONMENT = _env("ENVIRONMENT", "local").strip().lower()
DATABASE_BACKUP_URL = _env("DATABASE_BACKUP_URL", "")  # eva_backup (read-only): ops.py backup
DATABASE_ADMIN_URL = _env("DATABASE_ADMIN_URL", "")  # CREATEDB role: ops.py restore-test's throw-away database only
PG_TOOLS_PREFIX = _env("PG_TOOLS_PREFIX", "")  # runs pg_dump/pg_restore elsewhere, e.g. "docker exec -i -e PGHOST ... eva-pg"
PG_TOOLS_HOST = _env("PG_TOOLS_HOST", "")  # host[:port] as seen from where the tools run (empty = the URL's own)
# How the app reaches the data (API prompt 8: the only way): HTTP to eva_api through store/. EVA_API_TOKEN is the chat token.
# The app process has no database variable at all (boot_guard.refuse_database_env).
EVA_API_URL = _env("EVA_API_URL", "")
EVA_API_TOKEN = _env("EVA_API_TOKEN", "")  # secret: never logged, never in an error text
EVA_API_ADMIN_TOKEN = _env("EVA_API_ADMIN_TOKEN", "")  # secret: staff portal only; never logged or returned
# Client timeouts of store/ (database-managed, Admin > Settings > Data API); the API reads its own EVA_API_* from the environment
# that app_settings.refresh() fills from the database.
STORE_CONNECT_TIMEOUT_S = float(_env("STORE_CONNECT_TIMEOUT_S", "2"))
STORE_READ_TIMEOUT_S = float(_env("STORE_READ_TIMEOUT_S", "10"))
STORE_LONG_READ_TIMEOUT_S = float(_env("STORE_LONG_READ_TIMEOUT_S", "30"))
STORE_CACHE_TTL_S = float(_env("STORE_CACHE_TTL_S", "10"))
REDACT_STORED = _bool("REDACT_STORED", True)
RETENTION_DAYS = int(_env("RETENTION_DAYS", "90"))
# C06: a refresh reopens the chat (token in ?chat=) if it was active within this many minutes; 0 = off. Decided 2026-12-07.
RESUME_MINUTES = float(_env("RESUME_MINUTES", "120"))
REMEMBER_DEVICE = _bool("REMEMBER_DEVICE", True)  # F12: customers may opt in to a device cookie
# C02/A05: weekdays and times staff can join a chat live, e.g. "1-5 09:00-17:00"; empty = off (app_settings.live_hours_open).
LIVE_CHAT_HOURS = _env("LIVE_CHAT_HOURS", "")
# O5 (ops.py). Decided 2026-12-06, [COUNSEL] to confirm: daily backups kept this many days, no monthly/yearly copies.
BACKUP_RETENTION_DAYS = int(_env("BACKUP_RETENTION_DAYS", "30"))
HEALTH_MIN_FREE_MB = int(_env("HEALTH_MIN_FREE_MB", "500"))  # accepted default 2026-12-06
BACKUP_MAX_AGE_HOURS = float(_env("BACKUP_MAX_AGE_HOURS", "36"))  # ops.py health (PostgreSQL): newest dump older = unhealthy
HEALTH_STALE_HOURS = float(_env("HEALTH_STALE_HOURS", "24"))  # accepted default 2026-12-06; a provider with no traffic also reads stale
# S4 staff sign-in: "oidc" (st.login against the company identity provider, configured in the [auth] section of
# .streamlit/secrets.toml) or "password" (username = staff email + that person's own password, see below).
STAFF_AUTH = _env("STAFF_AUTH", "oidc").lower()


def _password_hashes(raw):
    """'email=scrypt$salt$hash,...' -> {email: hash}. Hashes come from `python ops.py hash-password`."""
    pairs = (p.split("=", 1) for p in raw.split(",") if "=" in p)
    return {email.strip().lower(): digest.strip() for email, digest in pairs if email.strip() and digest.strip()}


# Password mode: one hashed password per staff email; the role still comes from the allowlists below.
STAFF_PASSWORD_HASHES = _password_hashes(_env("STAFF_PASSWORD_HASHES", ""))
STAFF_EDITORS = {e.strip().lower() for e in _env("STAFF_EDITORS", "").split(",") if e.strip()}
STAFF_VIEWERS = {e.strip().lower() for e in _env("STAFF_VIEWERS", "").split(",") if e.strip()}
# Admin settings page (app_settings.py): may change settings in the UI. Env-only and locked there, so nobody can
# grant themselves rights. Admins also count as editors.
STAFF_ADMINS = {e.strip().lower() for e in _env("STAFF_ADMINS", "").split(",") if e.strip()}
# UI translations (pages/translations.py): translators edit and submit; translation admins (and STAFF_ADMINS) also
# approve, edit English and add languages. Env-only, locked like the other allowlists.
STAFF_TRANSLATORS = {e.strip().lower() for e in _env("STAFF_TRANSLATORS", "").split(",") if e.strip()}
STAFF_TRANSLATION_ADMINS = {e.strip().lower() for e in _env("STAFF_TRANSLATION_ADMINS", "").split(",") if e.strip()}
# Machine pre-translation (machine_translate.py): Google Cloud Translation. Empty hides the Pre-translate button.
GOOGLE_TRANSLATE_API_KEY = _env("GOOGLE_TRANSLATE_API_KEY", "")
STAFF_IDLE_MINUTES = float(_env("STAFF_IDLE_MINUTES", "30"))  # accepted default 2026-12-06
# Handoff email (handoff_mail.py, decided 2026-12-15): staff are emailed when a ticket is created. Empty recipients or
# host = no email. The addresses are set in Admin > Settings only (never committed: the repository is public).
HANDOFF_NOTIFY_EMAILS = [e.strip() for e in os.environ.get("HANDOFF_NOTIFY_EMAILS", "").split(",") if e.strip()]
# Privacy requests (access, deletion; evaluation 2026-12-18 #11) go to their own mailbox, set in Admin > Settings only. Empty = they
# use HANDOFF_NOTIFY_EMAILS, so a request is never lost.
PRIVACY_NOTIFY_EMAILS = [e.strip() for e in os.environ.get("PRIVACY_NOTIFY_EMAILS", "").split(",") if e.strip()]
SMTP_HOST = os.environ.get("SMTP_HOST", "").strip()
SMTP_PORT = int(_env("SMTP_PORT", "587"))
SMTP_TLS = _env("SMTP_TLS", "starttls")
SMTP_FROM = os.environ.get("SMTP_FROM", "").strip()
SMTP_USERNAME = os.environ.get("SMTP_USERNAME", "").strip()
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
# Handoff ticket mirror (handoff_mcp.py, decided 2026-12-16): every new ticket is also created in Zoho Desk through the
# evabotticketing MCP server. The URL holds the access key (a secret, set in Admin > Settings only: never commit it).
HANDOFF_MCP_URL = os.environ.get("HANDOFF_MCP_URL", "").strip()
HANDOFF_MCP_ORG_ID = os.environ.get("HANDOFF_MCP_ORG_ID", "").strip()
HANDOFF_MCP_DEPARTMENT_ID = os.environ.get("HANDOFF_MCP_DEPARTMENT_ID", "").strip()
HANDOFF_MCP_CONTACT_ID = os.environ.get("HANDOFF_MCP_CONTACT_ID", "").strip()
# C4: tickets the model may open in one conversation (code-triggered safety tickets are not limited). [CONFIRM]
MAX_TICKETS_PER_CONVERSATION = int(_env("MAX_TICKETS_PER_CONVERSATION", "3"))
# K1: an author may not approve their own content version. An env setting, not an admin toggle, so an editor cannot
# switch it off to approve their own text. Off by default: with one editor it could never pass. [CONFIRM]
CONTENT_TWO_PERSON = _bool("CONTENT_TWO_PERSON", False)
CONTENT_EXPIRY_WARN_DAYS = int(_env("CONTENT_EXPIRY_WARN_DAYS", "14"))  # admin expiry queue window. Accepted default 2026-12-06
CONTENT_REVIEW_DAYS = int(_env("CONTENT_REVIEW_DAYS", "180"))  # approve form prefills review due (decided 2026-12-06)
# V3 lessons (db.activate_lesson, lesson_policy.py). Hard caps: retire one to add one. Accepted defaults 2026-12-06; docs/OPEN_ITEMS.md,
# except the 90-day review-by date, which was specified.
LESSON_MAX_ACTIVE = int(_env("LESSON_MAX_ACTIVE", "5"))
LESSON_MAX_TOKENS = int(_env("LESSON_MAX_TOKENS", "400"))  # estimated tokens (routing.estimate_tokens), all active
LESSON_REVIEW_DAYS = int(_env("LESSON_REVIEW_DAYS", "90"))  # then it leaves new chats; re-propose to keep it
# K3: the admin page warns when the rendered knowledge block (prompts.knowledge_tokens) exceeds this. Decided
# 2026-12-06: the top of the proposed 30k-60k (the default knowledge alone is ~51k). docs/RETRIEVAL_TRIGGER.md.
KNOWLEDGE_WARN_TOKENS = int(_env("KNOWLEDGE_WARN_TOKENS", "60000"))
LESSON_MAX_CHARS = int(_env("LESSON_MAX_CHARS", "500"))
LESSON_VERBATIM_WORDS = int(_env("LESSON_VERBATIM_WORDS", "8"))  # a run this long copied from the customer is refused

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

# --- O2/O5 resilience. Judgements from BEST_PRACTICES, not sources; accepted as defaults 2026-12-06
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
# pointless. HTTP 402 and the "billing_error" type also disable a provider (providers.classify). Not covered: an
# org/workspace spend limit you set returns a plain 400 invalid_request_error with no code (non-retryable per call).
def _codes(extra):
    """Spend-cap error codes: Anthropic's documented one (platform.claude.com/docs/en/api/errors, checked 2026-12-06:
    a usage-tier spend cap is a 429 with details.error_code enforced_spend_limit_reached) plus any from .env."""
    return {"enforced_spend_limit_reached"} | {c.strip() for c in extra.split(",") if c.strip()}


SPEND_CAP_CODES = _codes(_env("SPEND_CAP_CODES", ""))


def _usd(name, default=""):
    value = float(_env(name, default) or 0)
    return value or None  # 0 switches a cap off


# --- O3 budgets and abuse limits. Accepted as defaults 2026-12-06 (spend caps still off); revisit from audit data.
# Global caps in USD, summed from usage_log.cost_usd per UTC day and calendar month. Empty = off (startup warning).
# Set them BELOW the provider console limit so MatiX degrades before the provider refuses.
DAILY_BUDGET_USD = _usd("DAILY_BUDGET_USD")
MONTHLY_BUDGET_USD = _usd("MONTHLY_BUDGET_USD")
BUDGET_ALERT_RATIO = float(_env("BUDGET_ALERT_RATIO", "0.8"))  # alert once per period at this share of a cap
# Per conversation: above the soft cap only tier-1 models answer and a person is offered; above the hard cap no
# model answers. Decided 2026-12-06: $0.25 / $1.00 (a normal chat costs cents). 0 = off.
CONVERSATION_SOFT_CAP_USD = _usd("CONVERSATION_SOFT_CAP_USD", "0.25")
CONVERSATION_HARD_CAP_USD = _usd("CONVERSATION_HARD_CAP_USD", "1.00")
# Token buckets (burst size, refills per minute) per browser session and per client IP.
RATE_SESSION_BURST = float(_env("RATE_SESSION_BURST", "10"))
RATE_SESSION_PER_MIN = float(_env("RATE_SESSION_PER_MIN", "10"))
RATE_IP_BURST = float(_env("RATE_IP_BURST", "30"))
RATE_IP_PER_MIN = float(_env("RATE_IP_PER_MIN", "30"))
# How many reverse proxies we run in front of Streamlit. 0 = trust no forwarded header and use the direct peer.
# N = take the N-th X-Forwarded-For entry from the right (the one our own outermost proxy appended).
TRUSTED_PROXY_HOPS = int(_env("TRUSTED_PROXY_HOPS", "0"))

# O1: frozen on every usage_log row. Engineering bumps it whenever any price below changes. Claude prices checked
# against platform.claude.com/docs/en/about-claude/pricing on 2026-12-06 (all matched); ".2" = Gemini cache read
# corrected to 0.1x input (Google's pricing page: $0.03 for gemini-3.5-flash-lite).
PRICE_VERSION = "2026-12-06.2"
# (input, output, cache read). A Claude id missing here is priced as Sonnet.
_CLAUDE_PRICES = {"claude-haiku-5-5": (0.10, 0.50, 0.01), "claude-sonnet-5-5": (2.0, 10.0, 0.10),
                  "claude-opus-5-5": (4.0, 20.0, 0.20), "claude-sonnet-5": (2.0, 10.0, 0.20),
                  "claude-sonnet-4-6": (3.0, 15.0, 0.30), "claude-haiku-4-5": (1.0, 5.0, 0.10)}

# V1 evals (evals/run_evals.py). [CONFIRM] docs/OPEN_ITEMS.md: the judge model; the reply cap is an accepted default (2026-12-06).
# The judge must differ from FAST_MODEL and MODEL (the runner refuses otherwise).
EVAL_JUDGE_MODEL = _env("EVAL_JUDGE_MODEL", "claude-opus-5-5")
EVAL_JUDGE_PRICES = _CLAUDE_PRICES.get(EVAL_JUDGE_MODEL, _CLAUDE_PRICES["claude-opus-5-5"])[:2]  # (input, output)
EVAL_DB_PATH = _env("EVAL_DB_PATH", "data/evals.db")  # never DB_PATH: eval conversations stay out of eva.db
EVAL_MAX_REPLY_CHARS = int(_env("EVAL_MAX_REPLY_CHARS", "1500"))
# A07: judge spend per calendar month (UTC) on scoring closed conversations (evals/score_conversations.py).
# Decided 2026-12-07: $20. 0 = scoring off. Separate from MONTHLY_BUDGET_USD, which counts usage_log only.
SCORING_MONTHLY_BUDGET_USD = float(_env("SCORING_MONTHLY_BUDGET_USD", "20") or 0)

# --- V2 weekly review and KPIs (pages/review.py, kpi.py). Numbers are judgements: [CONFIRM] docs/OPEN_ITEMS.md.
REVIEW_TAGS = ("wrong_answer", "hallucination", "missed_handoff", "unnecessary_handoff", "wrong_language", "tone",
               "stale_knowledge", "missing_knowledge", "retrieval_miss", "tool_error", "rating_noise", "good")
# [CONFIRM] which tags are "failures" that need a disposition: every tag except these two.
NON_FAILURE_TAGS = ("good", "rating_noise")
FAILURE_TAGS = tuple(t for t in REVIEW_TAGS if t not in NON_FAILURE_TAGS)
DISPOSITIONS = ("regression_case", "knowledge_edit", "lesson", "routing_change", "none")
SEVERITIES = ("low", "medium", "high")  # [CONFIRM] scale
SAMPLE_REASONS = ("thumbs_down", "handoff", "not_solved", "abandoned", "random")
# The reviewer's intent picker. Must equal evals/evalset.INTENTS (a test checks it); the app does not import evals.
REVIEW_INTENTS = ("login", "payment_access", "user_admin", "driver_id", "alerts_towing", "battery", "not_updating",
                  "device_fault", "install_remove", "sold_vehicle", "billing_renewal", "sales_quote", "reports",
                  "platform_howto", "alert_setup", "app_error", "alert_meaning", "safety", "grounding", "guardrail",
                  "chit_chat")
# conversations.outcome values. 'resolved' (before V2) was never confirmed by the customer: it counts as assumed.
CONFIRMED_OUTCOMES = ("confirmed_resolved",)
ASSUMED_OUTCOMES = ("assumed_resolved", "resolved")
REVIEW_RANDOM_SAMPLE = int(_env("REVIEW_RANDOM_SAMPLE", "12"))  # [CONFIRM] 10-15 random chats a week
KPI_MIN_N = int(_env("KPI_MIN_N", "10"))  # [CONFIRM] rates with a smaller denominator are greyed
ABANDON_AFTER_HOURS = float(_env("ABANDON_AFTER_HOURS", "24"))  # [CONFIRM] no outcome and idle this long = abandoned
ABANDON_MIN_TURNS = 3
REPEAT_CONTACT_DAYS = int(_env("REPEAT_CONTACT_DAYS", "7"))
# [COUNSEL] docs/OPEN_ITEMS.md: repeat contact from a hash of the audit IP + browser repurposes staff-audit data.
REPEAT_CONTACT_USE_IP = _bool("REPEAT_CONTACT_USE_IP", False)
# Long-prompt step: (prompt tokens above which every category is billed at the long rates, input, output).
# Anthropic's pricing page (2026-12-06): the threshold counts all input tokens, cache reads and writes included, and
# the long tier's cache rates are the same multiples (1.25x, 2x, 0.1x) of the long input price. Only Haiku 5.5 has it.
_CLAUDE_LONG = {"claude-haiku-5-5": (100_000, 0.50, 2.50)}


def _model(provider, tier, prices, context, enabled=True, long=None, vision=True):
    price_in, price_out, price_cache_read = prices
    m = {"provider": provider, "tier": tier, "price_in": price_in, "price_out": price_out,
         "price_cache_read": price_cache_read, "context": context, "enabled": enabled, "vision": vision}
    if long:
        m["long_above"], m["price_in_long"], m["price_out_long"] = long
    return m


CONFIRM = "[CONFIRM]"  # unverified: listed in docs/OPEN_ITEMS.md
# model id -> (retire_after "YYYY-MM-DD" or None if no retirement is announced, replacement model id).
# Check the providers' deprecation pages before changing a date; run the golden set before switching models.
# Checked 2026-12-06 (platform.claude.com/docs/en/about-claude/model-deprecations): no Claude model below is
# deprecated; the table gives only tentative earliest dates (Haiku 5.5 not before 2027-10-07, Sonnet 5.5 2027-09-28,
# Opus 5.5 2027-09-22, Sonnet 5 2027-06-30, Sonnet 4.6 2027-02-17), with at least 60 days' notice before retirement.
# Those are not retirements, so retire_after stays None. Successors marked [CONFIRM] are our choice, not announced.
_LIFECYCLE = {
    "claude-haiku-5-5": (None, f"{CONFIRM} claude-sonnet-5-5"),
    "claude-sonnet-5-5": (None, f"{CONFIRM} claude-opus-5-5"),
    "claude-opus-5-5": (None, CONFIRM),
    "claude-sonnet-5": (None, "claude-sonnet-5-5"),
    "claude-sonnet-4-6": (None, "claude-sonnet-5-5"),
    # 2026-12-06: only the dated claude-haiku-4-5-20251001 is listed, "Active", tentative date 2026-10-15 already past.
    "claude-haiku-4-5": (None, "claude-haiku-5-5"),  # row inconsistent: OPEN_ITEMS
    "gemini-3.5-flash-lite": (None, CONFIRM),  # Google, 2026-12-06: stable, no shutdown date, no successor named
    "qwen3:8b": (None, CONFIRM),  # local model: no provider retirement
}


def _with_lifecycle(models):
    """Adds retire_after and replacement to every entry; ids not in _LIFECYCLE get no date and [CONFIRM]."""
    return {mid: m | dict(zip(("retire_after", "replacement"), _LIFECYCLE.get(mid, (None, CONFIRM))))
            for mid, m in models.items()}


_gemini_in = float(_env("GEMINI_PRICE_IN", "0.30"))  # check Google's pricing page; these are defaults
# O2: a Gemini model with a long-prompt price step (e.g. a Pro model above 200k). No defaults: unset = no step.
# [CONFIRM] docs/OPEN_ITEMS.md: the threshold and prices come from Google's pricing page, verified by a person.
_above, _in_long, _out_long = (_env(n, "") for n in ("GEMINI_LONG_ABOVE", "GEMINI_PRICE_IN_LONG",
                                                      "GEMINI_PRICE_OUT_LONG"))
_gemini_long = (int(_above), float(_in_long), float(_out_long)) if _above and _in_long and _out_long else None
MODELS = _with_lifecycle({
    # Tier 1 answers simple turns; tier 2 also takes the turns the screen marks complex.
    FAST_MODEL: _model("anthropic", 1, _CLAUDE_PRICES.get(FAST_MODEL, _CLAUDE_PRICES["claude-sonnet-5-5"]), 1_000_000,
                       long=_CLAUDE_LONG.get(FAST_MODEL)),
    MODEL: _model("anthropic", 2, _CLAUDE_PRICES.get(MODEL, _CLAUDE_PRICES["claude-sonnet-5-5"]), 1_000_000,
                  long=_CLAUDE_LONG.get(MODEL)),
    GEMINI_MODEL: _model("gemini", int(_env("GEMINI_TIER", "2")),
                         (_gemini_in, float(_env("GEMINI_PRICE_OUT", "2.50")), _gemini_in / 10), 1_000_000,
                         enabled=bool(os.getenv("GEMINI_API_KEY")),  # presence only; the SDK reads the key
                         long=_gemini_long),
    OLLAMA_MODEL: _model("ollama", int(_env("OLLAMA_TIER", "1")), (0.0, 0.0, 0.0), OLLAMA_NUM_CTX,
                         enabled=bool(OLLAMA_HOST), vision=False),  # qwen3:8b reads no images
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
    "platform_error", "privacy_request", "other",
]
# Requests about one vehicle: a plate (as a token like [PLATE_1]) is required; an install may give a VIN instead.
PLATE_REQUIRED = {"driver_id", "false_alert", "battery", "no_communication", "device_fault", "install",
                  "deinstall", "cancellation_or_transfer"}
# S4: longest value accepted per tool argument (tools.validate_args); the schema's strict mode is Anthropic-only.
TOOL_MAX_LEN = {"summary": 500, "reason": 300, "note": 500, "contact_name": 100, "preferred_contact_time": 100,
                "contact_phone": 40, "plate": 20}
_URGENCY = {"type": "string", "enum": ["low", "medium", "high"]}
_PHONE = {"type": "string", "description": "Contact phone. Pass it exactly as it appears in the chat, "
                                           "including a redaction token such as [PHONE_1]."}

TOOLS = [
    _tool(
        "create_support_request",
        "Open a support request for a person to follow up. Ask for any field that is missing, then read back the details "
        "and call this only after the customer has said yes. For a request to see, correct or delete the customer's personal data use request_type privacy_request: never say whether any data exists and never promise deletion. One vehicle per request; if this chat already has an open request for the vehicle, use update_request instead. Customer details may appear as tokens like [PLATE_1], [PHONE_1] or "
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
        "Ask for an urgent callback from a person; this does not transfer the chat. Call when the customer asks for a person, reports a theft "
        "or security risk, has a repeating false alert, or several vehicles or users "
        "are affected. Returns the request number; a colleague then phones the customer back.",
        {
            "reason": {"type": "string", "description": "Why the handoff is needed"},
            "summary": {"type": "string", "description": "Short summary of the conversation so far"},
            "urgency": _URGENCY,
            "contact_phone": _PHONE,
        },
    ),
    _tool(
        "update_request",
        "Add a follow-up to this chat's open request instead of opening another: a new question, a detail the customer "
        "gave later, or a plate for a request filed without one. Never name a request number. Raise urgency only for a "
        "safety risk or a theft, never because the customer is upset or rude. Returns the request number.",
        {
            "note": {"type": "string", "description": "What the customer added, in English; keep tokens such as [PLATE_1]"},
            "plate": {"type": "string", "description": "A plate given now (a token like [PLATE_1]); empty if none"},
            "urgency": {"type": "string", "enum": ["unchanged", "medium", "high"]},
        },
    ),
]
# Sent to the model only while product scoping is on (tools.active()); with PRODUCTS empty the model's tools are
# exactly TOOLS, as before. It changes nothing by itself: the customer gets a "Continue with <product>" button.
PRODUCT_SWITCH_TOOL = _tool(
    "suggest_product_switch",
    "Call when the customer clearly asks about a different product from the one this chat covers (one of the listed "
    "product ids). Do not answer that question from this chat's knowledge. The customer is shown a button to continue "
    "in a new chat about that product; tell them so in one or two sentences. Never call it for the product this chat "
    "already covers, or when unsure which product they mean.",
    {"product": {"type": "string", "description": "The product id the customer is asking about"}},
)
