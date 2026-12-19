# Eva data API: design (API prompt 1)

Status: **implementation in progress** (prompts 2-6 are wired; cutover is not complete). Companion files: `docs/api/INVENTORY.md` (facts),
`docs/api/openapi.yaml` (the design contract; the live `openapi.json` has 146 operations: 144 `/v1` plus the two probes,
20 of them the admin-only `/v1/rbac/*` routes added with ADR 0001).
Every section gives the choice, the reason and the rejected alternative.

## 0. Decisions in force

D1-D9 and the dependency approval are recorded in INVENTORY.md section 8 (FastAPI, httpx, two service tokens, actor and role
headers, problem+json, cursor pagination, `/v1`, second process, `ops.py`/`tools/`/`evals/` direct). After the inventory you asked me to
proceed with my recommendations on three open points, so they are decisions here:

| # | decision | consequence |
|---|---|---|
| D10 | ~~Provider API keys are environment-only.~~ **Reversed 2026-12-15 (owner decision):** `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `GOOGLE_TRANSLATE_API_KEY` and `SMTP_PASSWORD` are editable in Admin > Settings (admins only), plain text in `settings_values`, portal wins over `.env`, Reset falls back to `.env`. | `GET /v1/settings/overrides` returns these `app_settings.RUNTIME_SECRETS` raw to every caller, the chat scope included, because the Streamlit process calls the providers; every other secret stays hidden from the chat. Risk accepted: database or backup access reveals the keys. |
| D11 | **A chat can only reach conversations it can prove it holds.** Chat-scope requests carry `X-Eva-Proofs` (the resume hashes of this browser session's chats and the device hash). | One **additive** `db` function, `conversation_access(conversation_id, proofs)`, is added in prompt 4 with its golden case. Existing `db.*` signatures do not change. Section 3.3. |
| D12 | **Chat-scope reads return projections**, not `SELECT *` rows. | Section 3.4. Withheld keys are present with `null`, so `store` keeps `db`'s key set. |

Additive `db` functions this design needs (new names only, nothing existing changes, each with a golden case in prompt 2/4):
`conversation_access` (D11) and the idempotency trio `idempotency_begin`, `idempotency_finish`, `idempotency_purge` (section 5).

## 1. Route table

Conventions: plural kebab-case nouns; actions that are not CRUD are nouns too (`takeover-claims`, `handbacks`, `approval`, `retirement`);
`/v1` prefix; JSON only; sync handlers (the `db` layer blocks), so FastAPI runs them in its thread pool.
A secret (resume hash, device hash, contact, rate-limit key that holds an email) never goes in a path or query: it goes in a header or a POST body.
"proof" = needs `X-Eva-Proofs` (3.3). "viewer-redacted" = contact, IP and User-Agent fields are `null` for role viewer (3.2).
Every public `db` function is routed, listed in the INTERNAL table, or recorded as `KNOWN_DEBT` in
`tests/test_api_coverage.py` (currently only `health_report`). The test enforces that accounting.
`health_report` is an intended design-brief endpoint, not implemented in the service; the design YAML keeps it as a
deferred operation, while the live OpenAPI JSON excludes it.

Rejected: one route per db function (`/v1/db/list_tickets`): it would be RPC over HTTP and leak function names. Rejected: GraphQL: one
transaction per call and fixed row shapes do not need it.

| # | method path | scope | min role | db function(s) | ok | idem | notes |
|--:|---|---|---|---|--:|---|---|
| 1 | `POST /v1/conversations` | chat | - | `create_conversation` | 201 | required | client_ip and user_agent are write-only: accepted here, never returned to chat scope. Location: /v1/conversations/{id}. |
| 2 | `GET /v1/conversations` | chat | - | `list_conversations` | 200 |  | Customer-deleted chats excluded (db). Sidebar list only; no enumeration without ids. [proof] |
| 3 | `POST /v1/resume-lookups` | chat | - | `resumable_conversation` | 200 |  | A POST so the hash never appears in a URL or access log. 200 with null when none qualifies. |
| 4 | `GET /v1/conversations/{id}` | chat, admin:read | viewer | `get_conversation` | 200 |  | Chat: ChatConversation projection. Staff: StaffConversation; client_ip/user_agent null for viewer. [proof, viewer-redacted] |
| 5 | `PATCH /v1/conversations/{id}` | chat | - | `set_conversation_language` + `set_handoff_reason` + `end_conversation` | 200 |  | Exactly one of the three fields per request (422 otherwise): each is its own db transaction. handoff_reason: first reason wins, still 200. [proof] |
| 6 | `DELETE /v1/conversations/{id}` | chat | - | `delete_conversation` | 204 |  | Soft delete (db). Repeating it is harmless. [proof] |
| 7 | `GET /v1/device-conversations` | chat | - | `device_conversations` | 200 |  | Device hash in header X-Eva-Device-Hash. |
| 8 | `PUT /v1/device-conversations` | chat | - | `remember_device` | 204 |  | Header X-Eva-Device-Hash. Every id must be authorised by proof. [proof] |
| 9 | `DELETE /v1/device-conversations` | chat | - | `forget_device` | 204 |  | Header X-Eva-Device-Hash. |
| 10 | `GET /v1/conversations/{id}/spend` | chat, admin:read | viewer | `conversation_spend` | 200 |  |  [proof] |
| 11 | `POST /v1/conversation-searches` | admin:write | editor | `find_conversations` | 200 |  | A POST because contact (phone, plate, name) is PII and must not be in a URL. |
| 12 | `POST /v1/verified-customer-lookups` | admin:write | editor | `verified_customer_ids` | 200 |  | db returns a set; client rebuilds it. |
| 13 | `POST /v1/exports` | admin:write | editor | `export_conversations` | 200 |  | Reads, but is a POST: ids can be many and the result holds real contact data. Audited; max 50 ids. Not stored, not idempotency-keyed. |
| 13b | `POST /v1/export-datasets` | admin:write | editor | `export_datasets` | 200 |  | Admin > Export (2026-12-19). A POST because the result holds real contact data. Editors only; audited in `export_events` (who, datasets, UTC window, row counts per table, never rows); over 100,000 rows in a table = 409, narrow the dates. Not stored, not idempotency-keyed. |
| 14 | `POST /v1/erasures` | admin:write | editor | `erase_conversations` | 201 | required | Irreversible. Actor from header recorded in erasure_log. Replay returns the first counts. |
| 15 | `GET /v1/conversation-outcomes` | admin:read | viewer | `outcome_stats` | 200 |  |  |
| 16 | `GET /v1/conversations/{id}/messages` | chat, admin:read | viewer | `load_messages` | 200 |  | Never carries staff_actor (db returns the boolean staff). Unbounded by design: the whole history rebuilds the seed. [proof] |
| 17 | `POST /v1/conversations/{id}/messages` | chat | - | `append_messages` | 201 | required | Append-only: no PUT/PATCH/DELETE route exists (405). Content blocks are opaque JSON, stored verbatim. Body cap 8 MiB. [proof] |
| 18 | `GET /v1/conversations/{id}/timeline` | admin:read | viewer | `message_timeline` | 200 |  | Includes staff_actor and cost per message (staff). |
| 19 | `GET /v1/grounding-flags` | admin:read | viewer | `list_grounding_flags` | 200 |  |  [cursor] |
| 20 | `POST /v1/messages/{id}/grounding-review` | admin:write | editor | `mark_grounding_reviewed` | 204 |  | Metadata only; never touches content. |
| 21 | `GET /v1/conversations/{id}/latest-staff-message` | chat | - | `last_staff_message_id` | 200 |  |  [proof] |
| 22 | `GET /v1/conversations/{id}/tickets` | chat, admin:read | viewer | `list_tickets` + `ticket_by_key` | 200 |  | With idempotency-key: 0 or 1 item (facade turns it into id\|None). [proof, viewer-redacted] |
| 22b | `POST /v1/conversations/{id}/tickets/{ticket_id}/updates` | chat | - | `update_ticket` | 200 | required | A follow-up on an open request: dated note on the ticket, a plate fills an empty one, urgency only goes up (evaluation 2026-12-18). [proof] |
| 23 | `POST /v1/conversations/{id}/tickets` | chat | - | `create_ticket` | 201 | required | Idempotency-Key header is passed to db as idempotency_key (db already dedupes under the conversation row lock). 409 tickets_full when max_tickets reached. [proof] |
| 24 | `GET /v1/tickets` | admin:read | viewer | `list_tickets` | 200 |  | Contact fields null for viewer. [cursor, viewer-redacted] |
| 25 | `GET /v1/tickets/{id}/request-number` | chat | - | `request_number` | 200 |  | Chat must name the conversation; API checks the ticket is on it. [proof] |
| 26 | `GET /v1/counts/tickets` | admin:read | viewer | `count_tickets` | 200 |  |  |
| 27 | `GET /v1/counts/feedback` | admin:read | viewer | `count_feedback` | 200 |  |  |
| 28 | `POST /v1/conversations/{id}/tool-calls` | chat | - | `record_tool_call` | 201 | required | Append-only audit row. [proof] |
| 29 | `PUT /v1/conversations/{id}/rating` | chat | - | `save_rating` | 204 |  | One rating per conversation (upsert), so PUT. [proof] |
| 30 | `GET /v1/ratings` | admin:read | viewer | `list_ratings` | 200 |  |  [cursor] |
| 31 | `PUT /v1/messages/{id}/feedback` | chat | - | `save_feedback` | 204 |  | One rating per reply (upsert), back to the review queue. [proof] |
| 32 | `GET /v1/feedback` | admin:read | viewer | `list_feedback` | 200 |  | client_ip and user_agent null for viewer. [cursor, viewer-redacted] |
| 33 | `GET /v1/feedback/{id}` | admin:read | viewer | `get_feedback` | 200 |  |  [viewer-redacted] |
| 34 | `POST /v1/feedback/{id}/dismissal` | admin:write | editor | `dismiss_feedback` | 204 |  |  |
| 35 | `GET /v1/accuracy` | admin:read | viewer | `accuracy_stats` | 200 |  |  |
| 36 | `GET /v1/content/current` | chat, admin:read | viewer | `current_content` | 200 |  |  [ETag] |
| 37 | `GET /v1/content/snapshot` | chat | - | `published_snapshot` | 200 |  | db returns a tuple; client rebuilds it. Never cached by the client (a new chat freezes it). |
| 38 | `GET /v1/content/revisions` | chat, admin:read | viewer | `content_by_revision_ids` | 200 |  |  [ETag] |
| 39 | `GET /v1/content/categories` | admin:read | viewer | `list_categories` | 200 |  |  |
| 40 | `POST /v1/content/categories` | admin:write | editor | `create_category` | 201 | optional | 409 duplicate_category. |
| 41 | `PATCH /v1/content/categories/{id}` | admin:write | editor | `update_category` | 204 |  |  |
| 42 | `GET /v1/content/categories/{id}/items` | admin:read | viewer | `list_items` | 200 |  |  |
| 43 | `POST /v1/content/categories/{id}/items` | admin:write | editor | `create_item` | 201 | optional | Always a draft over HTTP; status approved is only for the start-up import. |
| 44 | `PATCH /v1/content/items/{id}` | admin:write | editor | `update_item` | 204 |  | Archiving applies at once, as today. |
| 45 | `GET /v1/content/items/{id}/revisions` | admin:read | viewer | `list_revisions` | 200 |  |  |
| 46 | `POST /v1/content/items/{id}/revisions` | admin:write | editor | `add_revision` | 201 | optional | 200 with null when the body is unchanged. |
| 47 | `POST /v1/content/revisions/{id}/transitions` | admin:write | editor | `move_revision` | 204 |  |  |
| 48 | `POST /v1/content/revisions/{id}/approval` | admin:write | editor | `approve_revision` | 204 |  | Two-person rule inside db: 409 self_approval. |
| 49 | `POST /v1/content/publications` | admin:write | editor | `publish` | 201 | required | Advances the pointer for every new chat. |
| 50 | `GET /v1/content/publications` | admin:read | viewer | `list_publications` | 200 |  |  |
| 51 | `GET /v1/content/publication-preview` | admin:read | viewer | `publish_preview` | 200 |  |  |
| 52 | `GET /v1/content/expiring` | admin:read | viewer | `expiry_queue` | 200 |  |  |
| 53 | `GET /v1/content/unverified` | admin:read | viewer | `unverified_items` | 200 |  |  |
| 54 | `GET /v1/content/never-verified` | admin:read | viewer | `never_verified` | 200 |  |  |
| 55 | `GET /v1/lessons` | chat, admin:read | viewer | `active_lessons` + `list_lessons` | 200 |  | status=active is what a new chat freezes (chat or staff); status=all is list_lessons (staff). |
| 56 | `GET /v1/lesson-texts` | chat | - | `lessons_by_ids` | 200 |  |  [ETag] |
| 57 | `GET /v1/lesson-usage` | admin:read | viewer | `lesson_usage` | 200 |  | db returns a tuple. |
| 58 | `POST /v1/lessons` | admin:write | editor | `propose_lesson` | 201 | optional | owner = actor header. |
| 59 | `PUT /v1/lessons/{id}/case` | admin:write | editor | `link_lesson_case` | 204 |  |  |
| 60 | `POST /v1/lessons/{id}/approval` | admin:write | editor | `approve_lesson` | 204 |  | 409 lesson_no_case / lesson_self_approval. |
| 61 | `POST /v1/lessons/{id}/activation` | admin:write | editor | `activate_lesson` | 204 |  | 409 business_rule_refused when a cap would be exceeded. |
| 62 | `POST /v1/lessons/{id}/retirement` | admin:write | editor | `retire_lesson` | 204 |  |  |
| 63 | `POST /v1/lessons/{id}/promotion` | admin:write | editor | `promote_lesson` | 201 |  |  |
| 64 | `GET /v1/handoffs` | admin:read | viewer | `open_handoffs` | 200 |  |  |
| 65 | `GET /v1/conversations/{id}/takeover` | chat, admin:read | viewer | `takeover_holder` | 200 |  | Chat scope never sees the staff email. [proof] |
| 66 | `GET /v1/conversations/{id}/takeover-events` | admin:read | viewer | `takeover_events` | 200 |  |  |
| 67 | `POST /v1/conversations/{id}/takeover-claims` | admin:write | editor | `pickup` | 200 |  | 409 takeover_held when someone else holds the chat. |
| 68 | `POST /v1/conversations/{id}/staff-replies` | admin:write | editor | `staff_reply` | 201 | required | 409 not_holder. Text redacted by the portal before it is sent, as today. |
| 69 | `POST /v1/conversations/{id}/handbacks` | admin:write | editor | `handback` | 204 |  | 409 not_holder. |
| 70 | `POST /v1/usage-records` | chat | - | `record_usage` | 201 | required | Max 50 rows. Append-only. |
| 71 | `GET /v1/spend` | chat, admin:read | viewer | `spend_between` | 200 |  |  |
| 72 | `POST /v1/rate-limit-checks` | chat, admin:read | editor | `take_token` | 200 |  | Takes a token. Not retried. Chat scope: key prefix session: or ip: only. Admin scope: login: only (so a chat token cannot lock staff out). |
| 73 | `POST /v1/rate-limit-resets` | admin:write | editor | `reset_bucket` | 204 |  | Login buckets only; the key is never logged. |
| 74 | `POST /v1/budget-alerts` | chat | - | `record_budget_alert` | 200 |  | created is true only the first time (db). |
| 75 | `GET /v1/budget-alerts` | admin:read | viewer | `list_budget_alerts` | 200 |  |  |
| 75a | `POST /v1/error-events` | chat | - | `record_error` | 201 |  | Admin > Errors: critical and functional failures only; a fixed code and class names, never text (errorlog.py). |
| 75b | `GET /v1/error-events` | admin:read | viewer | `list_errors` | 200 |  | Window of at most 93 days (422 window_too_large). |
| 75c | `POST /v1/error-events/{id}/acknowledgement` | admin:write | editor | `acknowledge_error` | 200 |  | Final; `acknowledged` is true only the first time. |
| 76 | `GET /v1/analytics/usage-by-model` | admin:read | viewer | `usage_by_model` | 200 |  | Unbounded db result: the window cap is the bound (422 window_too_large). |
| 77 | `GET /v1/analytics/usage-by-day` | admin:read | viewer | `usage_by_day` | 200 |  | Unbounded db result: the window cap is the bound (422 window_too_large). |
| 78 | `GET /v1/analytics/usage-rows` | admin:read | viewer | `usage_rows` | 200 |  | Unbounded db result: the window cap is the bound (422 window_too_large). |
| 79 | `GET /v1/analytics/usage-breakdown` | admin:read | viewer | `usage_breakdown` | 200 |  | Unbounded db result: the window cap is the bound (422 window_too_large). |
| 80 | `GET /v1/analytics/thinking-billing` | admin:read | viewer | `thinking_billing_stats` | 200 |  | Unbounded db result: the window cap is the bound (422 window_too_large). |
| 81 | `GET /v1/analytics/tool-counts` | admin:read | viewer | `tool_counts` | 200 |  | Unbounded db result: the window cap is the bound (422 window_too_large). |
| 82 | `GET /v1/analytics/reply-sources` | admin:read | viewer | `reply_sources` | 200 |  | Unbounded db result: the window cap is the bound (422 window_too_large). |
| 83 | `GET /v1/analytics/conversation-facts` | admin:read | viewer | `conversation_facts` | 200 |  | Unbounded db result: the window cap is the bound (422 window_too_large). |
| 84 | `GET /v1/analytics/repeat-contacts` | admin:read | viewer | `repeat_contacts` + `repeat_contacts_by_device` | 200 |  | db returns a tuple. by=device is the [COUNSEL] variant. |
| 85 | `GET /v1/audit/conversations` | admin:read | viewer | `admin_conversations` | 200 |  | client_ip and user_agent null for viewer. [viewer-redacted] |
| 86 | `POST /v1/reviews` | admin:write | editor | `add_review` | 201 | optional | 409 on a second correction of the same finding. |
| 87 | `GET /v1/reviews` | admin:read | viewer | `current_reviews` | 200 |  |  |
| 88 | `GET /v1/conversations/{id}/reviews` | admin:read | viewer | `review_history` | 200 |  |  |
| 89 | `GET /v1/scores` | admin:read | viewer | `latest_scores` | 200 |  |  |
| 90 | `GET /v1/score-spend` | admin:read | viewer | `score_spend_since` | 200 |  |  |
| 91 | `GET /v1/settings/version` | chat, admin:read | viewer | `settings_version` | 200 |  |  [ETag] |
| 92 | `GET /v1/settings/overrides` | chat, admin:read | viewer | `settings_overrides` | 200 |  | Chat scope: secret settings are left out entirely. Admin scope read: secret values masked (null) with a secret_set list. Raw secrets only for admin:write + role admin. |
| 93 | `PUT /v1/settings/{name}` | admin:write | admin | `set_setting` | 204 |  | Role admin re-checked against the API own STAFF_ADMINS. Locked settings: 403 setting_locked. The API refuses a display text that contains the raw value of a secret. |
| 94 | `DELETE /v1/settings/{name}` | admin:write | admin | `set_setting` | 204 |  | Removes the override (db value None). |
| 95 | `GET /v1/settings/history` | admin:read | admin | `settings_history` | 200 |  |  |
| 96 | `GET /v1/ui-languages` | chat, admin:read | viewer | `ui_languages` | 200 |  |  [ETag] |
| 97 | `POST /v1/ui-languages` | admin:write | translator | `add_ui_language` | 201 |  | Translation admin only (i18n.can_review). Starts disabled. |
| 98 | `PATCH /v1/ui-languages/{code}` | admin:write | translator | `set_ui_language_enabled` | 204 |  |  |
| 99 | `GET /v1/ui-text/{lang}` | chat | - | `ui_text` | 200 |  |  [ETag] |
| 100 | `GET /v1/ui-translations` | admin:read | translator | `ui_translation_rows` | 200 |  |  |
| 101 | `GET /v1/ui-translations/{id}` | admin:read | translator | `ui_translation` | 200 |  |  |
| 102 | `POST /v1/ui-strings/{key}/translations` | admin:write | translator | `add_ui_translation` | 201 | optional | Never an edit: a new revision. |
| 103 | `PATCH /v1/ui-translations/{id}` | admin:write | translator | `set_ui_translation_status` | 204 |  | Approved is final (trigger): 409. |
| 104 | `PUT /v1/staff-sessions/current` | admin:read | viewer | `staff_seen` | 200 |  | Actor from header. Records activity; when idle, forgets the user and returns active:false. |
| 105 | `GET /v1/staff-sessions/current` | admin:read | viewer | `staff_idle` | 200 |  |  |
| 106 | `GET /v1/ops/health` | admin:read | admin | `health_report` | 200 |  | Deferred: design target only; absent from the service and live OpenAPI JSON. |
| 107 | `GET /v1/eval-runs` | admin:read | viewer | `list_eval_runs` | 200 |  | Cursor pagination, maximum 200 per page and 1,000 rows deep. |
| 108 | `GET /v1/eval-results/{key}` | admin:read | viewer | `get_eval_result` | 200 |  | Returns null when the cache key is absent. |
| 109 | `GET /v1/erasures` | admin:write | editor | `list_erasures` | 200 |  | Capped at 200; contains erasure metadata only. |
| 110 | `POST /v1/retention/purges` | admin:write | editor | `purge_older_than` | 200 | required | Days cannot be shorter than configured retention. Access log records action, actor hash, status and count; response contains only the count. |
| 111 | `GET /v1/reply-templates` | admin:write | editor | `reply_templates` | 200 |  | Query `topic`, `language`: the topic's own active templates first, then the general ones (Inbox reply suggestions, 2026-12-17). |
| 112 | `POST /v1/reply-templates` | admin:write | editor | `add_reply_template` | 201 | required | Body `topic`, `language`, `title`, `text`; the text is redacted. A change is a new template. 422 with the db message on a bad value. |
| 113 | `POST /v1/reply-templates/{id}/archive` | admin:write | editor | `archive_reply_template` | 204 |  | 404 when it does not exist or is archived already. Templates are never deleted. |
| 114 | `GET /v1/reply-suggestions` | admin:write | editor | `past_staff_replies` | 200 |  | Query `topic`, `language`, optional `exclude_conversation`, `limit` (1-20, default 8): how colleagues replied, merged with a use count, no author. |
| 115 | `GET /v1/grid-layouts/{grid_id}` | admin:read | staff | `grid_layout` | 200 |  | The caller's own saved column layout for one staff grid (2026-12-17); `layout` is null when none. Identity from the session, never the request. |
| 116 | `PUT /v1/grid-layouts/{grid_id}` | admin:write | staff | `save_grid_layout` | 204 |  | Replaces the caller's layout (column ids, widths, hide, sort only); 409 with the db message on a bad id or layout. |
| 117 | `DELETE /v1/grid-layouts/{grid_id}` | admin:write | staff | `reset_grid_layout` | 204 |  | Reset layout: back to the default; nothing saved is not an error. |
| 118 | `POST /v1/staff-login-sessions` | admin:write | staff | `create_staff_session` | 204 |  | Remember the signed-in caller under the SHA-256 of their browser's session token (2026-12-17, password sign-in survives a refresh). Only the hash is stored. |
| 119 | `POST /v1/staff-login-sessions/resume` | admin:write | none | `resume_staff_session` | 200 |  | Who a token hash belongs to (`email` null when unknown, idle or past the hard cap); counts as activity. Unattributed on purpose: nobody is signed in yet after a refresh. POST keeps the hash out of the URL. |
| 120 | `POST /v1/staff-login-sessions/end` | admin:write | staff | `end_staff_session` | 204 |  | Sign out: deletes the caller's own token only. |

**INTERNAL (no route), with the reason:**

| db function | reason |
|---|---|
| `connect` | returns a live connection object; cannot cross a process boundary |
| `init_db` | runs once at API start-up (lifespan); the portal stops calling it |
| `schema_version` | used by /readyz; its value is not exposed |
| `checkpoint` | called inside erase_conversations and by ops.py on the DB host |
| `backup_to` | writes a file on the DB host: ops.py only (D9) |
| `verify_backup` | file on the DB host: ops.py only (D9) |
| `restore_check` | pg_restore drill: ops.py only (D9) |
| `health_write` | ops.py write probe (D9) |
| `last_success_by_provider` | ops.py status line (D9) |
| `import_content` | first-run defaults, run by the API at start-up |
| `ensure_default_items` | start-up, same |
| `content_is_empty` | start-up, same |
| `ensure_ui_strings` | start-up default UI text |
| `record_eval_run` | evals/ stays direct (D9) |
| `put_eval_result` | evals/ only |
| `add_score` | evals/score_conversations.py only |
| `unscored_closed_conversations` | evals/score_conversations.py only |
| `list_tool_calls` | no runtime caller (tests and ETL only) |

Notes on specific choices:

- `POST /v1/resume-lookups`, `/v1/conversation-searches`, `/v1/verified-customer-lookups` are POSTs that read: the input is a secret or PII.
  Rejected: GET with the value in the query (it lands in access logs, proxies and browser history).
- `PATCH /v1/conversations/{id}` takes **one** of `language`, `handoff_reason`, `outcome`: they are three separate `db` transactions and the API must not promise atomicity it does not have.
- `GET /v1/conversations/{id}/tickets?idempotency-key=` carries `ticket_by_key`; the `store` facade turns "0 or 1 item" back into `id | None`.
- `PUT` for ratings and feedback: one row per key, repeating changes nothing (upsert). `POST` for everything that appends.
- The chat refresh path calls `takeover` and `latest-staff-message` separately, as the code does today. A combined read is added only if prompt 4's measurement needs it (section 6.4).
- `GET /v1/conversations/{id}/messages` is unbounded on purpose: a resume rebuilds the byte-identical seed from the whole history.
- The staff pages' `list_conversations` use does not exist (they use `admin_conversations`), so `GET /v1/conversations` is chat-only and requires `ids`.

## 2. JSON codec: Python types in, the same Python types out

The `store` facade must return exactly what `db.*` returns. The codec is stdlib `json` on both sides (not Pydantic serialisation, not `orjson`):
Pydantic response validation would coerce types (an `int` into a `float`, a missing key into `null`) and cost a second pass over large message lists.
Routes return plain data through `JSONResponse`-style encoding; the Pydantic models are used for **request** validation and for the OpenAPI document.
Rejected: `response_model` everywhere (coercion risk, double serialisation).

| Python value | on the wire | back in `store` |
|---|---|---|
| `None` | `null` | `None` |
| `bool`, `int`, `str` | JSON as is; ids stay below 2^53 (bigint ids are far below); `store` rejects a larger int rather than rounding it | same |
| `float` | JSON number, shortest round-trip repr; `NaN`/`Infinity` are refused (500 on output, 422 on input) | `float` (a JSON `1` stays `int`, `1.0` stays `float`: the parser keeps what was written) |
| timestamps | **always the exact string `db` returns**: `YYYY-MM-DD HH:MM:SS` (UTC, no zone, no `T`), `...:SS.fff` where `db` gives milliseconds. No `datetime` crosses the wire. Input windows and `now` use the same strings | `str` |
| `set` (`verified_customer_ids`) | sorted array | `set` (route knows its return type) |
| `tuple` (`published_snapshot`, `lesson_usage`, `repeat_contacts`, `repeat_contacts_by_device`) | object with named keys (`publication_id`/`items`, `active`/`tokens`, `repeats`/`base`) | tuple, in `db`'s order |
| input tuples (`import_content`, `ensure_default_items`) | not exposed (INTERNAL) | n/a |
| `dict` with string keys | object | `dict` (key order kept) |
| `bytes`, `Decimal`, `Row` | **never occur** (checked on both backends, INVENTORY 3) | n/a |
| message `content` (string or list of blocks: `thinking` with signature, `tool_use`, `tool_result`, base64 `image`) | opaque JSON, **not modelled**: no `extra="forbid"`, no re-ordering, no normalisation | identical |

The last row carries a CLAUDE.md rule: "stored history must equal what was sent, thinking blocks included". The API stores the parsed JSON through
`db.append_messages`, which serialises with the same `json.dumps` as today; a test (prompt 4) sends blocks with unusual keys, unicode, `1.0` and
a long signature and compares the stored text byte for byte with the direct path. Rejected: Pydantic models for blocks (a new block type from the
provider would be refused or silently dropped).

Canonical bodies: UTF-8, no BOM, `Content-Type: application/json`; request size caps in 6.2.

## 3. Authentication and authorisation

### 3.1 Tokens and scopes

- Two service tokens, `chat` and `admin`; each valid token is configured on the API as a **SHA-256 hash** (`EVA_API_CHAT_TOKEN_SHA256`,
  `EVA_API_ADMIN_TOKEN_SHA256`), plus an optional second slot each (`..._NEXT`) so a token rotates with no downtime. Compared with `hmac.compare_digest` over the hash.
  Tokens are random 32 bytes, base64url. Never logged, never in an error body or a URL.
- The `chat` token has scope `chat`. The `admin` token has `admin:read` and `admin:write`; a route needing `admin:write` rejects a read-only use of the token
  by method (GET never writes), and an explicit `admin:read`-only token can be issued later for dashboards.
- Rejected: one shared token (a leaked chat token would reach erasure). Rejected: JWT (nothing to carry but a scope; no issuer).
- **Soft spot, stated plainly:** the Streamlit process serves the customer app *and* the staff pages (`pages/`), so it holds both tokens. The scope split protects
  against a bug in a chat code path, not against a compromised Streamlit process. Splitting the portal into its own process is recommended after cutover (risk 2).

### 3.2 Actor, role and redaction (D4)

- Admin routes need `X-Eva-Actor: <email>` (lower-cased). The API holds `STAFF_EDITORS`, `STAFF_VIEWERS`, `STAFF_TRANSLATORS`, `STAFF_ADMINS` in its own environment
  (same values as the portal; they are in `app_settings` as locked settings) and **derives the role from them**. `X-Eva-Role` is a claim: if it is higher than the allowlist
  role the request is `403 role_mismatch`. So a header alone never raises privilege. A chat-scope request that sends `X-Eva-Actor` is `403 actor_not_allowed`.
- Role order for admin routes: `viewer` < `editor`; `translator` is a separate lane (translation routes only, plus `viewer` reads); `admin` (in `STAFF_ADMINS`) may also `PUT/DELETE /v1/settings/{name}` and read `settings/history`. The route table's "min role" column is the rule; `editor` includes `admin`.
- **Viewer redaction (server side, on top of `staff.contact`):** `client_ip`, `user_agent`, `contact_phone`, `plate`, `contact_name`, `preferred_contact_time`, ticket `payload`
  come back `null` for `viewer` and `translator`. Routes: `/v1/tickets`, `/v1/conversations/{id}`, `/v1/conversations/{id}/tickets`, `/v1/feedback[/{id}]`, `/v1/audit/conversations`.
  Routes whose whole purpose is contact data (`exports`, `conversation-searches`, `verified-customer-lookups`, `erasures`) require `editor`.
- `resume_hash`, `device_hash` are never returned to anyone (no caller reads them). `staff_actor` is returned only by staff routes (`timeline`, `takeover`, `takeover-events`, `handoffs`), never to the chat scope.

### 3.3 Conversation proofs (D11)

Today the chat process has the whole database and only Streamlit's session list limits which chats it shows. Over HTTP the chat token would otherwise read or write **any** conversation id (ids are sequential). Design:

1. For every chat route marked "proof", the facade sends `X-Eva-Proofs: h1,h2,...`: the SHA-256 resume hashes of the chats this browser session started or resumed (`ss.resume_tokens`) and the device hash (`ss.device_token`), at most 50. They are the values `db.create_conversation(resume_hash=...)` and `remember_device` already store.
2. The API authorises with `conversation_access(conversation_id, proofs)` (additive `db` function: true if the conversation's `resume_hash` or `device_hash` is in `proofs`, constant-time compare done in Python over the two fetched values, one indexed read). Failure is **404** (never 403: no existence leak).
3. The facade gets the proofs from a `contextvars` value that `ChatBot` sets once per run (about two lines in `chatbot.py` in prompt 4); `store` signatures stay `db`-identical.
4. `POST /v1/conversations` returns the new id and needs no proof; the hash it stores is the first proof. `resume-lookups` is itself the proof exchange.
5. Conversations from before C06 have no `resume_hash`: they are reachable only through a device hash or not at all from the chat. Acceptable: the chat only ever opened them from the browser session that created them.
6. Sizing: one extra read per proof-protected request (about 2-4 ms, section 5 of the inventory); `list_conversations(ids)` authorises its ids with one `conversation_access` call per id **in the API's own thread**, capped at 200 ids.

Rejected: a per-conversation HMAC capability (the facade would need to pass it as an extra argument, breaking `db`-identical signatures). Rejected: no check (the chat token equals full read of every customer's chat).
Residual risk: a compromised chat process still sees every chat it holds proofs for; it cannot enumerate others.

### 3.4 Chat projections (D12)

| route | chat scope returns | staff returns |
|---|---|---|
| `ChatConversation` (get/list) | `id, title, created_at, ended_at, deleted_at, language, lesson_ids, content_revision_ids, publication_id, seed_renderer_version, knowledge_tokens, handoff_reason, outcome, disclosure_shown_at`; `client_ip, user_agent, resume_hash, device_hash, verified_customer_id` are `null` | full row except `resume_hash`, `device_hash` (`null`); `client_ip`, `user_agent` `null` for viewer |
| `ChatTicket` | `id, ref, kind, created_at, plate, contact_phone, contact_name, preferred_contact_time` (the customer's own request, shown back to them by `app.py:365`); no `payload`, no `idempotency_key` | full row; contact fields `null` for viewer |
| messages | already free of `staff_actor` (a boolean `staff`) | `timeline` adds `staff_actor` |
| `takeover` | `holder` is `"staff"` or `null` (callers only use truthiness) | the email |

### 3.5 Route x scope matrix, in short

| group | chat | admin:read | admin:write |
|---|---|---|---|
| conversations (create, patch, delete, device, resume) | yes (proof) | no | no |
| conversation reads, messages, tickets (own) | yes (proof, projection) | yes (viewer+, redacted) | no |
| message append, tool-calls, usage-records, rating, feedback, budget-alerts, spend | yes | reads only (`spend`, `budget-alerts`) | no |
| content and lesson **reads** that a new chat needs (`content/current`, `snapshot`, `revisions`, `lessons?status=active`, `lesson-texts`) | yes | yes | no |
| content, lessons, translations **writes**, review queues, takeover writes, reviews | no | no | yes (editor; translator on translation routes) |
| analytics, audit, scores, counts, handoffs | no | yes (viewer+) | no |
| exports, erasures, searches, lookups | no | no | yes (editor) |
| settings: `version`, `overrides` (non-secret) | yes | yes | no |
| settings: `PUT/DELETE`, `history`, raw secrets | no | history (admin) | yes (admin) |
| `rate-limit-checks` | yes (`session:`/`ip:` keys) | yes (`login:` keys) | `rate-limit-resets`: `login:` keys only |
| `ops/health`, `staff-sessions` | no | yes | no |

Anything not on this list is `403 forbidden_scope`. Every route gets a negative test per wrong scope, generated from the OpenAPI file (prompt 7).

## 4. Errors

### 4.1 Shape (D5)

`Content-Type: application/problem+json`; body: `type` (`urn:eva:problem:<code>`), `title`, `status`, `code`, `detail`, `request_id`, `retryable` (bool), `errors[]` (`field`, `message`, only for 422).
`detail` carries the `db` message **only** for `ValueError` (business text staff read today), `IntegrityError` (trigger text; `dbcore.errors` already strips values and DETAIL) and `OperationalError` (already sanitised). For any other `DBError` it is the class name. Unknown exceptions: `500 internal_error`, text "Something went wrong", logged by class name only.

### 4.2 Catalogue

| code | status | raised by / meaning | client re-raises |
|---|---|---|---|
| `malformed_request` | 400 | bad JSON, bad header | `ValueError` |
| `unauthorized` | 401 | no or unknown token | `PermissionError` |
| `forbidden_scope` | 403 | token scope lacks the route | `PermissionError` |
| `forbidden_role` / `role_mismatch` / `actor_not_allowed` / `actor_required` | 403 | role below route minimum, claim above allowlist, actor sent on the chat scope, actor missing on a route with a role minimum | `PermissionError` |
| `setting_locked` | 403 | `PUT /v1/settings/{name}` for a locked setting | `ValueError` with the text |
| `not_found` | 404 | no such id; also an unauthorised conversation (3.3) | `None` / empty, as `db` returns |
| `method_not_allowed` | 405 | PUT/PATCH/DELETE on an append-only resource | n/a (programming error) |
| `tickets_full` | 409 | `ValueError(db.TICKETS_FULL)` (exact text match) | `ValueError(db.TICKETS_FULL)` |
| `duplicate_category` | 409 | `ValueError(DUPLICATE_CATEGORY)` | `ValueError(detail)` |
| `self_approval` | 409 | `ValueError(SELF_APPROVAL)` | `ValueError(detail)` |
| `lesson_no_case`, `lesson_self_approval` | 409 | the two lesson texts | `ValueError(detail)` |
| `business_rule_refused` | 409 | any other `ValueError` from `db` (text unchanged) | `ValueError(detail)` |
| `append_only_violation` | 409 | `IntegrityError` whose text contains "append-only" or "never deleted" | `db.IntegrityError(detail)` |
| `integrity_refused` | 409 | any other `IntegrityError` (e.g. "an approved translation is final") | `db.IntegrityError(detail)` |
| `takeover_held`, `not_holder` | 409 | `pickup` returned False; `staff_reply`/`handback` not holder | `False` / `None` return, as `db` |
| `idempotency_in_progress` | 409 | same key, first request not finished | retry later (client waits, then retries once) |
| `payload_too_large` | 413 | body above the route cap | `ValueError` |
| `validation_failed` | 422 | schema, ranges, `window_too_large`, one-field PATCH rule | `ValueError` |
| `idempotency_key_mismatch` | 422 | same key, different body | `ValueError` |
| `rate_limited` | 429 | API limiter (not the chat limiter); `Retry-After` | surfaced as `db.OperationalError(retryable=True)` |
| `db_busy` | 503 | `OperationalError` with "locked" / `retryable` | `db.OperationalError(detail, retryable=...)`; text keeps "locked" |
| `write_outcome_unknown` | 503 | `OperationalError` "may not have been saved" | `db.OperationalError(detail)`; text keeps the phrase `staff.friendly_error` matches |
| `db_unavailable` | 503 | other `OperationalError`, `DBError` | `db.OperationalError` / `db.DBError` |
| `internal_error` | 500 | anything else | `db.DBError("internal error")` |

`takeover_held` / `not_holder` exist because `db.pickup` returns `False` rather than raising: the route turns it into 409 and the client turns it back into the same `False`/`None`.
`staff_reply` returning `None` is `409 not_holder`; `handback` `False` is the same.

### 4.3 Reverse mapping rules (the `store` client)

1. Status 2xx: decode with the route's return type (section 2).
2. `problem+json`: switch on `code`; the table's last column. The exception **text is the `detail` verbatim**, so `str(exc) != db.TICKETS_FULL`, `"append-only" in text`, `"locked" in text`, `"may not have been saved" in text` keep working with no change in `chatbot.py` or `staff.py`.
3. `ConnectionError`, timeout, DNS failure, or a non-JSON 5xx: `db.OperationalError("database connection lost: may not have been saved, check, then try again")` for writes without an Idempotency-Key; for reads and keyed writes the same class with `retryable=True` after the retry rule (6.5). This is the text the portal already shows for a lost connection.
4. An unknown `code` becomes `db.DBError("unexpected API response")`; the body is never echoed.

Tests (prompt 2) force `IntegrityError`, `OperationalError` and a body with a password, URL and a row value in the engine text and assert none of them reaches a response body or a log line.

## 5. Idempotency

- **Who needs it:** the eight routes marked `required` in the table (conversation create, message append, ticket create, tool-call, usage-records, erasure, publication, staff-reply). They create rows with no natural uniqueness, so a retry after a timeout would duplicate them. Optional on creates that have a natural guard (category name, lesson proposal, ui translation, review).
- **Tickets are special:** the HTTP `Idempotency-Key` is passed to `db.create_ticket` as its `idempotency_key` argument, which already deduplicates under the conversation row lock (and the chat's key is a SHA-256 of function name + summary). So there is **one** mechanism for tickets, not two. A replay returns the same id and 201.
- **Table** (migration 30, both backends; additive): `api_idempotency (scope TEXT, idem_key TEXT, request_hash TEXT, status_code INTEGER NULL, response_json TEXT NULL, created_at TEXT)`, primary key `(scope, idem_key)`. `scope` = token scope + route template, so a key cannot collide across routes.
  `request_hash` = SHA-256 of the canonical JSON body (sorted keys, no whitespace) plus the path parameters. `response_json` holds only ids and counts (every keyed route returns ids/counts/booleans): **no message text, no PII is ever stored**; the request body is never stored.
- **Flow:** `idempotency_begin` inserts the row (status NULL) or returns the existing one. New: run the `db` function, then `idempotency_finish` stores status and response. Existing and finished with the same hash: return the stored response with `Idempotent-Replayed: true`. Same key, different hash: `422 idempotency_key_mismatch`. Existing and unfinished: `409 idempotency_in_progress` (an unfinished row older than 5 minutes is treated as abandoned and replaced).
- **Retention target:** 24 hours, pruned by `idempotency_purge` at API startup and daily with the other retention work. Keys are 8 to 128 characters of `[A-Za-z0-9_-]`.
- **Known gap:** the `db` write and `idempotency_finish` are two transactions. A crash between them leaves the key unfinished while the write exists. After 5 minutes a retry would write again. This is rare, bounded, and the same class of gap as today (a crash after the write); it is risk 1 in section 10. Closing it fully means putting the record inside each write transaction, i.e. changing `db.*` bodies, which the rules forbid.
- **DDL, SQLite** (append to `db.MIGRATIONS` as number 30; never edit an old one):
  ```sql
  CREATE TABLE IF NOT EXISTS api_idempotency (
      scope         TEXT NOT NULL,
      idem_key      TEXT NOT NULL,
      request_hash  TEXT NOT NULL,
      status_code   INTEGER,
      response_json TEXT,
      created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now')),
      PRIMARY KEY (scope, idem_key)
  );
  CREATE INDEX IF NOT EXISTS idx_api_idempotency_created ON api_idempotency(created_at);
  ```
- **DDL, PostgreSQL** (append to `dbcore.pg_migrations.PG_MIGRATIONS` as number 30, same schema as the other tables; timestamps are text as elsewhere):
  ```sql
  CREATE TABLE api_idempotency (
      scope         text NOT NULL,
      idem_key      text NOT NULL,
      request_hash  text NOT NULL,
      status_code   integer,
      response_json text,
      created_at    text NOT NULL DEFAULT to_char(now() AT TIME ZONE 'utc', 'YYYY-MM-DD HH24:MI:SS'),
      PRIMARY KEY (scope, idem_key)
  );
  CREATE INDEX idx_api_idempotency_created ON api_idempotency(created_at);
  GRANT SELECT, INSERT, DELETE ON api_idempotency TO eva_app;
  GRANT UPDATE (status_code, response_json) ON api_idempotency TO eva_app;
  ```
  (`eva_ro` gets nothing: it holds no reporting value. The `tests/test_pg_privileges.py` expectation list gains this table.)
- Rejected: keeping keys in memory (lost on restart, wrong with several Postgres workers). Rejected: a second HTTP-level mechanism for tickets.

## 6. Pagination, caching, limits

### 6.1 Pagination and windows (D6)

- **Cursor lists** (`limit` max 200, `cursor`, `next_cursor`): `/v1/tickets`, `/v1/feedback`, `/v1/ratings`, `/v1/grounding-flags`. The `db` functions take `limit` only and return newest first by id, so the API fetches `limit + offset_in_cursor` rows (cap 1000 in total) and slices at the cursor id. Deeper than 1000: `422 validation_failed` (`cursor_too_deep`). Rejected: adding `before_id` to `db` functions (changes signatures); rejected: offset lists (unstable while rows are appended).
- **Windowed reads** (`start`, `end`, strings in `db`'s format, `end` day included): `usage-*`, `conversation-facts`, `reply-sources`, `tool-counts`, `thinking-billing`, `repeat-contacts`, `audit/conversations`. They return everything in the window, so the window **is** the bound: max 93 days (`422 window_too_large`). `audit/conversations` also takes `limit` (max 500, db's own default).
- **Small admin lists with no growth** (`categories`, `items`, `revisions`, `publications`, `lessons`, `ui-translations`, `settings/history`): returned whole, capped by the db function's own limit where it has one.
- Sorting is whatever `db` returns today (documented per function in INVENTORY 3); no `sort` parameter in v1.

### 6.2 Body and header caps

| what | cap |
|---|---|
| `POST /v1/conversations/{id}/messages` | 8 MiB (an image message is about 2.7 MB; thinking blocks are large) |
| `POST /v1/usage-records` | 256 KiB and 50 rows |
| `POST /v1/exports`, `/v1/erasures` | 64 KiB and 50 conversation ids |
| every other body | 256 KiB |
| `ids` query lists | 200 (500 for `content/revisions`) |
| `X-Eva-Proofs` | 50 hashes (about 3.3 KB) |
| any header | 8 KiB |

### 6.3 Rate-limit classes (in-process token bucket, per token and class, `429` + `Retry-After`)

| class | routes | default per minute (burst) |
|---|---|---|
| `chat-read` | chat GETs | 1200 (200) |
| `chat-write` | chat POST/PUT/PATCH/DELETE | 600 (100) |
| `admin-read` | admin GETs | 600 (100) |
| `admin-write` | admin writes | 120 (30) |
| `destructive` | erasures, exports, publications, settings writes | 10 (5) |

Configurable by env. Separate from the customer abuse limits in `limits.py`, which stay (they are `db`-backed buckets reached through `rate-limit-checks`).
Several Postgres workers each hold their own bucket, so the real limit is the configured value times the worker count; documented, acceptable for a private API.

### 6.4 Caching and the "batched read" question

- `ETag` (weak, SHA-256 of the response body) and `If-None-Match` -> `304` on: `content/current`, `content/revisions`, `lesson-texts`, `ui-languages`, `ui-text/{lang}`, `settings/version`. This saves transfer and client decoding, **not the database call**: the API still runs the query to compute the ETag. Say so plainly.
- The real saving is a **client-side TTL cache in `store/`** for `ui-text`, `ui-languages` (10 seconds) and `settings/version` (per script run): the inventory shows 18 of the 31 calls of a plain first turn are `ui_text`/`ui_languages` and two more are `settings_version`. Nothing that a new chat freezes (`content/snapshot`, `lessons?status=active`) or that gates a write is ever cached. A staff approval of a translation shows in the chat within 10 seconds; that is the accepted staleness.
- With the cache a plain first turn needs about 11-13 API calls instead of 31. A `GET /v1/conversations/{id}/context` batched read is **not** designed in v1; prompt 4 measures first (budget to agree with you before that prompt).

### 6.4a Latency budget (agreed 2026-12-12, before API prompt 4)

| measure | budget |
|---|---|
| added overhead per chat turn, p95, API vs direct (same host or region) | <= 150 ms |
| one API call, p95, keep-alive | <= 15 ms |
| API calls in a plain first turn | <= 13 (31 direct today; the TTL cache in 6.4 is what gets it there) |
| time to first streamed token | no visible change |

Measured per turn with `tools/perf` (direct vs `DATA_ACCESS=api`) and recorded in `docs/api/PERF.md`. If p95 overhead is over budget, 
add the batched `GET /v1/conversations/{id}/context` read; do not tune the client first.

### 6.5 Client timeouts and retries (`store/`)

Connect 2 s, read 10 s (30 s for `exports` and `erasures`), pooled keep-alive, one `httpx.Client` per process. Retried once with 100-300 ms jitter: GETs, and writes that carry an Idempotency-Key. Never retried: `rate-limit-checks`, `staff-sessions` PUT, `takeover-claims`, writes without a key. A retried keyed write that hits `idempotency_in_progress` waits 1 s and retries once more.

## 7. Observability without data

- **Request id:** `X-Request-Id` is accepted if it matches `^[A-Za-z0-9_-]{8,64}$`, else a new UUID4 hex is made; it is echoed on every response and in every problem body, and `store` sends the Streamlit session's own id so the two logs join.
- **Log line per request** (one JSON line, stdlib `logging`): `ts, request_id, method, route_template, status, duration_ms, scope, role, actor_hash (first 12 hex of SHA-256 of the email), db_calls, retry (bool), replayed (bool)`. **Never** the URL with query, headers, bodies, tokens, proofs, hashes, emails, keys. The route template (`/v1/conversations/{id}`) is logged, not the path. Start-up and error logs name exception classes only (`dbcore` already strips engine text).
- **Metrics names** (stdlib counters, rendered as text at `GET /v1/ops/metrics`, admin scope; no third-party library): `eva_api_requests_total{route,status,scope}`, `eva_api_request_seconds{route}` (p50/p95/p99 window), `eva_api_db_calls_total{function}`, `eva_api_db_seconds{function}`, `eva_api_rate_limited_total{class}`, `eva_api_idempotent_replays_total`, `eva_api_db_errors_total{kind}`. Labels are route templates and function names only.
- **Health:** `GET /healthz` is unauthenticated, always `200 {"status":"ok"}` while the process answers. `GET /readyz` is unauthenticated, `200 {"status":"ready"}` when the database answers `schema_version()` and the schema is not older than the code, else `503 {"status":"not_ready"}`; neither prints a version, host, path or error. The admin `GET /v1/ops/health` from the design brief is deferred: `health_report()` remains the only API coverage debt and is not exposed by the service or live OpenAPI JSON.
- **`/docs`, `/redoc`:** never served (implemented in prompt 2: the contract is the file). `/openapi.json` needs the admin token. CORS is off (no browser calls the API).

## 8. Deployment (D8)

| | API (`eva_api`) | App (Streamlit: chat + portal) |
|---|---|---|
| command | `uvicorn eva_api.app:create_app --factory --host <private-ip> --port 8000 --workers N --timeout-graceful-shutdown 20` | unchanged (`streamlit run app.py`, 8501) |
| database env | `DB_PATH` or `DATABASE_URL`, `DATABASE_MIGRATOR_URL`, `DB_POOL_MAX`, `DB_STATEMENT_TIMEOUT_MS`, `DB_LOCK_TIMEOUT_MS`, `DB_SSLMODE`, `DB_SSLROOTCERT` | **none**: `boot_guard.py` refuses to start the app with `DB_PATH` (naming a file with data) or any `DATABASE_*URL` (prompt 8) |
| auth env | `EVA_API_CHAT_TOKEN_SHA256`, `EVA_API_ADMIN_TOKEN_SHA256` (+`_NEXT`) | `EVA_API_URL`, `EVA_API_TOKEN` (chat), `EVA_API_ADMIN_TOKEN` (portal) |
| locked settings it must share with the app | `STAFF_EDITORS/VIEWERS/TRANSLATORS/ADMINS`, `CONTENT_TWO_PERSON`, `REPEAT_CONTACT_USE_IP`, `LESSON_*` defaults, review vocabularies, `ENVIRONMENT` | same values (one `.env`, two processes) |
| provider keys | settings_values (plain text) | `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, ... (D10 reversed 2026-12-15) |
| in-process state | settings cache (own `app_settings.refresh()`), DB pool, rate-limit buckets, idempotency job | breakers, model slots, `app_settings` cache (reads `settings/overrides`) |

