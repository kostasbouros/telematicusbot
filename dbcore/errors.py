"""db.DBError, db.IntegrityError, db.OperationalError (DESIGN.md section 9). Engine errors never reach callers.

str(exc) never holds a connection string, a parameter or a DETAIL line: Postgres messages of class 22 and the
unknown kinds quote values, so only their type and SQLSTATE are kept."""
import sqlite3


class DBError(Exception):
    def __init__(self, message, sqlstate=None):
        super().__init__(message)
        self.sqlstate = sqlstate


class IntegrityError(DBError):
    def __init__(self, message, constraint=None, sqlstate=None, table=None):
        super().__init__(message, sqlstate)
        self.constraint = constraint
        self.table = table


class OperationalError(DBError):
    def __init__(self, message, sqlstate=None, retryable=False):
        super().__init__(message, sqlstate)
        self.retryable = retryable


# SQLite names the column, Postgres the index: callers compare the index name.
_SQLITE_CONSTRAINTS = {"handoff_tickets.ref": "idx_ticket_ref", "reviews.supersedes": "idx_reviews_supersedes"}


def from_sqlite(exc):
    """The db.* error for a sqlite3 error, keeping the engine text (trigger messages) except for unknown kinds."""
    text = str(exc)
    if isinstance(exc, sqlite3.IntegrityError):
        constraint = next((name for column, name in _SQLITE_CONSTRAINTS.items() if text.endswith(column)), None)
        return IntegrityError(text, constraint)
    if isinstance(exc, sqlite3.OperationalError):
        return OperationalError(text)
    return DBError(type(exc).__name__)


# R12: a write may have reached the server before the connection dropped; "locked" is not in it on purpose.
CONNECTION_LOST = "database connection lost: may not have been saved, check, then try again"
_BUSY = {"55P03": "lock timeout", "57014": "statement timeout", "57P01": "server restarting"}


def from_pg(exc):
    """The db.* error for a psycopg error, by SQLSTATE (DESIGN 9.2). Reads attributes only: no psycopg import."""
    code = getattr(exc, "sqlstate", None) or ""
    diag = getattr(exc, "diag", None)
    primary = getattr(diag, "message_primary", None) or ""
    if code.startswith("23"):  # 23E01 trigger refusals, 23505 unique, 23502/23503/23514/23001: no values in primary
        return IntegrityError(primary, getattr(diag, "constraint_name", None), code, getattr(diag, "table_name", None))
    if code in ("40001", "40P01"):
        return OperationalError(f"database is locked: {code}", code, retryable=True)
    if code.startswith("08") or code == "57P01":
        return OperationalError(f"{CONNECTION_LOST} ({code})", code)
    if code in _BUSY:
        return OperationalError(f"database is locked: {_BUSY[code]} ({code})", code)
    if not code and type(exc).__name__ in ("OperationalError", "InterfaceError"):  # no server answer at all
        return OperationalError(CONNECTION_LOST)
    if code == "42P01":
        return OperationalError("no such table", code)
    if code == "25006":
        return DBError("write in a read-only transaction", code)
    if code == "42501":
        # "permission denied for table usage_log" names an object, never a value
        target = primary.split(" for ", 1)[1] if " for " in primary else "object"
        return DBError(f"permission denied: {target}", code)
    return DBError(f"{type(exc).__name__} ({code or 'no sqlstate'})", code or None)
