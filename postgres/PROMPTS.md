# Build prompts for the PostgreSQL migration, in sequence

Read `DESIGN_BRIEF.md` first. One Claude Code session per prompt, on a new branch each. Merge and run `pytest -q`
before the next one. Stop where a prompt says **ASK**. Prompts 0 and 1 write documents only; no code changes.

## Shared preamble (paste at the start of every session)

```
You are working in the Eva repository as a database architect. Read CLAUDE.md fully; every rule in it stays in
force unless the prompt names the rule it changes. Read postgres/DESIGN_BRIEF.md and, when they exist,
docs/postgres/INVENTORY.md and docs/postgres/DESIGN.md. Rules for this work:
- No new dependency without asking me first (psycopg is only allowed after prompt 0 records my yes).
- SQL stays in db.py and the dbcore/ package once I approve it. Parameterised queries only, never f-strings or
  string concatenation into SQL. Never edit an old SQLite migration; Postgres gets its own migration list.
- Public db.* function names, arguments and return shapes do not change unless a prompt says so.
- Never read, print, copy or commit data/eva.db, any .env, secret or real customer data. All test data is
  synthetic (fake phones, plates, names). Tests use tmp_path SQLite files or throw-away Postgres databases.
- Every step ends green: pytest -q on SQLite, and on Postgres once prompt 2 exists. No test is skipped, weakened,
  deleted or marked xfail to get green; if one is wrong, say why and ask.
- Report at the end: what changed, test counts per backend, what you did not do, and any risk or data-loss path.
```

## Prompt 0: inventory, baseline and approvals (read-only)

```
Goal: a factual inventory of everything SQLite-specific, and a frozen baseline, before any design.
Do not change code except adding a new file docs/postgres/INVENTORY.md and a new tests/test_baseline_contract.py.

1. Record: pytest -q result and duration; db.py size; PRAGMA user_version after init_db on a fresh tmp file.
2. Tables: for every table list columns, types, nullability, defaults, PK, FKs, UNIQUE, CHECK, indexes, and the
   triggers on it (name, event, exact refusal message). Source of truth is the SQLite schema built by
   init_db(), not the migration text.
3. Every SQL statement in db.py (and any SQL anywhere else; grep sqlite3, execute, cursor): group by function,
   mark each SQLite-ism: AUTOINCREMENT, lastrowid, datetime()/strftime(), json_each, instr, COLLATE NOCASE,
   INSERT OR IGNORE/REPLACE, ON CONFLICT, group_concat, bare columns in GROUP BY, ORDER BY on nullable columns,
   implicit type coercion, PRAGMAs, backup(), executescript, rowcount use.
4. Every code path that catches sqlite3 errors or reads an exception message (staff.py, app_settings.py, pages/*).
5. Concurrency map: every write path that relied on BEGIN IMMEDIATE serialising writers (ticket idempotency and
   cap, two-person approval, publish pointer, lesson caps and expiry, takeover pickup/release, rate_buckets,
   usage_log attempt_no, settings revisions, staff_activity, content revision numbering, migration start-up).
   For each: the invariant, how SQLite enforced it, and what Postgres needs.
6. Data profile: row-count and size estimates per table from a SYNTHETIC generator you write
   (tests/support/synth.py) at 3 scales (small, 100k messages, 1M messages). Do not touch the real database.
7. Characterisation tests: tests/test_baseline_contract.py calls every public db.* function with synthetic data and
   stores its normalised result as a golden JSON file (tests/golden/). These must pass on SQLite today and are the
   contract Postgres must meet.
8. Environment check: is PostgreSQL 16 startable here (pg_lsclusters shows 16/main down; try pg_ctlcluster 16 main
   start, or initdb in a tmp dir)? Is psycopg installed? Write the exact commands that work.

ASK me before finishing: (a) approve the new dependencies psycopg[binary,pool] 3.x and nothing else;
(b) approve a documented exception in CLAUDE.md for dbcore/ (the backend package) and a one-off ETL tool;
(c) answer decisions D1 to D7 in postgres/DESIGN_BRIEF.md section 3 (show my recommendation next to each).
Definition of done: INVENTORY.md complete, golden contract tests pass on SQLite, my answers recorded in the file.
```

