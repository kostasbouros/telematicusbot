"""ops.py on PostgreSQL (prompt 7; docs/postgres/DESIGN.md 8): pg_dump backup, restore drill, health, no leaks.

Runs only with EVA_TEST_BACKEND=postgres. pg_dump/pg_restore come from PG_TOOLS_PREFIX if set, else from PATH, else
from the test container (tools/test_all.sh: docker exec into eva-pg16-test)."""
import json
import os
import shutil
from datetime import date, datetime, timezone

import pytest

import config
import db
import ops
from tests.support import raw

CONTAINER = os.environ.get("EVA_PG_CONTAINER", "eva-pg16-test")
DOCKER_PREFIX = "docker exec -i -e PGHOST -e PGPORT -e PGUSER -e PGPASSWORD -e PGDATABASE " + CONTAINER
pytestmark = pytest.mark.skipif(os.environ.get("EVA_TEST_BACKEND", "sqlite") != "postgres", reason="PostgreSQL only")
GREEK = "ώρεσ λειτουργίασ"


def _out(capsys):
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


@pytest.fixture
def pg_ops(request, monkeypatch, tmp_path):
    """Backup and admin URLs for this test's database, and a way to run the PostgreSQL client tools."""
    from psycopg.conninfo import conninfo_to_dict
    server = request.getfixturevalue("pg_server")
    name = conninfo_to_dict(config.DATABASE_URL)["dbname"]
    monkeypatch.setattr(config, "DATABASE_BACKUP_URL", server.conninfo(name, "eva_backup"), raising=False)
    monkeypatch.setattr(config, "DATABASE_ADMIN_URL", server.conninfo(), raising=False)
    if os.environ.get("PG_TOOLS_PREFIX"):
        prefix, host = os.environ["PG_TOOLS_PREFIX"], os.environ.get("PG_TOOLS_HOST", "")
    elif shutil.which("pg_dump"):
        prefix, host = "", ""
    elif shutil.which("docker"):
        prefix, host = DOCKER_PREFIX, "127.0.0.1:5432"  # the port inside the container
    else:
        pytest.skip("no pg_dump: install postgresql-client or set PG_TOOLS_PREFIX")
    monkeypatch.setattr(config, "PG_TOOLS_PREFIX", prefix, raising=False)
    monkeypatch.setattr(config, "PG_TOOLS_HOST", host, raising=False)
    monkeypatch.setattr(config, "BACKUP_RETENTION_DAYS", 30)
    return server, name, tmp_path / "backups"


def _seed():
    return db.create_conversation(title=GREEK)


def test_backup_verifies_prunes_and_restore_test_matches_counts(pg_ops, capsys):
    server, name, folder = pg_ops
    cid = _seed()
    folder.mkdir()
    old, other = folder / "eva-2026-10-01.dump", folder / "notes.txt"
    for f in (old, other):
        f.write_text("x")
    (folder / "eva-2026-10-01.dump.counts.json").write_text("{}")
    assert ops.backup(str(folder), today=date(2026, 12, 6)) == 0
    report = _out(capsys)
    path = folder / "eva-2026-12-06.dump"
    assert report["integrity"] == "ok" and report["counts"]["conversations"] == 1 and path.stat().st_size > 0
    assert not old.exists() and not (folder / "eva-2026-10-01.dump.counts.json").exists() and other.exists()
    assert GREEK not in json.dumps(report)

    assert ops.restore_test(folder=str(folder)) == 0
    drill = _out(capsys)
    assert drill["integrity"] == "ok" and drill["mismatch"] == {} and drill["counts"]["conversations"] == 1
    assert drill["amcheck"].startswith("ok") and drill["elapsed_s"] >= 0 and cid
    with server.admin() as conn:  # the throw-away database is gone
        assert conn.execute("SELECT count(*) FROM pg_database WHERE datname LIKE 'eva_restore_%'").fetchone()[0] == 0


