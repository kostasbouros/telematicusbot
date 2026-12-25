# MatiX: Greek/English support assistant for a vehicle telematics company (more languages from the staff UI)

A customer-support chatbot built on the architecture in Anthropic's "Customer support agent" guide, plus
streaming. Claude by default, with optional Gemini and local Ollama models, routed per message by cost.
Python 3.14+, Streamlit, the Anthropic SDK (plus `google-genai` and `ollama`). Two processes: the Eva data API
(`eva_api/`, the only process with database access; SQLite by default, PostgreSQL optional) and the Streamlit app (chat
and staff portal), which reaches its data only through the API and refuses to start with database settings.

## Setup
1. Get API access in the Claude Console: `ant auth login` (browser sign-in), or create an API key and
   put it in `.env.app` as `ANTHROPIC_API_KEY`, or paste it later in Admin > Settings > Providers (the portal value wins).
   A Claude subscription does not pay for the app's API calls.
2. Create the environment:
   ```
   py -m venv .venv            # Windows; python3 -m venv .venv elsewhere
   .venv\Scripts\activate      # source .venv/bin/activate elsewhere
   pip install -r requirements.txt
   copy .env.api.example .env.api   # cp on macOS/Linux: the data API's settings (database, token hashes)
   copy .env.app.example .env.app   # the app's settings (API URL and tokens, provider keys); paste keys yourself
   ```
   The app and the API need **separate** files: the app refuses to start when its environment holds `DB_PATH`
   (naming a file with data) or any `DATABASE_*URL`. `EVA_ENV_FILE` tells each process which file to read.
   `.env.example` remains the full list of settings; put each one in the file of the process that uses it.
   Dependencies (`requirements.txt`, minimums) include Streamlit, Anthropic, Google GenAI, Ollama, FastAPI,
   httpx/Uvicorn/Pydantic for the data API, psycopg for PostgreSQL, Authlib, Pillow, PDF/Word readers, and pytest.
   `.env.example` lists most settings but not all; the admin **Settings** tab and the configuration reference below cover every one.

## Run
Mint the two service tokens once: `python -m eva_api.mint_token`, run twice. Put each raw token in `.env.app`
(`EVA_API_TOKEN`, `EVA_API_ADMIN_TOKEN`) and each sha256 in `.env.api` (`EVA_API_CHAT_TOKEN_SHA256`,
`EVA_API_ADMIN_TOKEN_SHA256`). Then start two terminals, API first:
```
EVA_ENV_FILE=.env.api python -m uvicorn eva_api.app:create_app --factory --host 127.0.0.1 --port 8000 --workers 1
EVA_ENV_FILE=.env.app streamlit run app.py
```
PowerShell: `$env:EVA_ENV_FILE=".env.api"` before the first command, and `$env:EVA_ENV_FILE=".env.app"` before the
second. Or use Docker Compose: `docker compose up -d --build` (docs/api/RUNBOOK.md section 1).
Try: "My tracker on IKX-1234 stopped updating, call me on 6912345678 after 5pm" or the same in Greek.
MatiX replies in the customer's language.

Each message goes through a Haiku screen that blocks jailbreaks and rates the turn simple or complex
(faults, alerts, installs, cancellations, complaints, handoffs). The cost router then picks the model.
A question about where someone else's vehicle or person is (not on the customer's account) gets a fixed
reply instead (i18n `third_party`): MatiX can't share it, only the account holder sees it, police on 100.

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
low/medium). Setting `EFFORT` overrides the per-tier effort for every model. Thinking stays adaptive.

Known Claude prices (USD per million tokens, input / output / cache read; `PRICE_VERSION` 2026-12-06.2 is frozen
into every logged call):

| Model | In / out | Cache read |
|---|---|---|
| claude-haiku-5-5 | $0.10 / $0.50 (above 100K prompt tokens: $0.50 / $2.50) | $0.01 |
| claude-sonnet-5-5 | $2 / $10 | $0.10 |
| claude-opus-5-5 (default `EVAL_JUDGE_MODEL`) | $4 / $20 | $0.20 |
| claude-sonnet-5 | $2 / $10 | $0.20 |
| claude-sonnet-4-6 | $3 / $15 | $0.30 |
| claude-haiku-4-5 | $1 / $5 | $0.10 |

Gemini defaults to $0.30 in / $2.50 out (cache read is input/10), 1M context; it stays off until
`GEMINI_PAID_TIER_CONFIRMED=true`. `GEMINI_API_KEY` enables it (`GOOGLE_API_KEY` is not read). `config._LIFECYCLE`
holds model retirement dates; `routing.retirement_warnings` warns `RETIREMENT_WARNING_DAYS` (90) ahead.

## Budgets and abuse limits (O3)
Checked before any model call, after the safety keywords (`ChatBot.gate`):
- **Rate limits**: token buckets per browser session and per client IP (`RATE_*`), in SQLite. A refused message
  gets "please wait a minute" and is not stored. The IP comes only from proxy-set headers: set
  `TRUSTED_PROXY_HOPS` to the number of proxies in front of Streamlit (0 = ignore `X-Forwarded-For`).
- **Global caps**: `DAILY_BUDGET_USD` and `MONTHLY_BUDGET_USD`, summed from `usage_log` (UTC day, calendar
  month). Set them below the provider console limit. At 80% one alert per period (a `budget_alerts` row, a
  `budget_alert` log line, and banners on the audit and admin pages). At 100% MatiX is in **degraded mode**: no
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

## Reliability (O2)
Every model attempt, failed ones too, is a `usage_log` row with `turn_id`, `attempt_no`, status and error kind.
- **Retries**: up to `MAX_ATTEMPTS_PER_MODEL` (3) per model, jittered backoff from `BACKOFF_BASE_S` (0.5s) to
  `BACKOFF_CAP_S` (4s), and no new attempt after `TURN_DEADLINE_S` (25s).
- **Circuit breaker** per provider and model: `BREAKER_FAILURES` (5) failures within `BREAKER_WINDOW_S` (60s)
  skip that model for `BREAKER_COOLDOWN_S` (45s).
- **Billing stop**: an HTTP 402, a `billing_error`, an Anthropic spend-limit error, or a code in `SPEND_CAP_CODES`
  disables that provider for `PROVIDER_DISABLE_S` (3600s).
- **Concurrency**: `MAX_CONCURRENT_MODEL_CALLS` (6, per process, locked).
- **Partial replies** are stored with a status; the customer gets a **Retry** button. When nobody can answer, a
  static fallback reply is used and counted as a fallback in the KPIs.
The audit page has a per-model **Reliability** table built from these rows.

Gemini and Ollama see the same system prompt, knowledge seed and tools. History is stored as Claude content
blocks and converted for each provider (`providers.py`), so a conversation can move between providers. They
don't get Claude's thinking blocks or prompt cache, and the API drops (without billing) earlier Claude
thinking when a later Claude turn follows another model. A local model must support tool calling, and its
Greek is weaker: keep it on tier 1.

Plates, phone numbers, VINs, emails and card numbers typed in chat are redacted before the model sees them
(`REDACT_STORED`). Phones and plates get numbered tokens
(`[PHONE_1]`, `[PLATE_1]`); the real values are kept in the browser session only, never stored in the
conversation or sent to the model. The model passes the tokens into the tools, which put the real phone and
plate into the ticket (every other ticket field stays redacted) so staff can call back. MatiX's replies and the
request banner show the customer their real details. After an app restart the session values are gone: if
MatiX then needs an earlier phone or plate, the tool asks the customer to type it again.
Staff see the requests on the feedback page, under "Support requests".

