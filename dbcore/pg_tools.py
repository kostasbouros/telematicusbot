"""PostgreSQL operations behind db.py (docs/postgres/DESIGN.md 8, prompt 7): pg_dump backups, the restore drill and the
health numbers. ops.py reaches this only through db.backup_to / verify_backup / restore_check / health_report.

pg_dump and pg_restore run as subprocesses, optionally through config.PG_TOOLS_PREFIX (a container). The connection
goes in PG* environment variables, never on the command line, and tool output is never kept: errors name the tool
and its exit code only, so no DSN, password or row value reaches a log or an exception."""
import json
import os
import secrets
import shlex
import subprocess
import tempfile
import time

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

import config
from dbcore.errors import DBError, OperationalError
from dbcore.pg_backend import check_tls, connect_kwargs

TOOL_TIMEOUT_S = 3600
SIDECAR = ".counts.json"  # row counts of every table, taken in the same snapshot as the dump
_ENV = {"host": "PGHOST", "port": "PGPORT", "user": "PGUSER", "password": "PGPASSWORD", "dbname": "PGDATABASE",
        "sslmode": "PGSSLMODE", "sslrootcert": "PGSSLROOTCERT"}


def _url(setting, name):
    if not setting:
        raise DBError(f"{name} is not set")
    check_tls(setting)
    return setting


def _ops_connect(url):
    """An autocommit ops connection with no statement timeout (counting a big table is not a runaway query)."""
    kwargs = connect_kwargs("eva-ops")
    kwargs["options"] = "-c TimeZone=UTC -c search_path=eva -c statement_timeout=0 -c lock_timeout=5000"
    try:
        return psycopg.connect(url, **kwargs)
    except psycopg.Error as exc:
        raise DBError(f"{type(exc).__name__} (cannot connect)") from None


def _environment(url):
    """The PG* variables for one tool run: the URL's parts, config's TLS override, PG_TOOLS_HOST for a container."""
    parts = conninfo_to_dict(url)
    env = {k: v for k, v in os.environ.items() if k not in _ENV.values()}
    for key, var in _ENV.items():
        if parts.get(key):
            env[var] = str(parts[key])
    if config.DB_SSLMODE:
        env["PGSSLMODE"] = config.DB_SSLMODE
    if config.DB_SSLROOTCERT:
        env["PGSSLROOTCERT"] = config.DB_SSLROOTCERT
    if config.PG_TOOLS_HOST:
        host, _, port = config.PG_TOOLS_HOST.partition(":")
        env["PGHOST"] = host
        if port:
            env["PGPORT"] = port
        else:
            env.pop("PGPORT", None)
    return env


def _run(tool, args, url, stdin=None, stdout=None):
    """Runs one PostgreSQL client tool; returns its exit code. Output is discarded (it can quote values)."""
    command = shlex.split(config.PG_TOOLS_PREFIX) + [tool] + args
    try:
        done = subprocess.run(command, env=_environment(url), stdin=stdin, stdout=stdout or subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=TOOL_TIMEOUT_S)
    except FileNotFoundError:
        raise DBError(f"{tool} not found: install postgresql-client or set PG_TOOLS_PREFIX") from None
    except subprocess.TimeoutExpired:
        raise DBError(f"{tool} timed out") from None
    return done.returncode