- **Config fingerprint (planned):** a future health-report route could expose a SHA-256 over the *locked* settings that `db.py` reads, never their values. Neither the route nor the fingerprint comparison at app startup is implemented; the service currently has `/healthz` and `/readyz` only.
- **API-side settings refresh:** the lifespan calls `app_settings.refresh()` at start and a background task re-polls `settings_version()` every 5 seconds (not per request), so an admin change of `LESSON_MAX_ACTIVE` or `STAFF_IDLE_MINUTES` reaches the process that enforces it. `_clear_clients()` (imports `chatbot`, `providers`) is not run in the API: prompt 2 gives `refresh()` a hook argument so the API passes none.
- **Start-up order:** database up -> API starts: `init_db()` (migrations; Postgres under advisory lock `K_MIGRATE`) -> `ensure_default_content()` / `ensure_ui_strings()` (advisory lock `K_SEED`) -> `app_settings.refresh()` -> retention purge once, then daily -> `/readyz` turns 200 -> app starts. If the API is down the chat shows its normal outage message (the path it already has for a database outage).
- **SQLite rule:** exactly one API process, `--workers 1` (the single-writer rule and the "one instance" note in the Dockerfile stay true, now for the API). **Postgres:** `workers = 2` by default; each worker has its own pool of `DB_POOL_MAX` (10), so connections are `workers x DB_POOL_MAX` (20) and must stay below `max_connections` minus a reserve. The thread pool is capped to `DB_POOL_MAX` per worker (`anyio` limiter) so a burst queues in the API instead of starving the pool.
- **Shutdown:** SIGTERM -> stop accepting, finish in-flight requests (up to 20 s), `dbcore.close_all()`, exit. Idempotency rows of interrupted writes are covered by the 5-minute rule.
- **Local run** (Windows): `.venv/Scripts/python.exe -m uvicorn eva_api.app:create_app --factory --port 8000` and `.venv/Scripts/python.exe -m streamlit run app.py --server.port 8501`, with `EVA_API_URL=http://127.0.0.1:8000`. `docker-compose.yml` (api, app, postgres; prompt 8) runs the same layout; app, api and postgres share one network namespace (`net`) so the API and the database stay on loopback.
- **TLS:** only loopback API URLs may use plain HTTP. Every non-loopback API connection requires `https` with certificate verification; the API also refuses to start in production on a non-loopback address without a TLS certificate.