Greek, Greeklish (Greek in Latin letters) and mixed-language messages are handled (C5). Plate matching ignores
punctuation and treats Greek and Latin lookalike letters as equal. Other redaction tokens are numbered too
(`[NAME_n]`, `[DEVICE_ID_n]`).

## Customer chat
- Language: MatiX answers in the language of the customer's latest message (Greek, Greeklish and English are told apart in
  code; a short "ok", a number or a plate keeps the previous language). A choice the customer makes wins and sticks: the
  toggle (Greek, English, plus any language staff switched on on the Translations page), or asking in words, for example
  "answer in Greek please". `?lang=<code>` is such a choice on the first visit; `?widget=1` is the
  embedded-widget layout. A notice tells the customer they are talking to an AI (S1).
- Accessibility (C05, WCAG 2.1 AA; audit in `docs/accessibility-audit.md`): `<html lang>` follows the toggle,
  screen readers hear "MatiX replied" when a reply arrives (fixed i18n text in a `role="status"` region, never the
  model's words), icon-only buttons have names, form fields have 3:1 borders, and the phone field says it is required.
- Sidebar lists only this browser session's chats; new chat and per-chat delete (soft delete). With
  `REMEMBER_DEVICE` on (not in the widget), an opt-in "Remember my chats on this device" box also lists the chats
  this device began (audit F12); a chat reopened by a `?chat=` link is never linked to a device.
- Thumbs and an optional comment on each reply; **End chat** asks "was this solved?" and stores an outcome
  (for example `confirmed_resolved`, `escalated`) and a rating.
- **Talk to a person** button and form (phone validated) open a ticket with a handoff reason
  (`customer_button`, `customer_form`, `ai_unavailable`, or a safety category).
- **Image upload (C08, off by default)**: with `IMAGE_UPLOADS=true` (Admin > Settings) the customer may attach one
  image per message, `IMAGE_TYPES` (png,jpeg) up to `IMAGE_MAX_BYTES` (2 MB). `guardrails.clean_image` reads the
  type from the file itself, refuses pixel bombs, scales the image down to 1568 px and re-encodes it with Pillow,
  so EXIF/GPS and other metadata are dropped. It is stored as an Anthropic `image` block in the message (no
  migration) and is removed by the retention purge and erasure together with the chat. **Images are not
  redacted**: a notice asks for error screenshots only, with no faces, plates or documents ([COUNSEL]). Only
  vision models answer a turn with an image (`vision` in `config.MODELS`; local Ollama has none). Gemini gets
  the image inline, while Ollama sees `[image]` in later turns. The customer and exports see only a marker;
  staff open the image with **Show image** in a transcript. The safety pre-check, the Haiku screen and PII
  redaction read the text only, and a screened or refused turn is stored without its image.

## Safety pre-check (C1)
Before any model call, code checks the message against the "Safety keywords" content (`knowledge/safety_keywords.md`
by default). A match sends a canned reply and opens a ticket with no model call. The `theft_except:` line exempts
sales questions ("can it be stolen?"). Rate limits and budgets are checked right after.
The safety keywords and the code handoff triggers (talk to a person, billing dispute, cancellation or refund,
`guardrails._HANDOFF`) cover Greek with or without accents and common Greeklish spellings (C03). Native review
of all Greek wording and keywords: docs/greek-review.md.

## Grounding and citations (C3, K2-K4)
- MatiX may not invent prices or timelines. Replies end with `[sources: r12]`; the ids go to `messages.source_ids`
  and the marker is hidden from display only. A reply with no source goes to the "Unsupported figures" queue on the
  feedback page; figures the customer typed themselves are marked `echoed:`.
- `KNOWLEDGE_WARN_TOKENS` (60000) makes the admin page warn when the knowledge block grows too large.

## Tools
- `create_support_request(request_type, plate, summary, contact_name, contact_phone, preferred_contact_time,
  language, urgency)`: refused without a phone, and without a plate for vehicle-specific types (an install
  may give a VIN in the summary instead). Returns the request number, a random reference such as `REQ-7K3F9Q` (audit F13; requests from before migration 28 keep their old number), shown in a banner.
- `escalate_to_human(reason, summary, urgency, contact_phone)`: urgent handoff, same ticket table.

Details (`config.py`, `tools.py`): `request_type` is one of 16 values (`login_help`, `account_change`, `driver_id`,
`false_alert`, `battery`, `no_communication`, `device_fault`, `install`, `deinstall`, `cancellation_or_transfer`,
`billing`, `new_service`, `report`, `how_to`, `platform_error`, `other`). A plate is required for `driver_id`,
`false_alert`, `battery`, `no_communication`, `device_fault`, `install`, `deinstall` and
`cancellation_or_transfer`. Schemas are `strict`. Length caps: summary 500, reason 300, contact name 100,
preferred time 100, phone 40, plate 20, anything else 100. The customer's "yes" is a code match (`tools.is_yes`)
on Greek, English and Greeklish words, in messages of 80 characters or fewer.

Anything marked `[CONFIRM ...]` in `knowledge/*.md` is unverified. The marker is stripped from every reply
shown to customers, but kept in the stored history. On the admin page, **Unverified [CONFIRM] items** chooses
what the model sees: `exclude` (default) removes each `[CONFIRM: ...]` note and keeps the rest of the line (renderer
v4, new conversations only); a bare `[CONFIRM]` line or a marked table row is still left out whole. `mark` keeps them.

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
The staff pages (`/admin`, `/audit`, `/feedback`, `/review`, `/lessons`, `/inbox`, `/translations`) use Streamlit's OIDC sign-in (`st.login`) against the company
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

**Access (users, roles, groups, ACL templates).** Administrators manage who may sign in on **Access** (admin-only link in
the staff menu), with no restart. A *role* has a tier (admin, editor, viewer or translator: the staff role every page
checks) and ACL templates (named sets of `resource:action` permissions, e.g. `content:write`). A *group* hands roles to
its members. Nothing is deleted: users are disabled, roles, groups and templates archived, and the Audit tab lists every
change. Until the first staff user exists, the `STAFF_*` lists decide as before. To switch over, open **Access > Users >
Import users from the environment lists** (the same as `POST /v1/rbac/seed`); from then on the database decides.
`STAFF_ADMINS` always stay administrators and are managed in the environment only, so a bad edit cannot lock everyone
out. You cannot change your own roles or group membership, and the last administrator cannot be removed.

```
# Add a viewer through the staff API (admin token; the person is then given a role on the Access page)
curl -X POST "$EVA_API_URL/v1/rbac/users" -H "Authorization: Bearer $EVA_API_ADMIN_TOKEN" \
     -H "X-Eva-Actor: ana@example.com" -H "Idempotency-Key: add-bob-0001" \
     -H "Content-Type: application/json" -d '{"email": "bob@example.com", "display_name": "Bob"}'
```

In password mode a database user still needs a hash in `STAFF_PASSWORD_HASHES`. Permissions are enforced on the Access page
and its routes today; the other pages still check the tier.

A browser refresh keeps you signed in (decided 2026-12-17): signing in puts a random token in a browser cookie
(`eva_staff_session`, `SameSite=Strict`, `Secure` on https) and the database keeps only its SHA-256 and your email
(`staff_sessions`, never the token). A refresh or a new tab resumes from the cookie and lands on the same page, as long
as you were active within `STAFF_IDLE_MINUTES` (hard cap 30 days) and are still on an allowlist. **Sign out** deletes
the stored token and the cookie. The cookie is set by a small script, so it is not `HttpOnly`; a stolen cookie is
worth no more than a signed-in browser tab and stops working at the idle timeout.

A content save that looks like instructions to MatiX ("ignore previous instructions", role statements such as
`system:`, prompt tags, or a link to a website no current content mentions) is held back. The editor sees what was
flagged and a diff, and must tick an acknowledgement before it is saved; the flags are kept on the revision.

## Translations page (customer screen languages)
The customer screen's texts live in the database; `i18n.py` holds only the first-run defaults (English and Greek,
seeded as approved). A key added to `i18n.TEXT["en"]` registers itself on the next start and appears on `/translations`.

