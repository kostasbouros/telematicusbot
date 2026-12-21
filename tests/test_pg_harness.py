"""The PostgreSQL test plumbing itself (PostgreSQL prompt 2): roles, template, per-test clones, drop.

These tests need a server but not the MatiX schema, so they run in a postgres run (EVA_TEST_BACKEND=postgres) from
prompt 2 on. They use a probe migration of one table instead of the MatiX migrations. In a sqlite run they skip.
"""
import pytest

pytestmark = pytest.mark.no_eva_db

PROBE_TEMPLATE = "eva_probe_template"


def _probe_migration(app_url, migrator_url):
    import psycopg
    with psycopg.connect(migrator_url, autocommit=True) as conn:
        conn.execute("CREATE TABLE probe (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, note text NOT NULL)")
        conn.execute("GRANT SELECT, INSERT ON probe TO eva_app")


@pytest.fixture(scope="module")
def probe_template(pg_server):
    name = pg_server.make_template(PROBE_TEMPLATE, _probe_migration)
    yield name
    pg_server.drop(name)


def test_roles_exist(pg_server):
    with pg_server.admin() as conn:
        rows = conn.execute("SELECT rolname FROM pg_roles WHERE rolname = ANY(%s) ORDER BY rolname",
                            (["eva_app", "eva_migrator", "eva_ro"],)).fetchall()
    assert [r[0] for r in rows] == ["eva_app", "eva_migrator", "eva_ro"]


def test_server_is_postgres_16_or_newer(pg_server):
    assert pg_server.check() >= 16


def test_template_is_c_collation_utf8(pg_server, probe_template):
    with pg_server.admin() as conn:
        row = conn.execute("SELECT pg_encoding_to_char(encoding), datcollate, datctype, pg_get_userbyid(datdba) "
                           "FROM pg_database WHERE datname = %s", (probe_template,)).fetchone()
    assert row == ("UTF8", "C", "C", "eva_migrator")


def test_clones_are_isolated_and_use_the_app_role(pg_server, probe_template):
    import psycopg
    first, first_url = pg_server.clone(probe_template)
    second, second_url = pg_server.clone(probe_template)
    try:
        with psycopg.connect(first_url, autocommit=True) as conn:
            assert conn.execute("SELECT current_user").fetchone()[0] == "eva_app"
            conn.execute("INSERT INTO probe (note) VALUES (%s)", ("synthetic",))
            assert conn.execute("SELECT id, note FROM probe").fetchall() == [(1, "synthetic")]
        with psycopg.connect(second_url, autocommit=True) as conn:
            assert conn.execute("SELECT COUNT(*) FROM probe").fetchone()[0] == 0
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute("DELETE FROM probe")  # the grants travel with the clone
    finally:
        pg_server.drop(first)
        pg_server.drop(second)


def test_drop_removes_the_clone_even_with_an_open_connection(pg_server, probe_template):
    import psycopg
    name, url = pg_server.clone(probe_template)
    conn = psycopg.connect(url, autocommit=True)
    try:
        pg_server.drop(name)  # WITH (FORCE) ends the session
        assert not pg_server.exists(name)
    finally:
        conn.close()
