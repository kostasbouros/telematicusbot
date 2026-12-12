"""Shared setup for the prompt 9 perf tools (docs/postgres/PERF.md). Documented raw-SQL exception, like tools/sqlite_to_pg.py:
these scripts read statistics and run EXPLAIN on a throw-away perf database; none prints a row, a value or a URL.

DATABASE_URL_PERF is a superuser URL for the perf container (eva-pg16-perf, 127.0.0.1:15433). Role passwords are random,
kept in memory for one process and reset at the start of each tool, so run the tools one at a time.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
for entry in (str(ROOT), str(ROOT / "tools"), str(ROOT / "tools" / "perf")):  # scripts, not a package: tools.py shadows it
    if entry not in sys.path:
        sys.path.insert(0, entry)

import psycopg  # noqa: E402

import config  # noqa: E402
from tests.support import pg  # noqa: E402

DBNAME = "eva_perf"


def server():
    url = os.environ.get("DATABASE_URL_PERF")
    if not url:
        sys.exit("set DATABASE_URL_PERF (superuser URL of the eva-pg16-perf container)")
    srv = pg.Server(url)
    srv.check()
    srv.ensure_roles()
    return srv


def app_url(srv):
    return srv.conninfo(DBNAME, "eva_app")


def migrator_url(srv):
    return srv.conninfo(DBNAME, "eva_migrator")


def use_app(srv):
    """Point the app's config at the perf database as eva_app (the load test and the capture tool use db.* as the app does)."""
    config.DATABASE_URL = app_url(srv)
    config.DATABASE_MIGRATOR_URL = migrator_url(srv)


def admin(srv):
    return psycopg.connect(srv.conninfo(DBNAME), autocommit=True)
