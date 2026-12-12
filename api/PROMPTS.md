# Build prompts for the Eva Data API, in sequence

Read `DESIGN_BRIEF.md` first. One Claude Code session per prompt, on a new branch each. Merge and run
`bash tools/test_all.sh` before the next. Stop where a prompt says **ASK**. Prompts 0 and 1 write documents only.

### Shared preamble (paste at the start of every session)
```
You are working in the Eva repository as an API architect. Read CLAUDE.md fully; every rule stays in force unless
the prompt names the rule it changes. Read api/DESIGN_BRIEF.md and, when they exist, docs/api/INVENTORY.md,
docs/api/DESIGN.md and docs/api/openapi.json. Rules:
- No new dependency without asking me first. SQL stays in db.py and dbcore/ only; never edit an old migration;
  a schema change appends to db.MIGRATIONS AND dbcore/pg_migrations.PG_MIGRATIONS with the same number.
- db.* names, arguments and return shapes do not change. The API wraps them; it never reimplements them.
- Never read, print, copy or commit data/eva.db, .env, secrets or real customer data. Test data is synthetic.
  No request/response body, token, URL, password or row value in a log line, error body or test output.
- Every step ends green on both backends (bash tools/test_all.sh). No test is skipped, weakened, deleted or xfailed to
  get green; if one is wrong, say why and ask.
- Follow the api-design conventions: plural kebab-case nouns, correct status codes, problem+json errors, cursor
  pagination, Idempotency-Key on creating POSTs, /v1 versioning, OpenAPI is the source of truth.
- Report at the end: what changed, test counts per backend, what you did not do, risks, and the rollback step.
```

### Prompt 0 - inventory, baseline, decisions (read-only; writes docs/api/INVENTORY.md only)
```
Goal: facts before design. Change no code except adding docs/api/INVENTORY.md.
1. List every module that imports db or dbcore, and every db.* call site (file:line, function). Group by module and
   by domain (conversations, messages, tickets, content, lessons, takeover, analytics, settings, i18n, staff, ops).
2. For all 131 public db functions record: arguments (note non-JSON types: datetime/now, bytes, sets, tuples),
   return shape (dict, list, int, None, sqlite3.Row leaks, datetime), exceptions raised (ValueError(TICKETS_FULL),
   IntegrityError message substrings that callers match), whether it writes, and whether callers loop over it.
3. Find every place a caller relies on two db calls being consistent, any in-process state that must move or be
   shared (limits.py breakers, app_settings cache/version, db._INIT_LOCK, i18n caches, st.session_state use), and any
   direct dbcore/connect use outside db.py (ops.py, tools/, evals/).
4. Measure db calls per chat turn (new customer turn, resumed chat, tool turn, staff takeover refresh, each admin page
   load) with a counting wrapper in a throw-away test; report counts and the p50/p95 time per call on both backends.
5. Security inventory: which functions return customer PII, client_ip, user_agent, staff_actor; which are destructive
   (erase, purge, publish, set_setting); which tables are append-only.
6. Environment: confirm FastAPI/pydantic/httpx availability and versions, and how to start two processes locally.
ASK me before finishing: D1 to D9 in api/DESIGN_BRIEF.md (show my recommendation next to each), and approval of the
exact new dependencies.
Done when: INVENTORY.md is complete, my answers are recorded in it, no code changed, pytest still green.
```

