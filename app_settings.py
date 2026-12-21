"""Admin settings: the .env parameters admins may change on the admin page, applied live without a restart.

Overrides live in SQLite (db.settings_values, current value only; db.settings_revisions, append-only history with
secrets masked). refresh() runs at the start of every app and staff-page run: when the settings version changed it
puts the overrides into os.environ and reloads config, so every `config.X` read sees them. Locked settings (who may
sign in, safeguards, values read once at startup) are shown but never changed here.
"""
import importlib
import os
import re
import threading
from dataclasses import dataclass
from datetime import datetime

import config
import products
import store as db  # the data API (in the API process itself: the database, inside store.direct())

RIGHTS = "Locked: decides who can sign in or change things. Set it in .env, so nobody can grant themselves rights."
RESTART = "Read once when the app starts. Change it in .env and restart the app."
GUARD = "Locked: a safeguard staff must not switch off for themselves. Change it in .env, with sign-off."


@dataclass(frozen=True)
class Setting:
    name: str
    group: str
    kind: str  # int, float, usd, bool, choice, secret, text, url, list
    default: str
    help: str
    lo: float = None
    hi: float = None
    choices: tuple = ()
    lock: str = None
    warn: str = None  # shown in the confirm step: what can go wrong


def _s(name, group, kind, default, help, lo=None, hi=None, choices=(), lock=None, warn=None):
    return Setting(name, group, kind, default, help, lo, hi, tuple(choices), lock, warn)


