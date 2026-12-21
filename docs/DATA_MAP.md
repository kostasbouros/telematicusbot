# Data map: MatiX support chatbot

For legal counsel. This file lists the personal data MatiX handles, where it is kept, who receives it, how long it is kept and how it is erased. It describes the code as it is today. Anything marked **[COUNSEL]** or **[CONFIRM]** is not decided; docs/OPEN_ITEMS.md lists all of them.

## How customer text flows

1. A customer types a message in the chat (Greek, English, or a language staff switched on). There is no login. A browser session is the only identity.
2. Before any model sees the message, the code replaces personal details with placeholders such as `[PHONE_1]`, `[NAME_1]`, `[COORDS]` (guardrails.redact_pii). The placeholder-to-real-value list stays in the browser session's memory only. It is never stored and never sent to a model.
3. The redacted text goes to the model provider and is stored in the database exactly as sent.
4. If the customer asks for a callback, the code puts the real phone, plate and name back on the support ticket, so staff can call. These are the only real contact details stored.

What is redacted: email, phone numbers, card numbers, vehicle plates, VINs, IMEI numbers, device serials (after words like "device id" or "serial"), MAC addresses, map coordinates, street addresses (after a cue such as "οδός", "address:" or an English street name) and names (after a cue such as "my name is" or "με λένε"). Pattern-based redaction misses things. A bare name or address without a cue is not caught **[CONFIRM]**.

## Data classes

