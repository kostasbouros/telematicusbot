# Eva: SQLite to PostgreSQL. Design brief

Status: proposal, 2026-12-11. Nothing here is built. Written from a read of `db.py`, `ops.py`, `staff.py`,
`app_settings.py`, `tests/conftest.py` and CLAUDE.md. Facts marked [CHECK] must be confirmed by prompt 0.

## 1. Why, and why not

Move to Postgres if you need: more than one app process or VM, managed backups with point-in-time recovery,
a recovery point of seconds instead of a day, real roles and privileges, or the multi-tenant plan in `saas/`.
Do **not** move only to survive deployments: a persistent disk does that (see the earlier answer). A migration
is weeks of careful work and Eva's data is small. Decide with prompt 0's numbers, not by taste.

## 2. What the code looks like today (measured)

| Fact | Value |
|---|---|
| `db.py` | 2,205 lines, about 138 functions, the only place with SQL (rule in CLAUDE.md) |
| Schema | 30 `CREATE TABLE`, 25 triggers, 15 indexes, 26 migrations tracked by `PRAGMA user_version` |
| Append-only guards | 25 triggers using `RAISE(ABORT, ...)`; `staff.py:124-131` maps the error *text* ("append-only", "never deleted") to messages |
| Connection model | one short-lived connection per call, `BEGIN IMMEDIATE` for writes, WAL, `secure_delete` |
| SQLite-isms | `AUTOINCREMENT` (19), `datetime('now')` and friends (44), `ON CONFLICT` (8), `json_each` (13), `instr`, `COLLATE NOCASE` (1), `INSERT OR IGNORE/REPLACE`, `group_concat`, `lastrowid` (15), `conn.backup`, `wal_checkpoint`, `executescript` |
| Timestamps | TEXT in `YYYY-MM-DD HH:MM:SS`, compared as strings in Python |
| Leaks of `sqlite3` outside `db.py` | `staff.py`, `app_settings.py`, `pages/admin,feedback,lessons,review,translations.py` (only to catch `sqlite3.Error`) |
| Tests | 911 pass, about 110 s; autouse fixture gives each test its own file; 71 test lines touch `sqlite3`/`db.connect` directly (they probe triggers) |
| Sandbox | PostgreSQL 16.15 and `psql` installed, cluster `16/main` is **down**; no Python driver installed |

## 3. Decisions the owner must make (prompt 1 stops until they are answered)

| # | Decision | Recommendation |
|---|---|---|
| D1 | Keep SQLite as a second backend, or Postgres only after cut-over? | Both **during** the migration (differential tests need two); decide at the end. Dev and tests stay on SQLite if you keep it. |
| D2 | Timestamp type | `timestamptz` in UTC; `db.py` converts to today's `YYYY-MM-DD HH:MM:SS` strings so no caller changes. |
| D3 | Hosting | Cloud SQL for PostgreSQL 16, private IP, HA, PITR, same EU region as the app. Self-managed only if you accept running backups and failover yourself. |
| D4 | Driver (new dependency, CLAUDE.md says ask) | `psycopg[binary,pool]` 3.x. No ORM, no SQLAlchemy: `db.py` stays plain parameterised SQL. |
| D5 | Downtime for cut-over | Plan for a 15 to 60 minute read-only window; Eva offers a person while it lasts. |
| D6 | Erasure semantics | See section 6: Postgres has no `secure_delete`. Counsel must accept the replacement. |
| D7 | Amend CLAUDE.md | The ETL tool and the SQLite backend need a documented exception to "SQL only in db.py" and "stdlib sqlite3". |

## 4. Target architecture