_CLAUDE = tuple(config._CLAUDE_PRICES)
_EFFORT = ("low", "medium", "high")
SETTINGS = {s.name: s for s in [
    # --- Models and replies
    _s("MODEL", "Models & replies", "choice", "claude-sonnet-5-5",
       "The main Claude model (tier 2). Answers complex turns and is the backup when another provider fails.",
       choices=_CLAUDE, warn="Run the golden set (python evals/run_evals.py) before switching models."),
    _s("FAST_MODEL", "Models & replies", "choice", "claude-haiku-5-5",
       "The cheap Claude model (tier 1). Answers simple turns and screens every message.",
       choices=("claude-haiku-5-5", "claude-haiku-4-5"),
       warn="Run the golden set (python evals/run_evals.py) before switching models."),
    _s("MAX_TOKENS", "Models & replies", "int", "2048",
       "Longest reply, in tokens, for a model that has no tier limit below.", 256, 32000),
    _s("MAX_TOKENS_TIER1", "Models & replies", "int", "1024", "Longest reply, in tokens, from a tier-1 (cheap) model.",
       256, 32000),
    _s("MAX_TOKENS_TIER2", "Models & replies", "int", "2048", "Longest reply, in tokens, from a tier-2 (main) model.",
       256, 32000),
    _s("EFFORT", "Models & replies", "choice", "",
       "Thinking effort for every model. Empty = use the per-tier values below (recommended).", choices=("",) + _EFFORT),
    _s("EFFORT_TIER1", "Models & replies", "choice", "low", "Thinking effort of tier-1 models. Lower is faster and cheaper.",
       choices=_EFFORT),
    _s("EFFORT_TIER2", "Models & replies", "choice", "medium",
       "Thinking effort of tier-2 models. Higher can answer harder questions but costs more.", choices=_EFFORT),
    _s("SCREEN_INPUTS", "Models & replies", "bool", "true",
       "Let the cheap model screen each message first and send hard ones to the main model.",
       warn="Off: every message goes to the cheapest model, harder questions included."),
    _s("EXPECTED_OUTPUT_TOKENS", "Models & replies", "int", "500",
       "Reply length assumed when comparing the cost of models. Only affects which model is picked.", 50, 8000),
    _s("MAX_TOOL_ROUNDS", "Models & replies", "int", "5", "Tool calls (tickets, handoffs) the model may make per customer message.",
       1, 20),
    _s("LOOP_GUARD_REPEATS", "Models & replies", "int", "1",
       "An identical tool call repeated this many times in one turn stops the turn.", 1, 10),
    _s("MAX_HISTORY", "Models & replies", "int", "100",
       "Messages sent to the model per turn. Keep it high: trimming drops replayed thinking.", 10, 1000),
    _s("MAX_INPUT_CHARS", "Models & replies", "int", "2000", "Longest customer message accepted, in characters.",
       100, 20000),
    _s("IMAGE_UPLOADS", "Models & replies", "bool", "false",
       "Customers may attach one image (an error screenshot) per message. Images reach the model unredacted.",
       warn="Photos can show faces or number plates; they are stored with the chat until the retention purge."),
    _s("IMAGE_TYPES", "Models & replies", "list", "png,jpeg", "Image formats accepted (checked from the file itself)."),
    _s("IMAGE_MAX_BYTES", "Models & replies", "int", "2000000", "Largest image accepted, in bytes.", 10000, 5000000),
    _s("COMPETITORS", "Models & replies", "list", "", "Competitor names hidden from replies, separated by commas."),
    # --- Providers
    _s("ANTHROPIC_API_KEY", "Providers", "secret", "",
       "Claude API key from the Claude Console (starts with sk-ant-). " "Set it here or in .env: a value saved here wins, and clearing it here goes back to .env. Stored in plain "
       "text in the database: anyone with database or backup access can read it.",
       warn="A wrong key stops every Claude reply until it is fixed."),
    _s("GEMINI_API_KEY", "Providers", "secret", "",
       "Google Gemini API key. Gemini also needs paid terms confirmed below. " "Set it here or in .env: a value saved here wins, and clearing it here goes back to .env. Stored in plain "
       "text in the database: anyone with database or backup access can read it."),
    _s("GEMINI_PAID_TIER_CONFIRMED", "Providers", "bool", "false",
       "Tick only once the Google account is on paid terms. Unpaid terms let Google use customer chats.",
       warn="Customer conversations go to Google when this is on and a key is set."),
    _s("GEMINI_MODEL", "Providers", "text", "gemini-3.5-flash-lite", "The Gemini model id."),
    _s("GEMINI_PRICE_IN", "Providers", "float", "0.30", "Gemini input price, USD per million tokens (Google's pricing page).",
       0, 100),
    _s("GEMINI_PRICE_OUT", "Providers", "float", "2.50",
       "Gemini output price, USD per million tokens, thinking included.", 0, 100),
    _s("GEMINI_TIER", "Providers", "choice", "2", "1 = simple turns only; 2 = also faults, tickets and escalations.",
       choices=("1", "2")),
    _s("GEMINI_LONG_ABOVE", "Providers", "int", "",
       "Optional long-prompt price step: prompt tokens above which the long prices apply. Set all three or none.",
       1000, 10_000_000),
    _s("GEMINI_PRICE_IN_LONG", "Providers", "float", "", "Input price above the long-prompt step (USD per million).",
       0, 100),
    _s("GEMINI_PRICE_OUT_LONG", "Providers", "float", "", "Output price above the long-prompt step (USD per million).",
       0, 100),
    _s("OLLAMA_HOST", "Providers", "url", "", "Address of a local Ollama server, e.g. http://localhost:11434. Empty = off."),
    _s("OLLAMA_MODEL", "Providers", "text", "qwen3:8b", "Local model name. It must support tool calling."),
    _s("OLLAMA_NUM_CTX", "Providers", "int", "32768", "The local model's context window, in tokens.", 2048, 1_000_000),
    _s("OLLAMA_TIER", "Providers", "choice", "1", "1 = simple turns only; 2 = also harder turns.", choices=("1", "2")),
    # --- Budget and limits
    _s("DAILY_BUDGET_USD", "Budget & limits", "usd", "",
       "Spend cap per UTC day. Above it MatiX degrades. 0 or empty = no cap. Set it below the provider console limit."),
    _s("MONTHLY_BUDGET_USD", "Budget & limits", "usd", "", "Spend cap per calendar month. 0 or empty = no cap."),
    _s("BUDGET_ALERT_RATIO", "Budget & limits", "float", "0.8",
       "Share of a cap at which one alert is raised, e.g. 0.8 = at 80%.", 0.1, 1),
    _s("CONVERSATION_SOFT_CAP_USD", "Budget & limits", "usd", "0.25",
       "Above this spend in one chat, only cheap models answer and a person is offered. 0 = off."),
    _s("CONVERSATION_HARD_CAP_USD", "Budget & limits", "usd", "1.00",
       "Above this spend in one chat, no model answers. 0 = off."),
    _s("SCORING_MONTHLY_BUDGET_USD", "Budget & limits", "float", "20",
       "Most the judge model may spend per calendar month scoring closed chats (python evals/score_conversations.py). "
       "0 = scoring off. Not counted in the monthly cap above.", 0, 1000),
    _s("MAX_TICKETS_PER_CONVERSATION", "Budget & limits", "int", "3",
       "Support requests the model may open in one chat (safety tickets are not limited).", 0, 20),
    # --- Rate limits
    _s("RATE_SESSION_BURST", "Rate limits", "float", "10", "Messages one browser session may send in a burst.", 1, 10000),
    _s("RATE_SESSION_PER_MIN", "Rate limits", "float", "10", "Messages per minute one browser session gets back.", 1, 10000),
    _s("RATE_IP_BURST", "Rate limits", "float", "30", "Messages one network address may send in a burst.", 1, 10000),
    _s("RATE_IP_PER_MIN", "Rate limits", "float", "30", "Messages per minute one network address gets back.", 1, 10000),
    _s("TRUSTED_PROXY_HOPS", "Rate limits", "int", "0",
       "Reverse proxies in front of the app. 0 = ignore forwarded headers. Too high lets visitors fake their address.",
       0, 5, warn="A value above the real number of proxies lets anyone dodge the address rate limit."),
    # --- Reliability
    _s("TURN_DEADLINE_S", "Reliability", "float", "25", "Seconds after which no new reply attempt starts.", 5, 120),
    _s("MAX_ATTEMPTS_PER_MODEL", "Reliability", "int", "3", "First try plus retries per model.", 1, 10),
    _s("BACKOFF_BASE_S", "Reliability", "float", "0.5", "Base wait between retries, in seconds.", 0, 10),
    _s("BACKOFF_CAP_S", "Reliability", "float", "4", "Longest wait between retries, in seconds.", 0, 60),
    _s("BREAKER_FAILURES", "Reliability", "int", "5", "Failures within the window that pause a model.", 1, 100),
    _s("BREAKER_WINDOW_S", "Reliability", "float", "60", "Window for counting failures, in seconds.", 5, 3600),
    _s("BREAKER_COOLDOWN_S", "Reliability", "float", "45", "Pause before a paused model is tried again, in seconds.",
       5, 3600),
    _s("PROVIDER_DISABLE_S", "Reliability", "float", "3600",
       "Seconds a provider stays off after a spend-cap or billing error.", 60, 86400),
    _s("SPEND_CAP_CODES", "Reliability", "list", "",
       "Extra provider error codes that mean a billing stop, separated by commas."),
    # --- Content, lessons, review
    _s("CONTENT_EXPIRY_WARN_DAYS", "Content & lessons", "int", "14",
       "The expiry queue lists versions expiring within this many days.", 1, 365),
    _s("CONTENT_REVIEW_DAYS", "Content & lessons", "int", "180", "Default review-due date when approving content, in days.",
       7, 1095),
    _s("KNOWLEDGE_WARN_TOKENS", "Content & lessons", "int", "60000",
       "Warn on the content page when the knowledge block exceeds this many tokens.", 1000, 900_000),
    _s("LESSON_MAX_ACTIVE", "Content & lessons", "int", "5", "Most lessons active at once.", 0, 50),
    _s("LESSON_MAX_TOKENS", "Content & lessons", "int", "400", "Most estimated tokens of all active lessons together.",
       0, 10000),
    _s("LESSON_REVIEW_DAYS", "Content & lessons", "int", "90", "Days after activation a lesson leaves new chats.", 1, 365),
    _s("LESSON_MAX_CHARS", "Content & lessons", "int", "500", "Longest lesson text, in characters.", 50, 5000),
    _s("LESSON_VERBATIM_WORDS", "Content & lessons", "int", "8",
       "A lesson repeating this many consecutive customer words is refused.", 3, 50),
    _s("PRODUCTS", "Content & lessons", "list", "product-a,product-b",
       "Product ids customers pick from before their first question (lowercase letters, digits, hyphens; picker order). "
       "Each chat then gets the shared content plus that product's. Names are on the Translations page "
       "(product_name_<id>). Empty = no picker: every chat gets all content.",
       warn="Tag content items by product in Admin > Content before customers see a new product."),
    _s("PRODUCT_KEYWORDS", "Content & lessons", "text", "",
       "Words that point to a product, for a customer who types a question before picking one: "
       "“product-a: tracker x1, fleet app; product-b: dashcam”. If a question matches exactly one product, MatiX asks "
       "“Is this about X?” and never switches on its own. Also used in a chat after the pick: a question that names exactly one other product offers “Continue with X”. Whole words, case and accents ignored; add the Greek and Greeklish spellings customers use (“κάμερα, kamera”). Empty = no guessing."),
    _s("REVIEW_RANDOM_SAMPLE", "Content & lessons", "int", "12", "Random chats added to each weekly review sample.", 0, 100),
    _s("KPI_MIN_N", "Content & lessons", "int", "10", "Rates with fewer cases than this are greyed as low sample.", 1, 1000),
    _s("ABANDON_AFTER_HOURS", "Content & lessons", "float", "24",
       "A chat with no outcome, idle this long, counts as abandoned.", 1, 720),
    _s("REPEAT_CONTACT_DAYS", "Content & lessons", "int", "7",
       "A new chat from the same contact within this many days counts as a repeat contact.", 1, 90),
    # --- Privacy and operations
    _s("RETENTION_DAYS", "Privacy & operations", "int", "90",
       "Chats older than this are deleted once a day.", 1, 3650,
       warn="Lowering it deletes older conversations for good at the next daily purge."),
    _s("BACKUP_RETENTION_DAYS", "Privacy & operations", "int", "30", "Dated backups older than this are deleted.", 1, 3650,
       warn="Lowering it deletes older backups at the next backup run."),
    _s("HEALTH_MIN_FREE_MB", "Privacy & operations", "int", "500", "Health check: least free disk at the database folder, MB.",
       10, 1_000_000),
    _s("HEALTH_STALE_HOURS", "Privacy & operations", "float", "24",
       "Health check: a provider with no successful call for this long reads stale.", 1, 720),
    _s("BACKUP_MAX_AGE_HOURS", "Privacy & operations", "float", "36",
       "Health check (PostgreSQL): the newest dated backup file older than this reads unhealthy.", 1, 720),
    _s("RESUME_MINUTES", "Privacy & operations", "float", "120",
       "A page refresh reopens the customer's chat if it was active within this many minutes; 0 = off.", 0, 1440,
       warn="The link in the customer's address bar opens the chat for anyone who has it until then."),
    _s("REMEMBER_DEVICE", "Privacy & operations", "bool", "true",
       "Customers may tick 'Remember my chats on this device': a cookie lists that device's chats in History until the "
       "retention purge. Off by default for each customer; hidden in the website widget.",
       warn="Anyone using that device later sees its remembered chats. Counsel to confirm (docs/OPEN_ITEMS.md)."),
    _s("STAFF_IDLE_MINUTES", "Privacy & operations", "float", "30", "Staff are signed out after this long without a click.",
       5, 480),
    _s("LIVE_CHAT_HOURS", "Privacy & operations", "text", "",
       "When staff can join a handed-off chat live, as weekdays (1 = Monday) and times, e.g. 1-5 09:00-17:00 (server "
       "time). Inside these hours the customer is told a colleague can join; outside them only the callback is offered. "
       "Empty = live chat off. Staff can always pick up a chat from the Inbox page."),
    # --- Translations
    _s("GOOGLE_TRANSLATE_API_KEY", "Translations", "secret", "",
       "Google Cloud Translation API key for the Pre-translate button (a project with the Cloud Translation API "
       "enabled; 500,000 characters a month free). Empty hides the button. " "Set it here or in .env: a value saved here wins, and clearing it here goes back to .env. Stored in plain "
       "text in the database: anyone with database or backup access can read it.",
       warn="The English screen texts are sent to Google. Customer and model text never is."),
    # --- Notifications (handoff email: handoff_mail.py)
    _s("HANDOFF_NOTIFY_EMAILS", "Notifications", "list", "",
       "Staff addresses emailed when a customer asks for a person (a callback request or a handoff), separated by "
       "commas. Never shown to customers. Empty = no email. The email holds the customer's name, phone, email and plate.",
       warn="The email carries personal data: send it only to company mailboxes."),
    _s("PRIVACY_NOTIFY_EMAILS", "Notifications", "list", "",
       "Address(es) of the privacy contact (DPO) emailed when a customer asks to see or delete their data, separated by "
       "commas. Never shown to customers. Empty = those requests go to the staff addresses above. They are not sent to "
       "Zoho Desk.",
       warn="The email carries personal data: send it only to the company's privacy mailbox."),
    _s("SMTP_HOST", "Notifications", "text", "", "Mail server for the handoff email, e.g. smtp.office365.com. "
       "Empty = no email."),
    _s("SMTP_PORT", "Notifications", "int", "587", "Mail server port: 587 for STARTTLS, 465 for SSL.", 1, 65535),
    _s("SMTP_TLS", "Notifications", "choice", "starttls",
       "Encryption to the mail server. 'none' is allowed only for a server on this machine (localhost).",
       choices=("starttls", "ssl", "none")),
    _s("SMTP_FROM", "Notifications", "text", "", "Sender address of the handoff email, e.g. eva-noreply@example.com."),
    _s("SMTP_USERNAME", "Notifications", "text", "", "Mail account to sign in with. Empty = no sign-in (a relay)."),
    _s("SMTP_PASSWORD", "Notifications", "secret", "", "Password of the mail account. " "Set it here or in .env: a value saved here wins, and clearing it here goes back to .env. Stored in plain "
       "text in the database: anyone with database or backup access can read it."),
    # --- Notifications (ticket mirror to Zoho Desk through the evabotticketing MCP server: handoff_mcp.py)
    _s("HANDOFF_MCP_URL", "Notifications", "secret", "",
       "Address of the evabotticketing MCP server (Zoho MCP, ends in /message). It contains the access key, so it is "
       "kept secret. Every new handoff ticket is also created in Zoho Desk, with the customer's name, phone, "
       "email, plate and the whole chat. Empty = off. "
       "Set it here or in .env: a value saved here wins, and clearing it here goes back to .env. Stored in plain "
       "text in the database: anyone with database or backup access can read it.",
       warn="Each new ticket sends the customer's name, phone, email, plate, the request summary and the whole chat with MatiX to Zoho Desk."),
    _s("HANDOFF_MCP_ORG_ID", "Notifications", "text", "", "Zoho Desk organisation ID (digits). Empty = not sent."),
    _s("HANDOFF_MCP_DEPARTMENT_ID", "Notifications", "text", "", "Zoho Desk department ID (digits) that receives the tickets. Required."),
    _s("HANDOFF_MCP_CONTACT_ID", "Notifications", "text", "",
       "Zoho Desk contact ID (digits) the tickets are filed under, e.g. a shared 'MatiX bot' contact. Required."),
    # --- Data API (API prompt 4: everything but how a process reaches its data is kept in the database)
    _s("STORE_CONNECT_TIMEOUT_S", "Data API", "float", "2", "How long the app waits to reach the data API before it counts as down.", 0.2, 30),
    _s("STORE_READ_TIMEOUT_S", "Data API", "float", "10", "How long the app waits for one data API answer.", 1, 120),
    _s("STORE_LONG_READ_TIMEOUT_S", "Data API", "float", "30", "Same, for exports and erasures.", 5, 300),
    _s("STORE_CACHE_TTL_S", "Data API", "float", "10",
       "How long the app remembers UI text and the language list before asking the data API again (an unchanged answer costs no body). "
       "0 = ask every time. A translation staff approve reaches customers within this time.", 0, 600),
    _s("EVA_API_SETTINGS_POLL_SECONDS", "Data API", "float", "5", "How often the data API re-reads these settings from the database.", 1, 300),
    _s("EVA_API_RATE_CHAT_READ", "Data API", "text", "1200,200", "Data API limit per chat token for reads: requests per minute,burst.",
       warn="Too low and customers see 'busy' errors; the limit is per API worker."),
    _s("EVA_API_RATE_CHAT_WRITE", "Data API", "text", "600,100", "Data API limit per chat token for writes: requests per minute,burst."),
    _s("EVA_API_RATE_ADMIN_READ", "Data API", "text", "600,100", "Data API limit per admin token for reads: requests per minute,burst."),
    _s("EVA_API_RATE_ADMIN_WRITE", "Data API", "text", "120,30", "Data API limit per admin token for writes: requests per minute,burst."),
    _s("EVA_API_RATE_DESTRUCTIVE", "Data API", "text", "10,5", "Data API limit for erasures, exports and publications: requests per minute,burst."),
    _s("EVA_API_CHAT_TOKEN_SHA256", "Data API", "secret", "", "SHA-256 of the chat token the data API accepts (python -m eva_api.mint_token).",
       warn="Changing it logs the chat out of the API until its EVA_API_TOKEN matches."),
    _s("EVA_API_CHAT_TOKEN_SHA256_NEXT", "Data API", "secret", "", "A second chat token hash accepted during a rotation. Empty after it."),
    # Environment-only: the admin token may act as any staff email, so a hash set here would grant API access past sign-in.
    _s("EVA_API_ADMIN_TOKEN_SHA256", "Data API", "secret", "", "SHA-256 of the admin token the data API accepts.",
       lock=RIGHTS),
    _s("EVA_API_ADMIN_TOKEN_SHA256_NEXT", "Data API", "secret", "", "A second admin token hash accepted during a rotation. Empty after it.",
       lock=RIGHTS),
    # --- Locked: shown, never changed here
    _s("STAFF_ADMINS", "Locked", "list", "", "Emails that may change settings here.", lock=RIGHTS),
    _s("STAFF_EDITORS", "Locked", "list", "", "Emails that may change content and lessons.", lock=RIGHTS),
    _s("STAFF_VIEWERS", "Locked", "list", "", "Emails with read-only access to the staff pages.", lock=RIGHTS),
    _s("STAFF_TRANSLATORS", "Locked", "list", "", "Emails that may translate the customer screen (Translations page only).",
       lock=RIGHTS),
    _s("STAFF_TRANSLATION_ADMINS", "Locked", "list", "",
       "Emails that may also approve translations, edit the English text and add languages.", lock=RIGHTS),
    _s("STAFF_AUTH", "Locked", "text", "oidc", "oidc = company sign-in; password = local development only.", lock=RIGHTS),
    _s("STAFF_PASSWORD_HASHES", "Locked", "secret", "", "Hashed staff passwords for password sign-in.", lock=RIGHTS),
    _s("CONTENT_TWO_PERSON", "Locked", "bool", "false", "Content must be approved by someone other than its author.",
       lock=GUARD),
    _s("REDACT_STORED", "Locked", "bool", "true", "Redact personal data before messages are stored.", lock=GUARD),
    _s("REPEAT_CONTACT_USE_IP", "Locked", "bool", "false", "Use the audit IP for repeat-contact counts (needs legal sign-off).",
       lock=GUARD),
    _s("DB_PATH", "Locked", "text", "data/eva.db",
       "Where the database file lives (SQLite only; ignored when DATABASE_URL is set).", lock=RESTART),
    _s("DATABASE_URL", "Locked", "secret", "",
       "Empty = SQLite at DB_PATH. A PostgreSQL URL for the app role (eva_app).", lock=RESTART),
    _s("DATABASE_MIGRATOR_URL", "Locked", "secret", "",
       "Used only to apply schema migrations (eva_migrator). Empty = the app only checks the version.", lock=RESTART),
    _s("ENVIRONMENT", "Locked", "text", "local",
       "production = refuse a PostgreSQL connection that is not TLS verify-full with a CA file.", lock=RESTART),
    _s("DATABASE_BACKUP_URL", "Locked", "secret", "",
       "PostgreSQL URL of the read-only backup role (eva_backup), used only by ops.py backup.", lock=RESTART),
    _s("DATABASE_ADMIN_URL", "Locked", "secret", "",
       "PostgreSQL URL of a role that may create databases, used only by ops.py restore-test.", lock=RESTART),
    _s("PG_TOOLS_PREFIX", "Locked", "text", "",
       "Command put before pg_dump and pg_restore (for example to run them in a container). Empty = run them here.",
       lock=RESTART),
    _s("PG_TOOLS_HOST", "Locked", "text", "",
       "host[:port] of the database as seen from where pg_dump runs. Empty = the URL's own.", lock=RESTART),
    _s("DB_POOL_MAX", "Locked", "int", "10", "Most PostgreSQL connections this process opens.", lock=RESTART),
    _s("DB_STATEMENT_TIMEOUT_MS", "Locked", "int", "15000",
       "Longest single query before PostgreSQL cancels it.", lock=RESTART),
    _s("DB_LOCK_TIMEOUT_MS", "Locked", "int", "3000", "Longest wait for a row or advisory lock.", lock=RESTART),
    _s("DB_SSLMODE", "Locked", "text", "", "Empty = from the URL. Production: verify-full.", lock=RESTART),
    _s("DB_SSLROOTCERT", "Locked", "text", "", "Path of the server CA file (Cloud SQL server CA).", lock=RESTART),
    _s("EVA_API_URL", "Locked", "text", "", "Base URL of the Eva data API (the app's only way to its data). https unless it is loopback.",
       lock=RESTART),
    _s("EVA_API_TOKEN", "Locked", "secret", "", "Bearer token (chat scope) for the Eva data API.", lock=RESTART),
    _s("EVA_API_ADMIN_TOKEN", "Locked", "secret", "",
       "Bearer token for staff-only data API calls. Keep it out of customer requests.", lock=RESTART),
    _s("MAX_CONCURRENT_MODEL_CALLS", "Locked", "int", "6", "Model calls running at once in this process.", lock=RESTART),
    _s("EVAL_JUDGE_MODEL", "Locked", "text", "claude-opus-5-5", "Model that grades the golden set.", lock=RESTART),
    _s("EVAL_DB_PATH", "Locked", "text", "data/evals.db", "Database for eval runs.", lock=RESTART),
    _s("EVAL_MAX_REPLY_CHARS", "Locked", "int", "1500", "Longest eval reply graded.", lock=RESTART),
]}
EDITABLE = [n for n, s in SETTINGS.items() if not s.lock]
SECRETS = [n for n, s in SETTINGS.items() if s.kind == "secret" and not s.lock]
# Secrets the chat process itself uses (model clients, Pre-translate, the handoff email): the data API gives their raw
# values to the chat token too, so a key saved in Admin > Settings reaches the code that calls the provider (decided
# 2026-12-15). Other secrets (token hashes) stay hidden from the chat.
RUNTIME_SECRETS = ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_TRANSLATE_API_KEY", "SMTP_PASSWORD", "HANDOFF_MCP_URL")
GROUPS = list(dict.fromkeys(s.group for s in SETTINGS.values()))
# config attributes a reload must not change (locked) plus the derived one that goes with EVAL_JUDGE_MODEL.
_KEEP = [n for n, s in SETTINGS.items() if s.lock] + ["EVAL_JUDGE_PRICES"]


