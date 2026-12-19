"""The PostgreSQL migration runner (PostgreSQL prompt 4; docs/postgres/DESIGN.md section 5): applied once under an
advisory lock, recorded with a checksum, idempotent, safe with 8 processes starting together, and refusing a database
newer than the code or a shipped migration that was edited."""
import multiprocessing
import time

import pytest

import config
import db
import dbcore
from dbcore import pg_migrations
from dbcore.pg_migrations import PG_MIGRATIONS, checksum
from tests.support import pg

# Shipped migrations, frozen: CLAUDE.md "never edit an old migration" applies to PG_MIGRATIONS too.
SHIPPED = {28: "00d462223500463a9741fdb1846162c0e6a6b95686958164b88ddef4168769a3",  # 5a: el/en seed rows added (owner yes)
           29: "252f50b3b0c4b82a2920dae6d41bacbb3601c3f20ad73570dd3cb284a5e55946",  # prompt 9: perf indexes
           30: "109a0f7f1217ba404ed1b1778de564ddb6a3f8e910e8abf0b07834c79862d90f",  # API prompt 4: api_idempotency
           31: "0ccc6711015aaf0cd574d9d91dff4fd344ab2601448a400cbbb08e0967df9dfa",  # product MVP: product scoping
           32: "d9f06c5bde4384cd398282ecb389a15ce6c85346a1e2d176e72c3091f32f58e1"}  # Admin > Errors: error log


@pytest.mark.no_eva_db
def test_lists_aligned():
    """One logical version: every schema change appends to both lists with the same number (DESIGN 5.4)."""
    assert len(db.MIGRATIONS) == PG_MIGRATIONS[-1][0] == pg_migrations.code_version()
    versions = [v for v, _, _ in PG_MIGRATIONS]
    assert versions == sorted(set(versions)) and versions[0] == 28


@pytest.mark.no_eva_db
def test_shipped_migrations_are_unchanged():
    assert {v: checksum(text) for v, _, text in PG_MIGRATIONS if v in SHIPPED} == SHIPPED


@pytest.mark.no_eva_db
def test_checksum_ignores_line_endings_only():
    assert checksum("a\r\nb\n") == checksum("a\nb\n")
    assert checksum("a\nb\n") != checksum("a\nb \n")


@pytest.mark.no_eva_db
def test_check_refuses_newer_and_edited():
    good = {version: checksum(text) for version, _, text in PG_MIGRATIONS}
    pg_migrations.check(good)
    with pytest.raises(db.OperationalError, match="newer than this code"):
        pg_migrations.check({**good, max(good) + 1: "0" * 64})
    with pytest.raises(db.OperationalError, match="migration 28 was edited"):
        pg_migrations.check({28: "0" * 64})


# --- on a server ---------------------------------------------------------------------------------------------------

@pytest.fixture
def empty_db(pg_server):
    """An empty database (C collation, owned by eva_migrator), not migrated."""
    name = pg_server.prefix + "empty_" + str(time.monotonic_ns())
    pg_server.create_database(name)
    yield pg_server, name
    dbcore.close_all()
    pg_server.drop(name)


def _rows(server, name):
    with server.admin(name) as conn:
        return conn.execute("SELECT version, name, checksum, applied_at, applied_by FROM eva.schema_migrations "
                            "ORDER BY version").fetchall()


@pytest.mark.no_eva_db
def test_migrate_twice_is_a_no_op(empty_db):
    server, name = empty_db
    url = server.conninfo(name, "eva_migrator")
    assert pg_migrations.run(url) == [28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39]
    first = _rows(server, name)
    assert pg_migrations.run(url) == []
    assert _rows(server, name) == first
    assert [(v, n, c, by) for v, n, c, _, by in first] == [
        (28, "baseline = SQLite migrations 1-28", checksum(PG_MIGRATIONS[0][2]), "eva_migrator"),
        (29, "perf indexes (prompt 9)", checksum(PG_MIGRATIONS[1][2]), "eva_migrator"),
        (30, "api idempotency records (API prompt 4)", checksum(PG_MIGRATIONS[2][2]), "eva_migrator"),
        (31, "product-scoped chat (product MVP)", checksum(PG_MIGRATIONS[3][2]), "eva_migrator"),
        (32, "error log (Admin > Errors)", checksum(PG_MIGRATIONS[4][2]), "eva_migrator"),
        (33, PG_MIGRATIONS[5][1], checksum(PG_MIGRATIONS[5][2]), "eva_migrator"),
        (34, PG_MIGRATIONS[6][1], checksum(PG_MIGRATIONS[6][2]), "eva_migrator"),
        (35, PG_MIGRATIONS[7][1], checksum(PG_MIGRATIONS[7][2]), "eva_migrator"),
        (36, PG_MIGRATIONS[8][1], checksum(PG_MIGRATIONS[8][2]), "eva_migrator"),
        (37, PG_MIGRATIONS[9][1], checksum(PG_MIGRATIONS[9][2]), "eva_migrator"),
        (38, PG_MIGRATIONS[10][1], checksum(PG_MIGRATIONS[10][2]), "eva_migrator"),
        (39, PG_MIGRATIONS[11][1], checksum(PG_MIGRATIONS[11][2]), "eva_migrator")]


