# Eva Data API: design brief

## Context

Today the Streamlit chat (`app.py`, `chatbot.py`) and the staff portal (`pages/*.py`, `staff.py`, `app_settings.py`,
`i18n.py`, `limits.py`, `kpi.py` ...) call `db.*` in-process: **131 public functions in `db.py`, ~140 call sites in
24 modules**, on SQLite or PostgreSQL (`dbcore/` picks the backend from `DATABASE_URL`). The Postgres migration
(prompts 0-9) already made `db.py` the one place with SQL, and `tests/test_no_sql_outside_db.py` enforces it.

Goal: **no module of the chat or the portal touches the database. Everything goes through an HTTP API**, which is
the only process holding `DB_PATH` / `DATABASE_URL` and the only importer of `db.py` + `dbcore/`. Same behaviour on
both backends. The API follows the api-design skill (resource URLs, status codes, error envelope, pagination,
idempotency, versioning, rate limits, OpenAPI).

What already helps, so we reuse it instead of redesigning:
- `db.py` function names, arguments and return shapes are frozen by `tests/golden/` + `tests/test_baseline_contract.py`
  and the two-backend differential harness (`tests/differential/`). The API can be proven by replaying the same
  contract **through HTTP** and comparing.
- Error taxonomy `db.DBError / IntegrityError / OperationalError(retryable)` already hides engine text, URLs and values
  (`dbcore/errors.py`). It maps cleanly to HTTP.
- Each `db.*` call is already one short transaction (`connect(write=True)`), so **one endpoint = one db function = one
  transaction**. No cross-request transactions are needed.
- The repo already has a prompt-pack format (`postgres/PROMPTS.md`) and an "offender list that only shrinks" test
  style. We copy both.

## Architecture (recommended)

```
Browser -> Streamlit chat (app.py, chatbot.py) --\
Browser -> Streamlit staff pages (pages/*.py) ----+--> store/ (HTTP client facade) --HTTPS+bearer--> eva_api/ (FastAPI)
                                                                                                      |
                                                                                    db.py + dbcore/ (unchanged) -> SQLite | PostgreSQL
```
- `eva_api/` = new service package: app factory, routers per domain, schemas, auth, error mapping. It imports
  `db.py` and calls the existing functions. **No SQL moves, `db.py` and `dbcore/` stay at the repo root** (90 test
  files import them; moving them is churn with no benefit).
- `store/` = client facade with **the same function names and return shapes as `db.*`**, grouped by domain.
  A call site changes from `import db` to `import store as db` (or `from store import conversations`), so ~140 sites change
  one import line, not logic. `store` raises `db.*`-compatible exceptions (mapped back from HTTP) so
  `except db.IntegrityError` blocks in `staff.py` and pages keep working.
- Strangler switch `DATA_ACCESS=direct|api` (default `direct` until cutover) lets each prompt migrate one domain and
  roll back with a flag. Removed in the last prompt.
- Enforcement test (like `test_no_sql_outside_db`): `tests/test_no_db_outside_api.py` fails when anything except
  `eva_api/`, `ops.py`, `tools/`, `evals/`, `tests/` imports `db` or `dbcore`; a `KNOWN_DEBT` list that only shrinks to
  empty by the last prompt.
- Process model: one API process per database. SQLite keeps its single-writer rule (one API process, thread pool);
  Postgres can run several workers. The Streamlit container loses `DB_PATH` / `DATABASE_URL` / DB credentials and gets
  only `EVA_API_URL` + a service token.

## Decisions to confirm in prompt 0 (my recommendation first)

| # | Decision | Recommendation |
|---|---|---|
| D1 | Framework (new dependency, needs your yes) | **FastAPI + Pydantic v2 + uvicorn** (uvicorn/starlette already ship with Streamlit). Gives typed validation and generated OpenAPI. Fallback: bare Starlette + hand-written JSON schema. |
| D2 | HTTP client in `store/` | **httpx** (already installed via `anthropic`): connection pooling and timeouts. Stdlib `urllib` has no pooling; a chat turn makes ~30 db calls. |
| D3 | Auth between services | Two service tokens (`chat`, `admin`), constant-time compare, scopes `chat`, `admin:read`, `admin:write`; tokens in env/secrets, never logged. mTLS/OIDC later if the API is exposed beyond the private network. |
| D4 | Who is the staff actor | Portal authenticates staff (OIDC/password, unchanged) and sends `X-Eva-Actor` + `X-Eva-Role` with the admin token. API records the actor; API **redacts contact fields for `viewer`** server-side (defence in depth on top of `staff.contact`). Chat token may never send an actor. |
| D5 | Error format | RFC 9457 `application/problem+json` with stable `code`, `request_id`, field `errors[]`; never engine text beyond what `dbcore/errors.py` already allows. |
| D6 | Pagination | Cursor on the monotonic row id (`limit` max 200, `cursor`, `next_cursor`) for all unbounded lists; `start`/`end` ISO-8601 for time windows; offset only for small admin lists. |
| D7 | Versioning | URL prefix `/v1`; committed `docs/api/openapi.json`; a contract test fails on any unreviewed diff; additive changes only inside v1. |
| D8 | Topology | Same container image, second process (`docker compose` for dev, second container/VM service in prod). API on a private interface; not public. |
| D9 | `ops.py`, `tools/`, `evals/` | Stay direct (operator CLIs on the API host; documented exception, like D7 of the Postgres design). Backup/restore are **not** exposed over HTTP. |