# --- reading -----------------------------------------------------------------------------------------------------

def _raw(name):
    """The value config sees for this env name right now ('' = not set), parsed like config._env."""
    return os.getenv(name, "").split("#")[0].strip()


def current(name, overrides=None):
    """(value, source): source is 'override', '.env' or 'default'. Locked values come from config itself."""
    s = SETTINGS[name]
    if s.lock:
        value = getattr(config, name, None) if hasattr(config, name) else _raw(name)  # API-only names live in the env
        if isinstance(value, dict):  # password hashes: only which emails have one
            value = ", ".join(sorted(value))
        value = ", ".join(sorted(value)) if isinstance(value, set) else "" if value is None else str(value)
        return (value.lower() if s.kind == "bool" else value), ".env"
    overrides = db.settings_overrides() if overrides is None else overrides
    if name in overrides:
        return overrides[name], "override"
    original = _ORIGINAL.get(name, os.environ.get(name)) if _ORIGINAL else os.environ.get(name)
    value = (original or "").split("#")[0].strip()
    return (value, ".env") if value else (s.default, "default")


def display(name, value):
    """What a person may see: secrets only as 'set, ends …ab12'."""
    if SETTINGS[name].kind == "secret":
        if SETTINGS[name].lock:  # staff password hashes: not even a hint
            return "set" if value else "not set"
        return f"set, ends …{value[-4:]}" if value else "not set"
    return value if value != "" else "(empty)"


