# Eva: bilingual (Greek/English) support assistant for a vehicle telematics company

A customer-support chatbot built on the architecture in Anthropic's "Customer support agent" guide, plus
streaming. Claude by default, with optional Gemini and local Ollama models, routed per message by cost.
Python 3.11+, Streamlit, the Anthropic SDK (plus `google-genai` and `ollama`), and SQLite (stdlib) for persistence.

## Setup
1. Get API access in the Claude Console: `ant auth login` (browser sign-in), or create an API key and
   put it in `.env` as `ANTHROPIC_API_KEY`. A Claude subscription does not pay for the app's API calls.
2. Create the environment:
   ```
   py -m venv .venv            # Windows; python3 -m venv .venv elsewhere
   .venv\Scripts\activate      # source .venv/bin/activate elsewhere
   pip install -r requirements.txt
   copy .env.example .env      # cp on macOS/Linux; then paste your key yourself
   ```

## Run
```
streamlit run app.py
```
Try: "My tracker on IKX-1234 stopped updating, call me on 6912345678 after 5pm" or the same in Greek.
Eva replies in the customer's language.

Each message goes through a Haiku screen that blocks jailbreaks and rates the turn simple or complex
(faults, alerts, installs, cancellations, complaints, handoffs). The cost router then picks the model.

## Models and cost routing
Models live in `config.MODELS`: provider, tier, prices (USD per million tokens) and context window.

| Model | Provider | Tier | Enabled when | Default price in / out |
|---|---|---|---|---|
| `FAST_MODEL` (claude-haiku-5-5) | Claude | 1 | always | $0.10 / $0.50 (cache read $0.01) |
| `MODEL` (claude-sonnet-5-5) | Claude | 2 | always | $2 / $10 (cache read $0.10) |
| `GEMINI_MODEL` (gemini-3.5-flash-lite) | Gemini | `GEMINI_TIER` (2) | `GEMINI_API_KEY` is set and `GEMINI_PAID_TIER_CONFIRMED=true` | `GEMINI_PRICE_IN` / `GEMINI_PRICE_OUT` |
| `OLLAMA_MODEL` (qwen3:8b) | Ollama, local | `OLLAMA_TIER` (1) | `OLLAMA_HOST` is set | free |

For each message, `routing.rank()`:
1. keeps enabled models whose tier is high enough (simple turns: tier 1+; complex turns or a failed screen: tier 2);
2. drops models whose context can't hold the prompt plus a reply (the seed with the platform manual is
   about 50K tokens, more than Ollama's default 32K `OLLAMA_NUM_CTX`);
