"""O5 operations, stdlib only, no model calls. Run from cron (README "Operations").

    python ops.py backup [--dir backups]     dated online backup, verified, old files pruned
                                             (PostgreSQL: pg_dump -Fc as eva_backup, eva-YYYY-MM-DD.dump)
    python ops.py restore-test [FILE]        open a copy of the newest (or given) backup and check it
                                             (PostgreSQL: restore into a throw-away database, amcheck, compare counts)
    python ops.py health [--dir backups]     DB write, free disk, last success per provider; JSON out
                                             (PostgreSQL adds schema version, connections, replicas, log flags, backup age)
    python ops.py migrate                    apply pending schema migrations (PostgreSQL: as DATABASE_MIGRATOR_URL)

Each command exits 1 on failure, so cron or a monitor can alert on it."""
import argparse
import json
import os
import shutil
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone

import app_settings
import config
import db
import dbcore
import store as data_store

PREFIX = "eva-"
EXTENSIONS = (".db", ".dump")  # SQLite file backups, PostgreSQL pg_dump files (a .counts.json file goes with each dump)
CONNECTIONS_MAX_PCT = 80  # health: more than this share of max_connections in use reads "high"
REPLICATION_LAG_MAX_S = 60


def _postgres():
    return dbcore.backend_id()[0] == "postgres"


def _backups(folder):
    """Dated backup files in the folder, oldest first: [(date, path)]."""
    found = []
    for name in os.listdir(folder) if os.path.isdir(folder) else []:
        ext = next((e for e in EXTENSIONS if name.endswith(e)), None)
        if name.startswith(PREFIX) and ext:
            try:
                found.append((date.fromisoformat(name[len(PREFIX):-len(ext)]), os.path.join(folder, name)))
            except ValueError:
                pass  # not one of ours
    return sorted(found)


def backup(folder, today=None):
    today = today or datetime.now(timezone.utc).date()  # UTC, like every other date in MatiX
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{PREFIX}{today.isoformat()}{'.dump' if _postgres() else '.db'}")
    if os.path.exists(path):
        os.remove(path)  # a rerun the same day replaces that day's file
    try:
        db.backup_to(path)
        result, counts = db.verify_backup(path)
    except db.DBError as exc:  # our own messages: a tool name and an exit code, never a URL or a value
        print(json.dumps({"backup": path, "error": str(exc)}))
        return 1
    if result != "ok":
        print(json.dumps({"backup": path, "integrity": result}))
        return 1
    # Backups keep erased chats until they age out: retention follows the erasure policy (docs/DATA_MAP.md).
    cutoff = today - timedelta(days=config.BACKUP_RETENTION_DAYS)
    pruned = [p for d, p in _backups(folder) if d < cutoff]
    for p in pruned:
        os.remove(p)
        if os.path.exists(p + ".counts.json"):
            os.remove(p + ".counts.json")
    print(json.dumps({"backup": path, "integrity": result, "counts": counts, "pruned": pruned}))
    return 0


def restore_test(path=None, folder="backups"):
    if path is None:
        found = _backups(folder)
        if not found:
            print(json.dumps({"restore_test": "no backup found", "dir": folder}))
            return 1
        path = found[-1][1]
    if _postgres():
        return _restore_test_pg(path)
    with tempfile.TemporaryDirectory() as tmp:  # test a copy, the way a restore would use it
        copy = shutil.copy(path, os.path.join(tmp, "restore.db"))
        try:
            result, counts = db.verify_backup(copy)
        except Exception as exc:  # not a database, or tables missing
            result, counts = type(exc).__name__, {}
    print(json.dumps({"restore_test": path, "integrity": result, "counts": counts}))
    return 0 if result == "ok" else 1


def _restore_test_pg(path):
    """Restores the dump into a throw-away database, amchecks it and compares row counts (db.restore_check)."""
    try:
        report = db.restore_check(path)
    except db.DBError as exc:
        print(json.dumps({"restore_test": path, "error": str(exc)}))
        return 1
    ok = report["integrity"] == "ok"
    print(json.dumps({"restore_test": path, **report}))
    return 0 if ok else 1


def _newest_backup_age_h(folder, now):
    found = [p for _, p in _backups(folder) if p.endswith(".dump")]
    if not found:
        return None
    return (now - datetime.fromtimestamp(os.path.getmtime(found[-1]), timezone.utc)).total_seconds() / 3600


def _health_pg(report, folder, now):
    """PostgreSQL checks added to the report; returns True when all of them pass (DESIGN 6.5, 8.2, risk R9)."""
    from dbcore import pg_migrations
    version, code = db.schema_version(), pg_migrations.code_version()
    report["schema"] = {"version": version, "code": code, "status": "ok" if version == code else "mismatch"}
    info = db.health_report()
    used, limit = info["connections"]["used"], info["connections"]["max"]
    high = used * 100 > limit * CONNECTIONS_MAX_PCT
    report["connections"] = {"used": used, "max": limit, "status": "high" if high else "ok"}
    lag = info["replicas"]["lag_s"]
    report["replication"] = {**info["replicas"], "status": "lagging" if lag and lag > REPLICATION_LAG_MAX_S else "ok"}
    report["database_mb"] = info["database_mb"]
    flags = info["log_flags"]  # DESIGN 8.2: no bound parameter or statement text may reach the server log
    safe = flags["log_parameter_max_length"] == "0" and flags["log_parameter_max_length_on_error"] == "0" \
        and flags["log_statement"] == "none"
    report["log_flags"] = {"values": flags, "status": "ok" if safe else "warn"}
    age = _newest_backup_age_h(folder, now)
    stale = age is None or age > config.BACKUP_MAX_AGE_HOURS
    report["last_backup"] = {"age_hours": None if age is None else round(age, 1), "status": "stale" if stale else "ok"}
    checks = [report["schema"]["status"], report["connections"]["status"], report["replication"]["status"],
              report["last_backup"]["status"]]
    if config.ENVIRONMENT == "production":  # the log flags are Cloud SQL settings: a dev server does not have them
        checks.append(report["log_flags"]["status"])
    return all(c in ("ok",) for c in checks)


