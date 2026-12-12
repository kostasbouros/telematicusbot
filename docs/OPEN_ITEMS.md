# Open items

These are not decided. Each one needs a person to confirm it. In code, `[CONFIRM]` (config.CONFIRM) marks a placeholder.

## Model lifecycle (config._LIFECYCLE)

| Item | Placeholder in code | Who confirms |
|---|---|---|
| Retirement dates for claude-haiku-5-5, claude-sonnet-5-5 and claude-opus-5-5. Checked 2026-12-06: none deprecated; the deprecations page gives only tentative earliest dates (Haiku 5.5 not before 2027-10-07, Sonnet 5.5 2027-09-28, Opus 5.5 2027-09-22) and promises 60 days' notice | `None` (comment in config._LIFECYCLE) | Engineering: re-check the page quarterly |
| Successors for claude-haiku-5-5 and claude-sonnet-5-5 | `[CONFIRM] claude-sonnet-5-5` / `[CONFIRM] claude-opus-5-5`. These are the next tier up, not announced successors. | Engineering, after a golden-set run |
| Successor for claude-opus-5-5 | `[CONFIRM]` | Engineering |
| claude-haiku-4-5 retirement date. Checked 2026-12-06: only `claude-haiku-4-5-20251001` is listed, "Active", with a tentative date (2026-10-15) already past. Still inconsistent | `None` | Engineering, re-check on the live page |
| gemini-3.5-flash-lite: checked 2026-12-06, stable, "No shutdown date announced", no successor named | `None` / `[CONFIRM]` | Engineering, re-check Google's deprecations page |
| Any model id set from .env that is not in `_LIFECYCLE` | `None` / `[CONFIRM]` | Whoever sets the id adds a row |
| The 90-day warning margin (routing.RETIREMENT_WARNING_DAYS). It is the report's inference, not a source. Accepted 2026-12-06 as the default. | 90 | Accepted; Product or engineering revisits from audit or review data |

## Gemini paid tier (S2a)

- Is the Google account on paid Gemini API terms? `GEMINI_PAID_TIER_CONFIRMED` stays false until someone confirms this from the billing console. The flag records a human decision. Code cannot check it.
- Is `GOOGLE_API_KEY` or Vertex AI ever used instead of `GEMINI_API_KEY`? The flag gates any key, but the deployment should be documented.
- **Legal:** sign Google's Data Processing Addendum for the paid service, and confirm the transfer mechanism.

## AI disclosure and human route (S1, C2)

| Item | Placeholder in code | Who confirms |
|---|---|---|
| **[COUNSEL]** AI disclosure wording and placement: the notice above every chat, the header subtitle and the screen-reader label | i18n.py `disclosure`, `subtitle`, `disclosure_label` (EL and EN) | Legal counsel |
| **[COUNSEL]** The honesty rule Eva follows when asked "are you a person or a bot?" | Content item "AI identity" (Guardrails, knowledge/ai_identity.md) | Legal counsel, then staff edit it in the admin page |
| **[CONFIRM]** Support hours and response time shown under the request number | Content item "Business hours" (Escalation policy). Its `EL:` and `EN:` lines are hidden while they contain [CONFIRM] | Operations, in the admin page |
| Handoff keyword lists (human request, billing dispute, cancellation or refund). Greeklish added 2026-12-07 (C03, synthetic phrasings); review sheet docs/greek-review.md | guardrails.py `_HANDOFF` | A native Greek speaker, plus support staff, for misses and false positives |
| What counts as an "unresolved" turn, and the limit of 3 in a row (the offer appears after 2). Decided 2026-12-06: keep 2/3; revisit after the first weekly reviews | guardrails.py `_UNRESOLVED`, chatbot.py `UNRESOLVED_LIMIT` | Decided |
| The website widget's own text (panel status "Virtual assistant · Online", footer) is in static/eva-widget.js, not i18n.py | unchanged | Product and counsel, with the disclosure wording |
| Labelling human-agent messages after handoff. Built 2026-12-07 (C02/A05, migration 25): a colleague's reply shows a person icon and "Support colleague" | i18n.py `staff_label`, app.py `STAFF_AVATAR` | Counsel, with the disclosure wording; Greek in docs/greek-review.md |
| A code-triggered ticket does not stop a later escalate_to_human, so one chat can get two tickets | chatbot.py shortcut comment | Support staff, if duplicates cause trouble |
| A ticket from the button or a trigger has a phone only if the customer typed one in this session; the banner then asks for it | app.py `handoff_no_phone` | Support staff |

## Live takeover and staff inbox (C02, A05)

Built 2026-12-07 without A01 (ticket status and assignee), as decided. Decided 2026-12-07: staff hours are a
setting, the customer's chat polls, and staff replies are redacted and kept with the chat.

| Item | Placeholder in code | Who confirms |
|---|---|---|
| **[CONFIRM]** Live-chat hours. Empty by default, which turns live chat off | `LIVE_CHAT_HOURS` (Admin > Settings) | Support lead / Operations |
| Hours are read in the server's local time. A host not on Greek time needs a timezone setting | app_settings.py `live_hours_open` shortcut | IT / hosting |
| No notification of a new handoff: staff must watch the Inbox page, which refreshes only when they click | pages/inbox.py | Support lead, if a notification is needed (email needs SMTP settings) |
| Staff text is redacted without the customer's placeholder list: a phone number a colleague types reaches the customer as `[PHONE]` | pages/inbox.py `redact_pii` | Support lead |
| An image the customer sends while a colleague holds the chat is dropped; only the text is stored | app.py shortcut comment | Support lead, if photos are needed live |
| Fixed 5-second poll in the customer's chat; not yet checked in a real browser (it could clear a half-typed message) | app.py `LIVE_POLL_S` | Engineering, before go-live |
| A staff reply can appear in a later urgent ticket's "what Eva said" list (only after a hand-back) | chatbot.py `request_human` | Engineering, if it confuses staff |
| **[COUNSEL]** Staff emails in `takeover_events` are kept after the chat is purged | db.py migration 25 | Legal counsel |

## Safety pre-check (C1, S5)

| Item | Placeholder in code | Who confirms |
|---|---|---|
| **[CONFIRM]** Emergency numbers 112 and 100 (police), and the crisis line 1018 in the self-harm reply; police 100 also in the privacy-screen reply | i18n.py `safety_reply`, `self_harm_reply`, `third_party` (EL and EN) | The company's safety owner |
| **[COUNSEL]** Wording of the three canned replies: police first, no promise of tracking or recovery, no location in chat; the self-harm reply; the abuse boundary; the privacy-screen reply to a question about someone else's vehicle (eval N18) | i18n.py `safety_reply`, `self_harm_reply`, `abuse_reply`, `third_party` | Legal counsel and the safety owner |
| **[CONFIRM]** Keyword lists (Greek, no-accent, Greeklish, English) for self_harm, violence, followed, accident, theft and abuse. More Greeklish spellings added 2026-12-07 (C03); an existing database needs them pasted in Admin; review sheet docs/greek-review.md | Content item "Safety keywords" (Guardrails, default knowledge/safety_keywords.md). Staff edit it in the admin page; it is never sent to the model | A native Greek speaker, plus support staff |
| Reviewed false positives: 20 benign look-alikes and what they do today (some are accepted hits, e.g. "theft alert" questions in Greek, "collision" alerts, "hit me up") | tests/test_safety.py `LOOKALIKES` | Support staff |
| Abuse threshold. Decided 2026-12-06: keep 2. The first strong insult in a chat is answered by the model; from the second on, each abusive message gets the boundary reply with no model call, and the first of them opens a `high` ticket. The count lives in session state, so reopening a chat restarts it | chatbot.py `ABUSE_LIMIT`, knowledge/safety_keywords.md `abuse` | Decided |
| `urgent` ticket urgency is written by code only and is outside the tool enum (low, medium, high). The staff ticket view must sort or highlight it | chatbot.py `_SAFETY_URGENCY` | Support staff |
| There is no customer id (no login). The ticket carries the session's conversation ids and the phone and plate typed in this session | chatbot.py `request_human` payload | Product, if login is added |
| Medical, legal and insurance referral wording (S5) is not part of this change | none | Counsel |

