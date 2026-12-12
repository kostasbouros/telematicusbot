"""Throw-away PostgreSQL databases for the test suite (PostgreSQL prompt 2; docs/postgres/DESIGN.md 1.7).

Used only when EVA_TEST_BACKEND=postgres. DATABASE_URL_TEST is a superuser URL for a test server (tools/test_all.sh
starts a local postgres:16 container and sets it). Per test session:

1. the roles eva_migrator, eva_app, eva_ro and eva_backup exist, with random passwords kept in memory only;
2. one template database is created once (LC_COLLATE/LC_CTYPE 'C', from template0, owned by eva_migrator) and
   migrated by a callable;
3. each test gets `CREATE DATABASE ... TEMPLATE <template>` (a fast, isolated clone) and connects as eva_app, so
   the grants are exercised too; the clone is dropped WITH (FORCE) afterwards.

One test session per server at a time: the role passwords are reset at session start.
Identifiers and literals are composed with psycopg.sql (Identifier, Literal), never with f-strings. Nothing here
prints a URL or a password. psycopg is imported lazily, so a SQLite run never needs it.
"""
import importlib.util
import itertools
import os
import secrets

ROLES = ("eva_migrator", "eva_app", "eva_ro", "eva_backup")
SCHEMA_NOT_BUILT = "postgres schema not built (prompt 4 adds dbcore.pg_migrations)"


def migrate_worker(migrator_url, start_at):
    """One process of the parallel start-up test: waits for a shared start time, then runs the migrations. Returns the
    versions this process applied. Module level, because Windows starts processes by importing the target."""
    import time

    from dbcore import pg_migrations
    time.sleep(max(0.0, start_at - time.time()))
    return pg_migrations.run(migrator_url)


def schema_built():
    """True once the Postgres migrations exist (prompt 4). Until then every Postgres-side test skips."""
    try:
        return importlib.util.find_spec("dbcore.pg_migrations") is not None
    except ModuleNotFoundError:  # no dbcore package at all (before prompt 3)
        return False


class Server:
    """The test server behind DATABASE_URL_TEST."""

    def __init__(self, url):
        import psycopg  # noqa: F401 (fail here, clearly, if psycopg is missing)
        self.url = url
        self.passwords = {role: secrets.token_urlsafe(24) for role in ROLES}
        self.prefix = f"eva_t_{os.getpid()}_"
        self._numbers = itertools.count(1)
        self.created = set()

    def conninfo(self, dbname=None, role=None):
        """A connection string for `dbname` (default: the URL's own) as `role` (default: the superuser)."""
        from psycopg.conninfo import make_conninfo
        extra = {"connect_timeout": 5}
        if dbname:
            extra["dbname"] = dbname
        if role:
            extra.update(user=role, password=self.passwords[role])
        return make_conninfo(self.url, **extra)

    def admin(self, dbname=None):
        import psycopg
        return psycopg.connect(self.conninfo(dbname), autocommit=True)

    def check(self):
        """Raises if the server cannot be reached; returns its major version."""
        with self.admin() as conn:
            return conn.info.server_version // 10000

    def ensure_roles(self):
        from psycopg import sql
        create = sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}")
        alter = sql.SQL("ALTER ROLE {} LOGIN PASSWORD {}")
        with self.admin() as conn:
            for role in ROLES:
                exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone()
                conn.execute((alter if exists else create).format(sql.Identifier(role),
                                                                  sql.Literal(self.passwords[role])))
            conn.execute("GRANT pg_read_all_data TO eva_backup")  # prompt 7: the backup role reads everything, writes nothing

    def create_database(self, name, template="template0"):
        from psycopg import sql
        with self.admin() as conn:
            conn.execute(sql.SQL("CREATE DATABASE {} OWNER eva_migrator TEMPLATE {} ENCODING 'UTF8' "
                                 "LC_COLLATE 'C' LC_CTYPE 'C'").format(sql.Identifier(name), sql.Identifier(template)))
        self.created.add(name)

    def drop(self, name):
        from psycopg import sql
        with self.admin() as conn:
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))
        self.created.discard(name)

    def exists(self, name):
        with self.admin() as conn:
            return conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone() is not None

    def make_template(self, name, migrate):
        """(Re)creates the template database `name` and calls migrate(app_url, migrator_url) on it once."""
        self.drop(name)
        self.create_database(name)
        migrate(self.conninfo(name, "eva_app"), self.conninfo(name, "eva_migrator"))
        return name

    def clone(self, template):
        """A fresh database cloned from `template`; returns (name, eva_app connection string)."""
        name = self.prefix + str(next(self._numbers))  # an identifier, passed through sql.Identifier below
        self.create_database(name, template=template)
        return name, self.conninfo(name, "eva_app")

    def drop_all(self):
        for name in sorted(self.created):
            self.drop(name)