- **Roles** (`.env`, locked): `STAFF_TRANSLATORS` open only the Translations page. They save lines (as *pending*) and
  send their own lines for review. `STAFF_TRANSLATION_ADMINS` (and `STAFF_ADMINS`) can also approve lines, send them
  back, edit the English base text, add languages and switch them on or off. Admins may approve their own lines.
  Translating follows the `translations:write` permission, whatever the tier: editors have it by default, viewers do not, and a role
  made on the Access page can grant or withhold it. Approving and managing languages stay on the `STAFF_TRANSLATION_ADMINS` list.
- **Statuses:** pending → under review → approved. Customers see only the newest *approved* version of each line;
  any line without one shows in English. Approved versions are final (history is append-only): to correct one,
  save a new version. Filter by status, by *outdated* (English changed after the translation was approved) or by text.
- **Placeholders** such as `{id}` or `{mb}` must stay exactly as in English, or the save is refused.
- **New language:** add its code (`de`), its own name (`Deutsch`) and its English name (`German`). It starts off.
  Switching it on adds it to the customer's language picker, and **MatiX replies in it** ("Always reply in German
  only…"). First add the language's words to the *Safety keywords* content item: no evals cover it.
- **Pre-translate (Google Cloud Translation):** set `GOOGLE_TRANSLATE_API_KEY` (in `.env.app` or Admin > Settings > Translations) to a
  key from a Google Cloud project with the Cloud Translation API enabled (Basic/v2; the first 500,000 characters a
  month are free). Without a key the button is hidden. A translation admin can machine-translate the missing or
  outdated lines in the current filter. The results are saved as *under review*, never approved, and lines that lost a
  placeholder, an emoji or the names MatiX / Telematix are left for a person. Only the English screen texts are sent.
- **Guided setup:** `bash scripts/setup_translations.sh` walks through the Google Cloud key (saved to `.env.app`), the translator and
  translation-admin lists (saved to `.env.app` and `.env.api`), the restart and the first new language. Create both env files first;
  re-running keeps the values already saved. It never prints the key.

## Admin page: Analytics, Errors and Settings
The admin page (`/admin`) has four sections: **Content** (below), **Analytics**, **Errors** and **Settings**.

**Analytics** (every staff role): pick the last 7, 30 or 90 days or a custom range (UTC). Four KPI cards
(conversations, confirmed resolved, handoff rate, cost per conversation) show the change against the period of the
same length just before; rates with fewer than `KPI_MIN_N` cases show no change ("low n"). Below: volume and
language per day, busiest hours, outcome per day, handoff causes, cost per day by model, model mix, routing reasons,
most-cited knowledge, replies without a source and tool calls. Hover the ⓘ beside any number for what it counts.
Counts only (`analytics.py`, `db.usage_breakdown` / `reply_sources` / `tool_counts`); no customer text.

**Errors** (`staff_errors.py`, `errorlog.py`; every staff role reads, editors acknowledge): critical and functional
failures only, never informational events. Filter by period (up to 90 days), severity, source (chat, API, model,
tools, handoff email, data) and open/acknowledged. A row is a fixed code, class names, a conversation number and a
request id: no customer text, error message or traceback. To record a new failure, log it at `ERROR` (or
`CRITICAL` for service-level) with `extra={"error_code": "snake_case_code", "source": "tool"}`; warnings are not
recorded. Identical failures are stored once a minute; rows are deleted after `RETENTION_DAYS`.

**Settings** (`app_settings.py`, `staff_settings.py`): most `.env` parameters, grouped, each with hover help (what it
does, default, allowed range). Only emails in `STAFF_ADMINS` (env-only; admins also count as editors) can change
them; everyone else sees them read-only, secrets masked. A change is checked as you type ("Needs a whole number
between 1 and 20; you typed 2.5"), checked against related settings (daily budget above monthly, Gemini long-price
trio incomplete, same main and fast model), then shown as old → new with a required reason before **Apply**.
It applies from the next message in every session, no restart: overrides are stored in SQLite and each app/staff
page run calls `app_settings.refresh()`, which puts them into the environment and reloads `config`.
**Use .env value** removes an override; **Review revert** on a clicked history row sets the previous value again (a new,
recorded change). The history is append-only and shows secrets only as `set, ends …ab12`.

Locked (shown with a lock and the reason, never changeable here): `STAFF_ADMINS`, `STAFF_EDITORS`, `STAFF_VIEWERS`,
`STAFF_TRANSLATORS`, `STAFF_TRANSLATION_ADMINS`, `STAFF_AUTH`, `STAFF_PASSWORD_HASHES` (nobody may grant themselves rights), `CONTENT_TWO_PERSON`,
`REDACT_STORED`, `REPEAT_CONTACT_USE_IP` (safeguards), and `DB_PATH`, `MAX_CONCURRENT_MODEL_CALLS`, `EVAL_*`
(read once at startup).