# --- validation ----------------------------------------------------------------------------------------------------

def _num(text):
    return f"{text:g}" if isinstance(text, float) else str(text)


def validate(name, raw):
    """(normalised value, None) or (None, a message saying what is wrong and how to fix it)."""
    s = SETTINGS[name]
    text = "" if raw is None else str(raw).strip()
    if name in ("HANDOFF_NOTIFY_EMAILS", "PRIVACY_NOTIFY_EMAILS") or name == "SMTP_FROM":
        addresses = [p.strip() for p in text.split(",") if p.strip()]
        bad = next((a for a in addresses if not _EMAIL.fullmatch(a)), None)
        if bad or (name == "SMTP_FROM" and len(addresses) > 1):
            return None, f"Needs {'one email address' if name == 'SMTP_FROM' else 'email addresses separated by commas'}; “{bad or text}” is not."
        return ",".join(addresses), None
    if name in ("HANDOFF_MCP_ORG_ID", "HANDOFF_MCP_DEPARTMENT_ID", "HANDOFF_MCP_CONTACT_ID"):
        if text and not (text.isascii() and text.isdigit() and len(text) <= 30):
            return None, "Needs the numeric ID from Zoho Desk (digits only)."
        return text, None
    if name == "HANDOFF_MCP_URL":
        if text and not re.fullmatch(r"https://[^\s/]+/\S+", text):
            return None, "Needs the whole https:// address of the MCP server, copied from Zoho MCP (no spaces)."
        return text, None
    if name in ("SMTP_HOST", "SMTP_USERNAME"):  # empty allowed: no email / no sign-in
        if " " in text or len(text) > 200:
            return None, "Needs a single name without spaces (at most 200 characters)."
        return text, None
    if s.kind == "bool":
        return ("true" if text.lower() in ("1", "true", "yes", "on") else "false"), None
    if s.kind == "choice":
        if text in s.choices:
            return text, None
        return None, f"Pick one of: {', '.join(c or '(empty)' for c in s.choices)}."
    if s.kind in ("int", "float"):
        return _number(s, text)
    if s.kind == "usd":
        try:
            value = float(text or 0)
        except ValueError:
            value = -1
        if value < 0 or value > 100000:
            return None, f"Needs an amount in USD such as 5 or 12.50 (0 switches it off); you typed “{text}”."
        return f"{value:g}", None
    if s.kind == "secret":
        return _secret(name, text)
    if s.kind == "url":
        if text and not text.startswith(("http://", "https://")):
            return None, f"Needs a full address starting with http:// or https://, e.g. http://localhost:11434; you typed “{text}”."
        return text.rstrip("/"), None
    if name == "PRODUCT_KEYWORDS":
        return products.check_keywords(text)
    if name == "PRODUCTS":
        ids, problem = products.check_list([p.strip() for p in text.split(",") if p.strip()])
        return (None, problem) if problem else (",".join(ids), None)
    if s.kind == "list":
        return ",".join(p.strip() for p in text.split(",") if p.strip()), None
    if name == "LIVE_CHAT_HOURS":
        if text and not _hours(text):
            return None, f"Needs weekdays and times like 1-5 09:00-17:00 (1 = Monday, start before end); you typed “{text}”."
        return text, None
    if not text or " " in text or len(text) > 100:
        return None, "Needs a single name without spaces (at most 100 characters)."
    return text, None


