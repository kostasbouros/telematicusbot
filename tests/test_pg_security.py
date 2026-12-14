"""PostgreSQL security (prompt 7; docs/postgres/DESIGN.md 4, 6.2, 9, risk R10): TLS for non-local connections and all
production connections, secrets only from the environment, and no DSN or customer text in exceptions or logs."""
import logging
import os

import pytest

import app_settings
import config
import db
import dbcore
from dbcore import pg_backend

POSTGRES = pytest.mark.skipif(os.environ.get("EVA_TEST_BACKEND", "sqlite") != "postgres", reason="PostgreSQL only")
GREEK = "ώρεσ λειτουργίασ"
SECRET_SETTINGS = ("DATABASE_URL", "DATABASE_MIGRATOR_URL", "DATABASE_BACKUP_URL", "DATABASE_ADMIN_URL")


def test_production_requires_verify_full_with_a_ca_file(monkeypatch):
    monkeypatch.setattr(config, "ENVIRONMENT", "production")
    monkeypatch.setattr(config, "DB_SSLMODE", "")
    monkeypatch.setattr(config, "DB_SSLROOTCERT", "")
    for url in ("postgresql://eva_app:pw@db.example/eva",
                "postgresql://eva_app:pw@db.example/eva?sslmode=require",
                "postgresql://eva_app:pw@db.example/eva?sslmode=verify-full",  # no CA file
                "postgresql://eva_app:pw@db.example/eva?sslmode=verify-ca&sslrootcert=/ca.pem"):
        with pytest.raises(db.OperationalError, match="verify-full with a CA file") as caught:
            pg_backend.check_tls(url)
        assert "pw" not in str(caught.value) and "db.example" not in str(caught.value)
    pg_backend.check_tls("postgresql://eva_app:pw@db.example/eva?sslmode=verify-full&sslrootcert=/ca.pem")
    monkeypatch.setattr(config, "DB_SSLMODE", "verify-full")  # config may supply both instead of the URL
    monkeypatch.setattr(config, "DB_SSLROOTCERT", "/ca.pem")
    pg_backend.check_tls("postgresql://eva_app:pw@db.example/eva")
    with pytest.raises(db.OperationalError, match="URL is invalid"):
        pg_backend.check_tls("postgresql://[bad host secret")


def test_nonproduction_allows_tls_bypass_only_for_local_connections(monkeypatch):
    monkeypatch.setattr(config, "ENVIRONMENT", "local")
    pg_backend.check_tls("postgresql://eva_app:pw@127.0.0.1/eva?sslmode=disable")
    pg_backend.check_tls("postgresql://eva_app:pw@localhost/eva?sslmode=disable")
    with pytest.raises(db.OperationalError, match="verify-full with a CA file"):
        pg_backend.check_tls("postgresql://eva_app:pw@db.example/eva?sslmode=disable")
    with pytest.raises(db.OperationalError, match="verify-full with a CA file"):
        pg_backend.check_tls("postgresql://eva_app:pw@db.example/eva?sslmode=verify-full")
    pg_backend.check_tls("postgresql://eva_app:pw@db.example/eva?sslmode=verify-full&sslrootcert=/ca.pem")
    with pytest.raises(db.OperationalError, match="verify-full with a CA file"):
        pg_backend.check_tls("postgresql://eva_app:pw@localhost,db.example/eva?sslmode=disable")
    with pytest.raises(db.OperationalError, match="verify-full with a CA file"):
        pg_backend.check_tls("postgresql://eva_app:pw@/eva?hostaddr=203.0.113.8&sslmode=disable")
    pg_backend.check_tls("postgresql://eva_app:pw@/eva?hostaddr=127.0.0.1&sslmode=disable")
    with pytest.raises(db.OperationalError, match="verify-full with a CA file"):
        pg_backend.check_tls("service=remote sslmode=disable")
    monkeypatch.setenv("PGHOST", "db.remote.example")  # no host in the URL: libpq would use this one
    with pytest.raises(db.OperationalError, match="verify-full with a CA file"):
        pg_backend.check_tls("postgresql://eva_app@/eva?sslmode=disable")
    monkeypatch.setenv("PGHOST", "127.0.0.1")
    pg_backend.check_tls("postgresql://eva_app@/eva?sslmode=disable")