3. sorts by estimated cost: `routing.cost()` of an estimated usage, the same function that prices logged calls,
   so long-prompt steps (Haiku 5.5 above 100K tokens; a Gemini model's `GEMINI_LONG_ABOVE` step if set) apply to
   the ranking too. Output is `EXPECTED_OUTPUT_TOKENS`. For Claude, when the conversation's last turn used the
   same model, the seed and earlier messages are cache reads and only the new message is a cache write;
   otherwise the whole prompt is a cache write (1.25x). So a conversation stays on one model unless switching is
   really cheaper. Gemini and Ollama prompts are priced as plain input.

Each tier has its own output cap and effort (`MAX_TOKENS_TIER1/2`, `EFFORT_TIER1/2`; defaults 1024/2048 and
low/medium). Thinking stays adaptive.

## Budgets and abuse limits (O3)
Checked before any model call, after the safety keywords (`ChatBot.gate`):
- **Rate limits**: token buckets per browser session and per client IP (`RATE_*`), in SQLite. A refused message
  gets "please wait a minute" and is not stored. The IP comes only from proxy-set headers: set
  `TRUSTED_PROXY_HOPS` to the number of proxies in front of Streamlit (0 = ignore `X-Forwarded-For`).
- **Global caps**: `DAILY_BUDGET_USD` and `MONTHLY_BUDGET_USD`, summed from `usage_log` (UTC day, calendar
  month). Set them below the provider console limit. At 80% one alert per period (a `budget_alerts` row, a
  `budget_alert` log line, and banners on the audit and admin pages). At 100% Eva is in **degraded mode**: no
  model answers, the message is stored (hidden), the customer gets a static reply with the business hours, and
  one ticket per chat is opened (`ai_unavailable`).
- **Per conversation**: above `CONVERSATION_SOFT_CAP_USD` only tier-1 models answer and the chat offers a
  person; above `CONVERSATION_HARD_CAP_USD` no model answers. Defaults $0.25 and $1.00; set either to 0 to
  switch it off.
- **Loop guard**: a tool call repeated with identical arguments in one turn is not run; the turn ends with
  "couldn't finish" and `status='loop_guard'`.

The cheapest model answers; the others are fallbacks. If a model fails before any text or tool call (for
example, Ollama is not running), the next one takes the turn. After a tool has run, there is no retry, so a
support request is never opened twice. Token counts for ranking are estimated at ~4 characters per token.

Gemini and Ollama see the same system prompt, knowledge seed and tools. History is stored as Claude content
blocks and converted for each provider (`providers.py`), so a conversation can move between providers. They
don't get Claude's thinking blocks or prompt cache, and the API drops (without billing) earlier Claude
thinking when a later Claude turn follows another model. A local model must support tool calling, and its
Greek is weaker: keep it on tier 1.

Plates, phone numbers, VINs, emails and card numbers typed in chat are redacted before the model sees them
(`REDACT_STORED`). Phones and plates get numbered tokens
(`[PHONE_1]`, `[PLATE_1]`); the real values are kept in the browser session only, never stored in the
conversation or sent to the model. The model passes the tokens into the tools, which put the real phone and
plate into the ticket (every other ticket field stays redacted) so staff can call back. Eva's replies and the
request banner show the customer their real details. After an app restart the session values are gone: if
Eva then needs an earlier phone or plate, the tool asks the customer to type it again.
Staff see the requests on the feedback page, under "Support requests".

## Tools
- `create_support_request(request_type, plate, summary, contact_name, contact_phone, preferred_contact_time,
  language, urgency)`: refused without a phone, and without a plate for vehicle-specific types (an install
  may give a VIN in the summary instead). Returns the request number, e.g. `REQ-7`, shown in a banner.
- `escalate_to_human(reason, summary, urgency, contact_phone)`: urgent handoff, same ticket table.

Anything marked `[CONFIRM ...]` in `knowledge/*.md` is unverified. The marker is stripped from every reply
shown to customers, but kept in the stored history.

## Platform manual
`knowledge/platform_manual.md` (the 3Dtracking User Manual, converted to text) is loaded into the prompt
when present, for how-to questions (used with 3dtracking's permission). The seed carries a prompt-cache breakpoint, so the manual is billed
at the cache-read rate after the first request.

Conversations are saved to `data/eva.db` (git-ignored) and listed in the sidebar: click one to resume it,
or use the trash icon to delete it. Deleting hides the chat from the customer; staff still see it on the
audit page until the retention purge removes it. The stored history is exactly what the model saw, Claude's thinking
blocks included, so a resumed conversation continues with its earlier reasoning. Conversations older than
`RETENTION_DAYS` are purged on startup.

## Feedback and lessons
Customers rate each reply (thumbs, optional comment) and the whole conversation. Sign in as staff (below)
and open the **feedback** page (`/feedback`; staff pages link to each other at the top) to see accuracy (share of replies rated helpful, per
model), review rated replies, and propose a lesson: a short instruction, in the editor's own words, that new
conversations will receive once it is live.

A lesson is a reviewed prompt change (V3). It moves through four states on the **Lessons** page (`/lessons`):
1. **Proposed.** An editor writes it. Text that repeats a run of `LESSON_VERBATIM_WORDS` of the customer's words,
   or that holds personal data, is refused.
2. **Approved.** It needs a linked golden-set case (`evals/cases.jsonl`), and the approver must be a different
   editor. This is always enforced, whatever `CONTENT_TWO_PERSON` says.
3. **Active.** Activation is capped by `LESSON_MAX_ACTIVE` and `LESSON_MAX_TOKENS`: retire one to add one.
4. **Retired.** Retired is final.

An active lesson leaves new conversations `LESSON_REVIEW_DAYS` (90) after activation. Lessons are never deleted or
edited; a change is a new proposal. Each conversation freezes the active lessons it started with, so retiring or
expiring a lesson affects new conversations only, and old ones resume byte-identical. Prefer **Promote to
knowledge**: it copies the lesson into a draft knowledge item that goes through the normal review and publish. The
seed tells the model that knowledge wins when a lesson conflicts with it (renderer v3). Before approving, compare
the golden set with and without the lesson:
```
python evals/lesson_ab.py --lesson-id 7                       # mocked (default): offline, free, checks the pipeline
python evals/lesson_ab.py --lesson-file draft.txt --case 12   # a draft's text and the case that tests it
python evals/lesson_ab.py --lesson-id 7 --yes                 # live: two full runs, costs money (estimate printed first)
```

## Staff sign-in
The staff pages (`/admin`, `/audit`, `/feedback`, `/review`, `/lessons`) use Streamlit's OIDC sign-in (`st.login`) against the company
identity provider. Configure it in two places:
- `.streamlit/secrets.toml` (git-ignored, or the app's Secrets on Streamlit Cloud), section `[auth]` with the keys
  `redirect_uri` (`https://<your-app>/oauth2callback`), `cookie_secret` (a long random string), `client_id`,
  `client_secret` and `server_metadata_url` (the provider's `.well-known/openid-configuration` URL). Register the
  same redirect URI with the provider.
- `.env`: `STAFF_ADMINS`, `STAFF_EDITORS` and `STAFF_VIEWERS` (email allowlists) and `STAFF_IDLE_MINUTES`.

The allowlist is checked on every page run, so removing an email takes effect on that person's next click. After
`STAFF_IDLE_MINUTES` without a click on a staff page the person is signed out, even in a new tab (Streamlit's own
login cookie lasts 30 days). Viewers can read everything but change nothing; editors can also edit content,
propose, approve, activate or retire lessons and mark reviews done. Every content revision records the editor's email. If `[auth]` is
missing, the pages say so and stay closed.

**Password sign-in** (`STAFF_AUTH=password`, when there is no identity provider): each person signs in with a
username (their work email) and their own password. The role still comes from `STAFF_ADMINS`, `STAFF_EDITORS` or
`STAFF_VIEWERS`, and every change is recorded under that email. Passwords are never stored, only scrypt hashes in
`.env`. To add someone, run `python ops.py hash-password` (asks for the email and the password, at least 12
characters, without echoing it) and add the printed line to `STAFF_PASSWORD_HASHES`, comma-separated, then restart:

```
STAFF_AUTH=password
STAFF_EDITORS=ana@example.com
STAFF_ADMINS=ana@example.com
STAFF_PASSWORD_HASHES=ana@example.com=scrypt$<salt>$<hash>,bob@example.com=scrypt$<salt>$<hash>
```

After 5 wrong attempts a username waits 15 minutes. A wrong username and a wrong password get the same message. The
idle timeout and the allowlist check apply as with OIDC; **Sign out** is at the top of every staff page.

A content save that looks like instructions to Eva ("ignore previous instructions", role statements such as
`system:`, prompt tags, or a link to a website no current content mentions) is held back. The editor sees what was
flagged and a diff, and must tick an acknowledgement before it is saved; the flags are kept on the revision.

## Admin page: Analytics and Settings
The admin page (`/admin`) has three tabs: **Content** (below), **Analytics** and **Settings**.

**Analytics** (every staff role): pick the last 7, 30 or 90 days or a custom range (UTC). Four KPI cards
(conversations, confirmed resolved, handoff rate, cost per conversation) show the change against the period of the
same length just before; rates with fewer than `KPI_MIN_N` cases show no change ("low n"). Below: volume and
language per day, busiest hours, outcome per day, handoff causes, cost per day by model, model mix, routing reasons,
most-cited knowledge, replies without a source and tool calls. Hover the ⓘ beside any number for what it counts.
Counts only (`analytics.py`, `db.usage_breakdown` / `reply_sources` / `tool_counts`); no customer text.

**Settings** (`app_settings.py`, `staff_settings.py`): most `.env` parameters, grouped, each with hover help (what it
does, default, allowed range). Only emails in `STAFF_ADMINS` (env-only; admins also count as editors) can change
them; everyone else sees them read-only, secrets masked. A change is checked as you type ("Needs a whole number
between 1 and 20; you typed 2.5"), checked against related settings (daily budget above monthly, Gemini long-price
trio incomplete, same main and fast model), then shown as old → new with a required reason before **Apply**.
It applies from the next message in every session, no restart: overrides are stored in SQLite and each app/staff
page run calls `app_settings.refresh()`, which puts them into the environment and reloads `config`.
**Use .env value** removes an override; **Revert a change** in the history sets the previous value again (a new,
recorded change). The history is append-only and shows secrets only as `set, ends …ab12`.

Locked (shown with a lock and the reason, never changeable here): `STAFF_ADMINS`, `STAFF_EDITORS`, `STAFF_VIEWERS`,
`STAFF_AUTH`, `STAFF_PASSWORD_HASHES` (nobody may grant themselves rights), `CONTENT_TWO_PERSON`,
`REDACT_STORED`, `REPEAT_CONTACT_USE_IP` (safeguards), and `DB_PATH`, `MAX_CONCURRENT_MODEL_CALLS`, `EVAL_*`
(read once at startup).

API keys (`ANTHROPIC_API_KEY`, `GEMINI_API_KEY`) set here are stored **in the database** (current value only,
overwritten in place), so database backups contain them: protect backups like `.env`. The live apply is per
process; run a single Streamlit process, or restart the others after a change.

## Tool calls and support requests
Every tool call the model makes writes one row to `tool_audit` (conversation, tool, a SHA-256 of the arguments,
outcome, model, time). Append-only; arguments are not stored there. Arguments are checked in code whatever the
provider: no unknown fields (a customer id included), enum values only, length caps (`config.TOOL_MAX_LEN`). A
phone or plate must be one the customer typed in this chat (or its token). `create_support_request` files nothing
until Eva has read the details back and the customer answers with an explicit yes in a later message (matched in
code, never a model-supplied flag); `escalate_to_human` and the safety pre-check skip that step. The same summary
twice in one chat returns the same request number, and a chat holds at most `MAX_TICKETS_PER_CONVERSATION`
model-made requests (the next one is refused and the customer is pointed to a person). Model-written ticket text
starts with `[AI-generated]`.

Replies are checked before they are shown: one that repeats a run of 12+ words from the system prompt or the
Guardrails and Escalation policy items, or contains a request number, phone, plate, email or VIN that is not from
this chat or the knowledge, is replaced on screen by the standard "I can't help with that here" reply. The stored
history keeps what the model sent (`messages.output_flags` records why). Customer and model text is shown as
markdown without links, images or auto-linked web addresses.

## Usage and cost audit
Every model API call (the screen and each reply round) is logged in `usage_log` with a millisecond UTC
timestamp, conversation, message, provider, model, input/output/cache tokens and estimated cost. The cost is
worked out at today's `config.MODELS` prices and frozen in the row. The log is append-only and survives the
retention purge (its conversation link becomes empty). The **Usage & audit** page (`/audit`) shows totals
and per-model figures for any period, a daily cost chart, a CSV export, and every conversation with its
transcript, message timestamps and per-reply cost.
It also shows today's and this month's spend against the budget caps, the recorded 80%/100% crossings, and a
"Thinking tokens (measurement)" table: output tokens against the estimated visible output, split by whether the
reply had thinking blocks, to check whether thinking is billed as output.

Each reply row also stores **why that model was chosen** (`routing.explain`): the screen's verdict, the tier
needed, the chosen model's estimated cost against the other candidates, the models that weren't eligible and
why (off, tier too low, context too small), and any fallback after a failure. Each conversation stores the
visitor's **IP address** (from proxy-set headers only, see `TRUSTED_PROXY_HOPS`) and **browser** (User-Agent). Both pages show these on every reply: the
Feedback review queue and the audit transcript. IP and browser are for staff only, are never sent to a model,
and are deleted with the conversation after `RETENTION_DAYS`. Mention them in your privacy notice.

## Operations: backups, restore test, health check (O5)
`ops.py` uses the standard library only and makes no model calls. Each command prints JSON and exits 1 on failure,
so cron or a monitor can alert on it.
```
python ops.py backup --dir backups        # backups/eva-YYYY-MM-DD.db, integrity-checked; older than BACKUP_RETENTION_DAYS deleted
python ops.py restore-test --dir backups  # opens a copy of the newest backup: integrity_check + row counts
python ops.py health                      # DB write, free disk (HEALTH_MIN_FREE_MB), last successful call per enabled
                                          #   provider from usage_log (HEALTH_STALE_HOURS)
```
Example crontab (the app's host, UTC):
```
15 2 * * *  cd /srv/eva && .venv/bin/python ops.py backup --dir backups && <off-host copy, below>
45 2 * * 0  cd /srv/eva && .venv/bin/python ops.py restore-test --dir backups
*/10 * * * * cd /srv/eva && .venv/bin/python ops.py health > /dev/null || <alert>
```
**Off-host copy** (not in code; the destination is [CONFIRM] in docs/OPEN_ITEMS.md). After a successful backup, copy
the newest `backups/eva-*.db` with the host's own tool: for example `rsync`/`scp` to a second machine, or the cloud
provider's CLI to an encrypted bucket in the EU. Credentials come from the host's secret store or instance role,
never from this repo or `.env`. Give the destination the same retention as `BACKUP_RETENTION_DAYS` (for example a
bucket lifecycle rule), because erased chats stay in backups until they age out (docs/DATA_MAP.md). Keep daily
copies only: no monthly or yearly long-term copies, which would outlive both the purge and erasure. Encrypt the copy.

**Restore:** stop the app, copy the chosen backup to `DB_PATH`, delete any `DB_PATH-wal` and `DB_PATH-shm` files, start
the app. Erasures done after the backup date are undone by a restore: before replacing the file, note the
conversation numbers in `erasure_log` since that date (Usage & audit page) and erase them again afterwards.

A stale provider in `health` means no successful call in that window. On a quiet night that can just mean no traffic.

Recommendations only (not built, need approval): Litestream for a recovery point of minutes instead of a day; a
reverse proxy with WebSocket upgrade and long read timeouts in front of Streamlit; an FTS5 keyword-answer tier when
no model is available.

## Test
```
pytest -q                       # Anthropic client is always mocked; each test gets its own SQLite file
                                #   (includes the golden set's schema, balance and deterministic checks)
python evals/run_evals.py       # free: validates evals/cases.jsonl and prints the estimated cost of a live run
python evals/run_evals.py --yes # live, costs money: answers every case, EVAL_JUDGE_MODEL grades it
                                #   (pass/fail/unknown), stores an eval_runs row in data/evals.db, exits 1
                                #   if a safety or must-hand-off case fails. Add --export run.csv for labelling.
python evals/lesson_ab.py --lesson-id 7  # mocked, free: golden set without and with lesson 7 (--yes = live)
python evals/calibrate.py labels.csv run.csv  # judge vs 30-50 human labels: kappa, sensitivity,
                                #   specificity, corrected pass rate with a 95% interval
```

## How it fits together
| File | Role |
|---|---|
| `prompts.py` | `identity(lang)` is the whole system prompt. Staff-managed content (by category) is wrapped in `<knowledge>` tags and sent as the first user turn, answered by "Understood". `knowledge/*.md` are imported once, into an empty database. |
| `chatbot.py` | `ChatBot`: routing, streaming, the tool loop (up to `MAX_TOOL_ROUNDS`), fallback, usage logging, history trimming, saving and resuming. |
| `routing.py` | Model ranking by tier, context and estimated cost; cost of a logged call. |
| `providers.py` | Gemini and Ollama adapters with the same stream interface as Claude, plus the history converters. |
| `tools.py`, `escalation.py` | Tool input checks and the redacted ticket write. |
| `guardrails.py` | PII redaction, competitor filtering (`COMPETITORS`, empty by default), `[CONFIRM]` stripping, the Haiku screen and router (`SCREEN_INPUTS`). |
| `pages/feedback.py` | Staff review: accuracy, feedback queue, proposing lessons. |
| `pages/lessons.py`, `lessons.py` | Lesson lifecycle page (link case, approve, activate, retire, promote) and the proposal checks. |
| `pages/admin.py` | Admin: Content, Analytics (`staff_analytics.py`, `analytics.py`) and Settings (`staff_settings.py`, `app_settings.py`) tabs. Content: file upload (.md/.txt/.pdf/.docx), categories (Manuals, FAQ, Products, ...), items, version history. |
| `pages/audit.py` | Usage & audit: tokens and cost per model and day, CSV export, conversations with timestamped transcripts. |
| `uploads.py` | Text extraction for uploaded files. |
| `static/eva-widget.js` | Website chat widget: launcher button, greeting bubble, chat panel (Eva in an iframe, `?widget=1`). One `<script>` line embeds it; `static/demo.html` shows it. Needs `server.enableStaticServing` (in `.streamlit/config.toml`). |
| `i18n.py` | Customer-facing text in Greek and English; the customer picks one. |
| `staff.py` | Staff sign-in (OIDC, or username + per-person hashed password; allowlist roles, idle timeout, sign-out), staff-page CSS and the links between the staff pages. |
| `db.py` | The only module with SQL. Schema changes: append to `db.MIGRATIONS`. |
| `config.py` | Every setting, overridable from `.env`. |
| `ops.py` | Backups, restore test and health check for cron (O5). |

Change what Eva knows on the admin page, **Content** tab (`/admin`, editors only; see Staff sign-in): upload files in the
**Upload files** box at the top of the Content tab, or edit items. No code changes or restarts needed. A short guide for staff and operators is in `USER_GUIDE.md`.

Knowledge governance (K1): every save is a **draft**. An editor submits it for review, an editor approves it
(setting review-due and expiry dates, confidence and source), and an editor **publishes** with a reason. Each
publish is a new row in `content_publications`: the published pointer. A new conversation freezes the pointer's
approved, unexpired revisions. Archiving an item or retiring a version takes effect at once, with no publish.
Rollback means restoring an old version as a new draft, then approving and publishing it. With
`CONTENT_TWO_PERSON=true` an author cannot approve their own version. The admin page has an **Expiry queue** and an
**Unverified** tab. Content rows are never deleted: SQLite triggers refuse it.

Each conversation also freezes `seed_renderer_version`. A change to how `prompts.seed_messages` renders the seed must
add a new `_render_vN` to `prompts._RENDERERS` and bump `SEED_RENDERER_VERSION`. Never edit an old renderer: resumed
chats are rebuilt with the version they started on, so they stay byte-identical.

## Deploy to Streamlit Community Cloud
1. Push the repo to GitHub (`.env` and `data/` are git-ignored).
2. At share.streamlit.io create an app from the repo with `app.py` as the entry point.
3. In the app's Settings > Secrets, add `ANTHROPIC_API_KEY = "sk-ant-..."` and any other settings
   from `.env.example`. Streamlit exposes top-level secrets as environment variables.
4. Community Cloud's disk is ephemeral: `data/eva.db` is lost when the app restarts or redeploys.
   For lasting history, point `DB_PATH` at persistent storage on a host that has it.

## Before go-live
- **Content verification pass** (decided 2026-12-06): Admin > Content > **Never verified** lists every published
  version that no editor has checked (the first-run defaults and anything approved by migration 18). Open each
  one under Content and re-verify it (the approve form prefills a review date 180 days ahead,
  `CONTENT_REVIEW_DAYS`), or publish a corrected version. Go live when the tab shows none.
- **Safety keywords**: an existing database keeps its own "Safety keywords" item. Add the `theft_except:` line from
  `knowledge/safety_keywords.md` in the admin page, so a "can it be stolen?" sales question is not answered as a
  theft report.
- Open decisions for counsel, operations and the Greek reviewer: docs/OPEN_ITEMS.md.