_EMAIL = re.compile(r"[^@\s,]+@[^@\s,]+\.[^@\s,]+")
_HOURS = re.compile(r"([1-7])-([1-7]) (\d\d):([0-5]\d)-(\d\d):([0-5]\d)")


def _hours(text):
    """'1-5 09:00-17:00' -> (1, 5, (9, 0), (17, 0)), or None when malformed."""
    m = _HOURS.fullmatch(text.strip())
    if not m:
        return None
    d1, d2, h1, m1, h2, m2 = map(int, m.groups())
    return (d1, d2, (h1, m1), (h2, m2)) if d1 <= d2 and h1 < 24 and h2 <= 24 and (h1, m1) < (h2, m2) else None


def live_hours_open(now=None):
    """C02: inside LIVE_CHAT_HOURS? Empty or malformed reads as closed, so the customer gets the callback route."""
    hours = _hours(config.LIVE_CHAT_HOURS)
    if not hours:
        return False
    now = now or datetime.now()  # shortcut: server local time, add a timezone setting if the host is not in Greece
    d1, d2, start, end = hours
    return d1 <= now.isoweekday() <= d2 and start <= (now.hour, now.minute) < end


def _number(s, text):
    whole = s.kind == "int"
    if text == "" and s.default == "":
        return "", None  # optional (e.g. the Gemini long-price step): empty = not used
    try:
        value = int(text) if whole else float(text)
    except ValueError:
        value = None
    if value is None or not s.lo <= value <= s.hi:
        what = "a whole number" if whole else "a number (decimals allowed)"
        return None, f"Needs {what} between {_num(s.lo)} and {_num(s.hi)}; you typed “{text}”."
    return _num(value), None