## Resource model (v1, all JSON, plural kebab-case nouns, actions only where CRUD does not fit)

Rule: every public `db.*` function is either mapped below or on an explicit `INTERNAL` list in
`tests/test_api_coverage.py` (so a new db function without an endpoint fails CI).

**Chat scope (`chat`)** - used by `app.py`, `chatbot.py`, `limits.py`, `i18n.py`, `prompts.py`
| Method + path | db function(s) | Notes |
|---|---|---|
| `POST /v1/conversations` | create_conversation | 201 + `Location` |
| `GET /v1/conversations?ids=&device-hash=&resume-hash=&active-within-minutes=&limit=&cursor=` | list_conversations, device_conversations, resumable_conversation | `ids` max 200 |
| `GET/PATCH/DELETE /v1/conversations/{id}` | get_conversation, set_conversation_language, set_handoff_reason, end_conversation, delete_conversation | PATCH body: `language`, `handoff_reason`, `outcome`; DELETE = soft delete, 204 |
| `GET/POST /v1/conversations/{id}/messages` | load_messages, append_messages | append-only: **no PUT/PATCH/DELETE** exist; POST accepts a batch, `Idempotency-Key` |
| `GET/POST /v1/conversations/{id}/tickets` | list_tickets, create_ticket, ticket_by_key | `Idempotency-Key` header = today's idempotency_key; 409 `tickets_full` |
| `GET /v1/tickets/{id}` | request_number | exposes `request_number`, never the row id as the customer number |
| `POST /v1/conversations/{id}/tool-calls` | record_tool_call | append-only |
| `POST /v1/conversations/{id}/ratings`, `POST /v1/message-feedback` | save_rating, save_feedback | |
| `PUT/DELETE /v1/devices/{device-hash}/conversations` | remember_device, forget_device | body `conversation_ids` |
| `GET /v1/conversations/{id}/takeover` | takeover_holder | |
| `POST /v1/usage-records` | record_usage | batch, append-only |
| `POST /v1/rate-buckets/{key}/take`, `DELETE /v1/rate-buckets/{key}` | take_token, reset_bucket | 429 not used here: returns `{allowed, retry_after}` (a limiter result, not a failure) |
| `GET /v1/spend?start=&end=`, `GET /v1/conversations/{id}/spend` | spend_between, conversation_spend | |
| `GET /v1/content/current`, `/v1/content/revisions?ids=`, `/v1/lessons?status=active\|ids=` | current_content, published_snapshot, content_by_revision_ids, active_lessons, lessons_by_ids | ETag + `If-None-Match` (prompts rebuild the seed each turn) |
| `GET /v1/ui-languages`, `GET /v1/ui-text/{lang}` | ui_languages, ui_text | ETag |
| `GET /v1/settings/version` | settings_version | ETag/304 for `app_settings.refresh()` polling |

**Admin scope (`admin:read` / `admin:write`)** - `pages/*`, `staff.py`, `app_settings.py`, `kpi.py`, `analytics.py`
| Area | Endpoints | db functions |
|---|---|---|
| Content (K1) | `/v1/content/categories[/{id}]`, `/categories/{id}/items`, `/items/{id}[/revisions]`, `POST /revisions/{id}/approve`, `POST /revisions/{id}/move`, `POST /publications`, `GET /publications[/preview]`, `GET /items?filter=expiring\|unverified\|never-verified` | list_categories ... publish, expiry_queue |
| Lessons | `/v1/lessons`, `POST /lessons/{id}/approve\|activate\|retire\|promote`, `POST /lessons/{id}/case-links` | propose_lesson ... promote_lesson |
| Review queues | `/v1/feedback`, `POST /feedback/{id}/dismiss`, `/v1/grounding-flags`, `POST /messages/{id}/grounding-review` | list_feedback, dismiss_feedback, list_grounding_flags, mark_grounding_reviewed |
| Live takeover (A05) | `GET /v1/handoffs`, `POST /conversations/{id}/takeover/pickup\|replies\|handback`, `GET .../takeover/events` | open_handoffs, pickup, staff_reply, handback, takeover_events |
| Audit / analytics | `/v1/audit/conversations`, `/conversations/{id}/timeline`, `/analytics/{usage-by-model\|usage-by-day\|accuracy\|tool-counts\|reply-sources\|repeat-contacts\|facts}`, `/eval-runs`, `/eval-results/{key}`, `/budget-alerts` | admin_conversations ... budget alerts |
| Reviews / scores | `/v1/reviews`, `/conversations/{id}/reviews`, `/scores`, `/conversations/unscored` | add_review ... latest_scores |
| Data protection | `POST /v1/exports`, `POST /v1/erasures`, `GET /v1/erasures`, `POST /v1/retention/purges` | export_conversations, erase_conversations, list_erasures, purge_older_than. Admin-write only; erasure/purge need `Idempotency-Key`; fully audited |
| Settings | `GET /v1/settings`, `PUT /v1/settings/{name}`, `GET /v1/settings/history` | settings_overrides, set_setting, settings_history |
| Translations | `/v1/ui-languages`, `/v1/ui-strings/{key}/translations`, `POST .../{id}/status` | add_ui_language ... set_ui_translation_status |
| Staff session | `PUT /v1/staff-sessions/{email}` (record activity), `GET` (idle?) | staff_seen, staff_idle |

