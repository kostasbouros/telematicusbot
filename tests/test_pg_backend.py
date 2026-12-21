"""dbcore's PostgreSQL backend (PostgreSQL prompt 4; docs/postgres/DESIGN.md 1.2, 1.3, 1.6, 6, 9): backend selection,
the type boundary that keeps today's value formats, session settings, transactions, and the error mapping."""
from types import SimpleNamespace

import pytest

import config
import db
import dbcore
from dbcore import errors
from dbcore.errors import from_pg


# --- the error mapping, with stand-in exceptions (runs on every backend) ------------------------------------------

def _map(sqlstate, primary="", constraint=None, table=None, name="Error"):
    """from_pg on a stand-in for a psycopg error whose own text carries a DETAIL line with a value."""
    exc = type(name, (Exception,), {})(f"{primary}\nDETAIL: Key (name)=(secret value) already exists")
    exc.sqlstate = sqlstate
    exc.diag = SimpleNamespace(message_primary=primary, constraint_name=constraint, table_name=table)
    return from_pg(exc)


@pytest.mark.no_eva_db
def test_from_pg_integrity():
    error = _map("23E01", "a retired lesson stays retired", table="lessons")
    assert type(error) is db.IntegrityError and str(error) == "a retired lesson stays retired"
    assert error.sqlstate == "23E01" and error.table == "lessons"
    error = _map("23505", 'duplicate key value violates unique constraint "idx_ticket_ref"', "idx_ticket_ref")
    assert error.constraint == "idx_ticket_ref" and "secret value" not in str(error)
    for code in ("23502", "23503", "23514", "23001"):
        assert type(_map(code, "x")) is db.IntegrityError


@pytest.mark.no_eva_db
def test_from_pg_busy_and_retryable():
    for code in ("40001", "40P01"):
        error = _map(code)
        assert type(error) is db.OperationalError and error.retryable and "locked" in str(error)
    for code in ("55P03", "57014"):
        error = _map(code)
        assert type(error) is db.OperationalError and not error.retryable and str(error).startswith(
            "database is locked")
    for code in ("57P01", "08006"):  # R12: the write may have landed, so staff are not told "nothing was changed"
        error = _map(code)
        assert str(error).startswith(errors.CONNECTION_LOST) and "locked" not in str(error)
    assert str(_map(None, name="OperationalError")) == errors.CONNECTION_LOST
    assert str(_map("42P01", 'relation "x" does not exist')) == "no such table"


@pytest.mark.no_eva_db
def test_from_pg_never_quotes_values():
    for code in ("22007", "22P02", "42601", "XX000"):
        error = _map(code, 'invalid input syntax for type timestamp: "Γιώργος 6912345678"')
        assert type(error) is db.DBError and "Γιώργος" not in str(error) and code in str(error)
    assert str(_map("25006")) == "write in a read-only transaction"
    assert str(_map("42501", "permission denied for table usage_log")) == "permission denied: table usage_log"


# --- backend selection -----------------------------------------------------------------------------------------------

@pytest.mark.no_eva_db
def test_backend_follows_database_url_at_call_time(monkeypatch):
    monkeypatch.setattr(config, "DATABASE_URL", "")
    assert dbcore.backend().name == "sqlite" and dbcore.backend_id() == ("sqlite", config.DB_PATH)
    fake = "hunter2"  # not a credential: proves the password never reaches the key or a repr
    url = "postgresql://eva_app:" + fake + "@db.invalid/eva"
    monkeypatch.setattr(config, "DATABASE_URL", url)
    try:
        chosen = dbcore.backend()
        assert chosen.name == "postgres" and dbcore.backend() is chosen  # cached, no connection made yet
        key = dbcore.backend_id()
        assert key[0] == "postgres" and "hunter2" not in repr(key) and "db.invalid" not in repr(key)
        assert "hunter2" not in repr(chosen)
    finally:
        dbcore.close_all()


# --- on a server -------------------------------------------------------------------------------------------------------

@pytest.fixture
def pg_app(pg_eva, monkeypatch):
    """config.DATABASE_URL points at an empty MatiX clone, as eva_app."""
    server, name = pg_eva
    monkeypatch.setattr(config, "DATABASE_URL", server.conninfo(name, "eva_app"))
    yield
    dbcore.close_all()