def _secret(name, text):
    if name == "SMTP_PASSWORD":  # Gmail app passwords are shown as "abcd efgh ijkl mnop": 16 characters, spaces are display only
        text = "".join(text.split())
        if text and len(text) >= 16 and text.isascii() and text.isprintable():
            return text, None
    if not text:
        return None, "Paste the key. To keep the current key, leave the field empty and do not save."
    if any(c.isspace() for c in text) or len(text) < 20:
        return None, "That does not look like a whole key: it is too short or has spaces. Copy it again from the provider."
    if name == "ANTHROPIC_API_KEY" and not text.startswith("sk-ant-"):
        return None, "Claude keys start with “sk-ant-”. Copy the whole key from the Claude Console (API keys)."
    return text, None


def _f(values, name):
    try:
        return float(values.get(name) or 0)
    except ValueError:
        return 0.0


def _mail_problems(values):
    """Port 465 speaks SSL from the first byte; 587 starts plain and upgrades. The wrong pair fails at the handshake."""
    if not values.get("SMTP_HOST"):  # no mail host: mail is off, nothing to check
        return []
    port, mode = str(values.get("SMTP_PORT", "")), values.get("SMTP_TLS", "")
    if port == "587" and mode == "ssl":
        return ["Mail port 587 works with TLS “starttls”, not “ssl”. Set the TLS mode to starttls, or use port 465 with ssl."]
    if port == "465" and mode == "starttls":
        return ["Mail port 465 works with TLS “ssl”, not “starttls”. Set the TLS mode to ssl, or use port 587 with starttls."]
    return []


