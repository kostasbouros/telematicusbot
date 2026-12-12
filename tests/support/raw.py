"""Raw SQL that only tests run: backdating rows and probing triggers (DESIGN 1.7, owner_conn).

- SQLite: the app's own connection, `db.connect(write=True)`, as the tests always did.
- Postgres: the table owner (eva_migrator), on the same test database. eva_app's grants would refuse these statements
  before any trigger ran, so a probe would test the grant instead of the trigger, and a backdate could not happen.

SQL passed here must run on both backends: compute times in Python (`ago`), never `datetime('now', ...)`.
conftest's fresh_db sets OWNER_URL for each Postgres test and clears it afterwards."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import db

OWNER_URL = None


def ago(**delta):
    """UTC 'YYYY-MM-DD HH:MM:SS' that long ago (timedelta keywords), the format every timestamp column reads back as."""
    return (datetime.now(timezone.utc) - timedelta(**delta)).strftime("%Y-%m-%d %H:%M:%S")


@contextmanager
def connect():
    """One transaction for raw test SQL, with `?` placeholders on both backends and db.* errors."""
    if OWNER_URL is None:
        with db.connect(write=True) as conn:
            yield conn
        return
    import psycopg

    from dbcore import pg_backend
    with psycopg.connect(OWNER_URL, **pg_backend.connect_kwargs("eva-test-owner")) as raw:
        conn = pg_backend.Conn(raw)
        conn.execute("BEGIN")
        try:
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            raw.rollback()
            raise