def table_counts(conn):
    """{table: row count} for every table of the eva schema (names and numbers only)."""
    names = [r[0] for r in conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'eva' ORDER BY 1")]
    return {n: conn.execute(sql.SQL("SELECT count(*) FROM eva.{}").format(sql.Identifier(n))).fetchone()[0]
            for n in names}


def dump(path):
    """pg_dump -Fc of the eva schema as eva_backup, plus a counts sidecar from the same exported snapshot."""
    url = _url(config.DATABASE_BACKUP_URL, "DATABASE_BACKUP_URL")
    try:
        with _ops_connect(url) as conn:
            conn.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
            snapshot = conn.execute("SELECT pg_export_snapshot()").fetchone()[0]
            counts = table_counts(conn)
            with open(path, "wb") as out:
                code = _run("pg_dump", ["-Fc", "--schema=eva", "--snapshot=" + snapshot], url, stdout=out)
            conn.execute("ROLLBACK")
    except psycopg.Error as exc:
        raise DBError(f"{type(exc).__name__} during backup") from None
    if code:
        os.remove(path)
        raise DBError(f"pg_dump failed (exit {code})")
    with open(path + SIDECAR, "w", encoding="utf-8") as fh:
        json.dump(counts, fh)


def _toc_tables(path, url):
    """Tables with data in a dump's table of contents (pg_restore --list); None when the file is not a dump."""
    with open(path, "rb") as src, tempfile.TemporaryFile() as listing:
        if _run("pg_restore", ["--list"], url, stdin=src, stdout=listing):
            return None
        listing.seek(0)
        marker = " TABLE DATA eva "  # a line reads "123; 0 456 TABLE DATA eva <table> <owner>"
        return {line.split(marker, 1)[1].split()[0] for line in listing.read().decode("utf-8", "replace").splitlines()
                if marker in line}


def verify(path):
    """(result, counts): 'ok' when pg_restore reads the dump and every table of the sidecar has data in it."""
    try:
        with open(path + SIDECAR, encoding="utf-8") as fh:
            counts = json.load(fh)
    except (OSError, ValueError):
        return "no counts file", {}
    url = config.DATABASE_BACKUP_URL or config.DATABASE_ADMIN_URL or config.DATABASE_URL
    tables = _toc_tables(path, url or "postgresql://localhost/none")
    if tables is None:
        return "pg_restore cannot read the file", counts
    missing = sorted(set(counts) - tables)
    return ("ok" if not missing else "missing from the dump: " + ", ".join(missing)), counts


def _amcheck(conn):
    """'ok (n indexes)', 'unavailable' (no amcheck for this role or server) or 'corrupt'."""
    try:
        conn.execute("CREATE EXTENSION IF NOT EXISTS amcheck")
    except psycopg.Error:
        return "unavailable"
    try:
        rows = conn.execute(
            "SELECT bt_index_check(c.oid) FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
            "JOIN pg_am a ON a.oid = c.relam JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'eva' AND a.amname = 'btree' AND c.relpersistence = 'p' AND i.indisvalid").fetchall()
    except psycopg.Error:
        return "corrupt"
    return f"ok ({len(rows)} indexes)"


def restore_check(path):
    """The restore drill: restore the dump into a throw-away database, amcheck it, compare counts with the sidecar.
    The throw-away database is always dropped. Returns a report dict; ops.py decides the exit code."""
    started = time.monotonic()
    result, expected = verify(path)
    report = {"integrity": result, "expected": expected}
    if result != "ok":
        return report
    admin = _url(config.DATABASE_ADMIN_URL, "DATABASE_ADMIN_URL")
    name = "eva_restore_" + secrets.token_hex(6)
    try:
        with _ops_connect(admin) as conn:
            conn.execute(sql.SQL("CREATE DATABASE {} ENCODING 'UTF8' TEMPLATE template0").format(sql.Identifier(name)))
        try:
            _restore_into(path, make_conninfo(admin, dbname=name), report)
        finally:
            with _ops_connect(admin) as conn:
                conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))
    except psycopg.Error as exc:
        report["integrity"] = f"{type(exc).__name__} during restore"
    report["elapsed_s"] = round(time.monotonic() - started, 1)
    return report


def _restore_into(path, url, report):
    with open(path, "rb") as src:
        code = _run("pg_restore", ["--no-owner", "--no-privileges", "--exit-on-error", "-d", conninfo_to_dict(url)["dbname"]],
                    url, stdin=src)
    if code:
        report["integrity"] = f"pg_restore failed (exit {code})"
        return
    with _ops_connect(url) as conn:
        report["counts"] = table_counts(conn)
        report["amcheck"] = _amcheck(conn)
    wrong = {t: [report["expected"][t], report["counts"].get(t)] for t in report["expected"]
             if report["counts"].get(t) != report["expected"][t]}
    report["mismatch"] = wrong
    if wrong:
        report["integrity"] = "row counts differ from the backup"
    if report["amcheck"] == "corrupt":
        report["integrity"] = "amcheck found a damaged index"


def health(conn):
    """Numbers for ops.py health, read as the app role: connections, replicas, database size, the log flags (8.2)."""
    used, limit, size, replicas, lag = conn.execute(
        "SELECT (SELECT count(*) FROM pg_stat_activity), current_setting('max_connections')::int, "
        "pg_database_size(current_database()), (SELECT count(*) FROM pg_stat_replication), "
        "(SELECT max(EXTRACT(EPOCH FROM replay_lag)) FROM pg_stat_replication)").fetchone()
    flags = {n: conn.execute("SELECT current_setting(?)", (n,)).fetchone()[0]
             for n in ("log_parameter_max_length", "log_parameter_max_length_on_error", "log_statement")}
    return {"connections": {"used": used, "max": limit}, "database_mb": size // (1024 * 1024),
            "replicas": {"count": replicas, "lag_s": None if lag is None else float(lag)}, "log_flags": flags}