## 9. Migration plan, tests, cutover

### 9.1 Switch

*Superseded by prompt 8 (section 14): the switch was removed; this paragraph records how the migration ran.*
`DATA_ACCESS=direct|api` (default `direct`) plus `DATA_ACCESS_DIRECT_DOMAINS` (comma list, default empty) so one domain can fall back. `store/` has one module per domain with `db`-identical function names; in `direct` mode it forwards to `db.*` (zero behaviour change, the current tests prove it), in `api` mode it calls HTTP. The exception classes and `TICKETS_FULL` are re-exported (`store.IntegrityError is db.IntegrityError`, so existing `except` clauses are unchanged). Call sites change from `import db` to `import store as db` one module at a time.

### 9.2 Order and rollback

| prompt | domains | rollback |
|---|---|---|
| 2 | skeleton, `settings/version` only | stop the API; nothing depends on it |
| 3 | `store/`, differential harness third backend, `test_no_db_outside_api.py` with `KNOWN_DEBT` = today's offenders | `DATA_ACCESS=direct` (default) |
| 4 | chat: conversations, messages, tickets, tool-calls, ratings, feedback, devices, usage-records, rate-limit checks, spend, takeover reads, content/lessons/ui reads the chat needs | `DATA_ACCESS_DIRECT_DOMAINS=chat` |
| 5 | content, lessons, publications, translations, settings (D10 happens here) | per domain flag |
| 6 | takeover, review, audit, analytics, exports, erasures | per domain flag |
| 7 | hardening, performance, security review | n/a |
| 8 | remove the direct path (asks you first), compose file, runbook | redeploy the previous image; the only schema change is the additive migration 30 |

