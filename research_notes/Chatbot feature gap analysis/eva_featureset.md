# Eva support chatbot: current featureset inventory (repo c:\Claude Apps\telematicusbot, branch user-guide-walkthrough, checked 2026-12-07)

Source note: all sources are local repo files (no URLs). Citations use repo-relative paths. Not read: .env, secrets.toml, data/eva.db. Nothing was run; this is from reading README.md, CLAUDE.md, docs/GAP_CHECK.md, docs/OPEN_ITEMS.md, USER_GUIDE.md, SUPPORT_PLAN.md, app.py, pages/*.py, static/eva-widget.js, db.py, uploads.py.

## What can a customer do in the chat UI and widget, and what can't they do?

### Takeaway
Eva is a text-only, bilingual (Greek/English) web chat (Streamlit page plus an iframe website widget) for a vehicle-telematics company (3Dtracking platform). Customers can ask how-to/FAQ questions, get cited answers, request a callback/support ticket or a person, and rate replies. There is no file/image upload, voice, other channel, login, or account/order/device lookup.

### Cited Findings

#### Channels and surfaces
- One channel: the Streamlit web app (`streamlit run app.py`). `?widget=1` selects the embedded-widget layout, `?lang=el|en` sets the first-visit language — README.md "Customer chat"; app.py:171-175.
- Website widget `static/eva-widget.js`: one `<script>` line; launcher button, delayed greeting bubble (teaser), chat panel containing Eva in an iframe (loaded on first click, stays loaded so close/reopen keeps the conversation), "open in new tab" button. Options via data- attributes: `data-eva-url`, `data-lang` (el/en), `data-color`, `data-position` (left/right), `data-teaser` (on/off), `data-teaser-delay` (default 4000 ms). Needs `server.enableStaticServing`. `static/demo.html` is a demo page — static/eva-widget.js header; README.md "How it fits together".
- Widget has its own hard-coded Greek/English strings (panel status "Virtual assistant · Online", footer "AI assistant and can make mistakes"), not in i18n.py — docs/OPEN_ITEMS.md "AI disclosure and human route".
- Widget narrows the suggestion chips to one per line — app.py ~line 252.
- NOT present: WhatsApp, Viber, SMS, email, Messenger, phone/IVR, native mobile app, Slack/Teams. grep for webhook/smtp/email/whatsapp/slack/zendesk/freshdesk/requests/httpx/urllib in app.py, chatbot.py, tools.py, escalation.py, pages/, db.py, ops.py found no integration code (only staff-email identity and a password-hash helper).

#### Input types
- Text only: `st.chat_input` with `max_chars=MAX_INPUT_CHARS` (default 2000) — app.py:266; README config reference. No `st.file_uploader` or audio widget in app.py (the only `file_uploader` in the repo is the staff content upload, pages/admin.py:306). No voice input/output, no image/attachment, no location sharing found.
- Starter suggestion chips on the empty chat (Greek/English lists in app.py `SUGGESTIONS`), plus a hero title/body — app.py:~240-256.
- Customer text is redacted before the model sees it (REDACT_STORED): plates, phones, VINs, emails, card numbers, coordinates, IMEI/device serials/MAC, addresses, names; numbered tokens `[PHONE_1]`, `[PLATE_1]`, `[NAME_n]`, `[DEVICE_ID_n]`; real phone/plate kept only in browser session and put into tickets by the tools — README.md "Reliability"; docs/GAP_CHECK.md S2.

#### Languages
- Greek and English, one at a time, chosen by a toggle (segmented control); Eva's system prompt names the one language; never shows both side by side — CLAUDE.md; app.py:190-199; prompts.identity(lang).
- Greeklish (Greek in Latin letters), mixed-language messages, accent-less Greek handled via content ("Language, Greeklish and mixed input", Glossary EL/EN, Register items) and keyword lists; plates match with Greek/Latin lookalike letters treated as equal — README.md "Reliability"; docs/GAP_CHECK.md C5.
- Greek wording is flagged [CONFIRM] in many places pending a native-speaker review — docs/OPEN_ITEMS.md. Local Ollama model's Greek is weaker (keep to tier 1) — README.md.
- No other languages. Golden set: 61 cases, ~69% Greek — GAP_CHECK C5.

#### Reply formats
- Streamed text (word by word) with a typing indicator; markdown rendered via `guardrails.safe_markdown`: no links, images or auto-linked URLs from customer or model — README.md "Tool calls and support requests"; app.py `_stream_into`.
- Replies end with `[sources: r12]` citation markers that are stripped from display only and stored in `messages.source_ids` (customers do not see source citations) — README.md "Grounding and citations".
- `[CONFIRM]` markers stripped from every reply shown — README.md "Tools".
- Request-number info banner (`REQ-n`, plate, phone, "a colleague will contact you", business hours line) shown after a ticket — app.py handoff banner.
- No rich cards, buttons inside replies, carousels, quick-reply buttons from the model, file/PDF replies, or images (the model output is plain markdown).
- Partial replies show a "partial" caption and a Retry button; "queued" caption when all model slots are busy; static degraded-mode reply with business hours when budget is exhausted or no model answers — README.md Reliability, Budgets; app.py:310-316.

#### Conversation/session
- No customer login or identity. Sidebar lists only this browser session's chats (`ss.session_conversation_ids`), allows resuming and per-chat soft delete; new chat button — CLAUDE.md; app.py:219-245. A page refresh starts a new chat (listed in OPEN_ITEMS as open) — docs/GAP_CHECK.md O5.
- Resumed chats rebuild a byte-identical seed from frozen content/lesson ids and renderer version — CLAUDE.md.
- Retention: conversations purged after `RETENTION_DAYS` (default 90) at startup; customer delete is a soft delete (hidden from the customer, staff still see until purge) — README.md.
- AI disclosure notice at the top of every chat (S1, Art. 50), robot avatar; wording is a [COUNSEL] placeholder — GAP_CHECK S1.
- Safety and handoff replies, tickets etc. are described below.

#### Handoff / ticketing (customer side)
- "Talk to a person" button always visible (no model call) and a "request a call" form (name, phone [validated], plate, preferred call time, message) → ticket in SQLite `handoff_tickets` with a handoff reason (`customer_button`, `customer_form`, `ai_unavailable`, or a safety category) — README.md "Customer chat"; app.py:208-220.
- Model tools: `create_support_request` (16 request types; phone required, plate required for 8 vehicle-specific types; Eva reads details back and ticket only filed after an explicit customer "yes" matched in code in Greek/English/Greeklish; idempotent per (conversation, summary); cap `MAX_TICKETS_PER_CONVERSATION` = 3; model text prefixed `[AI-generated]`) and `escalate_to_human(reason, summary, urgency, contact_phone)` — README.md "Tools"; CLAUDE.md. These are the only two tools (config.TOOLS).
- Code-triggered handoffs after each turn: human request, billing dispute, cancellation/refund wording, tool failure, 3 unresolved turns in a row (offer shown after 2) — docs/GAP_CHECK.md C2. Keyword lists do not cover Greeklish — docs/OPEN_ITEMS.md.
- Safety pre-check (C1) before any model call: keyword lists (self_harm, violence, followed, accident, theft, abuse; Greek, no-accent, Greeklish, English) → canned reply with emergency numbers + ticket, urgency `urgent` written by code; sales question exemption via `theft_except:` line; abuse: first insult answered by model, from second on boundary reply with no model call and a `high` ticket — README.md "Safety pre-check"; docs/OPEN_ITEMS.md.
- Soft cap per conversation ($0.25 default): only tier-1 models and the chat offers a person; hard cap ($1.00): no model answers — README.md "Budgets".
- One ticket per chat in the banner (banner replaces the form once a ticket exists) — app.py:208.
- There is NO live human takeover: staff cannot reply inside a chat; no human-agent messages exist to label — docs/OPEN_ITEMS.md ("Labelling human-agent messages ... staff cannot reply inside a chat yet"); docs/GAP_CHECK.md C2. Handoff channel is "ticket in SQLite shown in app banner" — SUPPORT_PLAN.md (worked example template; Acme Insurance, not Eva's own plan).
- A code-triggered ticket does not stop a later `escalate_to_human`, so one chat can get two tickets; tickets from button/triggers have a phone only if the customer typed one — docs/OPEN_ITEMS.md.

#### Feedback (customer side)
- Thumbs up/down (+ optional comment) on every reply (`st.feedback("thumbs")`) — app.py:301-304.
- Sidebar whole-conversation rating (thumbs + "how can we improve" comment) — app.py:247-253.
- "End chat" flow asks "was this solved?" Yes / No / Skip → outcomes `confirmed_resolved`, `not_solved`, `assumed_resolved`; ends as `escalated` if a ticket exists — app.py:254-264; GAP_CHECK V2. No CSAT/NPS survey beyond thumbs.

#### Proactive features
- Widget greeting teaser bubble after a delay (static text, dismissible) — static/eva-widget.js.
- In-chat offers: "talk to a person" info banner after 2 unresolved turns; soft-cap offer — app.py:306-309.
- Starter suggestion chips.
- NOT present: proactive outbound messages, push/email/SMS notifications to customers, order/device alerts, page-context triggers (e.g. by URL), follow-up emails, appointment reminders. No status updates on tickets to the customer.

#### Account / order / device lookup
- No customer account, order, billing, device-status, tracking, quote or location lookup tool exists. Tools list is only the two ticket tools; README states Eva "never asks for passwords or card numbers, never promises dates, prices or refunds" and "won't discuss other customers" (USER_GUIDE.md). There is "no customer id (no login)" — docs/OPEN_ITEMS.md. `SUPPORT_PLAN.md` contains lookup_customer/get_order_status/get_quote rows but it is an unmodified worked example for a fictional insurer ("Replace with your own business"), not shipped features.
- How-to answers come from staff-managed knowledge including the full 3Dtracking platform manual (~50K tokens, used with the vendor's permission) injected into the prompt with prompt caching — README.md "Platform manual". No RAG/search tool: `search_knowledge`, FTS5, embeddings not built — docs/RETRIEVAL_TRIGGER.md; OPEN_ITEMS.

#### Guardrails visible to customers (behaviors)
- Grounding: Eva may not invent prices/timelines; replies without sources go to a review queue; ungrounded amounts/durations flagged (not hidden) — README.md; OPEN_ITEMS C3 ("Hide a flagged reply from the customer? ... no, flag and review only").
- Output check withholds a reply (display only) if it repeats 12+ words of the system prompt/guardrails or has an unknown request number/phone/plate/email/VIN → standard "I can't help with that here" reply — README.md.
- Haiku screen blocks jailbreaks and rates turns simple/complex (`SCREEN_INPUTS`, default on).
- Competitor filter `COMPETITORS` (empty by default).
- Rate limits per session and per hashed IP (token buckets); refused message is not stored — README.md "Budgets".

### Inferences
- Eva is a deflection + callback-ticket bot; its "action" capability is limited to filing a ticket row. Customers cannot self-serve anything transactional.
- Greek-language quality is a recognized open risk (many [CONFIRM] items), relevant to any gap analysis on language quality.
- Because tickets live only in SQLite and the app, a customer cannot track ticket status in the chat, and staff are not notified outside the portal (no email/webhook found).

### Gaps
- Exact suggestion chip texts and full i18n strings not recorded (i18n.py not read in full).
- Whether the widget handles `postMessage` events or host-page context was not read in full (only first ~80 lines of eva-widget.js).

---

## What can staff do in each admin page? Is there a human-agent inbox/live handoff or only tickets?

### Takeaway
Staff portal = 5 Streamlit pages (/admin, /audit, /feedback, /review, /lessons) with OIDC or per-person password sign-in and viewer/editor/admin roles. Handoff is ticket-only: tickets appear as a read-only table on the Feedback page with no status, assignment, reply, or notification. There is no inbox, live chat takeover, or agent reply channel.

### Cited Findings

#### Roles, auth, session
- Roles from env email allowlists (re-checked every page run): Viewer (read all, change nothing: `STAFF_VIEWERS`), Editor (+ edit/approve/publish content, propose/approve/activate/retire lessons, record review findings, export or erase customer data: `STAFF_EDITORS`), Admin (+ change settings: `STAFF_ADMINS`, env-only; admins count as editors) — USER_GUIDE.md "The people involved"; README.md "Staff sign-in".
- Sign-in: OIDC via `st.login` (Authlib; secrets in `.streamlit/secrets.toml`) or `STAFF_AUTH=password` (username = work email, per-person scrypt hash in `STAFF_PASSWORD_HASHES`, min 12 chars, `python ops.py hash-password`, lockout 15 min after 5 wrong attempts, same message for wrong user/password) — README.md. Role from allowlist, not IdP group claims (CONFIRM) — OPEN_ITEMS.
- Server-side idle timeout (`STAFF_IDLE_MINUTES` 30, `staff_activity` table), sign-out link on each page, links between staff pages; staff pages not linked from customer chat — README.md; USER_GUIDE.md.
- Not built: separate process/port/VPN allowlist for staff pages (staff pages share the customer app's host); IdP group-claim roles; SSO/SCIM beyond OIDC — docs/OPEN_ITEMS.md "Staff access". `DEV_ONLINE`/shared-password fallback is mentioned in OPEN_ITEMS (older text; README now describes per-person passwords).

#### /admin (Content, Analytics, Settings) — pages/admin.py (452 lines)
- Section switcher: Content | Analytics | Settings — pages/admin.py:~441.
- **Content** (editors write; others read): inner tabs Content, Categories, Expiry queue, Unverified, Never verified (count) — pages/admin.py:428.
  - File upload (.md, .txt, .pdf, .docx via pypdf/python-docx) to create content items — uploads.py `TYPES`; README.
  - Categories (default: Manuals, FAQ, Products, Guardrails, Escalation policy, Examples, etc.), items, per-item version history, drag order (positions), archive (never delete; SQLite triggers refuse deletes).
  - Knowledge governance K1: every save = draft → submit for review → approve (review-due, expiry, confidence, source) → publish with a reason (`content_publications` pointer). Rollback = restore old version as new draft, then approve+publish. Optional two-person rule `CONTENT_TWO_PERSON` (author ≠ approver, locked setting). Items carry language and tags (metadata only). Preview of the knowledge Eva receives (published). Knowledge token size with warning above `KNOWLEDGE_WARN_TOKENS` (60000) — README.md; GAP_CHECK K1/K3.
  - Save-time instruction-injection scan: content that looks like instructions to Eva (e.g. "ignore previous instructions", role statements, prompt tags, unknown links) is held; editor sees flags + diff and must tick an acknowledgement; flags kept on revision — README.md.
  - Expiry queue (expired, soon, past review date); Unverified `[CONFIRM]` items and "Never verified" pass for go-live; "Unverified [CONFIRM] items" mode radio `exclude` (default)/`mark`; Budget alert banners on admin and audit pages — README.md.
  - Staff-managed content also holds: safety keywords, business hours (EL/EN lines used in banners/degraded mode), AI identity, grounding, examples, glossary/register — knowledge/*.md defaults; OPEN_ITEMS.
- **Analytics** (all roles): 7/30/90 day or custom UTC range; 4 KPI cards (conversations, confirmed resolved, handoff rate, cost per conversation) with change vs previous period, "low n" below `KPI_MIN_N`; charts: volume and language/day, busiest hours, outcomes/day, handoff causes, cost/day by model, model mix, routing reasons, most-cited knowledge, replies without source, tool calls; ⓘ tooltips; counts only, no customer text — README.md; USER_GUIDE.md.
- **Settings** (admins edit; others read-only, secrets masked): grouped env parameters with help text, ranges, live validation, cross-setting checks, old→new diff with required reason, applies next message with no restart (stored in SQLite `settings_values`, `app_settings.refresh()`); append-only `settings_revisions` history with revert; secrets (API keys) can be stored in DB (current value only; backups contain them); locked settings: STAFF_*, CONTENT_TWO_PERSON, REDACT_STORED, REPEAT_CONTACT_USE_IP, DB_PATH, MAX_CONCURRENT_MODEL_CALLS, EVAL_* — README.md.

#### /audit (Usage & audit) — pages/audit.py (244 lines)
- Totals and per-model tokens/cost for any period, daily cost chart, CSV download of usage log, list of all conversations with timestamped transcripts and per-reply cost, IP address and browser (UA) per reply (staff only, never sent to model) — README.md "Usage and cost audit".
- Budget panel: today/month spend vs `DAILY_BUDGET_USD`/`MONTHLY_BUDGET_USD`, 80%/100% crossings; "Thinking tokens (measurement)" table; per-model Reliability table (attempts, failures, fallbacks).
- Routing explanation per reply (`routing.explain`): screen verdict, tier, cost vs candidates, ineligible models, fallbacks.
- DSAR/Erasure section (editors): find conversations by identifiers (plate key etc.), export as JSON (downloadable), hard-erase with secure_delete + WAL truncate, recorded in `erasure_log` — README.md; GAP_CHECK S2d; pages/audit.py:217-244.

#### /feedback — pages/feedback.py (118 lines)
- Accuracy per model (share of rated replies marked helpful) and conversation outcome counts.
- "To review" queue of thumbs-rated replies (question, reply, comment, model, cost, IP/UA); editors can write a lesson and propose it (instruction-like text needs acknowledgement; verbatim customer text and PII are refused) or dismiss.
- "Unsupported figures" queue (replies with figures not in sources; `echoed:` labelled; mark Reviewed; optionally hide echo-only).
- Lesson capacity summary; link to Lessons page.
- "Support requests" table: **read-only `st.dataframe`** of all tickets: request id (REQ-n), created, kind, type, urgency, plate, phone, name, preferred call time, language, summary, reason, conversation id, handoff payload — pages/feedback.py:100-113. The `handoff_tickets` table (db.py:50 plus ALTERs for kind, request_type, plate, contact_name, contact_phone, preferred_contact_time, language, payload, idempotency_key) has no status, assignee, notes, or resolution columns.
- Conversation ratings list (latest 50, with comments).

#### /review (Weekly review and KPIs) — pages/review.py (188 lines), kpi.py
- Tabs: Weekly sample, KPIs.
- Weekly sample: stratified sample of chats (every thumbs-down, handoff, etc.) plus `REVIEW_RANDOM_SAMPLE` (12) random; editors record a finding per chat (tag, severity, disposition, intent), append-only `reviews` with versioned corrections; others read — README.md; USER_GUIDE.md; GAP_CHECK V2.
- KPIs: outcomes, handoffs, fallbacks, feedback, repeat contacts (`REPEAT_CONTACT_DAYS` 7; IP-based repeat locked off by default), cost; abandoned (`ABANDON_AFTER_HOURS` 24); "low n" caution; paired warnings.

#### /lessons — pages/lessons.py (122 lines), lessons.py
- Lifecycle: Proposed → Approved (linked golden-set case in evals/cases.jsonl, approver ≠ owner, always enforced) → Active (caps `LESSON_MAX_ACTIVE` 5, `LESSON_MAX_TOKENS` 400; review-by 90 days then expires) → Retired (final). Never deleted/edited; change = new proposal. "Promote to knowledge" copies the lesson to a draft knowledge item. Renderer v3: knowledge wins on conflict. Page sections: Proposed, Approved not active, Active, Retired (expander) — README.md; pages/lessons.py:104-122.
- Offline A/B: `python evals/lesson_ab.py --lesson-id 7` (mocked default; `--yes` live).

#### Handoff / human agent capabilities (answer to the key question)
- Only tickets. No agent inbox, assignment, status workflow (open/closed), SLA timers, internal notes, staff reply into chat, transfer, canned responses, or customer-facing ticket updates found in pages/ or db.py (`list_tickets` is a plain SELECT; no update function). Docs: "staff cannot reply inside a chat yet" (OPEN_ITEMS), "Handoff channel: ticket in SQLite shown in app banner" (SUPPORT_PLAN template), staff "see the requests on the feedback page" (README). `urgent` urgency (code-only) "must sort or highlight" in the staff ticket view — flagged as an open item (OPEN_ITEMS C1/S5 table), the table does not sort or highlight it.
- Staff call the customer back by phone (callback model); there is no email/CRM/helpdesk push (no integration code found).

### Inferences
- Ticket follow-up must happen outside Eva (phone), with no tracking of whether a ticket was handled, so handoff rate/resolution of human work is invisible.
- The Feedback page is the de facto ticket queue; Viewers and Editors see the same read-only data.

### Gaps
- Did not read full pages/*.py line by line (read key parts: feedback.py partially, structure greps of the others); sub-features such as exact filters on the audit conversation list not verified.
- Whether a ticket CSV export exists: only the usage log CSV and DSAR JSON export were found.

---

## What integrations exist (ticketing, CRM, email, WhatsApp, analytics export)?

### Takeaway
None to external business systems. Integrations are LLM providers (Anthropic, optional Gemini and Ollama), OIDC identity provider for staff sign-in, a website embed script, GitHub Actions CI, and cron-friendly ops commands. Export is limited to a usage-log CSV and a DSAR JSON.

### Cited Findings
- LLM providers: Anthropic (Haiku 5.5 tier 1, Sonnet 5.5 tier 2, always on; Opus 5.5 as eval judge), Gemini (needs `GEMINI_API_KEY` + `GEMINI_PAID_TIER_CONFIRMED=true`), local Ollama (`OLLAMA_HOST`, default qwen3:8b) — README.md "Models and cost routing". Per-message cost routing by tier, context window and estimated cost; failover, retries, circuit breaker, billing stop — README.md.
- Staff identity: OIDC provider (any `.well-known/openid-configuration`) via Streamlit `st.login` — README.md.
- Website embed: `static/eva-widget.js` — see above.
- Ticketing/CRM/email/WhatsApp/SMS/Slack/webhooks: none found in code or docs. Tickets live only in SQLite `handoff_tickets`.
- Analytics export: usage log CSV on /audit; DSAR JSON export; eval CSV (`run_evals.py --export`); no BI connector, no GA/product analytics, no scheduled report email, no webhook. Dashboards are in-app Streamlit (Admin > Analytics, /review KPIs). Logs are JSON via `logs.py` (turn id as request id) — GAP_CHECK O1.
- Ops: `ops.py backup|restore-test|health` (JSON output, exit 1 on failure; designed for cron) — README.md O5. Off-host backup copy is documented but not coded; Litestream, reverse-proxy config, FTS5 keyword fallback are "Recommendations only (not built, need approval)" — README.md.
- CI: `.github/workflows/tests.yml` runs pytest on Python 3.11 and 3.14; BRANCH_PROTECTION.md describes the required check — README.md.
- Deploy: Streamlit Community Cloud or any host; Community Cloud disk is ephemeral so history is lost on restart unless `DB_PATH` points to persistent storage — README.md "Deploy". Single Streamlit process recommended for live settings apply — README.md.
- Persistence is SQLite (22 migrations) with WAL; Streamlit + SQLite replacement is "gap (decision item)" O6 — GAP_CHECK.

### Inferences
- A gap analysis should treat ticketing handoff, CRM, messaging channels, email notification and analytics export/BI as all missing; the data (tickets, usage, KPIs) exists in SQLite and could feed them.

### Gaps
- No evidence of a read API / REST endpoint for Eva; none found (Streamlit only).

---

## Evaluation, quality, safety, compliance, ops (cross-cutting inventory)

### Cited Findings
- Golden set: `evals/cases.jsonl`, 61 cases (EL/EN, adversarial, should_handoff, safety_must_pass, required_tool, forbidden strings); validator + deterministic checks in `pytest -q` (mocked); live runs `python evals/run_evals.py --yes` (costs money; free estimate by default) with LLM judge `EVAL_JUDGE_MODEL` (must differ from answering models), results in `data/evals.db`, calibration script (`evals/calibrate.py`: kappa/sensitivity/specificity vs 30-50 human labels); first live run passed grounding cases G1–G4 — README.md; GAP_CHECK V1; OPEN_ITEMS.
- ~30 test modules under tests/ (all model clients mocked).
- Audit trails: `usage_log` (append-only, one row per API attempt, cost frozen, no text), `tool_audit` (arg hashes), `content_revisions` + `content_publications` (actor, reason), `settings_revisions`, `erasure_log`, `reviews`, `staff_activity` — README.md; CLAUDE.md; docs/DATA_MAP.md.
- Privacy/compliance: AI disclosure (Art. 50), PII redaction before model, retention purge (90 days), DSAR export/erase, Gemini paid-tier gate, data map in docs/DATA_MAP.md; open [COUNSEL] items for retention periods, lawful basis, DSAR identity verification, disclosure wording — OPEN_ITEMS.md.
- Budgets/limits: daily/monthly USD caps with 80% alert and degraded mode at 100%; per-conversation soft/hard caps; loop guard on tool calls; rate limits; concurrency limit (6) — README.md.
- Model lifecycle tracking: `config._LIFECYCLE` with retirement warnings 90 days ahead — README.md.

### Gaps
- Not covered in notes: docs/BEST_PRACTICES.md (79 KB) was not read in detail (it is the Anthropic-guide-derived recommendations; GAP_CHECK summarises its enhancements).

---

## Explicit limitations and "not built" items stated by the repo

### Cited Findings
- No staff reply channel/live human handoff ("staff cannot reply inside a chat yet") — docs/OPEN_ITEMS.md.
- No customer login/customer id; ticket carries only session conversation ids plus typed phone/plate — docs/OPEN_ITEMS.md.
- Page refresh still starts a new chat (open) — GAP_CHECK O5.
- Not built: FTS5 keyword-answer fallback tier when no model is available; Litestream; reverse-proxy config for WebSockets; `search_knowledge` tool/RAG/embeddings/sqlite-vec — README.md "Recommendations only"; docs/OPEN_ITEMS.md; docs/RETRIEVAL_TRIGGER.md.
- Not built: pass^k (k=3) for safety subset (each case runs once); shadow replay of recent conversations with/without a lesson; V4 experimentation/A-B variants (`variant_id` column exists but NULL) — OPEN_ITEMS.md; GAP_CHECK V4.
- Not built (S3): routing tool-enabled turns to the strongest model; throttling repeat offenders per session; separate staff process/port/VPN — OPEN_ITEMS.md.
- Not built: cascade signals beyond empty Gemini block (O2); off-host backup copy is documentation only; O6 leaving Streamlit/SQLite is a decision item — OPEN_ITEMS.md; GAP_CHECK O6.
- Output check withholds a flagged reply only after streaming starts, so partial text may be visible; buffering would remove streaming — OPEN_ITEMS.md.
- Handoff keyword lists do not cover Greeklish; "unresolved turn" definition (limit 3, offer after 2) provisional — OPEN_ITEMS.md.
- Medical, legal and insurance referral wording (S5) not part of the change — OPEN_ITEMS.md.
- Grounding check only covers amounts/durations (not dates or bare numbers) and is seed-wide (a figure counts as sourced if it appears anywhere in knowledge) — OPEN_ITEMS.md.
- Many content items remain `[CONFIRM]`: emergency numbers (112, 100, 1018), business hours/contact details, Greek wording and keyword lists, FAQ lines excluded from prompt until verified ("Never verified" go-live pass) — OPEN_ITEMS.md; README "Before go-live".
- Live-database content conflicts: existing DB still has older "Guardrails" and "Tools & escalation" wording until staff edit — OPEN_ITEMS.md.
- Streamlit Community Cloud disk is ephemeral; API keys stored via Settings sit in DB backups — README.md.
- Tool schemas allow only the `request_type` enum of 16 values; no tool for lookups, quotes, scheduling — config.py via README.md "Tools".
- Stale docs: docs/GAP_CHECK.md says admin is a shared-password gate and 23-case golden set; it was updated in places but the README/CLAUDE.md (per-person passwords/OIDC, 61 cases, 22 migrations) are current. SUPPORT_PLAN.md is an unedited Acme Insurance template and lists tools (get_quote, lookup_customer, get_order_status) that Eva does not have — conflict noted; treat README/code as authoritative.

### Gaps
- Dates of OPEN_ITEMS decisions are 2026-12-05/06; items may have changed since the last commit (clean tree at 93e9ca2).