@pytest.mark.no_eva_db
def test_row_types_keep_todays_formats(pg_app):
    with db.connect() as conn:
        row = conn.execute("SELECT TIMESTAMPTZ '2026-12-11 10:00:00.1239+02'::timestamptz(0) AS s, "
                           "TIMESTAMPTZ '2026-12-11 10:00:00.1239+02'::timestamptz(3) AS ms, "
                           "DATE '2026-12-11' AS d, TRUE AS t, (1 > 2) AS f, AVG(x) AS avg, NULL::boolean AS n "
                           "FROM (VALUES (1), (2)) v(x)").fetchone()
    assert dict(row) == {"s": "2026-12-11 08:00:00", "ms": "2026-12-11 08:00:00.124", "d": "2026-12-11", "t": 1,
                         "f": 0, "avg": 1.5, "n": None}
    assert row[0] == row["s"] and row.keys() == ["s", "ms", "d", "t", "f", "avg", "n"] and len(row) == 7
    assert type(row["avg"]) is float and type(row["t"]) is int


@pytest.mark.no_eva_db
def test_timestamp_without_precision_fails_loud(pg_app):
    with db.connect() as conn:
        with pytest.raises(db.DBError, match="timestamp without precision: latest"):
            conn.execute("SELECT MAX(created_at) AS latest FROM conversations").fetchone()
        assert conn.execute("SELECT MAX(created_at)::timestamptz(0) AS latest FROM conversations").fetchone()[0] is None


@pytest.mark.no_eva_db
def test_timestamp_strings_round_trip(pg_app):
    with db.connect(write=True) as conn:
        cid = conn.insert_returning_id("INSERT INTO conversations (title, ended_at) VALUES (?, ?)",
                                       ("synthetic", "2026-12-11 10:20:30"))
        assert isinstance(cid, int)
        row = conn.execute("SELECT ended_at, created_at FROM conversations WHERE id = ?", (cid,)).fetchone()
        assert row["ended_at"] == "2026-12-11 10:20:30"  # TimeZone=UTC: no shift on the way in or out
        assert len(row["created_at"]) == 19
        assert conn.execute("SELECT COUNT(*) FROM conversations WHERE ended_at >= ? AND ended_at < ?",
                            ("2026-12-11", "2026-12-12")).fetchone()[0] == 1  # a date-only string compares too


@pytest.mark.no_eva_db
def test_session_settings(pg_app):
    with db.connect() as conn:
        settings = {r[0]: r[1] for r in conn.execute(
            "SELECT name, setting FROM pg_settings WHERE name IN ('TimeZone', 'search_path', 'statement_timeout', "
            "'lock_timeout', 'idle_in_transaction_session_timeout', 'application_name', 'client_encoding', "
            "'transaction_isolation', 'transaction_read_only')")}
    assert settings == {"TimeZone": "UTC", "search_path": "eva", "statement_timeout": "15000", "lock_timeout": "3000",
                        "idle_in_transaction_session_timeout": "30000", "application_name": "eva-app",
                        "client_encoding": "UTF8", "transaction_isolation": "repeatable read",
                        "transaction_read_only": "on"}
    with db.connect(write=True) as conn:
        assert conn.execute("SHOW transaction_isolation").fetchone()[0] == "read committed"


@pytest.mark.no_eva_db
def test_reads_cannot_write(pg_app):
    with pytest.raises(db.DBError, match="write in a read-only transaction"):
        with db.connect() as conn:
            conn.execute("INSERT INTO conversations (title) VALUES ('synthetic')")


@pytest.mark.no_eva_db
def test_write_rolls_back_on_error_and_commits_otherwise(pg_app):
    with pytest.raises(RuntimeError):
        with db.connect(write=True) as conn:
            conn.execute("INSERT INTO conversations (title) VALUES ('rolled back')")
            raise RuntimeError("boom")
    with db.connect(write=True) as conn:
        conn.execute("INSERT INTO conversations (title) VALUES ('kept')")
    with db.connect() as conn:
        assert [r["title"] for r in conn.execute("SELECT title FROM conversations")] == ["kept"]