def health(now=None, folder="backups"):
    now = now or datetime.now(timezone.utc)
    report = {}
    pg_ok = True
    try:
        report["db_write"] = "ok" if db.health_write() else "failed"
    except Exception as exc:
        report["db_write"] = type(exc).__name__
    if _postgres():  # the disk that matters is where dumps are written, not the (remote) database host
        where = os.path.abspath(folder)
        while not os.path.isdir(where):
            where = os.path.dirname(where)
        try:
            pg_ok = _health_pg(report, folder, now)
        except db.DBError as exc:
            report["postgres"] = str(exc)
            pg_ok = False
    else:
        where = os.path.dirname(os.path.abspath(config.DB_PATH))
    free_mb = shutil.disk_usage(where).free // (1024 * 1024)
    report["disk"] = {"free_mb": free_mb, "status": "ok" if free_mb >= config.HEALTH_MIN_FREE_MB else "low"}
    last = {}
    try:
        last = db.last_success_by_provider()
    except Exception as exc:
        report["db_read"] = type(exc).__name__
    providers = sorted({m.get("provider", "anthropic") for m in config.MODELS.values() if m.get("enabled", True)})
    report["providers"] = {}
    for p in providers:
        seen = last.get(p)
        if seen is None:
            status = "never"
        else:  # usage_log.created_at is UTC 'YYYY-MM-DD HH:MM:SS.fff'
            age = now - datetime.fromisoformat(seen).replace(tzinfo=timezone.utc)
            status = "ok" if age <= timedelta(hours=config.HEALTH_STALE_HOURS) else "stale"
        report["providers"][p] = {"last_success": seen, "status": status}
    healthy = (report["db_write"] == "ok" and "db_read" not in report and report["disk"]["status"] == "ok" and pg_ok
               and all(v["status"] == "ok" for v in report["providers"].values()))
    report["healthy"] = healthy
    print(json.dumps(report))
    return 0 if healthy else 1


def hash_password_cli():
    """Asks for an email and a password (not echoed) and prints the email=hash entry for .env."""
    import getpass

    import staff
    email = input("Staff email (their username): ").strip().lower()
    password = getpass.getpass("New password (at least 12 characters): ")
    if len(password) < 12 or password != getpass.getpass("Repeat it: "):
        print("Not saved: the password is shorter than 12 characters or the two entries differ.")
        return 1
    print("Add this to STAFF_PASSWORD_HASHES in .env (comma-separate several people), then restart the app:")
    print(f"{email}={staff.hash_password(password)}")
    return 0


def migrate():
    """Brings the schema to the code's version. On PostgreSQL this runs as DATABASE_MIGRATOR_URL (the app usually has
    no migrator URL and only checks the version). Prints version numbers only, never a URL."""
    import dbcore
    before = db.schema_version()
    if dbcore.backend_id()[0] == "postgres":
        if not config.DATABASE_MIGRATOR_URL:
            print("DATABASE_MIGRATOR_URL is not set", file=sys.stderr)
            return 1
        from dbcore import pg_migrations
        pg_migrations.run(config.DATABASE_MIGRATOR_URL)
    db.init_db()
    after = db.schema_version()
    print(f"schema version {after}" + (f" (was {before})" if after != before else ": nothing to do"))
    return 0


def main(argv=None):
    """D9: an operator tool owns its database. The app modules it uses (chatbot, prompts, app_settings) reach db in this
    process inside store.local_process(); the chat and the portal never can (store/__init__.py)."""
    try:
        with data_store.local_process():
            return _main(argv)
    finally:
        dbcore.close_all()  # close a PostgreSQL pool before interpreter shutdown (its __del__ then printed an error)


def _main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("backup").add_argument("--dir", default="backups")
    restore = sub.add_parser("restore-test")
    restore.add_argument("file", nargs="?")
    restore.add_argument("--dir", default="backups")
    health_cmd = sub.add_parser("health")
    health_cmd.add_argument("--dir", default="backups")
    sub.add_parser("migrate", help="apply pending schema migrations")
    sub.add_parser("hash-password", help="print a STAFF_PASSWORD_HASHES entry for one staff member")
    args = parser.parse_args(argv)
    if args.command == "hash-password":
        return hash_password_cli()
    if args.command == "restore-test":  # needs no live database
        return restore_test(args.file, args.dir)
    if args.command == "migrate":
        return migrate()
    try:
        db.init_db()  # applies pending migrations (SQLite); on PostgreSQL it only checks the version
    except db.DBError as exc:
        if args.command == "backup" or not _postgres():
            raise
        print(json.dumps({"healthy": False, "postgres": str(exc)}))  # a database behind the code is a health answer
        return 1
    app_settings.refresh()  # BACKUP_RETENTION_DAYS and health thresholds may be set on the admin page
    return backup(args.dir) if args.command == "backup" else health(folder=args.dir)


if __name__ == "__main__":
    sys.exit(main())
