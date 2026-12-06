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
3. sorts by estimated cost: input tokens × input price + `EXPECTED_OUTPUT_TOKENS` × output price. For Claude
   the knowledge seed is priced as a cache read when the conversation's last turn used the same model, otherwise
   as a cache write. So a conversation stays on one model unless switching is really cheaper.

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
model), review rated replies, and approve a lesson: a short instruction every new conversation receives.
Lessons are frozen into each conversation when it starts; retiring one affects new conversations only.
Only staff can approve lessons, so a customer's comment never reaches other customers' chats unreviewed.

## Staff sign-in
The staff pages (`/admin`, `/audit`, `/feedback`) use Streamlit's OIDC sign-in (`st.login`) against the company
identity provider. Configure it in two places:
- `.streamlit/secrets.toml` (git-ignored, or the app's Secrets on Streamlit Cloud), section `[auth]` with the keys
  `redirect_uri` (`https://<your-app>/oauth2callback`), `cookie_secret` (a long random string), `client_id`,
  `client_secret` and `server_metadata_url` (the provider's `.well-known/openid-configuration` URL). Register the
  same redirect URI with the provider.
- `.env`: `STAFF_EDITORS` and `STAFF_VIEWERS` (email allowlists) and `STAFF_IDLE_MINUTES`.

The allowlist is checked on every page run, so removing an email takes effect on that person's next click. After
`STAFF_IDLE_MINUTES` without a click on a staff page the person is signed out, even in a new tab (Streamlit's own
login cookie lasts 30 days). Viewers can read everything but change nothing; editors can also edit content,
approve or retire lessons and mark reviews done. Every content revision records the editor's email. If `[auth]` is
missing, the pages say so and stay closed. For local development only, `STAFF_AUTH=password` uses
`STAFF_PASSWORD` instead: read-only, and nothing is attributed.

A content save that looks like instructions to Eva ("ignore previous instructions", role statements such as
`system:`, prompt tags, or a link to a website no current content mentions) is held back. The editor sees what was
flagged and a diff, and must tick an acknowledgement before it is saved; the flags are kept on the revision.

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

Each reply row also stores **why that model was chosen** (`routing.explain`): the screen's verdict, the tier
needed, the chosen model's estimated cost against the other candidates, the models that weren't eligible and
why (off, tier too low, context too small), and any fallback after a failure. Each conversation stores the
visitor's **IP address** (the first `X-Forwarded-For` hop, or the direct address; "as reported", since the
browser can forge that header) and **browser** (User-Agent). Both pages show these on every reply: the
Feedback review queue and the audit transcript. IP and browser are for staff only, are never sent to a model,
and are deleted with the conversation after `RETENTION_DAYS`. Mention them in your privacy notice.

## Test
```
pytest -q                       # Anthropic client is always mocked; each test gets its own SQLite file
python evals/run_evals.py --yes # live, costs money: sends each case in evals/cases.jsonl, Haiku grades
                                #   the reply against its "expected" text (PASS/FAIL + reason)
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
| `pages/feedback.py` | Staff review: accuracy, feedback queue, lessons. |
| `pages/admin.py` | Content admin: file upload (.md/.txt/.pdf/.docx), categories (Manuals, FAQ, Products, ...), items, version history. |
| `pages/audit.py` | Usage & audit: tokens and cost per model and day, CSV export, conversations with timestamped transcripts. |
| `uploads.py` | Text extraction for uploaded files. |
| `static/eva-widget.js` | Website chat widget: launcher button, greeting bubble, chat panel (Eva in an iframe, `?widget=1`). One `<script>` line embeds it; `static/demo.html` shows it. Needs `server.enableStaticServing` (in `.streamlit/config.toml`). |
| `i18n.py` | Customer-facing text in Greek and English; the customer picks one. |
| `staff.py` | Staff sign-in (OIDC allowlist, roles, idle timeout; password mode for development) and the links between the staff pages. |
| `db.py` | The only module with SQL. Schema changes: append to `db.MIGRATIONS`. |
| `config.py` | Every setting, overridable from `.env`. |

Change what Eva knows on the **Content admin** page (`/admin`, editors only; see Staff sign-in): upload files in the
**Upload files** box at the top of the Content tab, or edit items. No code changes or restarts needed. Edits reach new conversations; open ones keep the content they started with. A short guide for staff and operators is in `USER_GUIDE.md`.

## Deploy to Streamlit Community Cloud
1. Push the repo to GitHub (`.env` and `data/` are git-ignored).
2. At share.streamlit.io create an app from the repo with `app.py` as the entry point.
3. In the app's Settings > Secrets, add `ANTHROPIC_API_KEY = "sk-ant-..."` and any other settings
   from `.env.example`. Streamlit exposes top-level secrets as environment variables.
4. Community Cloud's disk is ephemeral: `data/eva.db` is lost when the app restarts or redeploys.
   For lasting history, point `DB_PATH` at persistent storage on a host that has it.