### 9.3 Test strategy

- **Contract replay through HTTP:** `tests/differential/harness.py` gets a third backend `api` (in-process test client -> `eva_api` -> `db`); the same scenarios and `tests/golden/` files run direct vs API on SQLite and PostgreSQL and must match after the existing normalisation. This is the main proof that "wraps, never reimplements" holds.
- **Existing suites** run unchanged with `DATA_ACCESS=api` and `=direct` for each migrated domain.
- **Security:** scope x route negative tests generated from the OpenAPI file; viewer redaction; chat token never receives `client_ip`, `user_agent`, `staff_actor`, `resume_hash`, secrets; proof failures are 404; log and error bodies contain no URL/password/DETAIL/row value; oversize, unknown-field and malformed bodies; SQL-injection strings stored verbatim; no CORS; `/docs` off in production; two valid tokens at once (rotation).
- **Concurrency** (`tests/support/race.py`): double ticket POST with one key gives one ticket; two staff pickups give one 200 and one 409; replay under one key is identical.
- **Resilience:** API down, API slow, database down behind the API: the chat degrades as it does today; retries never duplicate a keyed write.
- Every step runs `bash tools/test_all.sh` on both backends, one run at a time (the shared Postgres test container is not safe for concurrent runs).

### 9.4 Definition of done for cutover (prompt 8)

