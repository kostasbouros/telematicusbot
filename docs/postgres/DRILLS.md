# Restore drills (PostgreSQL)

Drill reports for the backup and restore path (prompt 7, docs/postgres/DESIGN.md section 8). Each drill runs the real
`ops.py` commands, as the roles in the README, against a synthetic database. No customer data is used.

## Drill 1, 2026-12-12: 20,000 messages, PostgreSQL 16 (test container)

| Item | Value |
|---|---|
| Server | postgres:16 (eva-pg16-test, local Docker), roles eva_app, eva_migrator, eva_backup, admin with CREATEDB |
| Data | `tests/support/synth.build_scaled(20000)`: 2,000 conversations, 20,040 messages, 21,559 usage rows, 2,017 tool audit rows, 92 tickets, 406 scores, 146 UI translations |
| Database size | 32 MB |
| Client tools | pg_dump / pg_restore 16 via `PG_TOOLS_PREFIX` (docker exec into the container) |

| Step | Command | Result | Time |
|---|---|---|---|
| Migrate | `python ops.py migrate` | schema version 28 (was 0) | 0.7 s |
| Seed | `synth.build_scaled(20000)` | ok | 61.4 s |
| Backup | `python ops.py backup --dir ...` | `"integrity": "ok"`, dump file + `.counts.json` written | 1.4 s |
| Restore drill | `python ops.py restore-test --dir ...` | `"integrity": "ok"`, `"mismatch": {}`, `"amcheck": "ok (52 indexes)"` | 1.6 s inside ops (1.9 s wall) |
| Health | `python ops.py health --dir ...` | schema 28 = code 28, connections 7 of 100, no replica, last backup 0.0 h old | 0.4 s |

Data compared: every one of the 28 tables in the eva schema. The row count in the restored throw-away database equals the
count taken from the source in the same exported snapshot as the dump, for all tables (0 mismatches). The throw-away
database `eva_restore_*` was dropped after the run (checked: none left).

Health exit status 1 is expected here, and it is not a fault in the backup: the synthetic database has an enabled
`gemini` provider with no traffic ("never"), and `log_parameter_max_length = -1` is the server default, which is
reported as `warn` (counted only when `ENVIRONMENT=production`, where Cloud SQL must set it to 0).

## Notes

- The drill ran twice, to check that the timings are stable (backup 1.4 s and 1.6 s; restore-test 3.1 s and 1.6 s
  inside ops). The second run's reports are the ones above.
- The 1,000,000-message scale from the prompt 9 sizing set is not run yet: that is prompt 9's job, and the sizes here
  show the restore path scales with the dump size (about 1 s per 10,000 messages on this machine).
- Not measured: an off-host copy, the Cloud SQL automated restore, and a restore from a dump taken while the app was
  writing (pg_dump runs in a snapshot, so that case is covered by design, not by this drill).
- The synthetic data has no erasures, so `erasure_log` is empty in this drill; erasure coverage is in
  tests/test_erasure_everywhere.py.

## Repeat the drill

```
python ops.py migrate
python ops.py backup --dir backups
python ops.py restore-test --dir backups
python ops.py health --dir backups
```
Record in this file: date, message count, server version, the backup and restore-test JSON, and the times.

## Drill 2, 2026-12-12: SQLite to PostgreSQL ETL at 1,000,000 messages (prompt 8)

`python tools/sqlite_to_pg.py <source.db>` (load, sequences, ANALYZE, verify), as `eva_migrator`, into a freshly migrated,
empty database. Source and target ran on the same Windows machine (Docker postgres:16 on 127.0.0.1, default settings:
`shared_buffers` 128 MB, `max_wal_size` 1 GB). Synthetic data only, made by `python -m tests.support.etl_bulk --messages 1000000`
(72 s to build).

| Item | Value |
|---|---|
| Source | 100,000 conversations, 1,000,000 messages, 1,100,000 usage rows, 99,947 tool audit rows, 5,035 tickets, 9,995 ratings, 19,932 scores (2,334,911 rows); SQLite file 3.9 GB |
| Target size after load | 1,123 MB (the SQLite file also holds its own free pages and indexes) |

| Phase | Time |
|---|---|
| Preflight (source `quick_check` + `foreign_key_check` on 3.9 GB, target checks) | 87 s |
| Load, `messages` (1M rows) | 55 s |
| Load, `usage_log` (1.1M rows) | 24 s |
| Load, `conversations` + all other tables | 4 s |
| Sequences reset + ANALYZE | 2 s |
| Verify: counts, sha256 per table and per 10,000-row block, FKs, triggers, sequences (reads both sides in full) | 48 s |
| Verify: 26 golden `db.*` queries on a snapshot copy of the source and on the target (snapshot copy of 3.9 GB included) | 36 s |
| **Total, end to end** | **about 260 s (218 s without the golden step, measured in one run; the golden step in a second run)** |

Result: `verified`, 0 problems, 0 golden differences, every table's count and sha256 equal, 25 of 25 triggers enabled.
Another full run (before one fix, below) gave the same load times within 40% (messages 79 s, usage_log 37 s).

Against the D5 budget (cut-over under 5 minutes): the ETL itself fits, with little room, on this machine. Two points go
to the owner (R7):
- 87 s of it is SQLite's own integrity checks on the source. They can run before the freeze on a copy; the tool has no
  option for that yet, and I did not add one.
- The 5 minutes must also hold the freeze, the final backup and the `DATABASE_URL` switch; none of that is timed here.
  A real run goes to Cloud SQL over a network, which this drill did not measure: expect the load to be slower, and
  rehearse there (prompt 10) before trusting the number. If it misses, the next step is loading the two big tables in
  parallel (`--jobs`), which is not built.

Found while running it, and fixed: (1) an empty table whose SQLite counter was 0 (`content_publications`) made `setval`
fail; counters below 1 are now ignored. (2) A target that refused the connection during the golden step showed as "26
queries differ"; the report now says which side raised. (3) The dry-run constant was a guess (8 MB/s, 432 s estimate);
it is now 40 MB/s from this drill, which gives about 86 s for this source (the measured load took about 85 s).

Not measured: Cloud SQL, a restore of the loaded database, and a source that is being written to (the tool assumes the
app is stopped).

### Repeat the drill
```
python -m tests.support.etl_bulk --messages 1000000 --out <path outside the repo>
python ops.py migrate                      # against the empty target database
python tools/sqlite_to_pg.py <path> --dry-run
python tools/sqlite_to_pg.py <path>
```
Automated version: `EVA_ETL_1M=1 EVA_TEST_BACKEND=postgres DATABASE_URL_TEST=... pytest tests/test_etl.py -k million -s`.