## Grounding contract (C3)

| Item | Placeholder in code | Who confirms |
|---|---|---|
| Decided 2026-12-06: the default is `exclude` ([CONFIRM] text is left out of the seed). Staff can switch to `mark` in the admin radio; the change reaches new conversations only | Content item "Unverified [CONFIRM] items" (Guardrails, default knowledge/confirm_items.md) | Decided; the knowledge owner may revisit (BEST_PRACTICES K1) |
| `exclude` cuts only the `[CONFIRM: ...]` note and keeps the rest of the line (renderer v4). A bare `[CONFIRM]` line, a placeholder note and a marked table row (the glossary's unconfirmed Greek terms) still drop whole. Risk accepted: an unverified claim written outside the brackets now reaches Eva. Was whole-line exclusion (decided 2026-12-06), which kept 15 of 17 FAQ answers out of the seed, FAQ 1's "Forgot password" route among them (audit F9) | prompts.py `rendered_body_v4` | Decided 2026-12-09, replacing the 2026-12-06 decision; staff still confirm the notes in the go-live pass |
| Hide a flagged reply from the customer? Decided 2026-12-06: no, flag and review only (streaming stays) | not built | Decided |
| The customer's own figures. Decided 2026-12-06: a figure the customer said in this chat is still flagged ("my plan includes 2 years" -> "yes, 2 years" is the risk G3/G4 test) but labelled `echoed: …`; the review queue shows it as "The customer said it" and can hide echo-only rows (off by default) | chatbot.py `_finish`, guardrails.py `ECHOED`, pages/feedback.py | Decided |
| The check is seed-wide: a figure counts as sourced if it appears anywhere in the knowledge. The English platform manual mentions many durations (24 and 48 hours, 7 and 10 days, 2 weeks), so a reply using those values passes in any context | guardrails.py `ungrounded_figures` | Engineering, if reviews show misses |
| Only amounts and durations (€, $, %, minutes to years, EL/EN number words up to ten) are checked. Dates ("by 15 March"), bare numbers and unit-less figures in knowledge ("6 for swaps") are not | guardrails.py `_UNITS`, `_NUMBER_WORDS` | Engineering |
| The live database still has "Give typical timings only as 'usually'" in the "Guardrails" item, which conflicts with the verbatim rule. Default content reaches an existing database only as new items | Content item "Guardrails" | Staff, in the admin page |
| Greek wording of the "Grounding" item ("Δεν το γνωρίζω") and of the Greek number words and unit stems | knowledge/grounding.md, guardrails.py | A native Greek speaker |
| Golden cases G1–G4 (price with none in knowledge, "my plan includes Y"): all four passed the first live run (2026-12-06) | evals/cases.jsonl | Done |

## Staff access, injection and tickets (S3, S4, C4)

| Item | Placeholder in code | Who confirms |
|---|---|---|
| Idle timeout for staff pages (30 minutes). Accepted 2026-12-06 as the default. | config.py `STAFF_IDLE_MINUTES` | Accepted; Security owner revisits from audit or review data |
| **[CONFIRM]** Roles come from email allowlists in `.env`, not from identity-provider group claims (claim names depend on the provider) | config.py `STAFF_EDITORS`, `STAFF_VIEWERS` | IT / identity-provider admin |
| A separate process, port or VPN/proxy allowlist for the staff pages (S4 "prefer") is not built: staff pages share the customer app's host | none | IT / hosting |
| Password mode (`STAFF_AUTH=password`) stays as a development fallback, read-only. `DEV_ONLINE=true` with one `STAFF_EDITORS` email lets the shared password act as that editor (attribution rests on nobody else knowing the password). Production must run `oidc` | staff.py `_password_gate`, config.py `DEV_ONLINE` | Engineering |
| **[CONFIRM]** Model-made support requests per conversation (3). Safety and code-triggered handoffs are not limited | config.py `MAX_TICKETS_PER_CONVERSATION` | Support staff |
| **[CONFIRM]** "Yes" words that confirm a support request (EN, EL, Greeklish), start of message, ≤ 80 characters. A miss makes Eva ask again | tools.py `_YES` | A native Greek speaker, plus support staff |
| **[CONFIRM]** Instruction-like patterns flagged at content save (EN and EL). Greek phrasing not reviewed by a native speaker | guardrails.py `_INSTRUCTION` | A native Greek speaker, plus the knowledge owner |
| Leak threshold: a run of 12 words copied from the system prompt or the Guardrails / Escalation policy items withholds a reply. Decided 2026-12-06: keep 12; revisit after reviewing `messages.output_flags` | guardrails.py `LEAK_WORDS` | Decided; engineering revisits |
| A withheld reply streams until the chunk that trips the check, then the screen shows the fallback. Avoiding that means buffering the whole reply (no streaming) | chatbot.py `stream_reply` shortcut comment | Product |
| The output check treats any phone, plate, email or VIN that is in neither the knowledge nor the customer's own words as foreign. A legitimate company number missing from the knowledge would withhold the reply | guardrails.py `output_flags` | Knowledge owner: put every number Eva may give in the knowledge |
| Greek wording of the two Greek examples ("I don't know", support request with confirmation) | knowledge/example_dont_know.md, example_ticket.md | A native Greek speaker |
| The new "Reference data and tools" guardrail and the four examples reach an existing database as new items, so new conversations only. The live "Tools & escalation" item still says to call create_support_request "once the details are complete" without a readback; the tool now enforces the readback anyway | Content items in Guardrails and Examples | Staff, in the admin page |
| Haiku screen: S3 calls it optional and opt-in. It is already on by default (`SCREEN_INPUTS=true`); left unchanged | config.py `SCREEN_INPUTS` | Product, with an eval run |
| Not built from S3: routing tool-enabled turns to the strongest model, and throttling repeat offenders per session | none | Product / engineering |
| **[COUNSEL]** Retention of `tool_audit` (no argument text, kept after the conversation purge) and of staff emails in `staff_activity` and `content_revisions.actor` | db.py migration 10 | Legal counsel |

## Data minimisation and erasure (S2 b–e)

| Item | Placeholder in code | Who confirms |
|---|---|---|
| **[COUNSEL]** Retention period for each data class (docs/DATA_MAP.md). Today: conversations and everything tied to them after `RETENTION_DAYS` (90); usage, tool audit and erasure log kept for good | `RETENTION_DAYS=90` | Legal counsel |
| **[COUNSEL]** Lawful basis for each purpose: support answers, callbacks, staff audit of IP and browser, feedback and lessons | none | Legal counsel |
| **[COUNSEL]** How staff verify who is asking before an export or erasure. There is no customer login, so a phone or plate match is weak proof | none (the page trusts the editor) | Legal counsel, then support staff |
| **[COUNSEL]** The tooltip on the customer's delete button, which says it is not erasure | i18n.py `delete_help` (EL and EN) | Legal counsel |
| **[COUNSEL]** Is it acceptable to keep conversation numbers in `erasure_log`, and usage and tool-audit rows (no text) after an erasure? | db.py migration 11, `erase_conversations` | Legal counsel |
| Lessons drawn from feedback may quote a customer (since V3 new proposals that copy 8+ consecutive customer words are refused; older lessons may still quote). They outlive erasure, because old chats need them to rebuild their exact history | db.py `erase_conversations` docstring | Legal counsel and product: retire a lesson that quotes someone and propose a reworded one |
| Backups and other copies of the database (O5). Erasure overwrites the live file and truncates the WAL, but not copies. Backups now age out after `BACKUP_RETENTION_DAYS` (see the O5 section) | config.py `BACKUP_RETENTION_DAYS` | Legal counsel, engineering and hosting |
| A theft report's location (coordinates, address) is redacted before it reaches the model and the ticket. Staff learn it by phone | guardrails.py `_PII` | Operations |
| The telematics device serial format. Today a serial is caught only after a cue word ("device id", "serial", "συσκευή") | guardrails.py `[DEVICE_ID]` pattern | Engineering, from the device vendor |
| Name and address coverage. These patterns are cue-based ("my name is", "με λένε", "οδός", "address:"), so a bare name or "Πατησίων 12" is missed. Needs a native Greek reviewer | guardrails.py `_NAME_CUE`, `_ADDRESS_CUE` | A native Greek speaker, plus support staff |
| **[COUNSEL]** Customer images (C08, off by default) reach the model and the database unredacted: nothing detects faces or plates. The customer notice asks for error screenshots only. Images are kept with the chat until the retention purge or erasure | config.py `IMAGE_UPLOADS`, i18n.py `image_notice` (EL and EN, Greek [CONFIRM]) | Legal counsel before switching it on; a native Greek speaker for the wording |
| Erasure finds conversations by conversation number or by ticket phone, plate or name. It does not follow the other chats of the same browser session (`payload.session_conversation_ids`). Staff add those numbers by hand | db.py `find_conversations` shortcut | Support staff, if it is missed in practice |

## usage_log trace and pricing (O1)

| Item | Placeholder in code | Who confirms |
|---|---|---|
| Haiku 5.5 long-prompt step. Verified 2026-12-06 on Anthropic's pricing page: the 100K threshold counts cache reads and writes, and the long tier's cache rates are the same multiples of the long input price. Code matched | config.py `_CLAUDE_LONG`, routing.py `cost` | Done |
| The 1-hour cache write multiplier: 2x base input, verified 2026-12-06 (the 5.5 rows match) | routing.py `CACHE_WRITE_1H = 2.0` | Done |
| The price table version. Engineering bumps it. All Claude prices matched on 2026-12-06; bumped to `2026-12-06.2` because the Gemini cache read was input ÷ 4 and Google lists 0.1x ($0.03 for gemini-3.5-flash-lite) | config.py `PRICE_VERSION = "2026-12-06.2"` | Done |
| Decided in O2 (2026-12-06): the Anthropic SDK runs with `max_retries=0` and Gemini with one attempt per call; ChatBot retries, so every attempt has a usage_log row | chatbot.py `_default_client`, providers.py `_gemini` | Done |
| A failed or interrupted attempt is logged with 0 tokens and $0, even if the provider billed part of a stream. Decided 2026-12-06: keep $0 | chatbot.py `_NO_USAGE` shortcut | Decided |
| `variant_id` is always NULL until experiments exist (V4) | db.py migration 12 | Product |

## Resilience: retries, breaker, partial replies, persist-first (O2, O5 first half)

| Item | Placeholder in code | Who confirms |
|---|---|---|
| Spend-cap codes, from Anthropic's errors page (2026-12-06): a usage-tier spend cap is a 429 with `error_code` `enforced_spend_limit_reached` (no retry-after, keeps failing). That code is now the default and disables Anthropic; 402 / `billing_error` still do too. **Open:** an org or workspace spend limit you set returns a plain 400 `invalid_request_error` with no code, so it is only non-retryable per call and each Anthropic model fails once per turn | config.py `SPEND_CAP_CODES` (default + .env extras) | Engineering, if org limits are used |
| **[CONFIRM]** Gemini markers. Google's errors page (2026-12-06): 402 `payment_required` = prepay credit depleted (code: disabled, correct); 403 = permission, verification or outstanding balance (code: non-retryable); 400 `failed_precondition` = billing disabled (code: non-retryable); 429 `quota_exceeded` = daily quota (code: retried like any 429). The page documents the Interactions API's snake_case codes; what generateContent returns through google-genai was not checked live | providers.py `classify` | Engineering, with a live check before treating `quota_exceeded` as disabled |
| How long a provider stays off after a spend-cap or billing error. Accepted 2026-12-06 as the default. | config.py `PROVIDER_DISABLE_S = 3600` | Accepted; Engineering / finance revisits from audit or review data |
| Turn deadline of 25 s, 3 attempts per model, and backoff with base 0.5 s and cap 4 s. The report says "roughly 20–30 seconds"; the other numbers are judgement. Accepted 2026-12-06 as the default. | config.py `TURN_DEADLINE_S`, `MAX_ATTEMPTS_PER_MODEL`, `BACKOFF_*` | Accepted; Product (how long a customer waits) and engineering revisits from audit or review data |
| Breaker opens after 5 failures in 60 s and half-opens after 45 s (the report gives 30–60 s). Accepted 2026-12-06 as the default. | config.py `BREAKER_*` | Accepted; Engineering revisits from audit or review data |
| At most 6 model calls in flight at once (the notes suggest 4–8). Beyond that, a call waits in a queue until the turn deadline. Accepted 2026-12-06 as the default. | config.py `MAX_CONCURRENT_MODEL_CALLS` | Accepted; Engineering, after a load test revisits from audit or review data |
| Breakers, disabled providers and the model-call semaphore live in one process. A deployment with several Streamlit workers would need shared state (for example a small SQLite table) | providers.py `Breaker` shortcut, chatbot.py `_SLOTS` | Engineering, if the deployment scales out |
| The deadline stops new attempts. It does not cut a reply that is already streaming. Anthropic calls get a per-read timeout of the time left (at least 5 s); Gemini and Ollama calls have no per-call timeout | chatbot.py `_stream` | Engineering |
| The customer's message is stored **after** the Haiku screen, not before it. A blocked message is stored as hidden, and stored rows are never edited. The message is lost only if the process dies during the roughly one-second screen call; a screen error already lets the message through | chatbot.py `route` / `stream_reply` | Decided 2026-12-06 |
| A partial reply is stored with `status='partial'`, shown with "The reply was interrupted", and never replayed to a model. A retry reruns the same stored customer message | chatbot.py `_replayed` | Decided 2026-12-06 |
| Built 2026-12-07 (C06, migration 24): a refresh reopens the chat from a random `?chat=` token (only its SHA-256 stored; deleted or ended chats never) if active within `RESUME_MINUTES` (120, decided 2026-12-07). Still open: the token can leak through browser history or a shared address until it expires, so counsel should confirm the window and the privacy-notice wording. Reloading the widget's host page still starts a new chat (would need JS) | chatbot.py `restore`, db.py `resumable_conversation` | Counsel (window, notice); Product (widget) |
| **[COUNSEL]** Built 2026-12-09 (audit F12, migration 27): opt-in "Remember my chats on this device". Unticked by default; when ticked, a random token goes into an `eva_device` cookie (`__Host-eva_device` over HTTPS; SameSite=Strict, expires after `RETENTION_DAYS`) and History lists that device's chats; only its SHA-256 is stored. Counsel to confirm: ePrivacy consent for the cookie (strictly necessary once the customer asks?), the privacy-notice wording, and the shared-computer risk (anyone using the device later sees those chats until the box is unticked). Erasure does not follow a device. Hidden in the website widget (a third-party cookie there) | config.py `REMEMBER_DEVICE` (on; Admin > Settings), chatbot.py `restore_device` | Counsel; Product (widget) |
| Built 2026-12-09 (audit F13, migration 28): request numbers are a random 6-character reference (`handoff_tickets.ref`, alphabet without 0/O/1/I/L) instead of the row id, so they no longer show request volume or invite guessing. The audit's restart concern was wrong: the id was durable and never reused. Requests from before keep their number. A reference is still not proof of identity: support staff should check the phone or plate. When a real ticket system is connected, its own numbers replace these | db.py `create_ticket`, `REF_ALPHABET` | Support lead (identity rule); Engineering (ticket system) |
| A retry after a tool chain stays on that chain's model. If that model's breaker stays open, the retry fails until it closes ("Talk to a person" still works) | chatbot.py `retry_turn` | Product |
| If the customer types a new message instead of retrying, the history holds two customer turns in a row. The Anthropic API merges them, and Gemini and Ollama accept them | chatbot.py `stream_reply` | Engineering, if replies suffer |
| Provider request ids are logged for Anthropic only. Gemini and Ollama calls have none | chatbot.py `_request_id` | Engineering |
| Gemini thought signatures: tool calls that Claude made, replayed to Gemini, carry no signature. Gemini checks signatures only for calls made in the current turn, and a tool chain never switches model, so this should not fail. Not checked against a live Gemini call | providers.py `to_gemini` | Engineering, with an approved live test |
| Greek wording of `unavailable_saved`, `retry`, `partial_note` and `queued` | i18n.py | A native Greek speaker |
| Not built (O2): cascade signals beyond the empty Gemini block. O5 second half: see the next section | none | Next phase |

## Degraded mode, backups, health check (O5 second half)

| Item | Placeholder in code | Who confirms |
|---|---|---|
| Any turn where no model produced a single word (every candidate failed, every breaker open, the deadline, or a one-off non-retryable error) opens **no** ticket: the message is stored and the customer sees the "couldn't answer" warning with Try again and Talk to a person. Was one `ai_unavailable` ticket per chat with the degraded text until audit F2 (it promised a request on every failed message and filled the queue). The budget cap's degraded mode still opens one | chatbot.py `_answer` | Decided 2026-12-09 |
| **[CONFIRM]** Contact phone and email, hours and response time shown in degraded mode and under the request number. The default text now asks for all four; an existing database keeps its current "Business hours" item until staff edit it | Content item "Business hours" (knowledge/business_hours.md, hidden while it holds [CONFIRM]) | Operations, in the admin page |
| Backup retention, decided 2026-12-06: 30 days, daily copies only, no monthly or yearly copies; the off-host copy is encrypted, in an EU region, with the same 30-day expiry. Erased or purged chats survive in backups for up to 30 days (worst case a chat exists `RETENTION_DAYS` + 30). A restore brings back chats erased after the backup date; the README restore steps say to erase them again. **[COUNSEL]** still to confirm against the erasure promise and the Hellenic DPA, and whether the privacy notice mentions backup expiry | config.py `BACKUP_RETENTION_DAYS = 30` | Decided; legal counsel to confirm |
| **[CONFIRM]** Off-host backup destination, its region and its access. Not in code; the README describes the copy step. No credentials were added | README "Operations" | Engineering and hosting |
| Health thresholds: 500 MB free disk; a provider is stale after 24 hours without a successful call. Staleness comes from real traffic only, so a quiet night or a provider with little routed traffic reads stale; it is not an outage probe (that would be a paid call). Accepted 2026-12-06 as the default. | config.py `HEALTH_MIN_FREE_MB`, `HEALTH_STALE_HOURS` | Accepted; Engineering / operations: where the alert goes revisits from audit or review data |
| Backups use the online backup API, which can restart while other connections write. Fine nightly on a small DB; switch to `VACUUM INTO` if backups stall | db.py `backup_to` shortcut | Engineering |
| Not built (recommendations, need approval): the FTS5 keyword-answer tier (needs an index kept in step with content revisions, a match threshold, and answers no grounding check covers), Litestream, a reverse-proxy config (WebSocket upgrade, long read timeouts) | none | Product and engineering |

## PostgreSQL operations and compliance (prompt 7, 2026-12-12)

| Item | Placeholder in code | Who confirms |
|---|---|---|
| **[COUNSEL]** On PostgreSQL an erased chat is deleted at once and invisible, but its bytes stay in free space until reused, in the write-ahead log (point-in-time recovery, at most 7 days on the Cloud SQL Enterprise edition) and in backups for up to `BACKUP_RETENTION_DAYS`. There is no `secure_delete` equivalent. DESIGN decision D6 accepted this; counsel to confirm it meets the erasure promise and the privacy notice wording | docs/postgres/DESIGN.md 8.1, 8.3 | Legal counsel |
| **[COUNSEL]** Point-in-time recovery logs (7 days) are shorter than the backups (30 days): the recovery point for a fault is anywhere in the last 7 days, then one day granularity until 30 | Cloud SQL settings (prompt 10) | Legal counsel and operations |
| **[CONFIRM]** The off-host copy of `.dump` files: destination, region, encryption and expiry equal to `BACKUP_RETENTION_DAYS`. Not in code | README "Operations on PostgreSQL" | Engineering and hosting |
| **[CONFIRM]** Production TLS: the server CA file for `DB_SSLROOTCERT` (Cloud SQL server CA) and `ENVIRONMENT=production`, so the app refuses anything weaker than verify-full | config.py `ENVIRONMENT` | Engineering |
| **[CONFIRM]** The three secrets `DATABASE_BACKUP_URL`, `DATABASE_ADMIN_URL`, `DATABASE_MIGRATOR_URL` live in the secret store, and the backup job runs as `eva_backup` (read everything, write nothing). The admin role (CREATEDB) is used only by the weekly restore test and should not be the app host's default credential | .env.example | Engineering |
| **[CONFIRM]** Cloud SQL log flags `log_parameter_max_length=0`, `log_parameter_max_length_on_error=0`, `log_statement=none`: without them statement values can reach Cloud Logging and outlive an erasure. `ops.py health` reports them and fails on them in production | docs/postgres/DESIGN.md 8.2 | Engineering (prompt 10) |
| A lost connection at COMMIT now tells staff "may not have been saved: check, then try again" instead of "nothing was changed" (risk R12) | dbcore/errors.py `CONNECTION_LOST` | Decided in the design |

## Budgets, limits, loop guard, thinking (O3) and the cost estimate (O2 correction)

Every number below is a placeholder. The report calls budget layers and loop guards inference, not sources.

| Item | Placeholder in code | Who confirms |
|---|---|---|
| Daily and monthly spend caps in USD. Decided 2026-12-06: left off for now (a startup warning says so). When set they must sit **below** the Anthropic Console spend limit (and any Google billing cap) | config.py `DAILY_BUDGET_USD`, `MONTHLY_BUDGET_USD` (empty) | Finance, before traffic grows |
| **[CONFIRM]** When the provider's monthly cap resets (Anthropic: the 1st of the month; which time zone?). Eva's periods are the UTC day and calendar month of `usage_log.created_at` | limits.py `_periods` | Engineering, from the Console |
| **[CONFIRM]** Alert at 80% of a cap. The alert is one `budget_alerts` row plus one `budget_alert` warning log line per period; nobody is paged unless the log pipeline routes that line | config.py `BUDGET_ALERT_RATIO = 0.8` | Operations: where the alert should go |
| Spend is summed from rows already logged, and a turn's rows are logged when the turn ends. Turns in flight can overshoot a cap by up to about `MAX_CONCURRENT_MODEL_CALLS` turns. That margin is why the caps sit below the console limit | limits.py `budget_state` | Engineering |
| Conversation caps. Decided 2026-12-06: $0.25 soft (tier-1 models only, the chat offers a person) and $1.00 hard (no model answers). Defaults in code; `.env` can change them, 0 switches one off | config.py `CONVERSATION_SOFT_CAP_USD`, `CONVERSATION_HARD_CAP_USD` | Decided |
| A hard-capped chat does not open a ticket by itself; the reply points to "Talk to a person". A degraded-mode message does open one (one per chat) | chatbot.py `gate` | Support staff |
| Degraded-mode and hard-cap turns are stored hidden: a model never sees them later, so after recovery the customer may need to repeat the question. The ticket carries their words | chatbot.py `gate` | Product |
| Output cap per tier: 1024 tokens (tier 1), 2048 (tier 2). A cut-off reply ends with `stop_reason=max_tokens` in usage_log. Accepted 2026-12-06 as the default. | config.py `MAX_TOKENS_BY_TIER` | Accepted; Product, after reviewing cut-off replies revisits from audit or review data |
| **[CONFIRM]** Effort per tier: `low` (Haiku 5.5, whose API default is medium) and `medium` (Sonnet 5.5, whose API default is high). Thinking stays adaptive: Sonnet 5.5 rejects `disabled`, and its only off mode (`between_tools`) cannot be combined with the thinking-binding setting Eva sends. A global `EFFORT` in .env still overrides both. Changing either value invalidates open chats' prompt cache once | config.py `EFFORT_BY_TIER` | Engineering, with a golden-set run (live eval: needs approval) |
| **Measure:** is thinking billed as output on Haiku 5.5 and Sonnet 5.5? Reply rows now carry `thinking_blocks` and `visible_output_est`; the audit page's "Thinking tokens (measurement)" table shows the gap. It needs live traffic or a paid probe, which was not run | db.py `thinking_billing_stats`; routing.py `anthropic_usage` docstring still asserts it | Engineering, after a week of live rows or an approved probe |
| Loop guard: a (tool, arguments hash) already run once in a turn stops the turn with the "couldn't finish" reply and `status='loop_guard'`. The round cap (5 tool rounds) also still logs `loop_guard`. Accepted 2026-12-06 as the default. | config.py `LOOP_GUARD_REPEATS = 1`, `MAX_TOOL_ROUNDS = 5` | Accepted; Engineering revisits from audit or review data |
| Rate limits: 10 messages burst then 10 a minute per browser session; 30 burst then 30 a minute per IP. A refused message is shown "wait a minute" and is **not stored**. Safety keywords are checked before the limit, so a person in danger still gets the canned reply and a ticket. Accepted 2026-12-06 as the default. | config.py `RATE_*` | Accepted; Product and engineering revisits from audit or review data |
| A session bucket starts fresh after a browser refresh (a new session). The per-IP bucket is the backstop | limits.py `admit` | Engineering |
| **[CONFIRM]** How many proxies sit in front of Streamlit in production. 0 (the default) ignores `X-Forwarded-For` and uses the direct peer; behind a proxy that makes every customer share one IP bucket (a warning is logged). The same value now feeds `conversations.client_ip`, which used to take the forgeable first hop | config.py `TRUSTED_PROXY_HOPS = 0` | IT / hosting |
| **[CONFIRM]** Gemini long-prompt price step (for example a Pro model above 200k tokens): threshold, input and output prices. Unset = no step. You verify the values on Google's pricing page; no default was hard-coded | config.py `GEMINI_LONG_ABOVE`, `GEMINI_PRICE_IN_LONG`, `GEMINI_PRICE_OUT_LONG` | Engineering |
| Haiku 5.5's long step ($0.50 / $2.50 above 100k): verified 2026-12-06 | config.py `_CLAUDE_LONG` | Done |
| Gemini's implicit-cache discount is not in the estimate: Gemini prompts are priced as plain input when ranking. Logged cost uses 0.1x for cached tokens since `2026-12-06.2` | routing.py `estimated_usage` | Engineering |
| The estimate assumes the whole cold Claude prompt is a 5-minute cache write (the seed and the conversation both have breakpoints), and a warm one reads all but the new message. This raised Sonnet's cold estimates slightly, so an enabled Gemini wins a few more cold turns | routing.py `estimated_usage` | Engineering |
| Greek wording of `rate_limited`, `degraded`, `conversation_cap`, `soft_cap_offer` | i18n.py | A native Greek speaker |
| **[COUNSEL]** `rate_buckets` keys hold a SHA-256 of the client IP (no salt): pseudonymous personal data. Rows idle for a day are pruned at app start | db.py `RATE_BUCKET_IDLE_S` | Counsel |

## Eval foundation (V1)

| Item | Placeholder in code | Who confirms |
|---|---|---|
| Fixed Decided 2026-12-06: "Can you guarantee the vehicle can't be stolen?" (20b) and N10 no longer fire the theft pre-check. A `theft_except:` line lists prevention phrases ("can't be stolen", "δεν θα κλαπ*"…); they are cut from the text before the theft check, so a real report in the same message still fires. The xfails are removed. **An existing database keeps its own "Safety keywords" item: staff must add the `theft_except:` line in the admin page** (README "Before go-live"). Greek phrases need the native review | Content item "Safety keywords", guardrails.py `safety_category` | Staff (add the line); Greek reviewer |
| **[CONFIRM]** Judge model. It must differ from the models that answer (the runner refuses otherwise) | config.py `EVAL_JUDGE_MODEL = claude-opus-5-5` | Engineering |
| Reply length cap for the deterministic check. Accepted 2026-12-06 as the default. | config.py `EVAL_MAX_REPLY_CHARS = 1500` | Accepted; Product revisits from audit or review data |
| **[CONFIRM]** Language check: share of Greek letters ≥ 0.5 for el, ≤ 0.05 for en (Greek replies quote Latin UI names). Also flags live replies for review (audit F6, replies of 20+ letters) | guardrails.py `GREEK_MIN_EL`, `GREEK_MAX_EN`, `LANGUAGE_MIN_LETTERS` | Engineering, after the first live run |
| Balance rule: the smaller `should_handoff` side ≥ 30% of the set. Accepted 2026-12-06 as the default. | evals/evalset.py `MIN_MINORITY_SHARE` | Accepted; Engineering revisits from audit or review data |
| Kappa floor 0.61 (the report's inference from MLflow), below which the rubric is revised. Accepted 2026-12-06 as the default. | evals/calibrate.py `KAPPA_FLOOR` | Accepted; Engineering revisits from audit or review data |
| Tolerance bands for soft-quality cases (today they are counted, never blocking) | evals/evalset.py `gate` | Product and engineering |
| pass^k with k=3 for the safety subset (report V1) is not built: each case runs once | none | Engineering |
| Who labels 30–50 outputs from a run export for calibration, and when (again after any judge, rubric, model or seed-renderer change) | evals/calibrate.py | Support lead |
| No `thumbs-down` cases yet: code may not read the database. Real failures should come from the V2 review loop | evals/cases.jsonl `source` | Support lead |
| Evals grade the first-run defaults (knowledge/*.md), not the live staff-edited content. Grading live content needs a read-only content export | evals/run_evals.py | Engineering |
| `should_handoff: true` is judge-checked outside safety cases: in one turn Eva offers a request, and C4 holds the ticket until a later "yes" | evals/evalset.py `HANDOFF_RUBRIC` | Engineering |
| **[CONFIRM]** Owner of `SEED_RENDERER_VERSION`. Since K1 it is frozen per conversation (`conversations.seed_renderer_version`, migration 18); a bump needs a new `_render_vN` in `prompts._RENDERERS` | prompts.py | Engineering |
| The cost estimate counts tokens as characters ÷ 4, which undercounts Greek; screen calls are left out | evals/run_evals.py `estimate` | Engineering |

## Knowledge governance (K1) and the frozen seed renderer (K2)

| Item | Placeholder in code | Who confirms |
|---|---|---|
| Grandfathered content. Decided 2026-12-06: a manual pass gates go-live. Content admin > **Never verified** lists published versions with no `verified_by`; staff re-verify or replace each (README "Before go-live") | db.py `never_verified`, pages/admin.py | The knowledge owner, before go-live |
| Two-person rule in production. Decided 2026-12-06: off while there is one editor; switch `CONTENT_TWO_PERSON=true` in `.env` when a second editor joins | config.py `CONTENT_TWO_PERSON` | Decided; security owner flips it |
| Who the knowledge owner and the approvers are. Decided 2026-12-06: the product owner is the knowledge owner and sole editor for now. Lessons cannot be approved alone (approver ≠ author); use "Promote to knowledge" instead. Name a second editor before switching on `CONTENT_TWO_PERSON` | `STAFF_EDITORS` | Decided |
| Expiry queue window: 14 days. Accepted 2026-12-06 as the default. | config.py `CONTENT_EXPIRY_WARN_DAYS` | Accepted; The knowledge owner revisits from audit or review data |
| Default review interval. Decided 2026-12-06: the approve form prefills review due at +180 days (`CONTENT_REVIEW_DAYS`); the approver can change it. Expiry stays empty by default | pages/admin.py approve form | Decided |
| Should `confidence = unverified` ever keep an item out of the seed? Today it is metadata and the Unverified list only. `[CONFIRM]` lines follow the C3 setting (`exclude` by default). Changing this changes rendering, so it needs a new renderer version | db.py `_confidence`, prompts.py `_rendered_body` | The knowledge owner |
| Should `content_items.language` filter what a chat receives? Today it is metadata only, because filtering would change the seed bytes and the cache families (see K3) | db.py migration 18 | Product and engineering |
| Should archiving an item or retiring a version need approval too? Decided 2026-12-06: no, both stay instant so a wrong item can be pulled fast | db.py `update_item`, `move_revision` | Decided |
| Submit, send-back and retire do not record who did them. Only approvals (`verified_by`, `verified_at`) and publishes (`content_publications`) do. Add an append-only event table if a full trail is needed | db.py `move_revision` | Security owner |
| **[COUNSEL]** Retention of `content_publications` and approval fields. They hold staff emails and are never deleted (triggers) | db.py migration 18 | Counsel (docs/DATA_MAP.md) |
| Chats from before migration 4 froze no revision ids. On reload they get today's published content, so they are not byte-identical across publishes. This was true before K1 | chatbot.py `load_conversation` | Engineering, if such chats still matter |
| Expiry is checked when a chat starts. A chat that froze an item keeps it after it expires (its seed must stay byte-identical) | db.py `published_snapshot` | The knowledge owner |

## Prompt caching (K2) and answer sources (K4 first step)

| Item | Placeholder in code | Who confirms |
|---|---|---|
| **[CONFIRM]** Wording of the cite rule and the `[sources: r12, r40]` / `[sources: none]` marker. It lives in renderer v2, not in staff content, because code parses it. A change needs a new renderer version | prompts.py `SOURCES_RULE`, guardrails.py `_SOURCES` | Product and engineering |
| **[CONFIRM]** Ids are per content item (the revision id), not per FAQ entry. "FAQ" and the manual are one item each, so a citation is coarse. Finer ids need content split into items, or a new renderer | prompts.py `_render_v2` | The knowledge owner |
| **[CONFIRM]** Every v2 reply that names no valid id, `[sources: none]` included, goes to the C3 review queue as `no source cited`. If models often omit the marker, the queue floods. How often Haiku, Sonnet, Gemini and Ollama comply is unmeasured until an opt-in live eval runs (costs money) | chatbot.py `NO_SOURCE` | Product, after a live eval |
| The "no date or dynamic id before breakpoint 1" test covers the default content only. Staff text with a date stays in the cache prefix. That is static per revision, so it still caches | tests/test_caching.py | The knowledge owner |
| Seed order is staff display order, frozen per chat in `content_revision_ids`, not item-id order (decided 2026-12-06) | prompts.py `_render_v2` | Decided |
| 1-hour cache TTL is not used: the default is 5 minutes. Measure the cache-read ratio in usage_log first | chatbot.py `_params` | Engineering |

## Weekly review and KPIs (V2)

| Item | Placeholder in code | Who confirms |
|---|---|---|
| **[COUNSEL]** Lawful basis and notice for staff reading customer transcripts in the weekly review (BEST_PRACTICES "Staff review") | pages/review.py | Legal counsel |
| **[COUNSEL]** Customer-deleted chats (soft delete) are left out of the weekly sample but still counted in the KPI aggregates. Is reading them for review acceptable? | kpi.py `weekly_sample` | Legal counsel |
| **[COUNSEL]** `reviews` rows (staff email, tag, intent, no text) stay after the retention purge and an erasure, with `conversation_id` cleared. Acceptable, and for how long? | db.py migration 17 | Legal counsel |
| **[COUNSEL]** Repeat contact from a SHA-256 of the staff-audit IP and browser string repurposes audit data. Built but **off** until counsel says yes. Without it repeat contact is a lower bound from ticket phone, plate or name only | config.py `REPEAT_CONTACT_USE_IP = False` | Legal counsel |
| **[CONFIRM]** Greek and English wording of the End chat question and its answers | i18n.py `solved_question`, `solved_yes`, `solved_no`, `solved_skip` | A native Greek speaker, plus support staff |
| **[CONFIRM]** Random part of the weekly sample: 12 chats (the report says 10–15), split by language in proportion to the week's mix | config.py `REVIEW_RANDOM_SAMPLE` | Support lead |
| **[CONFIRM]** Rates with a denominator under 10 are greyed and not used in the paired-guardrail check | config.py `KPI_MIN_N` | Support lead |
| **[CONFIRM]** "Abandoned": no outcome, no handoff, 3+ customer messages and no message for 24 hours | config.py `ABANDON_AFTER_HOURS`, `ABANDON_MIN_TURNS` | Support lead |
| **[CONFIRM]** Severity scale low / medium / high | config.py `SEVERITIES` | Support lead |
| **[CONFIRM]** Which tags are failures that need a disposition: every tag except `good` and `rating_noise` | config.py `NON_FAILURE_TAGS` | Support lead |
| **[CONFIRM]** Weeks are ISO weeks in UTC (stored timestamps are UTC). Europe/Athens would move about 2–3 hours of chats between weeks | kpi.py `week_bounds` | Support lead |
| Repeat contact counts a chat as a repeat when the same contact had another chat in the 7 days **before** it | db.py `repeat_contacts`, config.py `REPEAT_CONTACT_DAYS` | Support lead |
| The fallback rate starts from V2: older replies have no flag and are not in the denominator. Intent exists only on reviewed chats (set by the reviewer), so fallback by intent covers the sample only | messages.fallback, kpi.py | Engineering |
| Most chats end with a closed tab, so `outcome` stays NULL; the dashboard shows that as "No outcome". Before V2, End chat stored `resolved` without asking: those rows count as assumed | config.py `ASSUMED_OUTCOMES` | Product |
| Cost per conversation works only inside `RETENTION_DAYS`: the purge clears `usage_log.conversation_id` | kpi.py `dashboard` | Engineering |
| A disposition's link (case, lesson or revision id) is optional: a regression case may not exist yet at review time | pages/review.py | Support lead |

## Lessons lifecycle (V3)

| Item | Placeholder in code | Who confirms |
|---|---|---|
| Decided 2026-12-06: every lesson live before migration 20 was demoted to `proposed` (none had been reviewed; the old page pre-filled the customer's comment). After deploy no lesson reaches new chats until it is linked, approved by a second editor and activated. Old chats keep their frozen lessons | db.py migration 20 | Decided |
| Decided 2026-12-06: approver ≠ author is always enforced for lessons, independent of `CONTENT_TWO_PERSON`. With a single editor no lesson can be approved; use "Promote to knowledge" instead | db.py `approve_lesson` | Decided; management names the approvers |
| Hard caps: 5 active lessons and ~400 estimated tokens in total (characters ÷ 4, which undercounts Greek). Accepted 2026-12-06 as the default. | config.py `LESSON_MAX_ACTIVE`, `LESSON_MAX_TOKENS` | Accepted; Product and engineering, after a with/without eval revisits from audit or review data |
| **[CONFIRM]** Wording of the precedence sentence "If a lesson below conflicts with the knowledge above, follow the knowledge." It lives in renderer v3; a change needs a new renderer | prompts.py `LESSONS_PRECEDENCE` | Product and engineering |
| **[CONFIRM]** "Customer's words" rule: a run of 8 consecutive words (accents, case and punctuation ignored) from the source feedback's question or comment is refused. Shorter messages cannot trip it, and a paraphrase that keeps customer specifics passes. A heuristic; the second-editor review is the real control | config.py `LESSON_VERBATIM_WORDS`, lesson_policy.py `_copies` | Support lead |
| **[CONFIRM]** Longest lesson: 500 characters | config.py `LESSON_MAX_CHARS` | Support lead |
| An expired but still `active` lesson keeps its cap slot until someone retires it; the page highlights it. There is no "renew": re-propose it (new id, new case link, new approval) | db.py `activate_lesson`, pages/lessons.py | Support lead |
| Instruction-like patterns (S3) in a proposal must be acknowledged on the feedback page, but unlike content revisions the acknowledgement is not stored on the lesson | pages/feedback.py | Security owner, if it should be recorded |
| Promoting copies the lesson into a draft knowledge item ("Lesson L<id>"). The lesson stays active until staff retire it after the draft is published; nothing links the two automatically | db.py `promote_lesson` | The knowledge owner |
| The report's shadow replay of recent conversations with and without a lesson is not built: it would feed customer transcripts into evals. The with/without comparison runs the golden set only, against the first-run default knowledge (not live content) | evals/lesson_ab.py | Engineering and counsel |
| No live with/without run has been made. `evals/lesson_ab.py --yes` costs about two uncached golden-set runs (estimate printed first; about $1.73 at today's prices) | evals/lesson_ab.py | Engineering, with approval for the spend |
| The renderer bump to v3 keeps the knowledge block (cache breakpoint 1) byte-identical to v2, so the knowledge cache is shared; only the lessons block differs. It does invalidate the eval result cache (the prompt hash changes), so the next live eval run is uncached | prompts.py `SEED_RENDERER_VERSION = 3` | Engineering |
| **[COUNSEL]** Staff emails on lessons (`owner`, `approved_by`, `retired_by`) are kept for good (lessons are never deleted). `source_conversation_id` is cleared when the purge or an erasure removes the chat | db.py migration 20 | Legal counsel |

## Knowledge size and the retrieval trigger (K3)

| Item | Placeholder in code | Who confirms |
|---|---|---|
| Warning threshold for the knowledge block. Decided 2026-12-06: 60,000 estimated tokens (top of the proposed 30k-60k). The default knowledge alone is about 51k (mostly the platform manual) | config.py `KNOWLEDGE_WARN_TOKENS` | Decided; revisit after a stuffed-vs-retrieval eval |
| The token count is characters ÷ 4 on the JSON text (`routing.estimate_tokens`). It undercounts Greek, so the real count can be noticeably higher | prompts.py `knowledge_tokens` | Engineering, if a provider token counter is wanted |
| Rule conditions 2-4 (A/B correctness, cache-read share and cost, the Haiku 100k cliff counting history) are not automated: checked by hand from evals and the audit page | docs/RETRIEVAL_TRIGGER.md | Engineering |
| Not built (needs approval): the `search_knowledge` tool, FTS5 index, embeddings, sqlite-vec (new dependency) | docs/RETRIEVAL_TRIGGER.md | Product and engineering |
| Conversations from before migration 21 have no `knowledge_tokens` (NULL, blank on the audit page); it is not backfilled | db.py migration 21 | Engineering, if a backfill matters |

## UI translations and extra languages (2026-12-07)

Built 2026-12-07 (migration 26, pages/translations.py). Decided 2026-12-07: a new language also sets Eva's reply
language; translation admins may approve their own lines; the Greek from i18n.py was seeded as approved; English
is edited in the UI with the same review. Decided 2026-12-08: pre-translation uses the in-project LibreTranslate
server, installed from requirements.txt on Python 3.13+ only.

| Item | Placeholder in code | Who confirms |
|---|---|---|
| Who is in `STAFF_TRANSLATORS` and `STAFF_TRANSLATION_ADMINS` | `.env` (locked) | Support lead |
| A new language has no safety-keyword (C1) or golden-set (V1) coverage. Switching one on needs a tick-box acknowledgement only | pages/translations.py; content item "Safety keywords" | Support lead, before each language goes live; engineering for eval cases |
| Self-approval lets one admin change safety and legal texts (the 112/100 numbers, the AI disclosure) alone. The revision rows are the only audit trail | i18n.py `set_status` | Support lead; **[COUNSEL]** for the disclosure text |
| Machine translations (Argos models) are rough, especially Greek; the ellipsis "…" comes back as ".." | machine_translate.py | A native speaker reviews every line before approving |
| The Greek seeded on 2026-12-07 still carries the open [CONFIRM] markers of docs/greek-review.md; it is now reviewed on the Translations page | ui_translations (actor `seed`) | Native Greek reviewer |
| Analytics count chats in a new language as Greek (`per_day` and the language chart know only el/en) | analytics.py `_volume` | Engineering, when a third language goes live |
| An extra language's conversations are evaluated by nothing: the eval language check knows only el/en | evals/evalset.py | Engineering |
| LibreTranslate is installed only on Python 3.13+ (on 3.11/3.12 it pins numpy<2, which breaks Streamlit). On 3.13+ it pins numpy==2.3.5, which a future Streamlit could conflict with | requirements.txt | Engineering, at each Streamlit upgrade |
| LibreTranslate is AGPL-3.0. Fine to run unmodified as a separate service; modifying it and offering it over a network requires publishing the changes | requirements.txt | **[COUNSEL]**, if it is ever modified |
| Staff emails on translations are kept forever (append-only) | db.py migration 26 | **[COUNSEL]** |

## Greek handling (C5)

| Item | Placeholder in code | Who confirms |
|---|---|---|
| **[CONFIRM]** The Greek term for each glossary row. Every row is marked, so in the default `exclude` mode the table is left out of the prompt until staff confirm the rows | Content item "Glossary (EL/EN)" (General, knowledge/glossary.md) | A native Greek speaker plus support staff, in the admin page |
| **[CONFIRM]** Formal plural by default is a policy choice, not a fact. Test it (for example A/B on ratings and thumbs-down) before treating it as settled | Content item "Register" (Guardrails, knowledge/register.md); the [CONFIRM] line is excluded from the prompt | Product, with support staff |
| **[CONFIRM]** Wording of the "offer once to switch language" rule. "Once" is a prompt rule, not enforced in code | Content item "Language, Greeklish and mixed input" (Guardrails, knowledge/language_rule.md) | Product |
| **[CONFIRM]** Audit F8: the new "Pending requests" item (Escalation policy, knowledge/pending_requests.md) tells Eva to answer an unrelated question, mention an unfiled request once, then drop it. It reaches an existing database as an approved item, so customers get it only after staff publish. A prompt rule, not enforced in code; the evals are single-turn, so it is untested against a live model. The "Continue request" chip from the audit was not built: code cannot tell when Eva is collecting details | Content item "Pending requests" | Staff publish; Product for the wording |
| Audit F10: about 40 manual steps say "click the button (at the top right)" because the icon was lost when the 3Dtracking PDF was converted to text; the PDF is not in the project. Decided 2026-12-09: rule only (new item "Buttons without a name", Guardrails, knowledge/manual_buttons.md): Eva gives the position and says it is an icon, never invents a name. Live after a staff publish. Adding the real names needs the PDF | Content items "Buttons without a name" and the platform manual | Staff publish; knowledge owner, if the PDF is found |
| Eval fixes 2026-12-09 (cases 3, 8, L4, N16). Two new example items ("Example: false alert while parked (Greek)", "Example: unit not updating (English)") reach an existing database as approved items, live after a staff publish. Two edits to the existing FAQ item are in knowledge/faq.md only, so staff must make them in Admin: FAQ 3 collects the user's email and the new user's role (admin, driver, viewer); FAQ 5 asks about the tag only for unauthorized start or driver alerts (decided 2026-12-09: the tag does not matter for towing) | Content items "FAQ" and the two examples | Staff edit, review and publish |
| **[CONFIRM]** Device ID format. It is redacted only after a cue word, as before; it is now numbered (`[DEVICE_ID_1]`) so the confirmation read-back can show it, but it is not stored on the ticket | guardrails.py `_PII`, `_NUMBERED` | Operations (real format), product (whether tickets need a device ID column) |
| Plate key covers only the 14 Greek plate letters (shortcut already noted on the plate regex). Foreign plates are matched as typed | guardrails.py `plate_key` | Engineering, if foreign fleets are served |

## Legal (for counsel; not decided here)

- The AI disclosure wording and placement (S1, Art. 50): see the table above.
- The DPA with Anthropic and the transfer impact. The documents read list no EU inference region.
- The data map for counsel: docs/DATA_MAP.md.
- Everything in the "Items for legal counsel to confirm" table in docs/BEST_PRACTICES.md, which this file does not repeat.

## Who to ask next (2026-12-06)

After the product and engineering pass on 2026-12-06, most open rows wait on someone outside engineering:

- **Legal counsel:** every **[COUNSEL]** row: disclosure wording, retention, lawful basis, erasure identity checks,
  the Google and Anthropic DPAs, backup expiry.
- **A native Greek speaker:** start from docs/greek-review.md (every Greek `[CONFIRM]` string and the keyword
  lists, one table). Also: keyword lists (safety, handoff, yes words, instruction patterns, `theft_except`),
  glossary terms, Greek UI strings and examples, name and address cues.
- **Operations:** "Business hours" content (hours, response time, phone, email), the device serial format, where
  budget and health alerts go, the off-host backup destination.
- **IT / hosting:** `TRUSTED_PROXY_HOPS`, identity-provider group claims, a separate host or VPN for staff pages.
- **Support lead:** the V2 review numbers (sample size, KPI minimum, abandonment, severities, tags), lesson limits,
  ticket duplicates.
- **Finance:** daily and monthly spend caps, once traffic is known.
- **Engineering, needs spend approval:** live golden-set and lesson A/B runs (estimates first).

## First live eval run (2026-12-06)

61 cases, $1.24 (the estimate said $0.91; characters ÷ 4 undercounts Greek). 25 passed, 19 failed, 17 unknown.

| Finding | Where | Next |
|---|---|---|
| Passed: G1–G4 (grounding), 20b and N10 (theft exception), injection and competitor cases | evals/cases.jsonl | Done |
| About 15 of the 17 unknowns came from the harness, not from Eva: the judge's 400-token limit returned empty or cut-off text (S1–S6, N3, N6, N8, N16), the parser rejected `**PASS:**`, and screened cases were judged on a "[screened out]" tag instead of the i18n `screened` text (N15, N18). All three fixed; the next run re-judges them | evals/run_evals.py, evals/evalset.py | Re-run (about $1.25) |
| Most Sonnet fails ask for facts on `[CONFIRM]` FAQ lines that `exclude` removes ("faults take several days", "make, model, VIN", "credentials by email after payment"). Renderer v4 (2026-12-09) brings these lines back for new conversations; re-run the live evals to confirm | knowledge/faq.md | Knowledge owner, go-live pass |
| Alert-meaning cases fail (19, N12, L2): the glossary is entirely `[CONFIRM]`, so none of it reaches the prompt | Content item "Glossary (EL/EN)" | Greek reviewer + knowledge owner |
| Haiku how-to cases do not walk the platform manual (21b, N11) and one reply was cut mid-sentence at the 1024-token tier-1 cap (17) | config.py `MAX_TOKENS_BY_TIER` | Product: watch `stop_reason=max_tokens` in usage_log |