def cross_check(values):
    """Problems between settings, given every effective value {name: value}. Returns a list of messages."""
    problems = []
    daily, monthly = _f(values, "DAILY_BUDGET_USD"), _f(values, "MONTHLY_BUDGET_USD")
    if daily and monthly and daily > monthly:
        problems.append(f"The daily budget (${daily:g}) is higher than the monthly budget (${monthly:g}). "
                        "Lower the daily budget or raise the monthly one.")
    soft, hard = _f(values, "CONVERSATION_SOFT_CAP_USD"), _f(values, "CONVERSATION_HARD_CAP_USD")
    if soft and hard and soft > hard:
        problems.append(f"The per-chat soft cap (${soft:g}) is higher than the hard cap (${hard:g}), so the "
                        "cheaper-model step would never happen. Make the soft cap the smaller one.")
    trio = [values.get(n, "") for n in ("GEMINI_LONG_ABOVE", "GEMINI_PRICE_IN_LONG", "GEMINI_PRICE_OUT_LONG")]
    if any(trio) and not all(trio):
        problems.append("The Gemini long-prompt step needs all three values (threshold, input and output price), "
                        "or none of them.")
    problems += _mail_problems(values)
    if _f(values, "BACKOFF_BASE_S") > _f(values, "BACKOFF_CAP_S"):
        problems.append("The base retry wait is longer than the longest retry wait. Make the base the smaller one.")
    if values.get("MODEL") == values.get("FAST_MODEL"):
        problems.append("The main model and the fast model must be different models.")
    if config.EVAL_JUDGE_MODEL in (values.get("MODEL"), values.get("FAST_MODEL")):
        problems.append(f"The eval judge ({config.EVAL_JUDGE_MODEL}) must differ from both reply models, "
                        "or the golden set cannot run. Pick another model.")
    return problems


