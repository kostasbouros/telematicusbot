# MatiX on PostgreSQL: performance and scale (prompt 9)

Status: 2026-12-12, branch `postgres-prompt-8-etl`. Synthetic data only. Tools: `tools/perf/` (seed, capture, load, stats;
documented SQL exception, CLAUDE.md). Budgets (unchanged, owner's): customer turn DB time p95 < 50 ms; staff list pages p95 < 300 ms.

## 1. Setup and caveats

| Item | Value |
|---|---|
| Server | `postgres:16` in Docker Desktop on the same Windows 11 laptop as the load generator, `eva-pg16-perf` (127.0.0.1:15433), default `shared_buffers=128MB`, `work_mem=4MB`, `pg_stat_statements`, `track_io_timing=on` |
| Data | `tests/support/synth.py --scale 1m` (SQLite, 100,000 conversations, 1,002,017 messages, 1,075,105 usage_log rows, 99,862 tool_audit, 5,038 tickets), loaded by `tools/sqlite_to_pg.py` (verified: counts, hashes, 26 golden queries, 0 different), `created_at` then spread uniformly over 180 days (synth stamps everything "now"), `VACUUM (ANALYZE)` |
| Size | messages 1.69 GB, usage_log 0.58 GB, conversations 80 MB, tool_audit 29 MB |
| Load generator | one Python process, 55 threads, so client CPU and the GIL are part of every number (Streamlit is also one process with threads) |
| Not Cloud SQL | loopback in Docker: one round trip is about 0.75 ms. Re-run on the target tier in prompt 10. |

Synthetic-data limits that change results: 250 distinct client IPs (real traffic has many more); every ticketed chat is an open
handoff (2,403 of them; real life: a handful); the date spread is mine. Sections 3 and 4 say where each one matters.

## 2. Hot-path plans: before and after (item 2)

Every `db.*` function the app calls was classified (`tools/perf/catalog.py`; the capture fails on an unclassified public
function). Each was run (1 warm-up + 5 timed) and each distinct statement explained with `EXPLAIN (ANALYZE, BUFFERS)`.

**Per chat turn** (25 functions): every statement is an index or primary-key lookup; none scans a table over 10k rows. Median wall time
per call is 3.3 to 11 ms, almost all of it round trips (section 3.3). The heaviest are `published_snapshot` (10 ms) and
`content_by_revision_ids` (11 ms), both over a few hundred rows.

**Seq scans on tables over 10k rows, before migration 29, and what was done:**

| Function (page) | Scan | Before | After | Action |
|---|---|---|---|---|
| `message_timeline` (audit) | `usage_log` 1.08M rows (join on `message_id`) | 146 ms | 3.9 ms | `idx_usage_message` |
| `list_feedback` (feedback) | `usage_log` 1.08M + `conversations` | 188 ms | 5.4 ms | `idx_usage_message` |
| `list_grounding_flags` (feedback) | `messages` 1.0M | 171 ms | 3.2 ms | partial `idx_messages_unreviewed_flags` |
| `reply_sources` (analytics) | `messages` 1.0M | 213 ms | 109 ms | `idx_messages_created` |
| `open_handoffs` (inbox) | `conversations` 100k | exec 33.6 ms | exec 16.4 ms | partial `idx_conversations_open_handoff` (wall time: section 4) |
| `repeat_contacts` (analytics) | `conversations` 100k | 85 ms | 67 ms | `idx_conversations_created` |
| `last_success_by_provider` (cron) | `usage_log` 1.08M, 80 ms | 124 ms | 128 ms | **none**: runs once a minute at most; an index on `(provider, created_at) WHERE status='ok'` would not avoid reading every provider row (no skip scan in PG16). Proposal: query the newest `ok` row per provider (3 providers, 3 index probes) if it is ever called often |
| `outcome_stats` (feedback) | `conversations` 100k | 34 ms | 33 ms | none: a whole-table GROUP BY, an index cannot help |
| `tool_counts` | `tool_audit` 100k | 10.6 ms | 10.4 ms | none: 8 ms; the planner prefers the scan |

Migration 29 (`dbcore/pg_migrations.py`, matching no-op in `db.MIGRATIONS`): five indexes. Build time on this data: 0.0 to 0.5 s each.
Write cost: `idx_usage_message` and `idx_messages_created` add one index entry per inserted `usage_log`/`messages` row; the
insert statements stayed at 0.08 ms mean in `pg_stat_statements` (section 6) with the indexes in place. The migration runner applies each migration in one transaction, so these are plain `CREATE INDEX` (they block writes to the table while they build; 0.5 s at 1M rows). If a much larger table ever needs them, build with `CREATE INDEX CONCURRENTLY` by hand first; that needs a runbook decision, not made here.

**Same functions on SQLite 1M** (`capture.py --backend sqlite`, the "today" baseline; SQLite data is not date-spread, so all rows fall inside
every window and its staff-page numbers are pessimistic): per-turn calls 1.8 to 4.9 ms each (one new connection per call), except `spend_between` 290 ms
(its "today" window holds every synthetic row, unspread). Summing the nine turn calls: about 28 ms without `spend_between`, 318 ms with it. Staff: `conversation_facts` 74 s, `usage_rows` 13 s, `message_timeline` 4.8 s, `usage_breakdown` 2.8 s.
Postgres is faster on every staff call that SQLite scanned. **A turn's nine calls cost about 42 ms p50 on Postgres against about 28 ms on SQLite** (3.3 vs about 2 ms per call):
slightly slower per call, so "no hot path slower than today" is not met for the per-turn calls in absolute terms, see 3.3. (`spend_between`
is the reverse: 4.8 ms on Postgres after the date spread, 290 ms on unspread SQLite; the two data sets are not comparable there.)

## 3. Load test (item 3)

50 simulated customers (3 to 6 turns per chat, 3 to 12 s think time, 10% of turns also reopen-style reads) and 5 staff (a page every 5 to 20 s), 10 minutes,
`DB_POOL_MAX=10`, `timeout=5`. A turn is 9 db calls (2 rate-limit, 2 spend, takeover check, reload, append, usage, tool audit); DB time is the
sum of the calls' wall time including any pool wait. No model call is simulated (no connection is held across one, DESIGN 6.1).

### 3.1 Run A: data as seeded (worst case)

Customer turn p50 42.7 ms, **p95 15,662 ms**, p99 24,410 ms; 0 errors; pool wait average 290 ms, 8,660 of 28,903 checkouts queued; peak 12
connections in `pg_stat_activity` (10 pool + the sampler and one in-flight reconnect), 10 active.
Cause, from the per-function table: every function, including 3 ms lookups, shows multi-second p95. Single calls are fine (p50 3 to 7 ms).
Two staff calls ran for 17 to 19 s each: `repeat_contacts_by_device` (about 100k rows hashed in Python: a pure CPU loop that holds the GIL, so
all 55 threads stall; it is off by default, `REPEAT_CONTACT_USE_IP`, and the 250-IP synthetic data makes its pair matching explode) and `open_handoffs` with
2,403 open chats (one extra `_holder` query per row, an N+1: 2 s). This is a client-side/GIL effect, not a database one: Postgres execution of both is 23 and 34 ms.
Both are test-data artifacts for the default configuration, but they show how one slow Python-side function can stall every customer in the single Streamlit process.

### 3.2 Run B: realistic data (handoffs ended through `db.end_conversation` except the newest 50; the IP-based call excluded as it is off by default)

| Measure | Result |
|---|---|
| Errors | 0 |
| Pool | max 10, peak 10 connections, **peak 5 active**, wait average **0.5 ms**, 621 of 44,276 checkouts queued |
| Customer turn DB time (n=4,938) | p50 **41.7 ms**, p95 **84.9 ms**, p99 343 ms, max 465 ms. **Budget p95 < 50 ms: MISSED** |
| Staff page DB time (sum of the page's calls), p50 / p95 | inbox 65 / 104 ms, feedback 128 / 185, review 174 / 196, lessons 8 / 9, session 10 / 15, translations 7 / 62, admin 29 / **348**, audit 590 / **662**, analytics (dashboard, not a list) 1,467 / 1,920 |
| Staff list pages p95 < 300 ms | met: inbox, feedback, review, lessons, session, translations. **Missed: audit (662), admin (348)** |

Slowest single calls (p50 / p95): `conversation_facts` 1,014 / 1,478 ms, `usage_rows` 203 / 274, `usage_breakdown` 209 / 220, `latest_scores` 161 / 182,
`reply_sources` 137 / 154, `usage_by_day` 124 / 144, `export_conversations` 81 / 120. Admin's p95 is one slow run (`list_revisions` 85 ms,
`list_items` 67 ms: a few slow runs; p50 is 29 ms).

### 3.3 Why the turn misses (and the proposal)

Per call: `db.get_conversation` 3.3 ms, of which the statement itself is 0.1 ms. Measured on the same connection: one round trip 0.75 ms;
BEGIN + statement + COMMIT 2.3 ms (3 round trips); pool checkout 0.76 ms (`check=ConnectionPool.check_connection` sends a probe).
So **four round trips per db call, about 3 ms, and nine calls make a 42 ms p50**. The p95 (85 ms) adds queueing behind staff page loads in the same process.
Proposals, none applied (they change DESIGN 6.1 and 6.3; owner's decision):

1. Drop `check=` on checkout and rely on `max_lifetime`, `reconnect_timeout` and the existing "reads retry once after the pool replaces the connection" (DESIGN 6.4):
   saves one round trip per call (about 0.75 ms, 9 calls: about 7 ms per turn).
2. Send BEGIN with the first statement (psycopg pipeline mode, or `BEGIN; ...` in one simple-query message): saves one more round trip (about 7 ms per turn).
3. A single-statement read needs no explicit transaction: autocommit already gives it one snapshot. Using it for the 7 single-statement calls per turn saves both BEGIN and
   COMMIT (about 1.5 ms per call, 10 ms per turn). Keep REPEATABLE READ only for multi-statement reads.
4. Merge calls: `take_token` ×2 and `spend_between` + `conversation_spend` into one transaction each (4 calls to 2: about 6 ms).
Together 1 to 3 would take a call from about 3.3 to about 1.5 ms and a turn from about 42 to about 20 ms p50 (estimate from the measured round-trip costs, not measured on a change).
Not tested here: on Cloud SQL (private IP, same zone) a round trip is typically 0.3 to 1 ms, so the same count of round trips gives a similar order of magnitude.
5. `spend_between` (daily budget) is the largest per-turn statement in `pg_stat_statements` (4,015 calls, 2.5 ms mean: a SUM over today's `usage_log` rows through
   `idx_usage_created`, growing through the day). A covering index `(created_at) INCLUDE (cost_usd)` would make it index-only; not added: a wider index on the hottest insert table.

Staff misses and proposals:
- **audit** (662 ms): the sum of 10 calls on one page, none over 274 ms. Fetching them lazily per tab (they feed different sections), or a shorter default window, fixes it without SQL changes.
- **admin** (348 ms): a handful of slow loads; p50 is 29 ms (cause not investigated). Watch it on the target tier.
- **analytics** (not a list page, 1.5 to 1.9 s): `conversation_facts` is 843 ms of execution: a correlated subquery per conversation over `messages`. Rewrite with grouped joins (one pass over messages in the window) or cache the dashboard for 60 s. Needs a `db.py` change and golden parity: not done here.
- **open_handoffs** N+1 (`_holder` per row): harmless with a handful of open chats, 2 s at 2,403. One query for all holders would make it a single round trip.
- **repeat_contacts_by_device**: quadratic in rows sharing an IP/browser hash; with 250 distinct synthetic IPs it takes 15 to 19 s on both backends (SQLite 12.9 s). Off by default. Needs counsel sign-off to enable; fix `_repeats` before it is switched on.

## 4. Autovacuum and bloat (item 4)

`ANALYZE` ran after the bulk load, then `VACUUM (ANALYZE)`. Append-only tables after the load tests (`pg_stat_user_tables`, `pgstattuple_approx`):

| Table | live rows | dead | autovacuum runs | total MB |
|---|---|---|---|---|
| messages | 1,020,078 | 0 | 2 | 1,689 |
| usage_log | 1,088,951 | 3,511 | 2 | 581 |
| tool_audit | 106,506 | 2 | 2 | 29 |
| conversation_scores / ratings / takeover_events / feedback / reviews | 981 to 20,313 | 0 | 1 to 2 | 0.4 to 7 |

- **The 46 to 52% "free space" every table shows is an artifact of my seeding**: the date spread was an `UPDATE` of every row, which rewrote each tuple once. A real append-only table is not updated; the 3,511 dead `usage_log` tuples are left by that and by the load test's inserts being rolled into the same pages. A load into a fresh schema has none. Table bloat on real traffic is therefore **not measured here**; measure it on the first week of production data.
- Autoanalyze did not run on the big tables during the 20 minutes of load (inserts under 10% of 1M rows, the `analyze_scale_factor` 0.1 default). Statistics stay good because the new rows follow the existing distribution; the date-range statements depend on the `created_at` histogram, so after a large backfill or the ETL run `ANALYZE` by hand (done in `tools/perf/seed.py`; add to the cut-over runbook).
- Recommendation for the two big append-only tables (`messages`, `usage_log`): `autovacuum_vacuum_insert_scale_factor = 0.02` (PG13+ vacuums insert-only tables: keeps the visibility map fresh for index-only scans and freezes pages early), `autovacuum_analyze_scale_factor = 0.02`, `autovacuum_vacuum_cost_limit = 1000`. Set per table (`ALTER TABLE ... SET (...)`) in a later migration once measured on Cloud SQL, not now.
- Docker's default `/dev/shm` of 64 MB made a parallel `VACUUM` fail ("could not resize shared memory segment"). Not a MatiX issue; on Cloud SQL the same limit does not apply. Mentioned because `max_parallel_maintenance_workers=0` was needed here.

## 5. Unused index

`idx_usage_turn` (52.8 MB) had **0 scans** in both load tests and the capture. The application never looks a usage row up by `turn_id` in the paths measured. Not dropped: the audit tooling or a support query may use it; propose confirming with a search of `db.py` and removing it with a new migration (saves 50 MB and one entry per usage insert).

## 6. pg_stat_statements top statements (item 5)

Run B only (reset before it), by total execution time. Normalised statement text, no values.

| # | Calls | Total ms | Mean ms | Statement |
|---|---|---|---|---|
| 1 | 28 | 25,348 | 905 | `conversation_facts` (the analytics dashboard) |
| 2 | 4,015 | 9,904 | 2.47 | `SELECT COALESCE(SUM(cost_usd), $3) FROM usage_log WHERE created_at >= $1 AND created_at < $2` (daily budget, per turn) |
| 3 | 28 | 5,526 | 197 | `usage_breakdown` |
| 4 | 26 | 3,015 | 116 | `usage_by_day` |
| 5 | 28 | 2,496 | 89 | `reply_sources` |
| 6 | 1,368 | 1,236 | 0.90 | `published_snapshot` / current content join |
| 7 | 26 | 1,058 | 40.7 | `usage_by_model` |
| 8 | 22 | 1,051 | 47.8 | `latest_scores` |
| 9 | 25 | 957 | 38.3 | `outcome_stats` |
| 10 | 8,030 | 664 | 0.08 | `INSERT INTO messages` |
| 11 | 8,030 | 657 | 0.08 | `INSERT INTO usage_log` |
| 12 | 26 | 592 | 22.8 | `usage_rows` |
| 13 | 28 | 389 | 13.9 | `tool_counts` |
| 14 | 415 | 347 | 0.84 | frozen revisions by id |
| 15 | 28 | 298 | 10.6 | `repeat_contacts` |
| 16 | 27 | 276 | 10.2 | `open_handoffs` |
| 17 | 4,015 | 273 | 0.07 | `INSERT INTO tool_audit` |
| 18 | 25 | 204 | 8.2 | `list_tickets` |
| 19 | 8,030 | 203 | 0.03 | `INSERT INTO rate_buckets ... ON CONFLICT` |

Execution time of the per-turn statements is small (inserts 0.03 to 0.08 ms; the budget SUM 2.5 ms is the only one over 1 ms). The customer turn's time is round trips, not statements. (The full top-20 by mean is in the capture output; its first eight are the same dashboard and audit statements.)

### Slow-query log recommendation (for prompt 10's Cloud SQL flags)

- `log_min_duration_statement = 200ms` (the 100 ms used here logged every dashboard statement; 200 ms keeps staff pages visible without noise), `log_lock_waits = on`, `log_temp_files = 10MB`, `deadlock_timeout = 1s`.
- `pg_stat_statements` (`shared_preload_libraries` is a Cloud SQL database flag), `pg_stat_statements.track = top`, `track_io_timing = on`; `auto_explain` is not available as a Cloud SQL flag in every tier: use Query Insights instead.
- Alert on `statement_timeout` (15 s) errors and on pool-wait errors ("database is locked: no free connection"): neither occurred in run B.
- Log statement **text only through `pg_stat_statements`** (normalised): never `log_statement = all`, since parameters can hold customer text (DESIGN section 6, prompt 7).

## 7. Definition of done

| Criterion | Status |
|---|---|
| Per-function plans captured, seq scans on large tables fixed with indexes justified by plan | done: 6 statements fixed or improved (section 2), 3 left alone with reasons |
| Load test run, p50/p95/p99, pool wait, connections, errors | done, two runs |
| Customer turn DB time p95 < 50 ms | **missed: 84.9 ms**; cause and proposals 3.3 |
| Staff list pages p95 < 300 ms | met on 6 of 8; **audit 662 ms and admin 348 ms missed**; proposals 3.3 |
| Autovacuum and bloat | measured; real-traffic bloat not measurable on seeded data (section 4) |
| `pg_stat_statements` top-20 and slow-query recommendation | done |
| Indexes tested on parity and ETL tests | see section 8 |

## 8. Tests

`bash tools/test_all.sh` after migration 29: SQLite 1,172 passed, Postgres 1,306 passed; the one failure on each side was the golden `schema_version`
(28 to 29, a deliberate change, golden updated). After that: contract, SQL-outside-db, schema parity and migration tests green on both backends
(141 and 156 passed), `tests/test_etl.py` on Postgres 35 passed (the 1M rehearsal is opt-in and was not re-run; the 1M load here used the same ETL, verified).
New: `test_perf_indexes_exist_and_a_database_at_28_upgrades` (a database at 28 holding data upgrades to 29), the `perf-indexes` parity rule, `test_no_sql_outside_db`
exemption for `tools/perf/`.