### Prompt 1 - API design and OpenAPI contract (documents only)
```
Goal: docs/api/DESIGN.md + docs/api/openapi.yaml a second engineer could implement without asking questions.
For every section give the choice, the reason and the rejected alternative.
1. Route table covering all 131 db functions (or listing it INTERNAL with a reason), using api/DESIGN_BRIEF.md's
   resource model as the starting point. Fix anything the inventory shows does not fit.
2. JSON codec: how datetimes, bytes, sets, tuples, None and large ints travel and come back as the exact Python types
   db.* returns today; one canonical timestamp format (today's UTC strings).
3. Auth and authorisation matrix: route x scope x role (editor/viewer/translator/admin), actor header rules, which
   fields are redacted for viewers, which routes are admin-write only.
4. Error catalogue: every code, status, problem+json shape, mapping from DBError/IntegrityError(constraint, trigger
   message)/OperationalError(retryable)/ValueError, and the reverse mapping the client uses to raise db.* exceptions.
5. Idempotency design (table, key scope, retention, replay and mismatch behaviour) with its migration 30 DDL for
   SQLite and Postgres.
6. Pagination, filtering, sorting, ETag/304 per route; limits and body-size caps; rate-limit classes.
7. Observability without data: request id, log fields, metrics names, health/readiness semantics.
8. Deployment: processes, ports, env vars for api vs app, which secrets each holds, start-up/migration order, SQLite
   single-process rule, Postgres worker count and pool sizing against dbcore's pool, graceful shutdown.
9. Migration plan per domain with the DATA_ACCESS switch and rollback; test strategy (contract replay through HTTP,
   both backends, security tests); definition of done for cutover.
10. Risks and open questions, ranked.
ASK me to approve DESIGN.md and openapi.yaml before prompt 2. No code.
```

### Prompt 2 - service skeleton and cross-cutting layer
```
Goal: eva_api/ runs, is secure and observable, exposes only /healthz, /readyz and one real slice (GET /v1/settings/version).
Build: app factory; config (EVA_API_* env, token hashes not raw tokens); bearer auth with scopes (constant-time);
actor/role headers (D4); request-id middleware; problem+json handlers (eva_api/errors.py table from DESIGN.md);
body-size and timeout limits; per-token rate limiter; structured logging with the no-bodies rule; OpenAPI export script
(python -m eva_api.export_openapi > docs/api/openapi.json); lifespan runs db.init_db() once.
Tests (both backends, in-process test client): auth matrix (no token, wrong scope, wrong role), error mapping incl. a
test that forces IntegrityError/OperationalError and asserts no URL/password/DETAIL/value in the body or log, request
id round trip, rate-limit 429 + Retry-After, openapi.json matches the committed file, health endpoints reveal nothing.
Add tests/test_api_coverage.py (every public db function is routed or INTERNAL; initially a shrinking KNOWN_DEBT list).
Do not change app.py or pages yet. Update README (run commands, curl examples) and CLAUDE.md "API service" paragraph.
```

### Prompt 3 - store/ client facade and contract replay
```
Goal: store/ calls the API with db-identical signatures, and the golden contract passes through HTTP.
Build: store/ package (http client with pooling, timeouts, retry rules, request id propagation; typed wrappers per domain
for the slices already routed; the JSON codec inverse; reverse error mapping to db.DBError/IntegrityError/OperationalError
with the same messages callers match); config DATA_ACCESS=direct|api (default direct) and EVA_API_URL / EVA_API_TOKEN.
Extend tests/differential/harness.py with a third backend "api" (test client -> eva_api -> db) so the same scenarios and
tests/golden/ files run direct vs API on sqlite and postgres and must be byte-identical after normalisation.
Add tests/test_no_db_outside_api.py with KNOWN_DEBT = today's offenders (it must shrink in later prompts, never grow).
Tests: timeouts, retry only for safe/idempotent calls, a retryable OperationalError is surfaced as db.OperationalError(retryable=True),
connection refused gives the same user-visible failure path the chat already handles for a DB outage.
```

### Prompt 4 - customer chat domain (conversations, messages, tickets, usage, limits)
```
Goal: the chat runs with DATA_ACCESS=api and no direct db import in app.py, chatbot.py, tools.py, limits.py, escalation.py.
Build the chat-scope routers listed in api/DESIGN_BRIEF.md (conversations, messages, tickets with Idempotency-Key,
tool-calls, ratings, message-feedback, devices, usage-records, rate-buckets, spend, takeover holder) with pydantic schemas,
then switch those modules to store/. Preserve every rule in CLAUDE.md: stored history equals what was sent, append-only,
customer identity from session state only, ticket cap and the is_yes confirmation, one usage_log row per attempt.
Tests: all existing chat tests pass unchanged with DATA_ACCESS=api and =direct; ticket idempotency under a concurrent
double POST (use tests/support/race.py); messages cannot be edited or deleted over HTTP (405); chat token gets 403 on every
admin route and never receives client_ip/user_agent/staff_actor; resumed chat seed is byte-identical.
Measure db-call latency per turn against the prompt 0 baseline; if over budget (state the budget with me first) add the batched context read.
Update docs/DATA_MAP.md and README route examples.
```