def test_restore_test_catches_a_truncated_dump_and_a_count_mismatch(pg_ops, capsys):
    server, name, folder = pg_ops
    _seed()
    assert ops.backup(str(folder), today=date(2026, 12, 6)) == 0
    capsys.readouterr()
    path = folder / "eva-2026-12-06.dump"
    counts = json.loads((folder / "eva-2026-12-06.dump.counts.json").read_text())
    counts["conversations"] += 1  # the sidecar says the source had one more row than the dump holds
    (folder / "eva-2026-12-06.dump.counts.json").write_text(json.dumps(counts))
    assert ops.restore_test(str(path)) == 1
    assert _out(capsys)["mismatch"] == {"conversations": [2, 1]}
    counts["conversations"] -= 1
    (folder / "eva-2026-12-06.dump.counts.json").write_text(json.dumps(counts))
    data = path.read_bytes()
    path.write_bytes(data[: len(data) // 2])
    assert ops.restore_test(str(path)) == 1
    assert _out(capsys)["integrity"] != "ok"
    with server.admin() as conn:
        assert conn.execute("SELECT count(*) FROM pg_database WHERE datname LIKE 'eva_restore_%'").fetchone()[0] == 0


def test_backup_failure_names_the_tool_and_leaks_nothing(pg_ops, capsys, monkeypatch, caplog):
    server, name, folder = pg_ops
    bad = server.conninfo(name, "eva_backup").replace(server.passwords["eva_backup"], "wrong-password-xyz")
    monkeypatch.setattr(config, "DATABASE_BACKUP_URL", bad)
    assert ops.backup(str(folder)) == 1
    out = capsys.readouterr().out
    assert "wrong-password-xyz" not in out and server.passwords["eva_backup"] not in out and "127.0.0.1" not in out
    assert "wrong-password-xyz" not in caplog.text


def test_restore_test_needs_the_admin_url(pg_ops, capsys, monkeypatch):
    _, _, folder = pg_ops
    assert ops.backup(str(folder), today=date(2026, 12, 6)) == 0
    capsys.readouterr()
    monkeypatch.setattr(config, "DATABASE_ADMIN_URL", "")
    assert ops.restore_test(str(folder / "eva-2026-12-06.dump")) == 1
    assert "DATABASE_ADMIN_URL is not set" in _out(capsys)["error"]


def test_health_reports_postgres_checks(pg_ops, capsys, monkeypatch):
    _, _, folder = pg_ops
    monkeypatch.setattr(config, "HEALTH_MIN_FREE_MB", 0)
    monkeypatch.setattr(config, "HEALTH_STALE_HOURS", 10 ** 6)
    with raw.connect() as conn:
        conn.execute("INSERT INTO usage_log (provider, model, purpose, cost_usd, status) VALUES (?, ?, ?, ?, ?)",
                     ("anthropic", "m", "reply", 0, "ok"))
    ops.health(folder=str(folder))
    report = _out(capsys)
    assert report["schema"]["status"] == "ok" and report["connections"]["status"] == "ok"
    assert report["last_backup"]["status"] == "stale" and report["healthy"] is False  # no dump yet
    assert report["replication"]["count"] == 0 and report["database_mb"] >= 0
    assert ops.backup(str(folder), today=datetime.now(timezone.utc).date()) == 0
    capsys.readouterr()
    assert ops.health(folder=str(folder)) == 0
    assert _out(capsys)["last_backup"]["status"] == "ok"


def test_health_flags_a_database_behind_the_code(pg_ops, capsys, monkeypatch):
    _, _, folder = pg_ops
    from dbcore import pg_migrations
    monkeypatch.setattr(pg_migrations, "code_version", lambda: 37)  # one ahead of the migrated database (36)
    monkeypatch.setattr(config, "HEALTH_MIN_FREE_MB", 0)
    assert ops.health(folder=str(folder)) == 1
    assert _out(capsys)["schema"] == {"version": 36, "code": 37, "status": "mismatch"}


def test_cli_backup_restore_health(pg_ops, capsys):
    _, _, folder = pg_ops
    assert ops.main(["backup", "--dir", str(folder)]) == 0
    assert ops.main(["restore-test", "--dir", str(folder)]) == 0
    assert datetime.now(timezone.utc).date().isoformat() in _out(capsys)["restore_test"]