## Prompt 1: target design (ADR, no code)

```
Goal: docs/postgres/DESIGN.md that a second engineer could implement without asking questions. Documents only.

Contents, each with the reason for the choice and the alternative rejected:
1. Backend architecture (dbcore/, Backend protocol, how DATABASE_URL selects, how config and app_settings change,
   how tests select a backend with EVA_TEST_BACKEND=sqlite|postgres).
2. Full target DDL for Postgres (docs/postgres/schema.sql), table by table, from INVENTORY.md: types (identity,
   timestamptz with the boundary conversion that keeps today's string format, boolean, jsonb where queried, text
   otherwise), constraints, FKs with ON DELETE rules, indexes justified by the real queries, lower(name) unique
   index replacing COLLATE NOCASE, collation choice and a Greek sorting test, ordering NULLS rules.
3. Every trigger as a plpgsql function: same event, same condition, same message substring (list the substrings
   staff.py relies on), SQLSTATE used, and how each maps to db.IntegrityError.
4. Roles and privileges matrix: eva_migrator, eva_app, eva_ro; which table gets which grant; which append-only
   tables eva_app cannot UPDATE or DELETE; how purge_older_than and erase_* still work (SECURITY DEFINER function
   or an explicit narrow grant, and why).
5. Migration framework: schema_migrations table, advisory lock, one transaction per migration, checksum of the
   migration text, rule "never edit shipped", how a SQLite database and a Postgres database report the same logical
   version.
6. Connection and transaction design: pool sizing from the Streamlit thread model, timeouts, isolation level per
   function class (read, simple write, invariant-protected write), retry rules (serialization failure, failover),
   what replaces BEGIN IMMEDIATE and WAL.
7. Concurrency matrix from INVENTORY.md section 5: per invariant the chosen mechanism (FOR UPDATE, unique+ON
   CONFLICT, advisory lock) and the test that proves it.
8. Erasure and retention design (brief section 6), including PITR and backup retention equal to BACKUP_RETENTION_DAYS.
9. Error taxonomy and the exact replacements for every sqlite3.* catch.
10. Risk register with likelihood, impact, mitigation, and the rollback story for each later prompt.
STOP: ask me to approve DESIGN.md. Do not start code until I say so.
```

## Prompt 2: the test harness first

```
Goal: tests that can prove equivalence before any Postgres query exists. Production code does not change.

1. conftest.py: a `backend` selector via EVA_TEST_BACKEND (default sqlite). For postgres: a session-scoped server
   (use the local PostgreSQL 16 started as recorded in INVENTORY.md, or DATABASE_URL_TEST if set), one template
   database created once by the migrations, and one `CREATE DATABASE ... TEMPLATE` clone per test (fast, isolated),
   dropped afterwards. The autouse fresh_db fixture keeps working for sqlite unchanged.
2. tests/differential/: a harness that replays a scripted, seeded sequence of operations through the public db.*
   API against both backends and compares normalised outputs (ids mapped by creation order, timestamps frozen via
   a clock fixture, floats rounded, ordering explicit). Start with 5 scenarios: a full customer chat, content
   draft-review-approve-publish, lesson lifecycle, handoff and takeover, retention purge and erasure.
3. tests/test_schema_parity.py: introspects both databases (information_schema / PRAGMA) and compares
   tables, columns, nullability, defaults, uniques, FKs, indexes, triggers against an explicit ALLOWED_DIFFERENCES
   list. Initially xfail is NOT allowed: the Postgres side is skipped with a clear reason until prompt 4 exists.
4. tests/test_no_sql_outside_db.py: fails if SQL keywords appear in strings outside db.py and dbcore/, or if
   sqlite3 is imported outside them (today it is in staff.py, app_settings.py, pages/*; list them as the known
   debt that prompt 3 clears).
5. A make-style script tools/test_all.sh that runs the suite on both backends and prints a one-line summary each.
Definition of done: sqlite suite unchanged and green; the Postgres selector works with 0 tests collected failing
for harness reasons; the harness and parity tests exist and are skipped only for "postgres schema not built".
```

## Prompt 3: the adapter layer, still on SQLite