def effective(overrides=None):
    overrides = db.settings_overrides() if overrides is None else overrides
    return {n: current(n, overrides)[0] for n in EDITABLE}


# --- changing --------------------------------------------------------------------------------------------------------

def _check_change(name, is_admin, reason):
    if not is_admin:
        raise PermissionError("Only administrators can change settings. Ask someone listed in STAFF_ADMINS.")
    if name not in SETTINGS:
        raise ValueError(f"{name} is not a setting this page manages.")
    if SETTINGS[name].lock:
        raise ValueError(f"{name}: {SETTINGS[name].lock}")
    if not (reason or "").strip():
        raise ValueError("Add a short reason, so the history explains why this changed.")


def preview(name, raw):
    """For the confirm step: (value, old display, new display) or raises ValueError with the friendly message."""
    value, error = validate(name, raw)
    if error:
        raise ValueError(error)
    overrides = db.settings_overrides()
    values = effective(overrides) | {name: value}
    problems = cross_check(values)
    if problems:
        raise ValueError(" ".join(problems))
    old = current(name, overrides)[0]
    return value, display(name, old), display(name, value)


def save(name, raw, actor, reason, is_admin):
    """Set an override. Returns False when the value is unchanged. Raises PermissionError / ValueError."""
    _check_change(name, is_admin, reason)
    value, old_display, new_display = preview(name, raw)
    if value == current(name)[0] and name in db.settings_overrides():
        return False
    db.set_setting(name, value, old_display, new_display, actor, reason.strip())
    refresh()
    return True


def reset(name, actor, reason, is_admin):
    """Remove the override: back to the .env value (or the default)."""
    _check_change(name, is_admin, reason)
    overrides = db.settings_overrides()
    if name not in overrides:
        return False
    rest = {k: v for k, v in overrides.items() if k != name}
    problems = cross_check(effective(rest))
    if problems:
        raise ValueError(" ".join(problems))
    old = display(name, overrides[name])
    db.set_setting(name, None, old, display(name, current(name, rest)[0]) + " (from .env)", actor, reason.strip())
    refresh()
    return True


# --- applying ----------------------------------------------------------------------------------------------------------

_LOCK = threading.Lock()
_ORIGINAL = {}  # env values before any override was applied in this process
_STATE = {"key": None, "active": False}


def _clear_clients():
    import chatbot
    import providers
    chatbot._default_client.cache_clear()
    providers._gemini.cache_clear()


def refresh(on_secrets_changed=None):
    """Apply the database overrides to this process when they changed. True when config was reloaded.
    on_secrets_changed: called instead of _clear_clients when a secret setting changed (the API passes a no-op: it
    holds no model clients and must not import chatbot).
    shortcut: per process and not atomic for a reader mid-turn; fine for one Streamlit process, move to a config
    object if the app ever runs several processes."""
    try:
        version = db.settings_version()
    except db.OperationalError:  # database not migrated yet
        return False
    seen = (db.backend_id(), version)  # which database, at which settings version
    if seen == _STATE["key"] or (version == 0 and not _STATE["active"]):
        _STATE["key"] = seen
        return False
    with _LOCK:
        if seen == _STATE["key"]:
            return False
        overrides = {k: v for k, v in db.settings_overrides().items() if k in EDITABLE}
        for name in EDITABLE:
            _ORIGINAL.setdefault(name, os.environ.get(name))
        secrets_before = {n: os.environ.get(n) for n in SECRETS}
        for name in EDITABLE:
            value = overrides.get(name, _ORIGINAL[name])
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        kept = {n: getattr(config, n) for n in _KEEP if hasattr(config, n)}
        importlib.reload(config)
        for n, v in kept.items():  # locked values (DB_PATH, allowlists, ...) never change while running
            setattr(config, n, v)
        if any(os.environ.get(n) != secrets_before[n] for n in SECRETS):
            (on_secrets_changed or _clear_clients)()
        _STATE.update(key=seen, active=bool(overrides))
    return True