def test_a_production_pool_is_never_opened_without_tls(monkeypatch):
    monkeypatch.setattr(config, "ENVIRONMENT", "production")
    monkeypatch.setattr(config, "DB_SSLMODE", "")
    monkeypatch.setattr(config, "DB_SSLROOTCERT", "")
    monkeypatch.setattr(config, "DATABASE_URL", "postgresql://eva_app:pw@127.0.0.1:1/eva")
    try:
        with pytest.raises(db.OperationalError, match="verify-full") as caught:
            db.health_write()
        assert "127.0.0.1" not in str(caught.value) and "pw" not in str(caught.value)
    finally:
        dbcore.close_all()


def test_every_database_url_is_a_locked_secret():
    for name in SECRET_SETTINGS:
        setting = app_settings.SETTINGS[name]
        assert setting.kind == "secret" and setting.lock, name
    assert app_settings.SETTINGS["ENVIRONMENT"].lock  # staff cannot switch the production check off from the page


@POSTGRES
def test_the_app_connects_as_eva_app_and_cannot_change_the_schema():
    with db.connect() as conn:
        assert conn.execute("SELECT current_user").fetchone()[0] == "eva_app"
    with pytest.raises(db.DBError, match="permission denied"):
        with db.connect(write=True) as conn:
            conn.execute("CREATE TABLE eva_probe (x integer)")
    with pytest.raises(db.DBError, match="permission denied"):
        with db.connect(write=True) as conn:
            conn.execute("DROP TABLE messages")


@POSTGRES
def test_the_backup_role_reads_and_cannot_write(pg_eva):
    import psycopg
    server, name = pg_eva
    with psycopg.connect(server.conninfo(name, "eva_backup"), autocommit=True, options="-c search_path=eva") as conn:
        assert conn.execute("SELECT count(*) FROM conversations").fetchone()[0] == 0
        for statement in ("INSERT INTO erasure_log (conversation_ids, row_counts) VALUES ('[]', '{}')",
                          "DELETE FROM conversations", "CREATE TABLE eva_probe (x integer)"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(statement)


@POSTGRES
def test_a_wrong_password_and_an_unreachable_host_leak_nothing(caplog, monkeypatch):
    from psycopg.conninfo import conninfo_to_dict, make_conninfo
    good = conninfo_to_dict(config.DATABASE_URL)
    caplog.set_level(logging.DEBUG)
    original = pg_backend.connect_kwargs
    monkeypatch.setattr(pg_backend, "connect_kwargs", lambda name="eva-app": {**original(name), "connect_timeout": 1})
    for broken in (make_conninfo(config.DATABASE_URL, password="wrong-password-xyz"),
                   make_conninfo(config.DATABASE_URL, host="203.0.113.9")):
        dbcore.close_all()
        monkeypatch.setattr(config, "DATABASE_URL", broken)
        with pytest.raises(db.DBError) as caught:
            db.health_write()
        text = str(caught.value) + repr(caught.value)
        for secret in ("wrong-password-xyz", "203.0.113.9", good["password"], good["dbname"]):
            assert secret not in text and secret not in caplog.text
    dbcore.close_all()


@POSTGRES
def test_a_constraint_violation_with_greek_text_leaks_nothing(caplog):
    caplog.set_level(logging.DEBUG)
    with pytest.raises(db.IntegrityError) as caught:
        with db.connect(write=True) as conn:
            for _ in range(2):
                conn.execute("INSERT INTO content_categories (name) VALUES (?)", (GREEK,))
    error = caught.value
    assert GREEK not in str(error) and GREEK not in repr(error) and GREEK not in caplog.text
    assert error.__cause__ is None and error.__suppress_context__  # psycopg's own text (with the DETAIL value) is cut off


@POSTGRES
def test_a_statement_timeout_leaks_nothing(monkeypatch, caplog):
    dbcore.close_all()
    monkeypatch.setattr(config, "DB_STATEMENT_TIMEOUT_MS", 50)
    with pytest.raises(db.OperationalError) as caught:
        with db.connect() as conn:
            conn.execute("SELECT pg_sleep(2)")
    assert str(caught.value).startswith("database is locked: statement timeout")
    assert config.DATABASE_URL not in caplog.text
    dbcore.close_all()


@POSTGRES
def test_the_backend_never_shows_its_url():
    assert config.DATABASE_URL not in repr(dbcore.backend()) and config.DATABASE_URL not in str(dbcore.backend_id())