`grep -rE "^(import|from) (db|dbcore)\b" app.py chatbot.py pages staff.py ...` returns nothing; `KNOWN_DEBT` empty; both backends green; `tests/test_api_coverage.py` green with the INTERNAL list as in this document; the Streamlit process boots with no database variable and refuses to boot with one; per-turn latency stays within the 150 ms p95 budget in `docs/api/PERF.md` under the production topology; the committed `docs/api/openapi.json` equals the running service; a fresh install, an upgrade from the current SQLite file, a switch to Postgres on the API only, and a rollback have been rehearsed.

## 10. Risks and open questions, ranked

1. **Idempotency crash window** (section 5): a crash between the write and `idempotency_finish` can allow a duplicate after 5 minutes. Bounded; closing it needs `db` changes. Decision for you: accept, or allow additive `db` variants that record the key inside the write transaction for the eight keyed routes.
2. **One Streamlit process holds both tokens** (3.1): a compromised app process reaches admin. Recommended after cutover: run the staff portal as its own process with only the admin token (needs the portal entry point separated from `app.py`'s multipage layout).
3. **HTTP latency per turn.** Measured in prompt 7 over real loopback HTTP against PostgreSQL (`docs/api/PERF.md`): one customer adds about 124 ms p95 per turn (15.5 ms per call), inside the 150 ms turn budget with little margin and just over the 15 ms per-call budget; about half of it is this Windows machine's HTTP floor (6.5 ms for a no-op). With 4 and 8 concurrent clients on one laptop sharing cores with PostgreSQL the whole turn is 199 and 322 ms p95, which is over budget there. A same-region Linux run is the figure that settles it and has not been made.
4. **Config divergence** between app and API (locked settings, allowlists): the planned fingerprint check is not implemented; a wrong `.env` on the API can silently change the two-person rule.
5. **Old chats without a resume hash** are unreachable from the chat scope unless device-linked (3.3.5). Confirm that is acceptable.
6. **Provider key storage policy:** D10 was reversed on 2026-12-15 at the owner's request: keys are portal-managed again, stored in plain text. Encrypting them with a master key (a new dependency) was offered and declined; revisit if backups leave the host.
7. **Cursor lists are bounded at 1000 rows deep** and windows at 93 days because `db` has no `before_id`/paging arguments; a future need for deeper paging means a `db` change.
8. **`ValueError` -> 409 depends on message text** for `tickets_full`, lesson and approval codes. If a `db` message is reworded the code falls back to `business_rule_refused`; a test pins each text.
9. **Body size:** 8 MiB message bodies (images, thinking blocks) occupy a worker thread; the API limits concurrent large bodies by the thread cap.
10. **Server-side viewer redaction duplicates `staff.contact`**: two places to keep in step; a test compares the field lists.
11. **Routes left out of v1:** `list_tool_calls` has no runtime portal caller and remains INTERNAL. `list_erasures` is available only to editors; eval-run reads are admin:read.
Open questions: accept or change risk 1 and decide whether to split the portal process (risk 2). The 150 ms p95 per-turn budget is documented in `docs/api/PERF.md`. The API owns automatic retention at startup and daily; this moved from the Streamlit process in API mode.

## 11. Changes made while building prompt 4 (slice 1), 2026-12-12

- **Idempotency is uniform.** The `Idempotency-Key` header is handled by the API for every keyed POST, tickets included; `db.create_ticket`'s own `idempotency_key` travels in the body and still dedupes under the conversation lock. Two requests with different header keys but the same db key make one ticket (tested). This replaces "one mechanism for tickets" in section 5: changing `db` was not needed and a ticket created without a db key stays without one.
- **`created_at` of `api_idempotency` is `timestamptz(0)` on PostgreSQL**, like every other table (section 5 said text).
- **Additive db functions** added: `idempotency_begin`, `idempotency_finish`, `idempotency_release`, `idempotency_purge`, `conversation_access`, `ticket_conversation_id` (authorises `request-number` from the ticket alone). All INTERNAL, each with a golden case.
- **Slice 1 is chat scope only.** `get_conversation`, `load_messages`, `list_tickets` also list `admin:read` in section 1; that opens with the portal prompt, with the staff projection and viewer redaction. The staff `list_tickets(None)` was moved to the staff API in prompt 6.
- **The proof rule (D11) means a new session cannot load a chat by id.** Existing tests that build a second session and call `ChatBot.load_conversation(cid)` directly predate D11; they pass in direct mode and fail with `EVA_TEST_DATA_ACCESS=api` (see the prompt 4 report).
- **Configuration policy (decision 2026-12-12): everything except connectivity is a database-managed setting.** Done for the API limits, poll interval, chat token hashes and the client timeouts. The admin token hashes went back to the environment (2026-12-14): the admin token may act as any staff email, so a hash set from the UI would grant API access past sign-in. Not done yet: the settings that decide who may sign in or switch a safeguard off (`STAFF_*`, `STAFF_AUTH`, `CONTENT_TWO_PERSON`, `REDACT_STORED`, `REPEAT_CONTACT_USE_IP`, `ENVIRONMENT`) still live in the environment and are locked in the UI, which contradicts the decision. Moving them needs a bootstrap admin, a two-person change and an audit row, and the app must not be able to lock everyone out; it is a security change of its own.

## 12. Changes made while building prompt 4 (slice 2), 2026-12-13

- **Routes added (chat scope, 20 db functions):** the sidebar list, resume lookups, device link/unlink/list, per-chat spend, latest staff message, takeover flag, tool-call audit, rating, message feedback, usage records, global spend, rate-limit checks, budget alerts, and the five content/lesson reads a new or resumed chat needs. Their operation ids and paths are the design's.
- **Deviations from the design yaml, each small:**
  1. `GET /v1/content/current|snapshot` and `GET /v1/lessons` take an optional `now` query value: db's own argument, which the contract cases and replays pass. Without it nothing differs.
  2. `POST /v1/rate-limit-checks`: the chat token is refused only for the staff `login:` prefix, not allowed only for `session:`/`ip:`. The golden case spends an unprefixed key; the point of the rule (a chat token must not be able to lock a staff member out) holds.
  3. `GET /v1/spend` requires `start` and `end` (db has no defaults); the design marked them optional.
  4. `GET /v1/lessons?status=all` is 403 for the chat token (the staff list comes with the portal prompt).
  5. `takeover_holder` answers `"staff"` or null to the chat; the staff email is withheld. `store.takeover_holder` therefore returns that, and the chat only ever tests it for truth.
  6. No ETag/304 on the content reads yet: that is prompt 5, with the UI-text routes.
- **Start-up moved.** With `DATA_ACCESS=api` `app.py` does not call `init_db`, the first-run defaults or `purge_older_than`; the API does (start-up, and the purge every 24 h). A failure there is logged by class name and does not stop the API.
- **A leak found and closed:** httpx logs `HTTP Request: GET <full URL>` at INFO and `logs.setup()` puts the root logger at INFO, so the chat process would have logged API URLs (with ids). `store/client.py` now holds `httpx`, `httpx2` and `httpcore` at WARNING; a test pins it.
- **`record_tool_call(None, ...)`** (an audit row with no chat) cannot travel: the route is per chat. `store` keeps that call on db. See the prompt 4 report: the contract replay's "every routed case sent a request" guard names it.
- **Not built:** the client-side TTL cache, because the calls it would save (`ui_text`, `ui_languages`) are prompt 5 routes; `settings_version` is already polled, not per turn.

## 13. Changes made while building prompt 6

- Staff pages and helpers use `store/`; no `pages/*.py` module imports `db`. The API implements takeover, review, feedback/grounding, audit, analytics, evaluation reads, budget-alert reads, exports, erasures, retention purges, staff activity and rate-bucket resets.
- Viewer and translator projections redact contact, IP, User-Agent and ticket payload fields in the API response. The UI still uses `staff.contact()` / `staff.sees_contact()` to display its existing placeholder.
- Audit and analytics time windows reject invalid/reversed ranges and spans over 93 calendar days. Unbounded windowed collections and queue lists use cursors, page sizes are at most 200, and cursor traversal is capped at 1,000 rows.
- Erasure and retention-purge POSTs require `Idempotency-Key`. Erasure writes the existing durable `erasure_log`; retention purges are audited in the API's structured access log with the action, hashed actor, status and count (not a new database ledger). Both responses contain counts only.
- Staff-session routes carry the database function's `idle_minutes` argument as a bounded `idle-minutes` query parameter; the staff UI supplies the configured value.
- API startup and the daily task run conversation, rate-bucket and idempotency retention cleanup.
- No dependencies or database migrations were added. `KNOWN_DEBT` contains only `health_report`; `list_tool_calls` remains INTERNAL.

## 14. Cutover (prompt 8), 2026-12-14

- **The direct path is gone** (approved 2026-12-14). `config.DATA_ACCESS` and its setting were removed; `store/` sends
  every routed function over HTTP. db's exception classes and constants pass through (`store.IntegrityError is
  db.IntegrityError`); any other db function raises `store.NotADataProcess` unless the process is a data process.
- **Data processes.** The API (`create_app` calls `store.mark_data_process()`) and the D9 operator tools (`ops.py`,
  `evals/*.py` `main()` through `store.local_process()`) may enter `store.direct()`, which sends the shared app modules
  (`app_settings`, `prompts`, `i18n`, `chatbot` in evals) to db in-process. `tests/test_no_db_outside_api.py` allows
  that door only in `eva_api/`, `ops.py`, `evals/`, `tools/`; `KNOWN_DEBT` is empty and asserted empty.
- **Boot guard** (`boot_guard.py`): the Streamlit process stops (exit 78, `os._exit`, because Streamlit catches
  `SystemExit`) when its environment or top-level Streamlit secrets hold any non-empty `DATABASE_*URL`, or `DB_PATH`
  naming a non-empty file. It prints names only. It runs as `python -m boot_guard` before Streamlit (image CMD,
  covered by tests/test_boot_guard.py) and again at the top of `app.py` and in `staff._signed_in_role` (a staff page opened first).
  Empty values and a missing/empty file are allowed, so an image default `DB_PATH` cannot trip it.
- **`EVA_ENV_FILE`** picks the dotenv file (`config.load_dotenv`), so the app and the API run from one folder with
  `.env.app` / `.env.api`.
- **Tests** always run through the in-process API (the former `EVA_TEST_DATA_ACCESS=api` mode); the fixture marks the
  test process as a data process for `fresh_db`'s first-run defaults. Tests of direct mode were rewritten into tests of
  its absence (`test_store`), and the resilience test compares the API outage text with db's own error text.
  Test conveniences, each named here so it can be reviewed: the chat proof check reduced to "the chat exists" unless a
  test is marked `proofs_enforced` (as before); `sign_in_staff_per_call` (tests/differential/harness.py) signs in the
  staff actor a call names, with the role the test configured, unless marked `staff_identity_enforced`; `own_api` for
  tests that start their own API; `STORE_CACHE_TTL_S = 0` so a test reads its own writes (except tests/test_api_budget.py, which counts calls at the
production TTL). conftest's `real_main_module` puts pytest's `__main__` back after each test: AppTest leaves `app.py`
  there, and a later spawn process (race, parallel migration) re-ran it and, without the API, died at start-up in a loop. Two tests that relied on the
  page touching the database were rewritten: the feedback page on an empty database (the API now creates the tables when
  it starts) and the idle sign-out (the clock moves forward; the API refuses an idle limit under 1 minute).
- **Role fixes found by the API-only suite**: `/v1/staff-sessions/current` and `/v1/rate-limit-resets` now accept the
  role `staff` (any of viewer, editor, admin, translator). A translator could not sign in before. Any staff member may
  clear only their own `login:<actor>` bucket; anyone else's bucket still needs an editor.
- `ops.py` closes its PostgreSQL pool at exit (the rehearsal showed a harmless finalizer error).
- **Topology**: one image, two roles; `docker-compose.yml` puts postgres, api and app in one network namespace (`net`):
  loopback HTTP to the API and a loopback database (dbcore's TLS rule exempts only loopback, so a compose host name such
  as `postgres` would be refused without verify-full, found in the rehearsal), only 8501 published;
  `deploy/postgres-init.sh` = schema.sql part 0 from `.env.postgres`. Env values containing `$` (scrypt hashes) must be
  single-quoted: compose interpolates `$` in env files (found in the rehearsal).
- **Runbook**: docs/api/RUNBOOK.md (install, upgrade, PostgreSQL switch, token rotation, backups on the API host,
  rollback, incidents, rehearsal log).


## 15. Product-scoped chat (steps 1 to 3), 2026-12-15

- **Several products on one item** (2026-12-16, no migration): `content_items.product` holds one id or several as a sorted
  comma-separated tag (`dashcam,tracker`); `update_item(product=...)` takes an id, a `"a,b"` string or a list
  (`products.join` validates and sorts); a chat matches it with `',' || product || ',' LIKE '%,<id>,%'` (ids hold no comma, `%`
  or `_`; a product id with a wildcard is refused). `product_snapshot` and `starter_questions` use it; the wire format
  stays one string. Existing single-id tags are already valid.
- **Migration 31** (SQLite and PostgreSQL, same number): `content_items.product` (NULL = shared by every product),
  `content_categories.purpose` (`knowledge` | `starters`), `conversations.product` and `conversations.continued_from`,
  `lessons.product` (a trigger fixes it once the lesson is approved; not yet used by the chat, planned step 4).
- **Routes** (all additive; db names, arguments and return shapes unchanged apart from optional kwargs):
  `GET /v1/content/snapshot?product=` -> `product_snapshot` (no `product` = `published_snapshot`; `unsure` = shared items
  only); `GET /v1/starter-questions?product=&language=` -> `starter_questions` (chat scope, ETag, at most 4);
  `product` and `continued_from` in the `POST /v1/conversations` body; `product` on the content item update and `purpose`
  on category creation (editor routes).
- **Scoping happens at chat start.** The conversation freezes the ids of `product_snapshot(product)`; the seed renderer
  is unchanged, so no `SEED_RENDERER_VERSION` bump and a resumed chat is byte-identical. Starter categories never enter
  the snapshot.
- **Setting** `PRODUCTS` (Admin > Settings > Content & lessons); empty switches the feature off. A change re-runs
  `ensure_default_ui_text` in the API so `product_name_<id>` appears on the Translations page.
- **Product lessons (step 4).** `propose_lesson(..., product=None)` (fixed once approved by the migration-31 trigger);
  `product_lessons(product, now)` = shared plus that product's active, unexpired lessons (`unsure`/None = shared only),
  routed as `GET /v1/lessons?status=active&product=` (the store client sends `unsure` for None, because an absent
  parameter means every lesson). `activate_lesson` checks `LESSON_MAX_ACTIVE` / `LESSON_MAX_TOKENS` on the largest set
  one chat would receive (`_worst_lesson_view`); with no product tags it is the old plain total. The product id is
  validated by db (a bad id is `business_rule_refused` 409 with db's text), not by a route pattern, so the API and
  the direct call give the same error.
- **Detection and moving (step 5).** `PRODUCT_KEYWORDS` (`products.match`, code only, whole words, case and accents
  ignored) -> the app asks "Is this about X?" when exactly one product matches a question typed before picking; nothing is
  sent or stored before the customer says yes. The model gets the tool `suggest_product_switch(product)` only while
  `PRODUCTS` is set (`tools.active()`; with it empty the tools are exactly `config.TOOLS`). It validates the id against
  `config.PRODUCTS`, writes a normal tool_audit row, and only remembers the offer (`ss.switch_offer`): app.py shows
  "Continue with <product>", and the button starts a NEW conversation (`ChatBot.new_conversation(product,
  continued_from=old)`) with the customer's last stored (redacted) text ready to send. No summary crosses chats. Staff:
  `GET /v1/conversations/{id}/continuations` -> `conversation_continuations` (viewer) so a transcript links both ways.
  The guidance for the model is the tool description; no default knowledge item was added (staff may add an example).
- **Evals and reports (step 6).** A golden case may carry `product` (validated like a product id, or `unsure`);
  `run_evals.answer` calls `new_conversation(product)`, the cache key and the leak check use that product's seed, and the
  estimate uses the largest seed. `admin_conversations` also returns `product` and `continued_from` (additive keys), and
  Usage & audit shows cost by product. Everything in the product plan is now built; nothing is deferred except a
  per-product cost cap and model-based product detection (see the plan).
- **Handoff email and portal-managed keys (2026-12-15).** `escalation.create_handoff` calls `handoff_mail.notify` in the
  app process (the chat-scope ticket projection hides contact fields, so the mail is built from the values the app
  already holds). `/v1/settings/overrides` returns `app_settings.RUNTIME_SECRETS` raw to the chat scope (D10 reversed).
