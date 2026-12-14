"""PostgreSQL backend (docs/postgres/DESIGN.md 1.2, 1.6, 6.1 to 6.3, 9): a psycopg 3 pool, session settings, rows
that read like sqlite3.Row with today's value formats, and errors mapped to db.* classes.

Used when config.DATABASE_URL is set. Nothing here logs or raises a connection string."""
import os
import threading
from contextlib import contextmanager
from datetime import timezone

import psycopg
import psycopg.conninfo
from psycopg_pool import ConnectionPool, PoolTimeout

import config
from dbcore import pg_migrations
from dbcore.errors import DBError, OperationalError, from_pg
from dbcore.keys import EVA_CLASSID
from dbcore.sql import to_pyformat

# Result type OIDs the row factory converts (pg_type.oid; fixed for built-in types).
_TIMESTAMPTZ, _DATE, _BOOL, _NUMERIC = 1184, 1082, 16, 1700
RETURNING_ID = " RETURNING id"  # the one constant suffix insert_returning_id adds (DESIGN 1.2)


class Row:
    """r[0], r["name"], keys(), dict(r), iteration over values: what db.py uses of sqlite3.Row."""
    __slots__ = ("_names", "_values")

    def __init__(self, names, values):
        self._names, self._values = names, values

    def __getitem__(self, key):
        if isinstance(key, str):
            try:
                return self._values[self._names.index(key)]
            except ValueError:
                raise IndexError(f"No item with that key: {key}") from None
        return self._values[key]

    def keys(self):
        return list(self._names)

    def __iter__(self):
        return iter(self._values)

    def __len__(self):
        return len(self._values)

    def __eq__(self, other):
        return isinstance(other, Row) and (self._names, self._values) == (other._names, other._values)

    def __hash__(self):
        return hash(self._values)

    def __repr__(self):
        return f"Row({dict(zip(self._names, self._values))!r})"


def _timestamp(digits):
    def convert(value):
        value = value.astimezone(timezone.utc)
        text = value.strftime("%Y-%m-%d %H:%M:%S")
        return f"{text}.{value.microsecond // 1000:03d}" if digits else text
    return convert


def _converter(name, oid, typmod):
    """How one result column reaches Python (DESIGN 1.6 type boundary); None = as psycopg loads it."""
    if oid == _TIMESTAMPTZ:
        if typmod not in (0, 3):
            raise DBError(f"timestamp without precision: {name}")
        return _timestamp(typmod)
    if oid == _DATE:
        return lambda v: v.isoformat()
    if oid == _BOOL:
        return int
    if oid == _NUMERIC:
        return float
    return None


def row_factory(cursor):
    result = cursor.pgresult
    names = tuple(c.name for c in cursor.description or ())
    converters = [_converter(n, result.ftype(i), result.fmod(i)) for i, n in enumerate(names)]

    def make(values):
        return Row(names, tuple(v if c is None or v is None else c(v) for c, v in zip(converters, values)))
    return make


class _Cursor:
    """The cursor db.py sees: fetches raise db.* errors too (a row conversion or a server error while streaming)."""

    def __init__(self, raw):
        self._raw = raw

    rowcount = property(lambda self: self._raw.rowcount)

    def _guard(self, fetch, *args):
        try:
            return fetch(*args)
        except psycopg.Error as exc:
            raise from_pg(exc) from None

    def fetchone(self):
        return self._guard(self._raw.fetchone)

    def fetchall(self):
        return self._guard(self._raw.fetchall)

    def fetchmany(self, size=1):
        return self._guard(self._raw.fetchmany, size)

    def __iter__(self):
        return iter(self.fetchall())


class Conn:
    """The connection db.py sees on Postgres. Same members as the SQLite Conn (DESIGN 1.2)."""

    dialect = "postgres"

    def __init__(self, raw):
        self.raw = raw
        self._savepoints = 0

    def _run(self, call, sql, params):
        try:
            return _Cursor(call(to_pyformat(sql), params))
        except psycopg.Error as exc:
            raise from_pg(exc) from None  # "from None": psycopg's own text can carry DETAIL with values

    def execute(self, sql, params=()):
        cursor = self.raw.cursor(row_factory=row_factory)
        return self._run(cursor.execute, sql, params)  # never None: to_pyformat doubled every %

    def executemany(self, sql, seq):
        cursor = self.raw.cursor(row_factory=row_factory)
        return self._run(cursor.executemany, sql, list(seq))

    def insert_returning_id(self, sql, params=()):
        return self.execute(sql + RETURNING_ID, params).fetchone()[0]

    @contextmanager
    def savepoint(self):
        """A nested rollback point: a failed statement inside it leaves the outer transaction usable."""
        self._savepoints += 1
        name = f"eva_sp_{self._savepoints}"  # a generated identifier, never a value
        self.execute("SAVEPOINT " + name)
        try:
            yield self
        except BaseException:
            self.execute("ROLLBACK TO SAVEPOINT " + name)
            raise
        else:
            self.execute("RELEASE SAVEPOINT " + name)

    def lock(self, key):
        """A transaction advisory lock (DESIGN 7.3), released at COMMIT or ROLLBACK."""
        self.execute("SELECT pg_advisory_xact_lock(?, ?)", (EVA_CLASSID, key))