- `db.py` stays the single public API. Underneath: `dbcore/` (backend selection by `DATABASE_URL`; empty means
  today's SQLite), a `Backend` protocol (connect, tx, execute, error classes), `sqlite_backend`, `pg_backend`.
  Public functions keep their names and return shapes. SQL text is written once per dialect only where it
  differs; shared SQL uses one placeholder style translated by the adapter.
- Errors: `db.IntegrityError`, `db.OperationalError`, `db.DBError` replace every `sqlite3.*` catch in `staff.py`,
  `app_settings.py`, `pages/*`. Trigger messages keep the substrings staff.py depends on.
- Pool: `psycopg_pool.ConnectionPool` (min 2, max about 10 per process), `statement_timeout`, `lock_timeout`,
  `idle_in_transaction_session_timeout`, TLS `verify-full`, retry on serialization failure and failover.
- Schema: a **new** baseline migration set for Postgres (do not replay SQLite DDL). Tracked in a
  `schema_migrations` table, applied under `pg_advisory_lock`, one transaction each, never edited once shipped.
  Identity columns (`GENERATED ALWAYS AS IDENTITY`) with `RETURNING id`; `lower(name)` unique index instead of
  `COLLATE NOCASE`; `jsonb` only where queried, `id = ANY(%s)` instead of `json_each`; `boolean` for flag columns.
- Append-only: plpgsql trigger functions raising `ERRCODE 23000`-class errors with the same messages, **plus**
  privileges (defence in depth): `eva_migrator` owns objects and runs DDL, `eva_app` has DML only and no
  `DELETE`/`UPDATE` on append-only tables except through the few allowed paths, `eva_ro` for reporting.
- Concurrency: SQLite serialised every writer. Postgres does not. Every write path needs an explicit rule:
  `SELECT ... FOR UPDATE`, a unique constraint plus `ON CONFLICT`, or an advisory lock. Prompt 6 lists them.

## 5. Known behaviour differences to test for (the usual traps)

1. Strict typing: text vs integer comparisons that SQLite tolerated now error. 2. `GROUP BY` must list every
non-aggregated column. 3. `NULL` sorts last ascending in Postgres, first in SQLite: add `NULLS FIRST` where order
is shown to people. 4. Text ordering of Greek depends on collation: pick one and test it. 5. `LIKE` is
case-sensitive. 6. Integer division and rounding of cost columns. 7. `lastrowid` does not exist. 8. A failed
statement aborts the whole transaction until rollback. 9. `DEFAULT (datetime('now'))` becomes `now()`.
10. Sequence values do not roll back, so ids can have gaps: any code assuming gapless ids is a bug.

## 6. Erasure and retention (compliance, needs counsel)

SQLite `secure_delete` overwrites freed pages. Postgres has no equivalent. Replacement: `DELETE`, then
autovacuum; disk encryption (CMEK on Cloud SQL); backups and PITR logs keep erased rows until they age out, so
set the PITR/backup retention equal to `BACKUP_RETENTION_DAYS` and document it in `docs/DATA_MAP.md`.
The README already says erased chats remain in backups until they age out; this keeps that promise.

## 7. Test strategy, as a DB architect would require

| Layer | What it proves | Pass rule |
|---|---|---|
| Characterisation (before any change) | Today's behaviour of every `db.*` function | Frozen golden outputs on SQLite |
| Whole suite on both backends | No behaviour change | 911+ tests green on SQLite **and** Postgres |
| Differential harness | Same operation sequence gives the same normalised result on both | Zero diffs, or each diff listed and approved |
| Schema parity | Same tables, columns, nullability, defaults, uniques, FKs, indexes, triggers | Report with an explicit allowed-differences list |
| Invariant tests | Every one of the 25 triggers refuses what it refused, with the same message; privilege tests for the three roles | One test per trigger and per role |
| Concurrency | Races cannot break a rule: two-person approval, ticket idempotency and cap, one takeover holder, publish pointer, lesson caps, usage attempt numbers, rate buckets, parallel migrations | N threads/processes with a barrier, repeated 200 times |
| ETL | SQLite file to Postgres is lossless | Row counts, per-table content hashes, FK integrity, sequences reset, triggers re-enabled, idempotent re-run, resume after kill |
| Performance | No hot path regresses | Seeded volume (for example 1M messages), `EXPLAIN (ANALYZE, BUFFERS)` on every hot query, p95 budget per function, pool saturation with 50 threads |
| Security | No injection, least privilege, TLS | No f-string SQL (lint), roles tested, `sslmode=verify-full` enforced, no secrets or customer text in logs |
| Operations | You can get the data back | Backup restore drill, PITR drill, failover drill, health check on lag and disk |
| Rehearsals | Cut-over works and is timed | Two full dry runs on a copy, rollback exercised once |

Test data is synthetic: never read or copy `data/eva.db` (CLAUDE.md rule). Fake phone numbers, plates and names.

## 8. Order of work

0 Inventory and approvals. 1 Design and decisions. 2 Test harness first. 3 Adapter layer on SQLite only.
4 Postgres schema and migrations. 5a to 5d Port the queries by domain. 6 Concurrency. 7 Operations and security.
8 Data migration tool. 9 Performance. 10 Google Cloud SQL. 11 Cut-over. 12 Close-out.
Each step ends with the full suite green and a commit. No step starts before the previous one is reviewed.