@pytest.mark.no_eva_db
def test_parallel_start_applies_each_migration_once(empty_db):
    server, name = empty_db
    url = server.conninfo(name, "eva_migrator")
    start_at = time.time() + 3  # all 8 processes are up by then; they then race for the advisory lock
    with multiprocessing.get_context("spawn").Pool(8) as workers:
        results = workers.starmap(pg.migrate_worker, [(url, start_at)] * 8)
    assert sorted(v for applied in results for v in applied) == [28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39]
    assert [r[0] for r in _rows(server, name)] == [28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39]


@pytest.mark.no_eva_db
def test_app_start_on_an_empty_database_without_migrator(empty_db, monkeypatch):
    server, name = empty_db
    monkeypatch.setattr(config, "DATABASE_URL", server.conninfo(name, "eva_app"))
    with pytest.raises(db.OperationalError, match="behind the code: run python ops.py migrate"):
        db.init_db()
    assert db.schema_version() == 0


@pytest.mark.no_eva_db
def test_app_start_runs_migrations_with_the_migrator_url(empty_db, monkeypatch):
    server, name = empty_db
    monkeypatch.setattr(config, "DATABASE_URL", server.conninfo(name, "eva_app"))
    monkeypatch.setattr(config, "DATABASE_MIGRATOR_URL", server.conninfo(name, "eva_migrator"))
    db.init_db()
    db.init_db()
    assert db.schema_version() == 39


@pytest.mark.no_eva_db
def test_a_newer_database_is_refused(pg_eva, owner_conn, monkeypatch):
    server, name = pg_eva
    owner_conn.execute("INSERT INTO schema_migrations (version, name, checksum) VALUES (999, 'from the future', %s)",
                       ("a" * 64,))
    owner_conn.commit()
    with pytest.raises(db.OperationalError, match="newer than this code"):
        pg_migrations.run(server.conninfo(name, "eva_migrator"))
    monkeypatch.setattr(config, "DATABASE_URL", server.conninfo(name, "eva_app"))
    try:
        with pytest.raises(db.OperationalError, match="newer than this code"):
            db.init_db()
    finally:
        dbcore.close_all()


@pytest.mark.no_eva_db
def test_an_edited_migration_is_refused(pg_eva, owner_conn):
    server, name = pg_eva
    owner_conn.execute("UPDATE schema_migrations SET checksum = %s WHERE version = 28", ("b" * 64,))
    owner_conn.commit()
    with pytest.raises(db.OperationalError, match="migration 28 was edited"):
        pg_migrations.run(server.conninfo(name, "eva_migrator"))


@pytest.mark.no_eva_db
def test_a_failed_migration_leaves_the_previous_version(pg_eva):
    server, name = pg_eva
    import psycopg
    broken = PG_MIGRATIONS + [(99, "broken", "CREATE TABLE eva.half_done (id int); SELECT 1/0;")]
    with pytest.raises(psycopg.errors.DivisionByZero):
        pg_migrations.run(server.conninfo(name, "eva_migrator"), broken)
    with server.admin(name) as conn:
        assert conn.execute("SELECT MAX(version) FROM eva.schema_migrations").fetchone()[0] == 39
        assert conn.execute("SELECT to_regclass('eva.half_done')").fetchone()[0] is None