**Platform**: `GET /healthz` (liveness, unauthenticated, no detail), `GET /readyz` (DB reachable + schema version,
unauthenticated, minimal), `GET /v1/ops/health` (admin, `health_report`), `GET /openapi.json` (admin token only in
prod). `init_db()` / migrations run at **API start-up only**; the portal no longer calls `db.init_db()`.

## Cross-cutting rules (apply in every prompt)

1. **Status codes**: 200/201(+Location)/204; 400 malformed, 401 no/invalid token, 403 wrong scope or role, 404, 409
   (IntegrityError, trigger refusals such as "approved is final", tickets_full, idempotency replay mismatch), 422
   validation, 429 (API rate limit, `Retry-After`), 503 (`OperationalError`, `Retry-After` when `retryable`), 500 (generic text only).
2. **Error mapping table** (single module `eva_api/errors.py`): `IntegrityError.constraint` -> stable `code`; trigger
   message substrings that `staff.py` / pages match today become `code`s so the client re-raises an identical
   `db.IntegrityError` message. Tests prove no URL, password, DETAIL, SQLSTATE detail or row value ever reaches a body or log.
3. **Idempotency**: `Idempotency-Key` on every non-idempotent POST that creates or acts (messages, tickets, usage-records,
   erasures, purges, publications). Stored per (scope, key, request-hash) in a small new table (migration 30, both
   backends); replay returns the first response; same key + different body = 422/409.
4. **Validation**: Pydantic models with `extra="forbid"`, length caps (message batch, text, ids list), `limit` clamped.
5. **Privacy rules from CLAUDE.md stay true**: customer identity comes from session state on the Streamlit side and is
   never taken from model input; `client_ip` / `user_agent` / `staff_actor` never returned to chat scope; request/response
   **bodies are never logged**; logs carry request id, route template, status, duration, scope only; no text in `usage_log`.
6. **Append-only tables** have no PUT/PATCH/DELETE routes at all (messages, usage_log, tool_audit, takeover_events,
   content_revisions, settings_revisions, ui_translations).
7. **Performance**: pooled keep-alive client, 2 s connect / 10 s read timeouts, idempotent GETs retried once with
   jitter, writes retried only with an Idempotency-Key. Measure calls per chat turn in prompt 0 and add one batched
   read (`GET /v1/conversations/{id}/context`) only if the numbers justify it. Cache: ETag/304 for content, settings, UI text.
8. **Both backends, always**: every API test runs under `EVA_TEST_BACKEND=sqlite` and `postgres` (`tools/test_all.sh`).
9. **Rate limiting** at the API (per token and per route class, in-process token bucket; reuses `db.take_token`'s shape) in
   addition to the customer chat limits that already exist.
10. **No new dependency without your yes** (D1, D2 asked in prompt 0). CLAUDE.md, README (API section + examples per route
    family), docs/DATA_MAP.md and the OpenAPI file are updated in the prompt that changes them.

## Verification of the whole feature (after prompt 8)
- `bash tools/test_all.sh` green on SQLite and Postgres; `pytest tests/test_no_db_outside_api.py tests/test_api_coverage.py tests/test_no_sql_outside_db.py`.
- `grep -rE "^(import|from) (db|dbcore)\b" app.py chatbot.py pages staff.py` returns nothing.
- Start `eva_api` and `streamlit run app.py` with only `EVA_API_URL` + token in the app env: open a chat, create a ticket, resume a
  chat, staff takeover, publish content, change a setting, run an erasure on synthetic data; stop the API and confirm the
  chat shows its normal outage message; `docs/api/openapi.json` matches the running service.
- `docs/api/PERF.md` shows per-turn latency within the budget agreed in prompt 4.

## Critical files
`db.py` and `dbcore/` (wrapped, not changed), `tests/golden/`, `tests/differential/harness.py`, `tests/test_no_sql_outside_db.py`
(pattern for the new enforcement test), `chatbot.py`, `app.py`, `staff.py`, `app_settings.py`, `pages/*.py`, `ops.py`,
`Dockerfile`, `cloudbuild.yaml`, `requirements.txt`, `CLAUDE.md`, `postgres/PROMPTS.md` (format reference).