| Data | Where | Real or redacted | Who can see it | Sent to a model? | Erased by |
|---|---|---|---|---|---|
| Chat messages (customer and MatiX); C08 customer images (metadata stripped, **not** redacted) inside the message | `messages`; first words also as `conversations.title` | Redacted (text only) | Staff (audit page) | Yes, redacted | Retention purge; erasure routine |
| Staff replies inside a chat (C02 live takeover), with the staff email | `messages` (`staff_actor`) | Redacted (staff text goes through the same redaction, with no placeholder list) | Staff (inbox and audit pages); the customer sees the text, never the email | Yes, after hand-back, as an earlier assistant turn; the email never | Retention purge; erasure routine |
| Takeover audit (staff email, pickup / reply / hand-back, time; no text) | `takeover_events` | No customer text; staff email real | Staff (inbox page) | No | **Kept**; triggers refuse deletion; the link to the conversation is cleared **[COUNSEL]** |
| Callback phone, email, plate, name | `handoff_tickets.contact_phone`, `contact_email`, `plate`, `contact_name` | **Real** | Staff (feedback page) | No | Retention purge; erasure routine |
| Ticket summary and handoff details (the customer's words, what MatiX said) | `handoff_tickets.summary`, `reason`, `payload` | Redacted | Staff | No (written from the chat) | Retention purge; erasure routine |
| IP address (from proxy-set headers only, `TRUSTED_PROXY_HOPS`) and browser string | `conversations.client_ip`, `user_agent` | Real | Staff (audit) | **Never** | Retention purge; erasure routine |
| Chat rating and comment | `ratings` | Comment redacted | Staff | No | Retention purge; erasure routine |
| Reply templates (staff-written answers offered in the Inbox; redacted on save; archive only) | `reply_templates` | Staff text, no customer data | Staff editors | No | Kept (archived, never deleted) |
| Saved table layouts (a staff person's column widths, order, hidden columns and sort per staff table; ids and numbers only) | `grid_layouts` | Staff UI preference, no customer data | The person themself | No | Kept until the person resets it |
| Staff sign-in sessions (SHA-256 of the browser's session token, the staff email, created and last-seen times; never the token itself) | `staff_sessions` | Staff credential-adjacent; hash only | The person themself | No | Idle timeout and a 30-day cap; deleted on sign out |
| Reply feedback (question, reply, comment) | `feedback` | Redacted | Staff | No | Retention purge; erasure routine |
| Lessons (staff-written rules drawn from feedback; V3: status, owner and approver emails, linked case, expiry, source conversation id) | `lessons` | Staff text. Proposals that copy 8+ consecutive customer words or hold PII are refused, but older lessons (before V3) may quote a customer | Staff; active ones sent in new chats | **Yes**, active and unexpired ones, to every new chat | **Not erased**, never deleted (trigger). `source_conversation_id` is cleared by the purge or erasure. Staff emails kept **[COUNSEL]** |
| Model usage log (tokens, cost, model, routing reason) | `usage_log` | No text | Staff | No | Kept for good; the link to the conversation is cleared |
| Weekly review findings (V2: reviewer email, tag, severity, disposition, intent, linked ids; no text) | `reviews` | No customer text; staff email real | Staff (weekly review page) | No | **Kept**; the link to the conversation is cleared **[COUNSEL]** |
| Chosen product (a configured id or `unsure`) and the chat it was moved from ("Continue with <product>"); the product a lesson is for | `conversations.product`, `conversations.continued_from`, `lessons.product` | No text | Staff (all roles; not personal data) | No | Retention purge; erasure routine |
| End chat answer (solved / not solved / skipped) and a per-reply fallback flag | `conversations.outcome`, `messages.fallback` | No text | Staff | No | Retention purge; erasure routine |
| Knowledge revision ids a reply named (K4, `[sources: r12]`) | `messages.source_ids` | No text (ids only) | Staff | No (the marker is in the stored reply, which is history) | Retention purge; erasure routine |
| Tool-call audit (tool name, status, a hash of the redacted arguments) | `tool_audit` | No text | Staff | No | Kept for good; the link to the conversation is cleared |
| Erasure log (who erased which conversation numbers, row counts) | `erasure_log` | No text | Staff | No | Kept for good |
| API idempotency records | `api_idempotency` | Opaque request key and request hash; saved response contains ids and counts only, never the request body | System | No | Expired records are purged at API startup and daily |
| Rate-limit buckets (O3): a SHA-256 of the client IP, or a random session id, and a token count | `rate_buckets` | Hashed (pseudonymous) | System | **Never** | Pruned after a day idle during retention cleanup at API startup and daily |
| Budget alerts (period, level, spend, cap) | `budget_alerts` | No text | Staff | No | Kept for good |
| Staff sign-in activity (staff email, last seen) | `staff_activity` | Real (staff) | System | No | Kept while active; deleted at the first visit after the idle timeout |
| Staff email on content edits | `content_revisions.actor` | Real (staff) | Staff | No | Kept (content is never deleted) |
| Staff email on content approvals and publishes (K1), with the publish reason | `content_revisions.verified_by`, `content_publications.actor` | Real (staff) | Staff | No | Kept; triggers refuse deletion **[COUNSEL]** |
| Customer-screen texts and their translations, with the translator's and approver's staff email | `ui_languages`, `ui_strings`, `ui_translations` | Staff text, no customer data; staff emails real | Staff (translations page); approved texts shown to customers | Only the fixed safety and limit replies, which become chat history like any reply | **Kept**; never deleted or edited (triggers). Staff emails kept **[COUNSEL]** |
| Judge verdicts on closed chats (A07): pass, fail or unknown, judge model, rubric hash, cost; no text | `conversation_scores` | No (verdicts only) | Staff (Review page, Judge scores tab) | No | Append-only (triggers refuse deletes and edits); `conversation_id` is cleared when the chat is purged or erased |
| Resume token, stored only as a SHA-256 hash (C06, the `?chat=` link) | `conversations.resume_hash` | Hash of a random token | System | No | Removed with the chat by the purge or erasure; a deleted or ended chat is never resumable |
| Device token, stored only as a SHA-256 hash (audit F12, opt-in "Remember my chats on this device"); the raw token is in the customer's `eva_device` cookie (`__Host-eva_device` over HTTPS) | `conversations.device_hash` | Hash of a random token | System | No | Cleared when the customer unticks the box; removed with the chat by the purge or erasure. The cookie expires after `RETENTION_DAYS` |
| Placeholder list | Browser session memory | Real | Nobody (code only) | **Never** | Gone when the session ends |

## Processors and recipients

| Recipient | What it receives | Condition | Terms |
|---|---|---|---|
| Anthropic (Claude API) | Redacted chat text, MatiX's instructions and knowledge; for judge scoring (A07), the redacted transcript of each closed chat, sent to `EVAL_JUDGE_MODEL` | Always (main provider) | Retained data not used for training without permission. 30-day retention, longer for flagged content. No EU inference region listed **[COUNSEL]: DPA and transfer mechanism** |
| Google (Gemini API) | Same as above | Only if `GEMINI_PAID_TIER_CONFIRMED` is true (off by default) | Paid-service terms only. Free-tier terms allow human review and product use **[COUNSEL]: DPA** |
| Ollama (self-hosted model) | Same as above | Only if `OLLAMA_HOST` is set | Runs on our own machine **[CONFIRM]: where it is hosted** |
| Google Cloud Translation v2 | English customer-screen texts only (staff-written, no customer data), when a translation admin clicks Pre-translate | `GOOGLE_TRANSLATE_API_KEY` is set in `.env.app` or Admin > Settings; the app makes the request over HTTPS using stdlib `urllib` | Google receives the selected staff-written strings. **[COUNSEL]: confirm applicable terms and processing region** |
| Staff mailbox (handoff email, SMTP server set in Admin > Settings) | One email per new ticket: request number, kind, urgency, reason and summary (redacted), preferred time, language, product, conversation id, and the customer's **real name, phone and plate** | `handoff_mail.py`, stdlib `smtplib`, TLS unless the server is localhost; off until `HANDOFF_NOTIFY_EMAILS`, `SMTP_HOST` and `SMTP_FROM` are set | The mail provider and every recipient mailbox hold this personal data; retention follows the mailbox, not `RETENTION_DAYS`. **[COUNSEL]: confirm the mail provider's terms** |
| Staff identity provider (OIDC) | Staff sign-in only, no customer data | Staff pages | **[CONFIRM]: which provider** |
| Eva data API (our own process, API prompts 2-8) | All of the app's chat and staff-portal data calls travel over HTTP to the API host (since the cutover there is no other path; the Streamlit process holds no database credentials and refuses to start with any). The API stores redacted chat text, ticket details and other records already described above. | Always | Our own infrastructure: no new recipient; only the API host holds the database credentials (and runs `ops.py` backups). Plain HTTP only on loopback (compose: the app shares the API container's network namespace); otherwise HTTPS with certificate verification. Viewer/translator projections redact protected ticket contact, IP, User-Agent and payload fields in the API response; editors may receive fields allowed by their role, and the UI still applies `staff.contact()` / `staff.sees_contact()`. |
| Hosting provider for the app and its database | Everything in the database | Always | **[CONFIRM]: provider, region, backups.** On PostgreSQL: Cloud SQL region and edition, once prompt 10 decides them |

## Retention

| Data | Today | Decision |
|---|---|---|
| Conversations and everything tied to them | Deleted after `RETENTION_DAYS` (default 90) by `db.purge_older_than`. It runs at API startup and daily. Staff-triggered API purges are idempotency-keyed and audited. | **[COUNSEL]: retention period per class** |
| Usage log, tool audit, erasure log | Kept indefinitely, no text | **[COUNSEL]** |
| Lessons, knowledge content | Kept indefinitely (needed to rebuild old chats exactly) | **[COUNSEL]** |
| Backups | `python ops.py backup` (nightly, cron) writes `backups/eva-YYYY-MM-DD.db` and deletes dated files older than `BACKUP_RETENTION_DAYS` (default 30). An erased or purged chat therefore survives in backups for at most that many days, then ages out. The off-host copy follows the same retention (README "Operations") | Decided 2026-12-06: 30 days, daily only, off-host encrypted in the EU with the same expiry. **[COUNSEL]: confirm; [CONFIRM]: the off-host provider** |
| Backups on PostgreSQL | Cloud SQL automated daily backups kept `BACKUP_RETENTION_DAYS`; point-in-time recovery logs kept min(`BACKUP_RETENTION_DAYS`, 7) days (Enterprise edition); `ops.py backup` pg_dump files (`eva-YYYY-MM-DD.dump`) pruned at `BACKUP_RETENTION_DAYS`. All copies encrypted at rest | Prompt 7, 2026-12-12. **[COUNSEL]: confirm that point-in-time logs shorter than the backups satisfy the erasure promise** |

**Lawful basis** for each processing purpose (answering support questions, callbacks, staff audit of IP and browser, quality review through feedback and lessons): **[COUNSEL]**.

## Deletion versus erasure

- **Customer's delete button: soft delete.** The chat disappears from the customer's list, but stays in the database for staff until the retention purge. The tooltip says this is not erasure **[COUNSEL]: wording**.
- **Erasure (DSAR):** staff editors use the "Erasure request" section on the Usage & audit page:
  1. Find the customer's conversations by conversation number, or by the phone, plate or name on their tickets. Chat text is stored redacted, so it cannot be searched.
  2. Download a readable JSON export: conversation details including IP and browser, messages, tickets, ratings and feedback.
  3. Tick the confirmation box and erase. This permanently deletes the conversations with their messages, tickets, ratings and feedback. Deleted database pages are overwritten (`secure_delete`), and the write-ahead log is truncated (`wal_checkpoint(TRUNCATE)`), so the data is not left in the database files.
  3b. On PostgreSQL rows are deleted at once, invisible to every query, and their space is reclaimed by autovacuum within minutes; there is no overwrite-on-delete (`secure_delete`). Copies in backups and recovery logs age out after `BACKUP_RETENTION_DAYS`. Server logs never contain query values (bound parameters are not logged, errors keep no DETAIL line).
  4. An `erasure_log` row records who erased which conversation numbers, and how many rows. It holds no text.
- What erasure does **not** reach: lessons that quote the customer, backup copies (until they age out after `BACKUP_RETENTION_DAYS`), and anything copied out of the app (exports, emails).

## Open items for counsel

These are also in docs/OPEN_ITEMS.md under S2.

- Retention period for each data class, and lawful basis for each purpose.
- How staff verify a requester's identity before export or erasure. There is no customer login, so a phone or plate match is weak proof.
- DPAs and transfer mechanisms with Anthropic and, if enabled, Google.
- Whether keeping conversation numbers in the erasure log, and usage and tool-audit rows without text, is acceptable after erasure.
- Lessons that may quote a customer, which outlive erasure.
- Backup copies and how erasure reaches them.
- The customer-facing wording of the delete tooltip.
- Whether staff seeing IP address and browser needs a separate basis or a shorter retention.
- Whether a DPIA is needed. The EDPB treats vehicle location as high risk, and customers may type locations.
