"""The database seam under db.py (DESIGN.md section 1). db.py is still the only public database API.

backend() reads config.DATABASE_URL at call time: empty = SQLite at config.DB_PATH, else PostgreSQL. Postgres backends
are cached per URL under a sha256 of it, so the URL (and any password in it) never sits in a key that might be
logged. psycopg is imported only when a Postgres backend is first needed."""
import hashlib
import threading
from typing import ContextManager, Protocol

import config
from dbcore.errors import DBError, IntegrityError, OperationalError
from dbcore.keys import EVA_CLASSID, K_LESSONS, K_MIGRATE, K_PUBLISH, K_SEED, K_SETTINGS
from dbcore.sqlite_backend import SqliteBackend

__all__ = ["Backend", "backend", "backend_id", "close_all", "DBError", "IntegrityError", "OperationalError",
           "EVA_CLASSID", "K_MIGRATE", "K_SEED", "K_PUBLISH", "K_LESSONS", "K_SETTINGS"]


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
_PG = {}
_LOCK = threading.Lock()


def backend_id():
    """("sqlite", DB_PATH) or ("postgres", sha256 of the URL): which database this call uses, without secrets."""
    url = getattr(config, "DATABASE_URL", "")
    if not url:
        return ("sqlite", config.DB_PATH)
    return ("postgres", hashlib.sha256(url.encode()).hexdigest())


def backend() -> Backend:
    key = backend_id()
    if key[0] == "sqlite":
        return _SQLITE
    with _LOCK:
        if key not in _PG:
            from dbcore.pg_backend import PgBackend
            _PG[key] = PgBackend(config.DATABASE_URL)
        return _PG[key]


def close_all():
    """Closes every Postgres pool of this process (tests, shutdown). The next backend() call opens a new one."""
    with _LOCK:
        backends = list(_PG.values())
        _PG.clear()
    for item in backends:
        item.close()
