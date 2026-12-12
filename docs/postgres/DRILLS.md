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
