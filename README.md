# Eva: bilingual (Greek/English) support assistant for a vehicle telematics company

A Claude customer-support chatbot built on the architecture in Anthropic's "Customer support agent"
guide, plus streaming. Python 3.11+, Streamlit, the Anthropic SDK, and SQLite (stdlib) for persistence.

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

Each message goes through a Haiku screen that blocks jailbreaks and routes the turn: Haiku answers
simple questions, Sonnet handles faults, alerts, installs, cancellations, complaints and handoffs.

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
or use the trash icon to delete it. The stored history is exactly what the model saw, Claude's thinking
blocks included, so a resumed conversation continues with its earlier reasoning. Conversations older than
`RETENTION_DAYS` are purged on startup.

## Feedback and lessons
Customers rate each reply (thumbs, optional comment) and the whole conversation. Set `STAFF_PASSWORD`
and open the **feedback** page (sidebar navigation) to see accuracy (share of replies rated helpful, per
model), review rated replies, and approve a lesson: a short instruction every new conversation receives.
Lessons are frozen into each conversation when it starts; retiring one affects new conversations only.
Only staff can approve lessons, so a customer's comment never reaches other customers' chats unreviewed.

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
| `chatbot.py` | `ChatBot`: streaming, the tool loop (up to `MAX_TOOL_ROUNDS`), history trimming, saving and resuming. |
| `tools.py`, `escalation.py` | Tool input checks and the redacted ticket write. |
| `guardrails.py` | PII redaction, competitor filtering (`COMPETITORS`, empty by default), `[CONFIRM]` stripping, the Haiku screen and router (`SCREEN_INPUTS`). |
| `pages/feedback.py` | Staff review: accuracy, feedback queue, lessons. |
| `pages/admin.py` | Content admin: categories (Manuals, FAQ, Products, ...), items, version history. |
| `static/eva-widget.js` | Website chat widget: launcher button, greeting bubble, chat panel (Eva in an iframe, `?widget=1`). One `<script>` line embeds it; `static/demo.html` shows it. Needs `server.enableStaticServing` (in `.streamlit/config.toml`). |
| `i18n.py` | Customer-facing text in Greek and English; the customer picks one. |
| `staff.py` | The `STAFF_PASSWORD` gate shared by the staff pages. |
| `db.py` | The only module with SQL. Schema changes: append to `db.MIGRATIONS`. |
| `config.py` | Every setting, overridable from `.env`. |

Change what Eva knows on the **Content admin** page (`/admin`); no code changes or restarts needed. Edits reach new conversations; open ones keep the content they started with. A short guide for staff and operators is in `USER_GUIDE.md`.

## Deploy to Streamlit Community Cloud
1. Push the repo to GitHub (`.env` and `data/` are git-ignored).
2. At share.streamlit.io create an app from the repo with `app.py` as the entry point.
3. In the app's Settings > Secrets, add `ANTHROPIC_API_KEY = "sk-ant-..."` and any other settings
   from `.env.example`. Streamlit exposes top-level secrets as environment variables.
4. Community Cloud's disk is ephemeral: `data/eva.db` is lost when the app restarts or redeploys.
   For lasting history, point `DB_PATH` at persistent storage on a host that has it.