@pytest.mark.no_eva_db
def test_savepoint_keeps_the_transaction_usable(pg_app):
    with db.connect(write=True) as conn:
        conn.execute("INSERT INTO handoff_tickets (conversation_id, reason, summary, urgency, ref) "
                     "VALUES (?, 'r', 's', 'low', 'A1')", (conn.insert_returning_id(
                         "INSERT INTO conversations (title) VALUES ('synthetic')"),))
        with pytest.raises(db.IntegrityError) as caught:
            with conn.savepoint():
                conn.execute("INSERT INTO handoff_tickets (conversation_id, reason, summary, urgency, ref) "
                             "VALUES (1, 'r', 's', 'low', 'A1')")
        assert caught.value.constraint == "idx_ticket_ref"
        assert conn.execute("SELECT COUNT(*) FROM handoff_tickets").fetchone()[0] == 1
        conn.lock(dbcore.K_SEED)
        assert conn.execute("SELECT COUNT(*) FROM pg_locks WHERE locktype = 'advisory' AND classid = ? "
                            "AND objid = ? AND pid = pg_backend_pid()", (dbcore.EVA_CLASSID, dbcore.K_SEED)
                            ).fetchone()[0] == 1


@pytest.mark.no_eva_db
def test_percent_and_named_placeholders(pg_app):
    with db.connect() as conn:
        assert conn.execute("SELECT '100%' AS p, ? AS q", ("x",)).fetchone()["p"] == "100%"
        assert conn.execute("SELECT '50%' AS p").fetchone()[0] == "50%"
        assert conn.execute("SELECT :a::text AS a", {"a": "x"}).fetchone()[0] == "x"


@pytest.mark.no_eva_db
def test_statement_timeout_is_busy(pg_app, monkeypatch):
    monkeypatch.setattr(config, "DB_STATEMENT_TIMEOUT_MS", 100)
    dbcore.close_all()
    with pytest.raises(db.OperationalError, match="database is locked: statement timeout"):
        with db.connect() as conn:
            conn.execute("SELECT pg_sleep(2)")


@pytest.mark.no_eva_db
def test_pool_exhausted_is_busy(pg_app, monkeypatch):
    monkeypatch.setattr(config, "DB_POOL_MAX", 1)
    dbcore.close_all()
    with db.connect():
        with pytest.raises(db.OperationalError, match="no free connection"):
            with db.connect():
                pass


@pytest.mark.no_eva_db
def test_checkpoint_is_a_no_op(pg_app):
    assert dbcore.backend().checkpoint() is True


@pytest.mark.no_eva_db
def test_schema_version(pg_app):
    db.init_db()  # no migrator URL: only the version check, which passes on the migrated clone
    assert db.schema_version() == 39


def test_sqlite_conn_has_the_same_members(monkeypatch):
    """The SQLite Conn matches the protocol: savepoint() rolls back only its own part, lock() is a no-op."""
    monkeypatch.setattr(config, "DATABASE_URL", "")  # SQLite in a postgres run too (fresh_db pins DB_PATH to tmp)
    db.init_db()
    with db.connect(write=True) as conn:
        assert conn.dialect == "sqlite"
        conn.lock(dbcore.K_SEED)
        cid = conn.insert_returning_id("INSERT INTO conversations (title) VALUES ('kept')")
        conn.execute("INSERT INTO handoff_tickets (conversation_id, reason, summary, urgency, ref) "
                      "VALUES (?, 'r', 's', 'low', 'A1')", (cid,))
        with pytest.raises(db.IntegrityError) as caught:
            with conn.savepoint():
                conn.execute("INSERT INTO conversations (title) VALUES ('rolled back')")
                conn.execute("INSERT INTO handoff_tickets (conversation_id, reason, summary, urgency, ref) "
                              "VALUES (?, 'r', 's', 'low', 'A1')", (cid,))
        assert caught.value.constraint == "idx_ticket_ref"
    with db.connect() as conn:
        titles = [r["title"] for r in conn.execute("SELECT title FROM conversations")]
    assert "kept" in titles and "rolled back" not in titles