@pytest.mark.no_eva_db
def test_baseline_refuses_a_non_c_collation(pg_server):
    import psycopg
    from psycopg import sql
    name = pg_server.prefix + "collation_" + str(time.monotonic_ns())
    with pg_server.admin() as conn:
        conn.execute(sql.SQL("CREATE DATABASE {} OWNER eva_migrator TEMPLATE template0 ENCODING 'UTF8' "
                             "LC_COLLATE 'en_US.utf8' LC_CTYPE 'en_US.utf8'").format(sql.Identifier(name)))
    pg_server.created.add(name)
    try:
        with pytest.raises(psycopg.Error, match="LC_COLLATE 'C'"):
            pg_migrations.run(pg_server.conninfo(name, "eva_migrator"))
        with pg_server.admin(name) as conn:
            assert conn.execute("SELECT to_regnamespace('eva')").fetchone()[0] is None
    finally:
        pg_server.drop(name)


@pytest.mark.no_eva_db
def test_ops_migrate(empty_db, monkeypatch, capsys):
    import ops
    server, name = empty_db
    monkeypatch.setattr(config, "DATABASE_URL", server.conninfo(name, "eva_app"))
    monkeypatch.setattr(config, "DATABASE_MIGRATOR_URL", server.conninfo(name, "eva_migrator"))
    assert ops.main(["migrate"]) == 0
    assert ops.main(["migrate"]) == 0
    out = capsys.readouterr().out
    assert out == "schema version 39 (was 0)\nschema version 39: nothing to do\n"
    assert "eva_migrator" not in out and "postgresql" not in out


@pytest.mark.no_eva_db
def test_ops_migrate_on_postgres_needs_the_migrator_url(empty_db, monkeypatch, capsys):
    import ops
    server, name = empty_db
    monkeypatch.setattr(config, "DATABASE_URL", server.conninfo(name, "eva_app"))
    assert ops.main(["migrate"]) == 1
    assert "DATABASE_MIGRATOR_URL is not set" in capsys.readouterr().err


def test_ops_migrate_on_sqlite(capsys, monkeypatch):
    import ops
    monkeypatch.setattr(config, "DATABASE_URL", "")  # SQLite in a postgres run too (fresh_db pins DB_PATH to tmp)
    db.init_db()
    assert ops.main(["migrate"]) == 0
    assert capsys.readouterr().out == "schema version 39: nothing to do\n"


@pytest.mark.no_eva_db
def test_perf_indexes_exist_and_a_database_at_28_upgrades(empty_db):
    """Prompt 9: migration 29 adds the indexes the EXPLAIN plans justified, on a database that already holds data."""
    server, name = empty_db
    url = server.conninfo(name, "eva_migrator")
    assert pg_migrations.run(url, PG_MIGRATIONS[:1]) == [28]
    with server.admin(name) as conn:
        conn.execute("INSERT INTO eva.conversations (title) VALUES ('x')")
    assert pg_migrations.run(url) == [29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39]
    with server.admin(name) as conn:
        names = {r[0] for r in conn.execute("SELECT indexname FROM pg_indexes WHERE schemaname = 'eva'")}
        assert conn.execute("SELECT count(*) FROM eva.conversations").fetchone()[0] == 1
    assert {"idx_usage_message", "idx_messages_created", "idx_messages_unreviewed_flags",
            "idx_conversations_open_handoff", "idx_conversations_created"} <= names


@pytest.mark.no_eva_db
def test_a_database_at_30_upgrades_to_product_scoping_with_its_data_shared(empty_db):
    """Migration 31 (product MVP) on a database that already holds data: everything existing is shared (product NULL),
    every category stays knowledge, and the app role may tag items and lessons."""
    server, name = empty_db
    url = server.conninfo(name, "eva_migrator")
    assert pg_migrations.run(url, PG_MIGRATIONS[:3]) == [28, 29, 30]
    with server.admin(name) as conn:
        conn.execute("INSERT INTO eva.conversations (title) VALUES ('old')")
        conn.execute("INSERT INTO eva.content_categories (name, position) VALUES ('Old', 1)")
    assert pg_migrations.run(url) == [31, 32, 33, 34, 35, 36, 37, 38, 39]
    with server.admin(name) as conn:
        assert conn.execute("SELECT product, continued_from FROM eva.conversations").fetchone() == (None, None)
        assert conn.execute("SELECT purpose FROM eva.content_categories").fetchone()[0] == "knowledge"
        grants = {r[0] for r in conn.execute(
            "SELECT table_name || '.' || column_name FROM information_schema.column_privileges "
            "WHERE grantee = 'eva_app' AND privilege_type = 'UPDATE' AND column_name = 'product'")}
    assert grants == {"content_items.product", "lessons.product"}
