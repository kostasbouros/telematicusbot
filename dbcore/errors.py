"""db.DBError, db.IntegrityError, db.OperationalError (DESIGN.md section 9). Engine errors never reach callers."""
import sqlite3


class DBError(Exception):
    sqlstate = None


class IntegrityError(DBError):
    def __init__(self, message, constraint=None):
        super().__init__(message)
        self.constraint = constraint


class OperationalError(DBError):
    retryable = False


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