```
Goal: introduce the seam without changing behaviour. After this prompt Eva still runs only on SQLite.

1. Create dbcore/ with the Backend protocol, sqlite_backend (today's connect() logic moved, unchanged semantics),
   and the backend selector. db.connect() becomes a thin wrapper. Keep one short-lived connection per call.
2. One placeholder style in shared SQL (use `?` and let the adapter translate to `%s` for Postgres); wrap row
   access so callers get the same dict-like rows.
3. Replace lastrowid with a helper `insert_returning_id(conn, sql, params)` (SQLite: lastrowid; Postgres will
   append RETURNING id). Replace rowcount users with the same helper pattern.
4. Introduce db.DBError, db.IntegrityError, db.OperationalError (SQLite maps sqlite3.* onto them). Replace every
   `except sqlite3.*` and message sniff in staff.py, app_settings.py, pages/admin,feedback,lessons,review,
   translations.py. The substrings staff.py needs ("append-only", "never deleted", "locked") are preserved.
5. Move SQLite-only statements behind backend hooks: backup(), checkpoint(), integrity_check(), PRAGMAs.
6. tests/test_no_sql_outside_db.py now passes with an empty known-debt list.
Definition of done: pytest -q passes with the same count as before plus the new tests; golden contract tests
unchanged; git diff shows no behavioural change; I can run the app exactly as before.
```

## Prompt 4: the Postgres schema, migrations and guards

```
Goal: an empty Postgres database that is logically identical to a fresh SQLite one. No query porting yet.

1. Implement dbcore/pg_backend.py (psycopg 3, pool, dict rows, timeouts, TLS settings from config, error mapping to
   db.* classes) exactly per DESIGN.md.
2. dbcore/pg_migrations.py: the baseline and following migrations from docs/postgres/schema.sql, applied under an
   advisory lock, recorded with a checksum; running twice is a no-op; running in 8 parallel processes applies each
   migration exactly once.
3. All 25 triggers as plpgsql with the SAME messages; roles eva_migrator, eva_app, eva_ro and grants per the matrix.
4. Tests (Postgres backend): schema parity passes with the ALLOWED_DIFFERENCES list reviewed by me; one test per
   trigger (the same update/delete attempt is refused with the same message on both backends); privilege tests
   (eva_app cannot DROP, cannot DELETE from append-only tables, eva_ro cannot write); migration idempotency;
   parallel-start test with multiprocessing; a downgrade-is-refused test (a database newer than the code).
Definition of done: parity and invariant tests green on Postgres; the SQLite suite unchanged; no db.* function is
ported yet, so most functional tests are still sqlite-only.
```

## Prompt 5a to 5d: port the queries by domain

Run four sessions, one domain each. Same prompt body, change the DOMAIN line.

```
DOMAIN 5a: customers, conversations, messages, usage_log, tool_audit, device/session tables.
DOMAIN 5b: content (categories, items, revisions, publications), lessons, golden cases, reviews, feedback, scoring.
DOMAIN 5c: takeover, handoff, tickets (support requests), staff activity, rate buckets, limits, kpi/analytics queries.
DOMAIN 5d: settings, translations, ui_languages, DSAR find/export/erase, retention purge, backup/health hooks.

Goal: every db.* function of this domain returns the same result on Postgres as on SQLite.
For each function: port the SQL (dialect hooks only where needed), then run its characterisation test, its
existing unit tests and the differential scenario on BOTH backends. Specific duties:
- Replace json_each(?) with `= ANY(%s)` and a list parameter; instr with position(); group_concat with string_agg;
  datetime('now', '-N days') with a computed UTC timestamp parameter; INSERT OR IGNORE/REPLACE with ON CONFLICT.
- Add explicit ORDER BY (with NULLS FIRST/LAST) wherever SQLite relied on implicit order; fix GROUP BY.
- Fix latent type bugs Postgres reveals; each fix gets a regression test and is also green on SQLite.
- Do not change any public signature or return shape. If you must, stop and ask.
- Every function that writes: say in a comment-free note in the report which concurrency rule from DESIGN.md
  section 7 it relies on (prompt 6 proves it).
Definition of done for the domain: all tests that touch these functions pass on both backends, differential
scenarios for the domain have zero diffs, and the report lists every behavioural difference found and fixed.
After 5d: the WHOLE suite (911+ tests) passes on Postgres with EVA_TEST_BACKEND=postgres.
```

