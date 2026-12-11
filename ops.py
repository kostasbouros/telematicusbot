"""O5 operations, stdlib only, no model calls. Run from cron (README "Operations").

    python ops.py backup [--dir backups]     dated online backup, verified, old files pruned
    python ops.py restore-test [FILE]        open a copy of the newest (or given) backup and check it
    python ops.py health                     DB write, free disk, last success per provider; JSON out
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

PREFIX = "eva-"


def _backups(folder):
    """Dated backup files in the folder, oldest first: [(date, path)]."""
    found = []
    for name in os.listdir(folder) if os.path.isdir(folder) else []:
        if name.startswith(PREFIX) and name.endswith(".db"):
            try:
                found.append((date.fromisoformat(name[len(PREFIX):-3]), os.path.join(folder, name)))
            except ValueError:
                pass  # not one of ours
    return sorted(found)


def backup(folder, today=None):
    today = today or date.today()
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{PREFIX}{today.isoformat()}.db")
    if os.path.exists(path):
        os.remove(path)  # a rerun the same day replaces that day's file
    db.backup_to(path)
    result, counts = db.verify_backup(path)
    if result != "ok":
        print(json.dumps({"backup": path, "integrity": result}))
        return 1
    # Backups keep erased chats until they age out: retention follows the erasure policy (docs/DATA_MAP.md).
    cutoff = today - timedelta(days=config.BACKUP_RETENTION_DAYS)
    pruned = [p for d, p in _backups(folder) if d < cutoff]
    for p in pruned:
        os.remove(p)
    print(json.dumps({"backup": path, "integrity": result, "counts": counts, "pruned": pruned}))
    return 0


def restore_test(path=None, folder="backups"):
    if path is None:
        found = _backups(folder)
        if not found:
            print(json.dumps({"restore_test": "no backup found", "dir": folder}))
            return 1
        path = found[-1][1]
    with tempfile.TemporaryDirectory() as tmp:  # test a copy, the way a restore would use it
        copy = shutil.copy(path, os.path.join(tmp, "restore.db"))
        try:
            result, counts = db.verify_backup(copy)
        except Exception as exc:  # not a database, or tables missing
            result, counts = type(exc).__name__, {}
    print(json.dumps({"restore_test": path, "integrity": result, "counts": counts}))
    return 0 if result == "ok" else 1


def health(now=None):
    now = now or datetime.now(timezone.utc)
    report = {}
    try:
        report["db_write"] = "ok" if db.health_write() else "failed"
    except Exception as exc:
        report["db_write"] = type(exc).__name__
    folder = os.path.dirname(os.path.abspath(config.DB_PATH))
    free_mb = shutil.disk_usage(folder).free // (1024 * 1024)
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
    healthy = (report["db_write"] == "ok" and "db_read" not in report and report["disk"]["status"] == "ok"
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
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("backup").add_argument("--dir", default="backups")
    restore = sub.add_parser("restore-test")
    restore.add_argument("file", nargs="?")
    restore.add_argument("--dir", default="backups")
    sub.add_parser("health")
    sub.add_parser("migrate", help="apply pending schema migrations")
    sub.add_parser("hash-password", help="print a STAFF_PASSWORD_HASHES entry for one staff member")
    args = parser.parse_args(argv)
    if args.command == "hash-password":
        return hash_password_cli()
    if args.command == "restore-test":  # needs no live database
        return restore_test(args.file, args.dir)
    if args.command == "migrate":
        return migrate()
    db.init_db()  # applies pending migrations (health_check table)
    app_settings.refresh()  # BACKUP_RETENTION_DAYS and health thresholds may be set on the admin page
    return backup(args.dir) if args.command == "backup" else health()


if __name__ == "__main__":
    sys.exit(main())