Provider API keys (`ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `GOOGLE_TRANSLATE_API_KEY`) and `SMTP_PASSWORD` can be set
in `.env.app` or by an admin in Admin > Settings (decided 2026-12-15): a key saved in Admin > Settings wins; Reset goes back to `.env`; stored in plain text in the database (anyone
with database or backup access can read them), shown only masked and never written to the settings history. A change
applies within seconds, without a restart.

The Content section has a status line and the Publish box (prefilled reason) at the top, then inner tabs: Work queue (filters: Needs action, My drafts, Awaiting review, Ready to publish, Expiring, Unverified, Never verified; bulk submit/approve with defaults), Content and Categories. Settings changes are staged and applied together with one reason.

## Weekly review and KPIs (V2)
The **Weekly review** page (`/review`, `pages/review.py`, `kpi.py`) shows a stratified weekly sample of chats plus
`REVIEW_RANDOM_SAMPLE` (12) random ones. Editors record a finding per chat (tag, severity, disposition); other
roles read only. The KPI dashboard counts outcomes, handoffs, fallbacks and repeat contacts. Related settings:
`ABANDON_AFTER_HOURS` (24, idle chats with no outcome count as abandoned), `REPEAT_CONTACT_DAYS` (7),
`REPEAT_CONTACT_USE_IP` (false, locked), `KPI_MIN_N` (10, smaller samples show "low n").

**Judge scores (A07, optional).** `python evals/score_conversations.py` scores every closed chat (ended with End
chat, not deleted by the customer) with `EVAL_JUDGE_MODEL`, through `ChatBot.judge`, using the golden set's
pass/fail/unknown rubric over the whole transcript. Without `--yes` it only prints the count and estimated cost;
`--yes` scores until `SCORING_MONTHLY_BUDGET_USD` (default 20, 0 = off; not counted in `MONTHLY_BUDGET_USD`)
would be passed. The judge sees only the chosen language and the stored, redacted text (no hidden turns, IP or
browser). Verdicts go to the append-only `conversation_scores` table (migration 23; no free text). The human
`reviews` table is never touched. Each chat is scored once per rubric. A failed API call stores nothing and is
retried on the next run. `--export labels.csv run.csv` writes the input for `evals/calibrate.py`, comparing the
judge with editors' current findings (a failure tag = fail). The **Judge scores** tab on `/review` shows the
counts and this month's spend.

## Tool calls and support requests
Every tool call the model makes writes one row to `tool_audit` (conversation, tool, a SHA-256 of the arguments,
outcome, model, time). Append-only; arguments are not stored there. Arguments are checked in code whatever the
provider: no unknown fields (a customer id included), enum values only, length caps (`config.TOOL_MAX_LEN`). A
phone or plate must be one the customer typed in this chat (or its token). `create_support_request` files nothing
until MatiX has read the details back and the customer answers with an explicit yes in a later message (matched in
code, never a model-supplied flag); `escalate_to_human` and the safety pre-check skip that step. The same summary
twice in one chat returns the same request number, and a chat holds at most `MAX_TICKETS_PER_CONVERSATION`
model-made requests (the next one is refused and the customer is pointed to a person). Model-written ticket text
starts with `[AI-generated]`.

Replies are checked before they are shown: one that repeats a run of 12+ words from the system prompt or the
Guardrails and Escalation policy items, or contains a request number, phone, plate, email or VIN that is not from
this chat or the knowledge, is replaced on screen by the standard "I can't help with that here" reply. The stored
history keeps what the model sent (`messages.output_flags` records why). Customer and model text is shown as
markdown without links, images or auto-linked web addresses.

## Live takeover and staff inbox (C02, A05)
The **Inbox** page (`/inbox`, `pages/inbox.py`, editors only) lists open handoffs. These are chats with a request
that have not been handed back since. The most urgent are listed first (urgent, high, medium, low), then the oldest,
and each row shows who holds the chat.

An editor opens a chat, reads the stored (redacted) transcript and clicks **Pick up**. While they hold the chat:
- MatiX does not answer it. The customer's messages are stored redacted, with no model call.
- Nobody else can pick it up.
- The editor's replies appear in the customer's chat with a person icon and the label "Support colleague".

**Hand back to MatiX** gives the chat back. MatiX then sees the colleague's replies as earlier assistant turns.

A holder with no pickup or reply for `STAFF_IDLE_MINUTES` releases the chat by itself. No reply is possible after
sign-out, idle timeout or hand-back: `db.staff_reply` checks the holder.

Staff text is redacted (phones, plates and names become `[PHONE]` and similar), so staff should not type personal data.

Every pickup, reply and hand-back is a row in the append-only `takeover_events` table (actor, action, time; a purge only
clears `conversation_id`). A staff reply is a `messages` row (`role='assistant'`) with `staff_actor` set. It is kept
and purged with the chat.

`LIVE_CHAT_HOURS` (for example `1-5 09:00-17:00`, ISO weekdays, server time; empty = off) decides two things for the
customer:
- Inside those hours, the request banner says a colleague can join, and the chat checks for staff replies every 5 seconds (`st.fragment`).
- Outside them, only the callback is offered.
- Privacy requests: when a customer asks to see or delete their data, MatiX files a `privacy_request` and says only that identity is
  checked first and the answer comes within a month; it never says whether data exists. Set `PRIVACY_NOTIFY_EMAILS` (Admin >
  Settings > Notifications) to the privacy mailbox; staff see these on Feedback > Privacy requests with a due date. They are not
  sent to Zoho Desk.
- Contact details once: if MatiX already has the customer's phone (and name) from a request in this chat, a second request for
  another vehicle reuses them instead of asking again. A short privacy notice sits under the AI notice, so the customer reads how
  the phone number is used before any form or question asks for it (Admin > Translations can edit it per language).
- One fault, one request: when the customer adds a question or a plate to a request MatiX already filed in this chat, it adds it to
  that request (`update_request`) and staff get an "update to a request" email. A different plate is a new request. The Support
  requests table shows the notes at the end of the summary, each with its time.
- Either way MatiX only promises a callback: after a request is filed it says a colleague will call back, with no time and no
  "I'm connecting you". If staff approved a `Business hours` line in Admin > Content (`EN:` / `EL:` lines), it adds it,
  for example `EN: Monday–Friday 09:00–17:00`. Without that line it gives no hours.

Editors can always pick up a chat. There are no notifications: staff watch the Inbox.

### Reply suggestions

While you hold a chat, a **Suggested replies** box above the reply field offers pre-set answers for the chat's topic
(its request type) and language: first the **template library** (editors add and archive templates right there; the
first run ships about a dozen per language, Greek wording to be confirmed), then **How colleagues replied to similar
chats**: earlier staff replies on the same topic and language, identical texts merged with a use count and no author.
**Use** only puts the text in the reply box. Edit it and press **Send**: nothing is sent by itself and no model is
involved. **Save as template** turns a good past reply into a library template. Templates are never edited or deleted
(archive one and add a new one); their text is redacted like any staff reply.

### Saved table layouts

Every staff table (Translations, Audit, Admin, Inbox, ...) remembers **your** column widths, column order, hidden columns
and sort. Drag a column edge, move a header or click it to sort: the next visit, from any browser, opens the table the
same way. Under each table, **Reset layout** returns that table to the default. Layouts are per person and per table;
only column ids and numbers are stored (never cell text), in `grid_layouts` (migration 35). Developers: use
`staff_grid.grid("page.table", rows)` instead of `st.dataframe`; the id must stay the same for the same table.

**Click a row to open it.** Where a table lists things you can open (Inbox, Audit conversations, Weekly review, Translations,
Access, Settings history), click a row, or focus it and press Space: its details open below and the row stays highlighted.
In the Inbox the **Pick up** cell opens the chat and takes it. On Admin > Errors, tick the rows to acknowledge. Developers:

```python
opened = staff_grid.pick("page.table", rows, keys)    # the clicked record's key, or None; keys has one entry per row
ticked = staff_grid.tick("page.table", rows, keys)    # tick boxes; any change of the rows clears them
wanted = staff_grid.take_action("page.table")         # a clicked button cell, once (see pages/inbox.py)
```

Migration 25 adds `messages.staff_actor` and `takeover_events`.

## Usage and cost audit
Every model API call (the screen and each reply round) is logged in `usage_log` with a millisecond UTC
timestamp, conversation, message, provider, model, input/output/cache tokens and estimated cost. The cost is
worked out at today's `config.MODELS` prices and frozen in the row. The log is append-only and survives the
retention purge (its conversation link becomes empty). The **Usage & audit** page (`/audit`) shows totals
and per-model figures for any period, a daily cost chart, a CSV export, and every conversation with its
transcript, message timestamps and per-reply cost.
It also shows today's and this month's spend against the budget caps, the recorded 80%/100% crossings, and a
"Thinking tokens (measurement)" table: output tokens against the estimated visible output, split by whether the
reply had thinking blocks, to check whether thinking is billed as output. It also has the per-model
**Reliability** table (O2) and an **Erasure request (DSAR)** section: editors export a person's data as JSON and
hard-erase it; each erasure is recorded in `erasure_log` (see docs/DATA_MAP.md).

Each reply row also stores **why that model was chosen** (`routing.explain`): the screen's verdict, the tier
needed, the chosen model's estimated cost against the other candidates, the models that weren't eligible and
why (off, tier too low, context too small), and any fallback after a failure. Each conversation stores the
visitor's **IP address** (from proxy-set headers only, see `TRUSTED_PROXY_HOPS`) and **browser** (User-Agent). Both pages show these on every reply: the
Feedback review queue and the audit transcript. IP and browser are for staff only, are never sent to a model,
and are deleted with the conversation after `RETENTION_DAYS`. Mention them in your privacy notice.

## Export page (data to CSV or Excel)

Open **Export** in the staff navigation (editors only: the files hold real phone, plate, name, visitor IP and chat text).

1. Tick the data: **Content** (every revision saved in the window, plus what is published now), **Statistics (usage and cost)**
   (one row per model call), **Feedback and ratings** (reply ratings, chat ratings, privacy requests), **Conversations and
   tickets** (chats, messages, support tickets, tool calls, errors).
2. Set the window, From and To, each a date and a time in Athens time. From is included, To is not.
3. Pick **Excel (.xlsx)** (one workbook, one sheet per table) or **CSV** (one file, or one zip of CSV files when several
   tables are ticked), press **Prepare export**, then **Download**.

Example: Statistics for 1 Dec 00:00 to 8 Dec 00:00 as CSV downloads `eva-export-2026-12-01_2026-12-08.csv`.

- Times inside the files are UTC, as stored (Athens is UTC+2 in winter, UTC+3 in summer).
- A table over 100,000 rows in the window refuses the export: narrow the dates.
- A cell that starts with `=`, `+`, `-` or `@` gets a leading `'` so a spreadsheet never runs it as a formula.
- Every export writes one append-only `export_events` row (who, datasets, window, row counts, never the rows).
- API: `POST /v1/export-datasets` (editor scope; the person is the signed-in caller). Decision: `docs/decisions/0003-data-export.md`.

## Operations: backups, restore test, health check (O5)
`ops.py` uses the standard library only and makes no model calls. Each command prints JSON and exits 1 on failure,
so cron or a monitor can alert on it.
```
python ops.py backup --dir backups        # backups/eva-YYYY-MM-DD.db (UTC date), integrity-checked; older than BACKUP_RETENTION_DAYS deleted
python ops.py restore-test --dir backups  # opens a copy of the newest backup: integrity_check + row counts
python ops.py health                      # DB write, free disk (HEALTH_MIN_FREE_MB), last successful call per enabled
                                          #   provider from usage_log (HEALTH_STALE_HOURS)
python ops.py migrate                     # apply pending schema migrations; on PostgreSQL runs as DATABASE_MIGRATOR_URL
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

### Operations on PostgreSQL (`DATABASE_URL` set)
The same three commands work on PostgreSQL; with `DATABASE_URL` empty nothing above changes.
```
python ops.py backup --dir backups        # pg_dump -Fc as eva_backup -> backups/eva-YYYY-MM-DD.dump (UTC date; + .dump.counts.json)
python ops.py restore-test --dir backups  # restore the newest dump into a throw-away database, amcheck, compare counts
python ops.py health --dir backups        # adds schema version, connections, replicas, log flags, newest backup age
```
- **backup** runs `pg_dump` in a snapshot (the row counts of every table are taken in the same snapshot and kept in
  the `.counts.json` file beside the dump), then `pg_restore --list` must read it and list data for every table.
  Old dumps are pruned after `BACKUP_RETENTION_DAYS`, like the SQLite files.
- **restore-test** creates `eva_restore_<random>` with `DATABASE_ADMIN_URL`, restores the dump (`--no-owner
  --no-privileges --exit-on-error`), runs `amcheck` on every btree index where the extension is available, compares
  every table's row count with the `.counts.json` file, and always drops the throw-away database. The JSON includes
  `elapsed_s`. Run it weekly; it is the proof that a backup can be restored (drill reports: docs/postgres/DRILLS.md).
- **health** also fails when the database schema differs from the code, connections exceed 80% of `max_connections`,
  a replica lags more than 60 s, or the newest `.dump` is older than `BACKUP_MAX_AGE_HOURS` (36). The server log flags
  of docs/postgres/DESIGN.md 8.2 are reported always and fail the check when `ENVIRONMENT=production`. The disk check
  looks at the backup folder.
- **Roles and settings** (all secrets come from the environment or the secret store, never from the Settings page):
  `DATABASE_URL` (eva_app, the only role the app uses), `DATABASE_BACKUP_URL` (eva_backup: `GRANT pg_read_all_data`,
  nothing else), `DATABASE_ADMIN_URL` (a role with CREATEDB, restore-test only), `DATABASE_MIGRATOR_URL` (migrations).
  `ENVIRONMENT=production` makes every connection refuse anything but `sslmode=verify-full` with a CA file
  (`DB_SSLROOTCERT`). `pg_dump` and `pg_restore` (`postgresql-client`, installed in the Docker image) run through
  `PG_TOOLS_PREFIX` when they live elsewhere, for example `docker exec -i -e PGHOST -e PGPORT -e PGUSER -e PGPASSWORD
  -e PGDATABASE <container>` with `PG_TOOLS_HOST=127.0.0.1:5432`. The connection is passed as `PG*` environment
  variables, never on a command line.
- **No customer text in logs or errors:** database errors keep only the SQLSTATE and the constraint or table name;
  `ops.py` prints tool names and exit codes only. Set the Cloud SQL flags `log_parameter_max_length=0`,
  `log_parameter_max_length_on_error=0`, `log_statement=none` (health reports them).
- **Restore:** `pg_restore --no-owner --no-privileges -d <new database> backups/eva-YYYY-MM-DD.dump`, then grant the
  roles as in docs/postgres/schema.sql, point `DATABASE_URL` at it and run `python ops.py migrate`. As with SQLite,
  erasures made after the backup date are undone: erase them again from `erasure_log`.
- **Erasure:** rows are deleted at once and invisible to every query; space is reclaimed by autovacuum within minutes
  (there is no overwrite-on-delete). Copies in dumps, Cloud SQL backups and point-in-time logs age out after
  `BACKUP_RETENTION_DAYS` (logs: at most 7 days on the Enterprise edition). docs/DATA_MAP.md has the wording.

### Moving a SQLite database into PostgreSQL (one-off cut-over)
`tools/sqlite_to_pg.py` loads an existing `eva.db` into a migrated, empty PostgreSQL database. Stop the app, run
`python ops.py backup` (it checkpoints the WAL), run `python ops.py migrate` against the new database, then:
```
export DATABASE_MIGRATOR_URL=postgresql://eva_migrator@host/eva?sslmode=verify-full   # the URL is never an argument
python tools/sqlite_to_pg.py data/eva.db --dry-run       # counts, target checks, estimated time; writes nothing
python tools/sqlite_to_pg.py data/eva.db                 # load, reset sequences, ANALYZE, verify; exit 1 on any problem
python tools/sqlite_to_pg.py data/eva.db --resume        # continue after a crash (finished tables are kept)
python tools/sqlite_to_pg.py data/eva.db --verify-only   # re-run the checks on a loaded target
```
- It refuses unless the target is at the current schema with every trigger enabled and every table empty (only the
  seeded `el` and `en` rows of `ui_languages` are allowed), and the source columns match the target's.
- The source is opened read-only. Each table loads in one transaction, with its user triggers disabled only inside it;
  a crash leaves that table empty and the triggers on. Progress is kept in the `eva_etl` schema (names, counts, hashes).
  A failed or bad load is fixed by dropping and recreating the target database; the source is never touched.
- Verification compares row counts, a sha256 per table (and per 10,000-row block, to name the damaged block), foreign
  keys, triggers, sequences (each is set to the highest id SQLite ever issued, so erased ids are not reused) and about
  25 read-only `db.*` queries run on a snapshot of the source and on the target.
- It prints table names, counts, hashes and timings only: never a row, a value or a connection string. Timings from a
  rehearsal at 1M messages: docs/postgres/DRILLS.md. Switch `DATABASE_URL` only after it prints `verified`.

A stale provider in `health` means no successful call in that window. On a quiet night that can just mean no traffic.

Recommendations only (not built, need approval): Litestream for a recovery point of minutes instead of a day; a
reverse proxy with WebSocket upgrade and long read timeouts in front of Streamlit; an FTS5 keyword-answer tier when
no model is available.

## Data API (`eva_api/` and `store/`, API prompts 2-8)

Since the cutover (API prompt 8) the data API is the **only** way to the database. `store/` keeps the public `db.*`
function signatures for the app and the staff portal and sends every call over HTTP to `eva_api/`, which calls
`db.py`/`dbcore/`. There is no direct mode (`DATA_ACCESS` is gone). A `db` function without a route cannot be called
from the app. `health_report` is the only function without a route (coverage debt), so `GET /v1/ops/health` is not
exposed: run `python ops.py health` on the API host instead. `list_tool_calls` remains internal.

The API runs the schema migrations, the first-run defaults (knowledge and screen texts) and the retention purge, at
start-up and then daily, including cleanup of expired idempotency records. The operator tools that need the database
(`ops.py`, `evals/`, `tools/`) run on the API host with the API's environment (decision D9).

### Tokens and the two environments
Create separate chat and admin service tokens with `python -m eva_api.mint_token` (run it twice). Each raw token is
shown once: place it in the app's secret store as `EVA_API_TOKEN` or `EVA_API_ADMIN_TOKEN`. Configure its SHA-256 in
the API's `EVA_API_CHAT_TOKEN_SHA256` (environment, or Admin > Settings > Data API) or, for the admin token,
`EVA_API_ADMIN_TOKEN_SHA256` in the API's environment (locked in the UI; restart the API after a change). Never copy
raw tokens into source, logs, shell history or tickets. Rotation with two valid tokens at once: docs/api/RUNBOOK.md
section 4.

| | API (`.env.api`) | app (`.env.app`) |
|---|---|---|
| database | `DB_PATH` or `DATABASE_URL` (+ `DATABASE_MIGRATOR_URL`, `DATABASE_BACKUP_URL`, `DATABASE_ADMIN_URL`) | **none**: the app refuses to start (`boot_guard.py`, exit code 78; the message names the variable, never its value) |
| tokens | `EVA_API_CHAT_TOKEN_SHA256`, `EVA_API_ADMIN_TOKEN_SHA256` (+ `_NEXT`) | `EVA_API_URL`, `EVA_API_TOKEN`, `EVA_API_ADMIN_TOKEN` |
| provider keys | none | `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `GOOGLE_TRANSLATE_API_KEY` |
| both, identical | `STAFF_AUTH`, `STAFF_*` allowlists, `CONTENT_TWO_PERSON`, `REDACT_STORED` | same |

`EVA_API_URL` must be `https://` unless the API is on loopback (`127.0.0.1` / `localhost`). SQLite requires one API
worker. PostgreSQL can use several, within the pool and connection limits in
[docs/api/DESIGN.md](docs/api/DESIGN.md#8-deployment-d8).

### Routes and security

- **Chat:** conversations, append-only messages, tickets, ratings, feedback, device links, usage, rate limits, spend,
  takeover state, and the published content/lesson reads needed to rebuild a chat. Chat requests prove access with
  `X-Eva-Proofs`; hashes are never put in URLs. Creating writes that require idempotency use `Idempotency-Key`.
- **Staff portal:** takeover pickup/reply/handback; feedback and grounding queues; reviews and scores; audit and
  analytics; eval-run reads; budget-alert reads; exports, erasures and retention purges; staff activity and rate-bucket
  resets. Audit/analytics date ranges are validated and capped at 93 calendar days. Cursor lists allow at most 200
  rows per page and 1,000 rows of traversal.
- **Privacy:** the API applies viewer/translator redaction before returning fields; the UI still uses
  `staff.contact()` / `staff.sees_contact()` for its existing placeholder. Erasure and retention-purge requests require
  `Idempotency-Key`; erasure keeps the existing `erasure_log`, and purge audit events contain metadata only. Export
  and erasure are editor-only. Rate-bucket reset accepts `login:` keys only.
- **Auth and logs:** the API checks the actor against its own staff allowlists; `X-Eva-Role` is only a claim. Errors
  use `application/problem+json`. One structured log line records the route template, status, duration, scope, role,
  hashed actor and counts; URLs, headers, bodies, tokens, emails and row values are excluded.

Health/readiness probes are `GET /healthz` and `GET /readyz`. `/docs` and `/redoc` are disabled. The live contract is
[`docs/api/openapi.json`](docs/api/openapi.json), exported with
`python -m eva_api.export_openapi > docs/api/openapi.json`; `docs/api/openapi.yaml` describes the design.
Operations (fresh install, upgrade, switch to PostgreSQL, token rotation, backups, rollback, incidents):
[docs/api/RUNBOOK.md](docs/api/RUNBOOK.md).

## Test
```
pytest -q                       # Anthropic client is always mocked; each test gets its own SQLite file and
                                #   reaches it, like the app, through an in-process data API
                                #   (includes the golden set's schema, balance and deterministic checks)
python evals/run_evals.py       # free: validates evals/cases.jsonl and prints the estimated cost of a live run
python evals/run_evals.py --yes # live, costs money: answers every case, EVAL_JUDGE_MODEL grades it
                                #   (pass/fail/unknown), stores an eval_runs row in data/evals.db, exits 1
                                #   if a safety or must-hand-off case fails. Add --export run.csv for labelling.
python evals/run_evals.py --yes --only 3,N16  # live, just these cases; a partial run is not recorded
python evals/lesson_ab.py --lesson-id 7  # mocked, free: golden set without and with lesson 7 (--yes = live)
python evals/calibrate.py labels.csv run.csv  # judge vs 30-50 human labels: kappa, sensitivity,
                                #   specificity, corrected pass rate with a 95% interval
python evals/score_conversations.py        # free: count and estimated cost of judging the unscored closed chats
python evals/score_conversations.py --yes  # live, costs money: score them within SCORING_MONTHLY_BUDGET_USD
python evals/score_conversations.py --export labels.csv run.csv  # judge vs human findings, for calibrate.py
```
CI (`.github/workflows/tests.yml`) runs `pytest` on Python 3.14; `BRANCH_PROTECTION.md` describes the
required check. The golden set has 74 cases (55 Greek, 19 English); the schema has 28 migrations (27: the opt-in device hash,
28: random request references).

More docs: `USER_GUIDE.md` (staff and operator walkthrough), `docs/BEST_PRACTICES.md`, `docs/DATA_MAP.md`,
`docs/GAP_CHECK.md`, `docs/OPEN_ITEMS.md`, `docs/RETRIEVAL_TRIGGER.md`, `docs/greek-review.md`,
`docs/accessibility-audit.md`.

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
| `pages/lessons.py`, `lesson_policy.py` | Lesson lifecycle page (link case, approve, activate, retire, promote) and the proposal checks. |
| `pages/admin.py` | Admin: Content, Analytics (`staff_analytics.py`, `analytics.py`), Errors (`staff_errors.py`, `errorlog.py`) and Settings (`staff_settings.py`, `app_settings.py`) sections. Content: file upload (.md/.txt/.pdf/.docx), categories (Manuals, FAQ, Products, ...), items, version history. |
| `pages/inbox.py` | Live inbox (C02/A05): open handoffs, pick up, reply inside the customer's chat, hand back. |
| `pages/audit.py` | Usage & audit: tokens and cost per model and day, CSV export, conversations with timestamped transcripts. |
| `pages/export.py`, `exporter.py` | Export page (editors): CSV or Excel of content, statistics, feedback or conversations for a from/to date and time (Athens). `exporter.py` builds the files; no SQL. |
| `uploads.py` | Text extraction for uploaded files. |
| `limits.py` | O3 budgets and abuse limits: global spend caps, per-conversation caps, rate buckets and the degraded-mode check. No SQL (db.py). |
| `logs.py` | Stdlib JSON logging. Only ids, enums and numbers go in the log lines; never customer or model text. |
| `kpi.py`, `pages/review.py` | Weekly review sample, review findings and the KPI dashboard (V2). |
| `evals/` | Golden set (`cases.jsonl`), the live and free runners, the judge scorer, the lesson A/B test and calibration. |
| `products.py` | Product list rules: ids, validation, screen-text key names. `PRODUCTS` empty = feature off. |
| `handoff_mail.py` | Handoff email to staff when a ticket is created (stdlib `smtplib`, background thread, TLS unless localhost); called only by `escalation.create_handoff`. |
| `static/eva-widget.js` | Website chat widget: launcher button, greeting bubble, chat panel (MatiX in an iframe, `?widget=1`; `data-product` starts it on one product). One `<script>` line embeds it; `static/demo.html` shows it. Needs `server.enableStaticServing` (in `.streamlit/config.toml`). |
| `i18n.py` | Customer-screen text: `texts(lang)` (approved translations, else English per line), the enabled languages, and the translation actions with their rights checks. `TEXT` is only the first-run defaults. |
| `pages/access.py` | Access page (administrators): staff users, roles, groups, ACL templates and their audit trail. |
| `pages/translations.py`, `machine_translate.py` | Translations page (statuses, filters, languages) and the Google Cloud Translation client for Pre-translate. |
| `staff.py` | Staff sign-in (OIDC, or username + per-person hashed password; allowlist roles, idle timeout, sign-out), staff-page CSS and the links between the staff pages. |
| `db.py` | The only module with SQL. Schema changes: append to `db.MIGRATIONS`. |
| `config.py` | Every setting, overridable from `.env`. |
| `ops.py` | Backups, restore test and health check for cron (O5). |

Change what MatiX knows on the admin page, **Content** tab (`/admin`, editors only; see Staff sign-in): upload files in the
**Upload files** box at the top of the Content tab, or edit items. No code changes or restarts needed. A short guide for staff and operators is in `USER_GUIDE.md`.

Knowledge governance (K1): every save is a **draft**. An editor submits it for review, an editor approves it
(setting review-due and expiry dates, confidence and source), and an editor **publishes** with a reason. Each
publish is a new row in `content_publications`: the published pointer. A new conversation freezes the pointer's
approved, unexpired revisions. Archiving an item or retiring a version takes effect at once, with no publish.
Rollback means restoring an old version as a new draft, then approving and publishing it. With
`CONTENT_TWO_PERSON=true` an author cannot approve their own version. The admin Work queue has **Expiring** and
**Unverified** filters. Content rows are never deleted: SQLite triggers refuse it.

Each conversation also freezes `seed_renderer_version`. A change to how `prompts.seed_messages` renders the seed must
add a new `_render_vN` to `prompts._RENDERERS` and bump `SEED_RENDERER_VERSION`. Never edit an old renderer: resumed
chats are rebuilt with the version they started on, so they stay byte-identical.

## Configuration reference
Defaults come from `config.py`. Most app settings can be initialized in `.env` and changed in Admin > Settings;
🔒 = locked and environment-only.

| Group | Settings (default) |
|---|---|
| Models | `MODEL` (claude-sonnet-5-5), `FAST_MODEL` (claude-haiku-5-5), `MAX_TOKENS` (2048), `MAX_TOKENS_TIER1/2` (1024/2048), `EFFORT` (empty), `EFFORT_TIER1/2` (low/medium), `SCREEN_INPUTS` (true), `EXPECTED_OUTPUT_TOKENS` (500) |
| Keys | `ANTHROPIC_API_KEY`, `GEMINI_API_KEY` (secrets; `.env.app` or Admin > Settings, portal wins) |
| Gemini | `GEMINI_PAID_TIER_CONFIRMED` (false), `GEMINI_MODEL`, `GEMINI_PRICE_IN/OUT` (0.30/2.50), `GEMINI_TIER` (2), optional `GEMINI_LONG_ABOVE`, `GEMINI_PRICE_IN_LONG`, `GEMINI_PRICE_OUT_LONG` (all three or none) |
| Ollama | `OLLAMA_HOST` (off), `OLLAMA_MODEL` (qwen3:8b), `OLLAMA_NUM_CTX` (32768), `OLLAMA_TIER` (1) |
| Conversation | `MAX_TOOL_ROUNDS` (5), `LOOP_GUARD_REPEATS` (1), `MAX_HISTORY` (100), `MAX_INPUT_CHARS` (2000), `COMPETITORS` (empty), `MAX_TICKETS_PER_CONVERSATION` (3), `IMAGE_UPLOADS` (false), `IMAGE_TYPES` (png,jpeg), `IMAGE_MAX_BYTES` (2000000) |
| Budgets | `DAILY_BUDGET_USD`, `MONTHLY_BUDGET_USD` (off), `BUDGET_ALERT_RATIO` (0.8), `CONVERSATION_SOFT_CAP_USD` (0.25), `CONVERSATION_HARD_CAP_USD` (1.00), `SCORING_MONTHLY_BUDGET_USD` (20, judge scoring; 0 = off) |
| Rate limits | `RATE_SESSION_BURST/PER_MIN` (10/10), `RATE_IP_BURST/PER_MIN` (30/30), `TRUSTED_PROXY_HOPS` (0) |
| Reliability | `TURN_DEADLINE_S` (25), `MAX_ATTEMPTS_PER_MODEL` (3), `BACKOFF_BASE_S/CAP_S` (0.5/4), `BREAKER_FAILURES/WINDOW_S/COOLDOWN_S` (5/60/45), `PROVIDER_DISABLE_S` (3600), `SPEND_CAP_CODES` (empty), `MAX_CONCURRENT_MODEL_CALLS` (6) 🔒 |
| Products | `PRODUCTS` (product-a,product-b; empty = no picker, all content for every chat), `PRODUCT_KEYWORDS` (empty; "id: word, word; id2: word", for the "Is this about X?" confirmation, and, once a product is picked, for the "Continue with X" button when a question names exactly one other product; include Greek and Greeklish spellings, e.g. `product-b: dashcam, κάμερα, kamera`) |
| Content | `CONTENT_EXPIRY_WARN_DAYS` (14), `CONTENT_REVIEW_DAYS` (180), `KNOWLEDGE_WARN_TOKENS` (60000), `CONTENT_TWO_PERSON` (false) 🔒 |
| Lessons | `LESSON_MAX_ACTIVE` (5), `LESSON_MAX_TOKENS` (400), `LESSON_REVIEW_DAYS` (90), `LESSON_MAX_CHARS` (500), `LESSON_VERBATIM_WORDS` (8) |
| Review/KPI | `REVIEW_RANDOM_SAMPLE` (12), `KPI_MIN_N` (10), `ABANDON_AFTER_HOURS` (24), `REPEAT_CONTACT_DAYS` (7), `REPEAT_CONTACT_USE_IP` (false) 🔒 |
| Privacy/data | `DB_PATH` (data/eva.db) 🔒, `REDACT_STORED` (true) 🔒, `RETENTION_DAYS` (90), `RESUME_MINUTES` (120; a refresh reopens the chat via a random `?chat=` token, only its SHA-256 is stored; deleted or ended chats never; 0 = off), `REMEMBER_DEVICE` (true; customers may tick "Remember my chats on this device": an `eva_device` cookie (`__Host-eva_device` over HTTPS, so another subdomain cannot plant one) lists that device's chats in History, only its SHA-256 is stored; hidden in the widget), `LIVE_CHAT_HOURS` (empty = off; e.g. `1-5 09:00-17:00`, when staff can join a handed-off chat live) |
| Operations | `BACKUP_RETENTION_DAYS` (30), `HEALTH_MIN_FREE_MB` (500), `HEALTH_STALE_HOURS` (24), `BACKUP_MAX_AGE_HOURS` (36, PostgreSQL) |
| PostgreSQL | `DATABASE_URL`, `DATABASE_MIGRATOR_URL`, `DATABASE_BACKUP_URL`, `DATABASE_ADMIN_URL` (secrets, 🔒), `ENVIRONMENT` (local; `production` requires TLS verify-full) 🔒, `PG_TOOLS_PREFIX`, `PG_TOOLS_HOST` 🔒, `DB_POOL_MAX` (10), `DB_STATEMENT_TIMEOUT_MS` (15000), `DB_LOCK_TIMEOUT_MS` (3000), `DB_SSLMODE`, `DB_SSLROOTCERT` 🔒 |
| Staff | `STAFF_AUTH` (oidc) 🔒, `STAFF_ADMINS/EDITORS/VIEWERS/TRANSLATORS/TRANSLATION_ADMINS` 🔒, `STAFF_PASSWORD_HASHES` 🔒, `STAFF_IDLE_MINUTES` (30) |
| Data API | `EVA_API_URL`, `EVA_API_TOKEN`, `EVA_API_ADMIN_TOKEN` 🔒 (app); `EVA_API_ADMIN_TOKEN_SHA256[_NEXT]` 🔒 (API environment); chat token hashes, rate limits and client timeouts in Admin > Settings > Data API. `EVA_ENV_FILE` (environment only) picks each process's env file |
| Translations | `GOOGLE_TRANSLATE_API_KEY` (secret; `.env.app` or Admin > Settings; empty hides the Pre-translate button) |
| Notifications | `HANDOFF_NOTIFY_EMAILS` (empty = no email), `SMTP_HOST` (empty = off), `SMTP_PORT` (587), `SMTP_TLS` (starttls; ssl; none = localhost only), `SMTP_FROM`, `SMTP_USERNAME`, `SMTP_PASSWORD` (secret), `HANDOFF_MCP_URL` (secret; empty = no Zoho Desk ticket), `HANDOFF_MCP_DEPARTMENT_ID`, `HANDOFF_MCP_CONTACT_ID`, `HANDOFF_MCP_ORG_ID` |
| Evals | `EVAL_JUDGE_MODEL` (claude-opus-5-5; must differ from `MODEL` and `FAST_MODEL`), `EVAL_DB_PATH` (data/evals.db), `EVAL_MAX_REPLY_CHARS` (1500), all 🔒 |

Streamlit config (`.streamlit/config.toml`): sidebar navigation off (pages link to each other), static serving on
for the widget, light theme with the brand red and Poppins font. Staff OIDC secrets live in
`.streamlit/secrets.toml`.

## Deploy to Streamlit Community Cloud
Community Cloud runs only the app. The data API must run on a host of yours with a persistent disk (or PostgreSQL),
reachable over **https** (the app refuses plain HTTP beyond loopback).
1. Push the repo to GitHub (`.env*` files and `data/` are git-ignored).
2. Run the API on your host (docs/DEPLOY_GCP.md, part B, or docs/api/RUNBOOK.md), behind HTTPS.
3. At share.streamlit.io create an app from the repo with `app.py` as the entry point.
4. In the app's Settings > Secrets add `EVA_API_URL = "https://..."`, `EVA_API_TOKEN`, `EVA_API_ADMIN_TOKEN`,
   `ANTHROPIC_API_KEY` and the app settings from `.env.app.example`. **No** `DB_PATH` or `DATABASE_*URL`: the app
   refuses to start with them.

## Deploy on Google Cloud
Step by step: **[docs/DEPLOY_GCP.md](docs/DEPLOY_GCP.md)**. It covers two layouts:
- **A. Cloud Run + Cloud SQL** (recommended): one Cloud Run service with two containers from the one image, the
  Streamlit app (public, port 8501) and the data API as a sidecar on `127.0.0.1:8000` (never exposed), PostgreSQL 16
  on Cloud SQL over private IP with TLS verify-full, secrets in Secret Manager. Template: `deploy/cloudrun-service.yaml`.
- **B. One VM + `docker-compose.yml`** (cheaper): api + app + postgres on one Compute Engine VM, Caddy for HTTPS.

Either way the image is built from the `Dockerfile` (there is no Cloud Build config), the app
container never gets `DB_PATH` / `DATABASE_*URL`, and backups and `ops.py` run on the API side. Do not run the api on
Cloud Run with SQLite: its disk is wiped on every restart. Procedures (upgrade, PostgreSQL switch, token rotation,
rollback, incidents): [docs/api/RUNBOOK.md](docs/api/RUNBOOK.md).

If the build machine's antivirus or proxy re-signs HTTPS (for example Avast's HTTPS scanning), `pip` fails with
`CERTIFICATE_VERIFY_FAILED`: export that product's root certificate as a PEM file and pass it as a build secret,
`docker build --secret id=extra_ca,src=root.pem -t ... .` (trusted only while packages install, never stored in the image).

## Before go-live
- **Content verification pass** (decided 2026-12-06): Admin > Content > Work queue > **Never verified** lists every published
  version that no editor has checked (the first-run defaults and anything approved by migration 18). Open each
  one under Content and re-verify it (the approve form prefills a review date 180 days ahead,
  `CONTENT_REVIEW_DAYS`), or publish a corrected version. Go live when the tab shows none.
- **Safety keywords**: an existing database keeps its own "Safety keywords" item. Add the `theft_except:` line from
  `knowledge/safety_keywords.md` in the admin page, so a "can it be stolen?" sales question is not answered as a
  theft report. Also copy the Greeklish terms added in C03 (2026-12-07) from that file into each category line;
  without them an older database misses spellings such as "mou piran to amaxi".
- **Extra languages** (Translations page): before switching one on, add its words to the "Safety keywords" item
  and have a native speaker approve its screen texts; no evals cover it. Fill `STAFF_TRANSLATORS` and
  `STAFF_TRANSLATION_ADMINS` in `.env`.
- Open decisions for counsel, operations and the Greek reviewer: docs/OPEN_ITEMS.md.