## Prompt 6: concurrency and invariants (the part SQLite hid)

```
Goal: prove every rule that BEGIN IMMEDIATE used to guarantee, on Postgres.
For each row of the concurrency matrix in DESIGN.md write a test with threads (and processes where the rule
spans app instances) released together by a barrier, repeated 200 times with randomised timing:
- two approvers on one revision: exactly one approval, approver != author holds under race;
- same ticket summary submitted by N threads: one request, same id for all; the per-chat cap is never exceeded;
- two staff pick up one chat: exactly one holder, the other gets the documented error; release/idle race;
- two publishes: pointer moves once per call, never skips or mixes revisions;
- lesson activation vs the caps (count and tokens) from N threads, and expiry at the same moment;
- usage_log attempt_no uniqueness per turn; rate_buckets under contention (no lost update, no negative tokens);
- revision numbering and settings revisions are gapless-per-key or unique, as the code requires;
- N processes start with an empty database: schema is built once;
- deadlock check: run the whole matrix concurrently and assert no deadlock and no lock_timeout.
Fix real races with the cheapest mechanism (unique constraint, FOR UPDATE, advisory lock), never by widening a
transaction to the whole request. Show before/after test output for each fixed race.
Definition of done: all concurrency tests green 200/200 on Postgres; the same scenarios still pass on SQLite.
```

## Prompt 7: operations, security and compliance on Postgres

```
Goal: everything ops.py and the README promise today still works, plus Postgres-grade safety.
1. ops.py: `backup` (pg_dump custom format, integrity-checked by pg_restore --list, retention by
   BACKUP_RETENTION_DAYS), `restore-test` (restore into a throw-away database, run amcheck where available, compare
   row counts with the source), `health` (connect, migration version equals code, replication lag if a replica
   exists, disk and connection headroom, last backup age). SQLite behaviour unchanged when DATABASE_URL is empty.
2. Security: TLS verify-full required in production, credentials only from env/secret store, no customer text or
   DSN in logs or exceptions (tests assert it), statement/lock/idle timeouts set, the app connects as eva_app only.
3. Erasure and retention: erase_* and purge_older_than behave as designed in DESIGN.md section 8; a test proves an
   erased conversation is gone from every table and from an export; docs/DATA_MAP.md gets the PITR/backup lines.
4. Docs: README operations section, USER_GUIDE admin notes, docs/OPEN_ITEMS.md entries for counsel.
Definition of done: backup, restore, health and erasure tests green; a restore drill report (time taken, data
compared) saved in docs/postgres/DRILLS.md.
```

## Prompt 8: the data migration tool

```
Goal: move an existing SQLite database into Postgres losslessly, repeatably and safely.
Build tools/sqlite_to_pg.py (documented exception to the SQL rule, per my approval in prompt 0). It must:
- refuse to run unless the target is empty and migrated to the current schema ("empty" allows the two ui_languages
  rows, el and en, that the Postgres baseline migration seeds, as SQLite migration 25 does; owner decision 2026-12-12);
- read the SQLite file read-only; never print rows; log only table names, counts and hashes;
- load in FK-safe order, in batches, inside one resumable transaction per table, with user triggers disabled on
  the target only for the load (ALTER TABLE ... DISABLE TRIGGER USER) and re-enabled and verified afterwards;
- convert types per DESIGN.md (timestamps, booleans, JSON), preserve ids, then reset every identity sequence to max(id);
- verify: row counts, per-table content hash over a stable column order, FK integrity, a sample of golden queries
  returning identical results, and every trigger still enabled;
- support --dry-run (counts and estimated time only), --resume, and be idempotent on failure and restart.
Tests (synthetic data only): a generated SQLite database covering every table and edge case (NULLs, unicode and
Greek text, large text, max ids, soft-deleted rows, expired lessons); ETL then verify; kill the process mid-table
and resume; run twice; corrupt one row on purpose and prove the verifier catches it; time it at 1M messages.
Definition of done: all ETL tests green; a rehearsal report in docs/postgres/DRILLS.md with timings.
```

## Prompt 9: performance and scale

