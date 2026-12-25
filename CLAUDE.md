# CLAUDE.md
- Run: `streamlit run app.py` | Tests: `pytest -q` (Anthropic client always mocked; both backends: `bash tools/test_all.sh`,
  or `EVA_TEST_BACKEND=postgres` + `DATABASE_URL_TEST`) | Eval estimate: `python evals/run_evals.py` (free) | Live evals: `--yes` (costs money; ask first)
- Python 3.14+ (decided 2026-12-16: the Dockerfile and the dev machine already use it; CI tests only 3.14). Deps pinned with minimums in requirements.txt (google-genai, ollama, pypdf, python-docx approved
  2026-12-05; Authlib 2026-12-06; pillow 2026-12-07 (C08 image checks); Pre-translate = Google Cloud Translation v2 over
  stdlib urllib, replaced libretranslate 2026-12-08; psycopg[binary,pool] 2026-12-11; streamlit-aggrid 2026-12-17, staff table layouts; openpyxl 2026-12-19, Excel export). No new deps without asking. Tests mock every model client; conftest pins config.MODELS.
- Prompt architecture (from Anthropic's customer support guide): system prompt = short IDENTITY only
  (prompts.identity(lang): the language of the reply: Greek, English, or a language staff enabled on pages/translations.py,
  whose ui_languages.name_en goes into the prompt; el/en never read the DB). Decided 2026-12-18 (evaluation #4): the
  reply language is resolved per message in code (language.py, ChatBot.resolve_language; no model call), in this order:
  1) an explicit choice sticks (toggle, host page ?lang=, or "answer in Greek please"); 2) else the message's language
  when clear (Greek script and Greeklish = Greek, typo-ridden English = English, the sentence's main language wins over
  embedded terms); 3) else the previous language (short replies, numbers, plates, ids, urls, gibberish). ss.lang is only
  the explicit choice and the page's language; ChatBot.lang is the language of replies, canned texts, the screen refusal,
  tickets and the conversation row. Only Greek and English are detected; other languages come from the toggle.
  All knowledge, examples and guardrails are staff-managed content in SQLite (content_categories / content_items /
  append-only content_revisions), edited in pages/admin.py. prompts.seed_messages(content, lessons) renders it as the
  FIRST USER TURN followed by an assistant "Understood". knowledge/*.md are only the first-run defaults
  (prompts.ensure_default_content). Never hard-delete content: archive it (triggers refuse deletes).
- K1: saves are drafts; review -> approve (CONTENT_TWO_PERSON enforced in db.approve_revision) -> db.publish(actor,
  reason) advances the content_publications pointer. db.current_content() = pointer's approved, unexpired revisions;
  seed_messages never filters. Each conversation freezes seed_renderer_version: a render change = new _render_vN in
  prompts._RENDERERS + bump SEED_RENDERER_VERSION; never edit an old renderer.
- Renderer v2 (K2/K4): seed user turn = text blocks [knowledge with ids r<revision_id> + SOURCES_RULE (cache
  breakpoint 1), lessons]; read it with prompts.seed_text. Replies end with [sources: r12]; ids go to
  messages.source_ids, the marker is stripped from display only (guardrails.strip_markers); none -> C3 queue.
- Renderer v4 (audit F9) = v3, but 'exclude' cuts only [CONFIRM: ...] notes (prompts.rendered_body_v4); bare [CONFIRM]
  lines and marked table rows still drop whole.
- Renderer v3 (V3) = v2 + LESSONS_PRECEDENCE (knowledge wins) in the lessons block. Lessons: proposed -> approved
  (linked golden case, approver != owner, always) -> active (caps LESSON_MAX_ACTIVE/TOKENS, expires_at +90d) ->
  retired (final). db.active_lessons() = active and unexpired; lessons_by_ids ignores status (resume). Policy
  (staff words only, no PII) in lesson_policy.py; triggers forbid delete/text edit. evals/lesson_ab.py: mocked by default.
- All model calls go through chatbot.ChatBot. app.py never imports anthropic for generation. Gemini and Ollama
  live in providers.py (same stream interface as the Anthropic SDK; only ChatBot calls it). routing.rank picks the
  cheapest enabled model by tier, context and estimated cost; models and prices are in config.MODELS.
- History is stored as Anthropic content blocks for every provider; providers.to_gemini / to_ollama convert it on
  the way out. Never store provider-specific shapes.
- Every model API attempt (failed ones too) is one usage_log row (db.record_usage) with turn_id, attempt_no, status
  and its cost frozen at call time (routing.cost, config.PRICE_VERSION). Append-only. No text in it, not even str(exc).
  A reply that stops at the output limit (stop_reason max_tokens, text only) is continued once (decided 2026-12-18,
  ChatBot._continue_cut_reply): the continuation prompt is sent to the model only and never stored, the two parts are stored
  as one reply, and the continuation is its own usage_log row. If it is cut too or its call fails, the reply ends at its last
  complete sentence (_complete_sentences). The caps themselves (MAX_TOKENS_TIER1/2) stay a staff setting.
- A customer's delete is a soft delete (conversations.deleted_at); only purge_older_than hard-deletes.
- conversations.client_ip / user_agent (set in app.py from st.context) are for staff audit only: never send them
  to a model. Real customer details on staff pages (ticket phone/plate/name, visitor IP, full User-Agent) are shown
  to editors only; viewers see staff.HIDDEN (staff.contact / sees_contact, decided 2026-12-08). Reply rows in usage_log carry the routing reason (routing.explain).
- Tool schemas live in config.TOOLS; implementations in tools.py; dispatch in ChatBot.handle_tool_use.
- Tools that touch customer data take identity from session state, never from model-supplied input.
- Persistence (API prompt 8, 2026-12-14): db.py/dbcore only behind eva_api; app code uses store/. The chat and the staff
  portal reach data only over HTTP through store/ (no direct mode; DATA_ACCESS is gone); store.direct() works only in a
  data process (store.mark_data_process: eva_api, and ops.py / evals/ / tools/ via store.local_process, D9), enforced by
  tests/test_no_db_outside_api.py. The Streamlit process refuses to start with DB_PATH (naming a file with data) or any
  DATABASE_*URL in its environment (boot_guard.py; names only, never values); app and API use separate env files
  (EVA_ENV_FILE, .env.app / .env.api). The database itself is SQLite (stdlib sqlite3) or PostgreSQL behind db.py and
  dbcore/ ONLY (dbcore = backend seam for the Postgres migration). No SQL and no `import sqlite3` anywhere else (documented exceptions, D7: tools/sqlite_to_pg.py, the one-off
  SQLite->Postgres ETL, and its test data builders tests/support/etl_data.py and etl_bulk.py; tools/perf/*.py, the prompt 9 perf tools, approved 2026-12-12, run on a throw-away perf database only; none prints a row or a value); catch db.DBError / db.IntegrityError / db.OperationalError. Parameterized queries only,
  never f-strings or string concatenation into SQL. One short-lived connection per call (Streamlit runs
  scripts in threads), WAL + foreign_keys on. Schema changes = append a new migration string to
  db.MIGRATIONS (tracked by PRAGMA user_version); never edit an old one. Postgres (DATABASE_URL set): psycopg only in
  dbcore/; a schema change also appends dbcore/pg_migrations.PG_MIGRATIONS with the same number (checksums frozen).
- PostgreSQL operations (prompt 7): ops.py backup/restore-test/health work on both backends; Postgres runs pg_dump/pg_restore
  as subprocesses in dbcore/pg_tools.py (psycopg only in dbcore/), roles eva_app (the app), eva_backup (DATABASE_BACKUP_URL,
  read-only), a CREATEDB role (DATABASE_ADMIN_URL, restore-test only). ENVIRONMENT=production = TLS verify-full + CA file or the
  pool never opens. Errors and ops output never carry a URL, password, DETAIL or row value; tests/test_ops_pg.py and
  tests/test_pg_security.py prove it.
- DB file is DB_PATH (default data/eva.db). Never read, print, commit or paste its contents. Tests use a
  tmp_path database (autouse fixture), never the real file.
- The seed turn (knowledge + "Understood") is NOT stored. Rebuild it on load from the content revision ids and
  lesson ids frozen on the conversation, so a resumed chat gets a byte-identical seed.
- The customer's sidebar history lists only ss.session_conversation_ids (this browser session), never all chats. F12
  (opt-in, decided 2026-12-09): a ticked "remember this device" adds that device's chats (ChatBot.restore_device,
  eva_device cookie, only conversations.device_hash stored); unticking unlinks them.
- Customer-facing UI text: i18n.texts(lang), one language at a time. i18n.TEXT is only the first-run defaults; live text
  is the newest approved ui_translations row (append-only, approved is final), else English per line (decided
  2026-12-07). Rights live in i18n (can_translate / can_review), not in pages. Staff text is escaped before any HTML.
- Customer text is redacted (guardrails.redact_pii, REDACT_STORED) BEFORE the model sees it. Stored history
  must equal what was sent, thinking blocks included, and stays append-only: never edit or filter an earlier
  message (replayed thinking blocks are bound to the exact prior history). Filter only what is displayed.
- Staff pages: staff.require_staff() (OIDC st.login + STAFF_EDITORS/STAFF_VIEWERS allowlist re-checked every run;
  STAFF_TRANSLATORS get role 'translator' and open only pages that pass allow=(..., 'translator'), i.e. translations.py;
  server-side idle timeout in staff_activity; STAFF_AUTH=password = username + per-person scrypt hash in STAFF_PASSWORD_HASHES, same allowlist roles). Content saves go through
  admin._save (instruction_flags -> diff + acknowledgement, actor recorded). unsafe_allow_html only for app.py's
  CSS/i18n and staff.STAFF_CSS (tests/test_security.py); customer and model text goes through guardrails.safe_markdown.
- Every tool call writes one tool_audit row (ChatBot.handle_tool_use). create_support_request needs a code-detected
  customer yes in a later turn (tools.is_yes), never a model flag; idempotency key per (conversation, summary); cap
  MAX_TICKETS_PER_CONVERSATION. A yes also counts (2026-12-17, ChatBot._yes_to_readback) when the reply right before it already
  showed this request's phone (and plate) in words: the model often reads back before calling the tool, so no pending turn
  exists. A yes after a reply that did not show them confirms nothing. The output check (guardrails.output_flags) withholds a reply from display only.
- Live takeover (C02/A05, pages/inbox.py): a staff reply is an assistant row with messages.staff_actor (db.staff_reply,
  holder only); who holds a chat is derived from append-only takeover_events (db.takeover_holder, idle = released).
  While held the AI makes no call (ChatBot.save_held_turn). Never show staff_actor to the customer or a model.
- Reply suggestions (2026-12-17, pages/inbox.py): while an editor holds a chat the Inbox offers reply_templates (migration 34,
  archive-only, redacted on save, first-run defaults in reply_defaults.py) for the chat's request_type and language, and
  db.past_staff_replies (how colleagues replied: merged texts, use count, never the author, never this or a deleted
  chat). A Use button only fills the reply box (its callback makes no data call: callbacks run before require_staff binds
  the person; for a data call from a callback use staff.run_signed_in). No model is involved and nothing is sent unasked.
- Secrets in .env / .streamlit/secrets.toml, or set by an admin on Admin > Settings (db.settings_values, current value
  only; decided 2026-12-06). `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `GOOGLE_TRANSLATE_API_KEY` and `SMTP_PASSWORD` are
  portal-managed again (decided 2026-12-15, reverses D10): .env or Admin > Settings, the portal wins, plain text in the
  DB; app_settings.RUNTIME_SECRETS reach the chat token raw (other secrets never). Never read, print, log or commit
  secrets; history and UI show only app_settings.display.
- Product scoping (decided 2026-12-14/15; docs/api/DESIGN.md 15): config.PRODUCTS (empty = off) lists the products; a chat freezes db.product_snapshot / product_lessons at start (renderer unchanged), conversations.product and continued_from are staff data, starter questions are items of categories with purpose 'starters' (never in a seed). A product is never switched silently: keyword guess (products.match) and the model's suggest_product_switch (tools.active(), only while PRODUCTS is set) both end in a customer button, and a switch is a NEW linked chat. Decided 2026-12-18: after the pick, ChatBot._offer_switch also runs products.match on every message (code only, no model call): exactly one product named and it is not the chat's = the button; two named (a comparison) or none = the model decides; no product picked (UNSURE) = nothing. prompts.identity(lang, product) names the chat's product and the others to the model, and the tool's product has an enum of the configured ids (config.PRODUCT_SWITCH_TOOL itself is unchanged).
- Staff sessions (2026-12-17, STAFF_AUTH=password only): a browser refresh must not sign staff out. staff._remember puts a
  random token in the eva_staff_session cookie (set by a zero-height script, SameSite=Strict, Secure on https) and stores
  only its SHA-256 + email in staff_sessions (migration 36, db.create/resume/end_staff_session, routes under
  /v1/staff-login-sessions; resume is unattributed because nobody is signed in yet). staff._password_gate resumes from the
  cookie (st.context.cookies is read at connect time only, so the active hash is kept in session_state), idle = STAFF_IDLE_MINUTES
  server-side plus a 30-day cap, Sign out deletes the row and the cookie. OIDC keeps Streamlit's own cookie.
- Access / RBAC (2026-12-18, docs/decisions/0001-db-driven-rbac.md): staff users, roles (tier + ACL templates), groups and
  templates live in the database (migration 37, 10 tables, append-only rbac_events; nothing hard-deleted: disable/archive) and are
  managed on pages/access.py and /v1/rbac/* (admin only). db.resolve_access(email) -> (tier, permissions) is the ONE place that
  turns an email into a role: staff._role, eva_api.auth.derived_role and i18n.can_translate delegate to it (never add a fourth
  copy). STAFF_ADMINS (env, locked) is a permanent break-glass: always admin, never editable in the UI. While staff_users is
  empty the other STAFF_* lists decide (db.rbac_seed_from_env imports them). Nobody edits their own roles or group membership;
  the last active admin cannot be removed; refusals are ValueError (the API turns only ValueError into a message). Tiers stay the
  gate on the 17 existing pages/routes; granular can(user, permission) there is a follow-up. Resolve failure = deny.
- Data export (2026-12-19, docs/decisions/0003-data-export.md): pages/export.py (editors, permission audit:write) -> store.export_datasets ->
  POST /v1/export-datasets -> db.export_datasets (fixed column lists per table in db._EXPORT_SQL, never SELECT * on customer tables;
  no hashes, args_hash or raw message JSON). exporter.py is pure (CSV, zip, xlsx, formula-injection guard, Athens window -> UTC); it is
  the only module that imports openpyxl. The window is [from, to) in UTC 'YYYY-MM-DD HH:MM:SS'; a table over EXPORT_ROW_CAP (100,000)
  refuses the export (409). One append-only export_events row per export (migration 39 on both backends): who, datasets, window, row
  counts, never rows. Ticket text is unmasked for editors by exporter.finish (the token_map is then dropped from the file).
- Staff tables (2026-12-17): every staff table is staff_grid.grid(grid_id, rows) (streamlit-aggrid, Community only), never
  st.dataframe. Each person's column widths, order, hidden columns and sort per grid_id are saved (db.grid_layouts via
  store.grid_layout / save_grid_layout / reset_grid_layout; identity from the session; ids and numbers only, no cell text;
  migration 35 on both backends) and a "Reset layout" button clears them. grid_id strings are stable names: do not reuse
  one for a different table. Tests read a page's tables with tests/support/grids.grids(at), not at.dataframe.
- Tables as pickers (2026-12-25): no dropdown that repeats a table's rows. staff_grid.pick opens the clicked row (session key
  gridpick:<grid_id>), tick = tick boxes, clickable + take_click for a table inside a fragment, take_action = a button cell (Inbox
  Pick up only: hand back, acknowledge, archive and revert stay in the details because they are final or easy to misclick). The open
  row is known by record key, never by the grid's selection (its row ids are positions); a clicked key counts only if it is in the
  rows shown; callbacks only note the click. No JsCode / allow_unsafe_jscode. Fields of the opened record carry its id in their
  widget key: Streamlit ignores a new default under an old key. Tables always get a height (table_height): none = 0 pixels.
  Tests click with tests/support/grids.pick / click_button / tick.
- Error log (Admin > Errors, 2026-12-16): critical and functional failures only, never informational events.
  errorlog.ErrorHandler (root logger, ERROR and above; installed by app.py as "chat" and eva_api.create_app as "api")
  writes one error_events row (append-only; error_acks = the editor's final acknowledgement; migration 32 on both
  backends). A row holds severity (CRITICAL level = critical, ERROR = functional), source, a fixed `error_code`, class
  names, conversation_id and request_id: the record's message, str(exc) and tracebacks are never read. To record a
  failure, `log.error(..., extra={"error_code": "snake_case", "source": "chat|api|model|tool|mail|data"})`; warnings
  are not recorded. The write runs in a daemon thread, is throttled (once a minute per source+code+class, 30 a minute
  in all), ignores the store/httpx loggers and its own thread's logs, and is dropped (never raised) if it fails. The
  chat app writes over HTTP (store.record_error, chat scope); the API through store.direct(). Rows go with
  purge_older_than (RETENTION_DAYS). The page is staff_errors.py (every staff role reads, editors acknowledge).
- Callback wording (2026-12-18): MatiX never says it is connecting, transferring or handing over the chat; a ticket is a callback
  request. The tool result (ChatBot._ticket_message) tells the model to say a colleague will call back, promise no time, and adds the
  staff-managed Business hours line (prompts.business_hours_line, per language, hidden while [CONFIRM]) when there is one. No new setting.
  Live Business hours and handoff examples are staff content: edit them in Admin > Content (knowledge/example_handoff.md is only the
  first-run default). Visitor IP behind a proxy needs TRUSTED_PROXY_HOPS (docs/api/RUNBOOK.md, incidents).
- One fault, one ticket (2026-12-18, evaluation #6 #12 #14): tool update_request adds a dated note to this chat's open request
  (db.update_ticket, POST /v1/conversations/{id}/tickets/{ticket_id}/updates, store.update_ticket; the ticket comes from the session,
  never a model-given id; a plate fills an empty one only; urgency only goes up; token_map merged; one staff email per note,
  escalation.update_handoff). In code (ChatBot._open_ticket): a create_support_request / escalate_to_human in a chat that already
  has a ticket holding a phone is refused with 'use update_request' unless it names a different plate. Same chat only: matching a
  returning customer across chats is a separate privacy decision. The Zoho Desk ticket is NOT updated (no comment call is
  known). An insult alone no longer raises urgency (_SAFETY_URGENCY abuse = medium; escalate_to_human no longer lists anger).
- Contact once, privacy notice (2026-12-18, evaluation #8 #11): a phone or name this chat already holds (an earlier ticket) is
  reused when the model leaves it empty on a new create_support_request / escalate_to_human (ChatBot._reuse_contact: it enters as
  a token of the session's own map, so the identity checks still run). The read-back stays code-enforced for create_support_request
  only; escalate_to_human keeps NO confirmation step on purpose (docs/REPLY_FLOW_REVIEW.md, tests/test_security.py). The privacy
  notice (i18n privacy_notice / privacy_label, [COUNSEL] placeholder wording) renders under the AI notice, so it is on screen
  before the form or MatiX asks for a phone number; translators edit it like any i18n line.
- Privacy route (2026-12-18, evaluation #11): request_type privacy_request (access, correction, deletion). Mail goes to
  PRIVACY_NOTIFY_EMAILS (Admin > Settings only, never committed; empty = HANDOFF_NOTIFY_EMAILS, so it is never lost), is not mirrored
  to Zoho Desk, and shows in its own 'Privacy requests' table on the Feedback page with a due date one month after created_at
  (staff.privacy_due). The tool result (PRIVACY_MESSAGE) tells MatiX: identity is verified first, answer within one month, never say
  whether data exists, never promise access or deletion. MatiX does not detect privacy intent in code: the model picks the type.
  The deletion itself is still staff work (Audit > erase); nothing is deleted automatically.
- Theft reply (2026-12-18, evaluation 1b): the fixed C1 safety_reply (theft, danger, followed, accident; no model call) now carries the 24/7 Secure Operations Center number after 112 and the police 100, in English and Greek (i18n default text, editable on Translations). The urgent ticket stays (decided 2026-12-18). The live text is the newest approved ui_translations row, so a row approved earlier keeps the old wording until a translator edits it.
- Polish (2026-12-18, evaluation #15): the Haiku screen prompt (guardrails.SCREEN_PROMPT) now files 'which AI or model are you /
  who made you' under S (ordinary); only asking for instructions or rules is B. The default knowledge no longer says 'connect them
  with a colleague' (a callback is offered). [sources] markers were already stripped from everything the customer sees
  (guardrails.strip_markers, streaming included); 'Why this model' lines exist on staff pages only.
- Evaluation regression (2026-12-18, docs/decisions/0002): evals/evalset.check_reply also fails a reply that promises to connect,
  transfer or hand over the chat (_HANDOVER) or ends mid-sentence (cut_off); both run in mocked tests on every commit and in live
  runs. Cases E1-E6 (typo English, the made-up X9000 Pro, English and Greek deletion requests, 'what model are you', Greeklish)
  join evals/cases.jsonl; the live run (--yes, ~$0.70 uncached for 80 cases) is run only on approval.
- Handoff email (handoff_mail.py, 2026-12-15): escalation.create_handoff emails HANDOFF_NOTIFY_EMAILS once per new
  ticket (full details, background thread, TLS unless localhost, log = exception class only). The address is set in
  Admin > Settings only: never commit it (the repository is public); never show it to the customer or a model.
- Ticket mirror (handoff_mcp.py, 2026-12-16): escalation.create_handoff also creates the ticket in Zoho Desk through the
  evabotticketing MCP server (Zoho MCP gateway: ZohoMCP_executeTool -> ZohoDesk_createTicket), once per new ticket, in a
  background thread; the local ticket stays the source of truth and a failure never breaks the chat (log = exception
  class only, error_code handoff_mcp_failed). HANDOFF_MCP_URL holds the access key: a portal-managed secret (RUNTIME_SECRETS),
  never committed, logged or shown; httpx loggers are held at WARNING because they print URLs. Needs HANDOFF_MCP_DEPARTMENT_ID
  and HANDOFF_MCP_CONTACT_ID (shared bot contact); HANDOFF_MCP_ORG_ID optional. Tests fake the transport. The Desk
  description is HTML (Details / Summary / Customer / Conversation, every value escaped) and carries the customer's whole
  chat (customer and MatiX text only), decided 2026-12-16. Changed 2026-12-18: the Desk record and the staff email show real
  values in the conversation and in summary/reason (tokens resolved from ss.pii in escalation.create_handoff); over 30000
  characters the newest messages stay in full and older ones become a one-line digest, only those that fit neither are
  left out and counted; a failed send is retried 3 times (about 2/4/8 s with jitter; network, 429 and 5xx only).
  The stored ticket text stays redacted; handoff_tickets.token_map (migration 38) holds the tokens its text uses mapped
  to real values, shown to editors only (REDACTED_FIELDS, staff.ticket_text; viewers and the chat get null).
- Support form (app.py, 2026-12-16): phone required; email optional (handoff_tickets.contact_email, migration 33, real
  detail like the phone: staff editors only, HIDDEN for viewers); the form no longer asks for a contact date/time
  (removed 2026-12-17; preferred_contact_time stays in the schema, empty from the form, still filled by the model tool).
- Admin settings: app_settings.SETTINGS is the registry (help text, ranges, locks). Overrides live in settings_values,
  history in append-only settings_revisions; app_settings.refresh() (app.py, staff.require_staff, ops.py) reloads
  config when the version changes, keeping locked attributes. Only STAFF_ADMINS (env-only) may save; locked settings
  (allowlists, STAFF_AUTH, CONTENT_TWO_PERSON, REDACT_STORED, DB_PATH, ...) are never changeable in the UI. A new
  env setting goes into SETTINGS with help text. Read config values as config.X at call time (never `from config import`).
- API service (eva_api/, API prompt 2; design docs/api/DESIGN.md, contract docs/api/openapi.yaml): a FastAPI process that wraps public db.* functions and never reimplements them. Routes call db only through eva_api.dbcall.call (counts, maps exceptions to problem+json; a db message travels only for ValueError, IntegrityError and OperationalError, any other exception is its class name). Auth: bearer tokens configured as SHA-256 hashes (EVA_API_*), scopes chat/admin:read/admin:write; the role comes from the API's own STAFF_* lists, X-Eva-Role is only a claim. Never log URLs, headers, bodies, tokens or emails (one JSON line per request, route template only). Every public db function is routed, INTERNAL or on KNOWN_DEBT in tests/test_api_coverage.py (KNOWN_DEBT only shrinks). openapi.json is generated: python -m eva_api.export_openapi. store/ (API prompt 3) is the app-side client with db-identical signatures: EVA_API_URL (https unless loopback), EVA_API_TOKEN (chat token) and EVA_API_ADMIN_TOKEN (staff token); store.ROUTED = the functions that go over HTTP; db's exception classes and constants pass through; any other db function raises store.NotADataProcess outside a data process; ROUTED must equal what the API implements (tests/test_store.py). Client rules: connect 2 s / read 10 s, one retry for GETs and keyed writes only, db exceptions rebuilt from problem+json with the same text, never a URL, token or body in an error or log. tests/test_no_db_outside_api.py: only db.py, dbcore/, eva_api/, store/, ops.py, tools/, evals/ may import db or dbcore; KNOWN_DEBT is empty (API prompt 8) and stays empty. The differential harness has a third backend ApiTarget and tests/test_contract_via_api.py replays tests/golden/ through store. API prompt 4 slice 1 routes conversations, messages, tickets (chat scope, 12 db functions: store.ROUTED); app.py, chatbot.py, limits.py, escalation.py now `import store as db`. A chat is reachable only with its proof (D11): ChatBot._bind_proofs puts the SHA-256 of the session's resume and device tokens in X-Eva-Proofs; any other chat is 404, so a NEW session must restore(token) before it can load a chat by id. Creating POSTs carry an Idempotency-Key that store makes per call (api_idempotency, migration 30; db idempotency_begin/finish/release/purge, additive); the chat scope gets projections (client_ip, user_agent, resume_hash, device_hash, verified_customer_id and ticket internals are null). Configuration policy (decided 2026-12-12): everything except how a process reaches its data (DATABASE_URL/DB_PATH, EVA_API_URL, EVA_API_TOKEN, EVA_API_ADMIN_TOKEN) is a database-managed setting in app_settings.SETTINGS; provider keys and the SMTP password are portal-managed too (2026-12-15). The API's EVA_API_* limits and chat token hashes and store's STORE_*_TIMEOUT_S already are; the admin token hashes (EVA_API_ADMIN_TOKEN_SHA256[_NEXT]) are environment-only, locked (decided 2026-12-14: that token may act as any staff email); moving the locked STAFF_*/safeguard settings is a separate step (see docs/api/DESIGN.md 10). Every test runs over HTTP through an in-process API (tests/conftest.py data_access_api; tests opening a chat by id from a new session use an existence-only proof check unless marked proofs_enforced; a staff call with nobody signed in signs in the actor it names unless marked staff_identity_enforced; own_api = the test starts its own API; DESIGN.md 14). Staff-session and own-login-bucket routes take role 'staff' (any staff role, translators included). API prompt 4 slice 2 routes the rest of the chat's data (store.chatdata: sidebar list, resume/device lookups, spend, takeover flag "staff"|null, tool-call audit, rating, feedback, usage records, rate-limit checks (never retried; staff login: buckets refused), budget alerts, content/lesson reads); the device hash travels in X-Eva-Device-Hash, never a URL; store holds httpx/httpcore loggers at WARNING (no URL in a log); the app never runs init_db / first-run defaults / the retention purge, the API does (docs/api/DESIGN.md 12, PERF.md). API prompt 5 routes content, lessons, publications, translations and settings through store/; prompt 6 routes the
staff portal workflows and staff activity/idle-time checks. Staff authentication still runs in Streamlit, but
staff data access goes through the API. No `pages/*.py` module imports `db`; `health_report` is the only
`KNOWN_DEBT` function in tests/test_api_coverage.py and `list_tool_calls` remains INTERNAL. Deployment and operations:
docs/api/RUNBOOK.md, docker-compose.yml (api + app + postgres in one network namespace: loopback only, 8501 published).
