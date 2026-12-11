"""SQLite: today's connect() and the SQLite-only statements (PRAGMAs, WAL checkpoint, backup, integrity check)."""
import os
import sqlite3
from contextlib import contextmanager

import config
from dbcore.errors import from_sqlite


class Conn:
    """The connection db.py sees: sqlite3 errors come out as db.* errors; cursors and rows are sqlite3's own."""

    dialect = "sqlite"

    def __init__(self, raw):
        self.raw = raw

    def execute(self, sql, params=()):
        try:
            return self.raw.execute(sql, params)
        except sqlite3.Error as exc:
            raise from_sqlite(exc) from exc

    def executemany(self, sql, seq):
        try:
            return self.raw.executemany(sql, seq)
        except sqlite3.Error as exc:
            raise from_sqlite(exc) from exc

    def executescript(self, sql):
        try:
            return self.raw.executescript(sql)
        except sqlite3.Error as exc:
            raise from_sqlite(exc) from exc

    def insert_returning_id(self, sql, params=()):
        """The new row's id (Postgres will append RETURNING id)."""
        return self.execute(sql, params).lastrowid

    @contextmanager
    def savepoint(self):
        """A nested rollback point inside BEGIN IMMEDIATE (Postgres needs it after a failed statement)."""
        self._savepoints = getattr(self, "_savepoints", 0) + 1
        name = f"eva_sp_{self._savepoints}"  # a generated identifier, never a value
        self.execute("SAVEPOINT " + name)
        try:
            yield self
        except BaseException:
            self.execute("ROLLBACK TO " + name)
            self.execute("RELEASE " + name)
            raise
        else:
            self.execute("RELEASE " + name)

    def lock(self, key):
        """Nothing to do: BEGIN IMMEDIATE already serialises writers (Postgres takes an advisory lock)."""


class SqliteBackend:
    name = "sqlite"

    @contextmanager
    def connect(self, write=False):
        """A new short-lived connection per call (Streamlit runs scripts in threads)."""
        folder = os.path.dirname(config.DB_PATH)
        if folder:
            os.makedirs(folder, exist_ok=True)
        try:
            raw = sqlite3.connect(config.DB_PATH, timeout=5, isolation_level=None)
        except sqlite3.Error as exc:
            raise from_sqlite(exc) from exc
        raw.row_factory = sqlite3.Row
        conn = Conn(raw)
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA secure_delete = ON")  # S2: deleted rows are overwritten, not left in free pages
            if write:
                conn.execute("BEGIN IMMEDIATE")
            yield conn
            if write:
                conn.execute("COMMIT")
        except BaseException:
            if raw.in_transaction:
                raw.execute("ROLLBACK")
            raise
        finally:
            raw.close()

    def schema_version(self):
        with self.connect() as conn:
            return conn.execute("PRAGMA user_version").fetchone()[0]

    def migrate(self, migrations):
        """Apply the migrations this database lacks. BEGIN IMMEDIATE serializes app + ops.py on an empty database."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")  # exclusive lock across processes
            version = conn.execute("PRAGMA user_version").fetchone()[0]  # re-read: another process may have finished
            for migration in migrations[version:]:
                conn.executescript(migration)

    def checkpoint(self):
        """S2: copy the WAL into the database and truncate it. False when another connection was reading."""
        with self.connect() as conn:
            busy = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
        return not busy

    def backup_to(self, path):
        """A consistent copy of the live database (sqlite3 online backup API).
        shortcut: backup() restarts while others write; fine nightly on a small DB, else switch to VACUUM INTO."""
        with self.connect() as conn:
            dest = sqlite3.connect(path)
            try:
                conn.raw.backup(dest)
            finally:
                dest.close()

    def verify_backup(self, path):
        """Open a backup file read-only: (PRAGMA integrity_check result, row counts of the main tables)."""
        conn = sqlite3.connect(f"file:{os.path.abspath(path)}?mode=ro", uri=True)
        try:
            result = conn.execute("PRAGMA integrity_check").fetchone()[0]
            counts = {"conversations": conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0],
                      "messages": conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0],
                      "tickets": conn.execute("SELECT COUNT(*) FROM handoff_tickets").fetchone()[0]}
        finally:
            conn.close()
        return result, counts

    def close(self):
        """Nothing to close: SQLite connections are opened per call."""