def check_tls(url):
    """Non-local connections, and every production connection, require TLS verify-full and a CA file."""
    try:
        parts = psycopg.conninfo.conninfo_to_dict(url)
    except psycopg.Error:
        raise OperationalError("database URL is invalid") from None
    hosts = [item.strip().strip("[]").lower()
             for key in ("host", "hostaddr") for item in (parts.get(key) or "").split(",") if item.strip()]
    if not hosts:  # libpq then takes the target from these variables: judge the real one, not the empty URL
        hosts = [item.strip().strip("[]").lower() for key in ("PGHOST", "PGHOSTADDR")
                 for item in os.environ.get(key, "").split(",") if item.strip()]
    local_hosts = {"localhost", "127.0.0.1", "::1"}
    local = not parts.get("service") and (not hosts or all(item.startswith("/") or item in local_hosts for item in hosts))
    if config.ENVIRONMENT != "production" and local:
        return
    if (config.DB_SSLMODE or parts.get("sslmode")) != "verify-full" or not (config.DB_SSLROOTCERT or parts.get("sslrootcert")):
        raise OperationalError("database TLS must be verify-full with a CA file for non-local connections")


def _options():
    return (f"-c TimeZone=UTC -c search_path=eva -c statement_timeout={int(config.DB_STATEMENT_TIMEOUT_MS)} "
            f"-c lock_timeout={int(config.DB_LOCK_TIMEOUT_MS)} -c idle_in_transaction_session_timeout=30000")


def connect_kwargs(application_name="eva-app"):
    """Session settings and TLS for an app connection (DESIGN 6.2). TLS from config only when set: else the URL's."""
    kwargs = {"options": _options(), "application_name": application_name, "client_encoding": "UTF8",
              "autocommit": True, "connect_timeout": 5}
    if config.DB_SSLMODE:
        kwargs["sslmode"] = config.DB_SSLMODE
    if config.DB_SSLROOTCERT:
        kwargs["sslrootcert"] = config.DB_SSLROOTCERT
    return kwargs


class PgBackend:
    name = "postgres"

    def __init__(self, url):
        self._url = url
        self._pool = None
        self._lock = threading.Lock()
        self._version_ok = False

    def __repr__(self):
        return "PgBackend()"  # never the URL

    def _get_pool(self):
        with self._lock:
            if self._pool is None:
                check_tls(self._url)
                self._pool = ConnectionPool(self._url, min_size=1, max_size=int(config.DB_POOL_MAX), timeout=5,
                                            max_idle=300, max_lifetime=3600, kwargs=connect_kwargs(),
                                            check=ConnectionPool.check_connection, open=True, name="eva")
            return self._pool

    @contextmanager
    def _checkout(self):
        try:
            with self._get_pool().connection() as raw:
                yield raw
        except PoolTimeout:
            raise OperationalError("database is locked: no free connection") from None
        except psycopg.Error as exc:
            raise from_pg(exc) from None

    @contextmanager
    def connect(self, write=False):
        """One transaction per call (DESIGN 6.3): reads get one snapshot and cannot write; writes READ COMMITTED."""
        with self._checkout() as raw:
            conn = Conn(raw)
            conn.execute("BEGIN" if write else "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
            try:
                yield conn
                conn.execute("COMMIT")
            except BaseException:
                if raw.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
                    raw.rollback()
                raise

    def _applied(self):
        with self.connect() as conn:
            if conn.execute("SELECT to_regclass('eva.schema_migrations') IS NOT NULL").fetchone()[0] == 0:
                return {}
            return {r[0]: r[1] for r in conn.execute("SELECT version, checksum FROM schema_migrations")}

    def schema_version(self):
        return max(self._applied(), default=0)

    def migrate(self, _sqlite_migrations=None):
        """init_db on Postgres (DESIGN 5.2): run the migrations if this process has the migrator URL, then check, as
        the app role, that the database is at the code's version. The check is cached once it passes."""
        if config.DATABASE_MIGRATOR_URL:
            pg_migrations.run(config.DATABASE_MIGRATOR_URL)
        if self._version_ok:
            return
        done = self._applied()
        pg_migrations.check(done)
        if max(done, default=0) < pg_migrations.code_version():
            raise OperationalError("database schema is behind the code: run python ops.py migrate")
        self._version_ok = True

    def checkpoint(self):
        """Postgres's WAL is internal: nothing to do (DESIGN 6.5)."""
        return True

    def backup_to(self, path):
        from dbcore import pg_tools
        pg_tools.dump(path)

    def verify_backup(self, path):
        from dbcore import pg_tools
        return pg_tools.verify(path)

    def restore_check(self, path):
        from dbcore import pg_tools
        return pg_tools.restore_check(path)

    def health_report(self):
        from dbcore import pg_tools
        with self.connect() as conn:
            return pg_tools.health(conn)

    def close(self):
        with self._lock:
            if self._pool is not None:
                self._pool.close()
                self._pool = None
