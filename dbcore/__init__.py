"""The database seam under db.py (DESIGN.md section 1). db.py is still the only public database API."""
from typing import ContextManager, Protocol

from dbcore.errors import DBError, IntegrityError, OperationalError
from dbcore.sqlite_backend import SqliteBackend

__all__ = ["Backend", "backend", "DBError", "IntegrityError", "OperationalError"]


class Backend(Protocol):
    name: str

    def connect(self, write: bool = False) -> ContextManager: ...
    def schema_version(self) -> int: ...
    def migrate(self, migrations) -> None: ...
    def checkpoint(self) -> bool: ...
    def backup_to(self, path) -> None: ...
    def verify_backup(self, path) -> tuple: ...
    def close(self) -> None: ...


_SQLITE = SqliteBackend()


def backend() -> Backend:
    """The backend for this call. Prompt 4 adds the Postgres branch on config.DATABASE_URL (read at call time)."""
    return _SQLITE