```
Goal: no hot path is slower than today, and the system holds its target load.
1. Seed 1M messages, 100k conversations, realistic content and usage_log with tests/support/synth.py.
2. For every function the app calls per chat turn, per staff page load and per cron job: capture the SQL, run
   EXPLAIN (ANALYZE, BUFFERS), and fix seq scans on large tables with indexes justified by the plan. Record
   before/after in docs/postgres/PERF.md. Add indexes only through a new Postgres migration.
3. Load test: 50 concurrent simulated customers plus 5 staff sessions for 10 minutes against the pool settings in
   DESIGN.md; report p50/p95/p99 per db function, pool wait time, connections used, errors. Budget: customer turn
   DB time p95 under 50 ms, staff list pages p95 under 300 ms (change the budgets only with my approval).
4. Autovacuum and table bloat check on the append-only tables; ANALYZE after bulk load.
5. pg_stat_statements top-20 report and a slow-query log recommendation.
Definition of done: budgets met or each miss explained with a proposal; PERF.md committed; indexes tested on both
parity and ETL tests.
```

## Prompt 10: Google Cloud SQL

```
Goal: a reproducible, secure Cloud SQL for PostgreSQL 16 setup for Eva. Produce files, do not create paid
resources without my explicit yes per resource.
1. deploy/gcp/README.md and deploy/gcp/*.sh (gcloud commands, idempotent): instance in the EU region I choose,
   private IP only, HA (regional) on, automated backups and PITR with retention = BACKUP_RETENTION_DAYS, CMEK or
   Google-managed encryption (my choice), maintenance window, deletion protection, flags (log_min_duration_statement,
   pg_stat_statements, timeouts), databases, roles with random passwords stored in Secret Manager (never printed).
2. Connectivity: Cloud SQL Auth Proxy or private IP from the VM, firewall rules, TLS verify-full with the server CA,
   DATABASE_URL built from secrets at start, connection limit math (pool max x processes < max_connections).
3. Monitoring: alerts for CPU, memory, disk, connections, replication lag, failed backups, and a budget alert;
   an uptime check on the app health endpoint that includes the DB.
4. Failover drill script and runbook: trigger a failover, measure app recovery, confirm no lost committed rows.
5. Cost table with the instance sizes you recommend for small, medium and large, clearly marked as estimates.
ASK me before creating any billable resource. Definition of done: scripts pass shellcheck and a dry run; runbook
reviewed; no secret appears in any file.
```

## Prompt 11: cut-over rehearsal and production runbook

```
Goal: a rehearsed, time-boxed, reversible cut-over.
1. Write docs/postgres/CUTOVER.md: preconditions, freeze procedure (a maintenance banner and Eva offering a person
   while writes are blocked: implement a read-only switch in app_settings if none exists, with tests), final
   backup, ETL, verification checklist, switch of DATABASE_URL, smoke tests (customer chat, handoff, staff
   login, content publish, erasure), monitoring watch list, and the decision point for rollback.
2. Rollback plan: before go-live the SQLite file stays untouched and read-only; rollback within the window means
   back to that file and replaying nothing (state exactly what data after the switch is lost), after the window a
   Postgres to SQLite export is NOT supported unless I ask. Say this plainly.
3. Run two full rehearsals on a copy: record durations, row counts, hash matches, any diff; fix the tooling after
   each. Add tests/test_cutover_readonly.py for the freeze switch.
4. A go/no-go checklist with named owners and numeric thresholds.
Definition of done: two clean rehearsals logged in DRILLS.md; I sign the go/no-go checklist myself.
```

## Prompt 12: close-out

```
Goal: leave one clear, documented system.
1. After 30 days of stable production (I will tell you), apply my D1 decision: either keep both backends with the
   CI matrix, or remove SQLite from the app (keep the ETL tool and the archived file).
2. Update README, USER_GUIDE, CLAUDE.md (backend rules, error classes, how to run tests on Postgres, new deps and
   exceptions I approved), docs/DATA_MAP.md, docs/OPEN_ITEMS.md. Remove dead code and the baseline golden files
   that are no longer needed, with my approval.
3. Final review: run the code-review skill at high effort on the whole branch range, fix findings with tests, and
   report anything deliberately left.
Definition of done: full suite green on the chosen backend(s); docs match the code; a one-page runbook for
"database is slow", "database is down", "restore needed", "erase a customer".
```