### Prompt 5 - content, lessons, publication, i18n, settings
```
Goal: prompts.py, i18n.py, app_settings.py, pages/admin.py, pages/lessons.py, pages/translations.py, staff_settings.py use the API.
Build the content/lessons/publication/translations/settings routers with ETag/304 on the read-heavy routes. The K1 rules
stay in db.py (two-person approval, publish pointer, lesson caps and expiry) and are only surfaced as 409 codes.
Settings: locked settings still cannot be changed over HTTP (test it); settings_revisions is append-only; only STAFF_ADMINS
may PUT (the portal sends the actor; the API re-checks the admin allowlist from its own config, never trusts the header alone for admin-only routes).
Tests: renderer version freezing unaffected (seed_text byte-identical), approver != owner enforced through HTTP, publish is
idempotent per Idempotency-Key, 304 paths, translator role limited to translation routes.
```

### Prompt 6 - staff portal: takeover, review, audit, analytics, data protection
```
Goal: pages/inbox.py, review.py, audit.py, feedback.py, staff.py, kpi.py, analytics.py, staff_analytics.py use the API; no pages/*.py imports db.
Build the admin-scope routers for takeover (pickup/replies/handback with holder-only rule), reviews/scores, feedback and
grounding queues, audit and analytics windows (start/end validated, cursor pagination, caps), eval runs, budget alerts,
exports, erasures and retention purges (admin-write only, Idempotency-Key, audited, response never contains erased values).
Role redaction server-side for viewers (D4); staff.contact/sees_contact still applied in the UI.
Tests: viewer gets HIDDEN fields from the API itself; erasure through HTTP leaves erasure_log and removes data on both
backends (tests/test_erasure_everywhere.py equivalent through the API); idle timeout and staff_seen via the API; takeover
race (two staff pick up) yields exactly one 200 and one 409.
```

### Prompt 7 - hardening, performance, security review
```
Goal: production readiness. (1) Security tests: token scopes on every route (auto-generated from openapi.json: every route
has a negative test per wrong scope), problem+json never leaks, oversized/ malformed/ unknown-field bodies, SQL-injection
style strings stored verbatim, CORS off, no open /docs in prod, TLS to the API when not on loopback (verify-full style like
the Postgres rule), token rotation (two valid tokens at once). (2) Performance: run tools/perf against API vs direct,
record p50/p95 and throughput in docs/api/PERF.md, tune pool sizes and workers, add the batched read only if justified.
(3) Resilience: API down, API slow, DB down behind the API; the chat degrades the way it does today; retries do not
duplicate writes. (4) Run /code-review high and /security-review on the branch and fix findings.
```

### Prompt 8 - cutover and enforcement
```
Goal: the portal and chat can no longer reach the database even by mistake.
Remove DATA_ACCESS and the direct path from store/ (API only); empty KNOWN_DEBT in tests/test_no_db_outside_api.py; add a
start-up assertion that the Streamlit process refuses to boot if DB_PATH-with-data or DATABASE_URL is present in its
environment (name only, never the value). Update Dockerfile, cloudbuild.yaml, a docker-compose.yml (api + app + postgres),
README deploy section, CLAUDE.md (persistence rule now "db.py/dbcore only behind eva_api; app code uses store/"),
docs/DATA_MAP.md, docs/api/RUNBOOK.md (token rotation, rollback, how ops.py backup runs on the API host, incident steps).
Rehearse: fresh install, upgrade from the current SQLite file, switch to Postgres by DATABASE_URL on the API only, rollback.
ASK me before removing the direct path.
```

