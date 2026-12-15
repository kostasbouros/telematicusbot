"""O5 operations: backup + restore test + health check. No model client is involved (no paid calls)."""
import json
import os
import sqlite3
from datetime import date, datetime, timedelta, timezone

import pytest

import config
import db
from tests.support import raw
import ops


# These read the SQLite backup file itself; the PostgreSQL dump, restore drill and health are in tests/test_ops_pg.py.
BACKUPS_ARE_SQLITE = pytest.mark.skipif(os.environ.get("EVA_TEST_BACKEND", "sqlite") == "postgres",
                                        reason="SQLite file backups (PostgreSQL: tests/test_ops_pg.py)")


def _out(capsys):
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


@BACKUPS_ARE_SQLITE
def test_backup_opens_passes_integrity_check_holds_a_known_row_and_prunes_old_files(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(config, "BACKUP_RETENTION_DAYS", 30)
    cid = db.create_conversation(title="known row")
    folder = tmp_path / "backups"
    folder.mkdir()
    old, kept = folder / "eva-2026-10-01.db", folder / "eva-2026-11-20.db"
    for f in (old, kept, folder / "notes.txt"):
        f.write_text("x")
    assert ops.backup(str(folder), today=date(2026, 12, 6)) == 0
    path = folder / "eva-2026-12-06.db"
    assert _out(capsys)["integrity"] == "ok"
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert conn.execute("SELECT title FROM conversations WHERE id = ?", (cid,)).fetchone() == ("known row",)
    finally:
        conn.close()
    assert not old.exists() and kept.exists() and (folder / "notes.txt").exists()  # only our dated files age out

    assert ops.restore_test(folder=str(folder)) == 0  # newest file
    report = _out(capsys)
    assert report["restore_test"] == str(path) and report["counts"]["conversations"] == 1


def test_restore_test_fails_on_a_file_that_is_not_a_database(tmp_path, capsys):
    bad = tmp_path / "eva-2026-12-06.db"
    bad.write_bytes(b"not sqlite" * 100)
    assert ops.restore_test(str(bad)) == 1
    assert ops.restore_test(folder=str(tmp_path / "missing")) == 1


@BACKUPS_ARE_SQLITE  # PostgreSQL health also needs a recent dump: tests/test_ops_pg.py covers it
def test_health_reports_db_write_and_a_stale_provider_without_model_calls(capsys, monkeypatch):
    now = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(config, "HEALTH_STALE_HOURS", 24.0)
    monkeypatch.setattr(config, "HEALTH_MIN_FREE_MB", 0)
    with raw.connect() as conn:  # test setup: usage rows as ChatBot would have logged them
        for created in ("2026-12-04 12:00:00.000", "2026-12-06 11:00:00.000"):
            conn.execute("INSERT INTO usage_log (created_at, provider, model, purpose, cost_usd, status) "
                         "VALUES (?, ?, ?, ?, ?, ?)", (created, "anthropic", "m", "reply", 0, "ok"))
        conn.execute("INSERT INTO usage_log (created_at, provider, model, purpose, cost_usd, status) "
                     "VALUES (?, ?, ?, ?, ?, ?)", ("2026-12-06 11:30:00.000", "anthropic", "m", "reply", 0, "error"))
    assert ops.health(now) == 0
    report = _out(capsys)
    assert report["db_write"] == "ok" and report["providers"]["anthropic"]["status"] == "ok"
    assert set(report["providers"]) == {"anthropic"}  # Gemini and Ollama are disabled in tests

    # 48 hours later the last success is stale (errors do not count as success).
    assert ops.health(now + timedelta(hours=48)) == 1
    report = _out(capsys)
    assert report["providers"]["anthropic"]["status"] == "stale" and report["healthy"] is False


@BACKUPS_ARE_SQLITE
def test_health_flags_low_disk_and_a_provider_never_seen(capsys, monkeypatch):
    monkeypatch.setattr(config, "HEALTH_MIN_FREE_MB", 10 ** 12)
    assert ops.health() == 1
    report = _out(capsys)
    assert report["disk"]["status"] == "low" and report["providers"]["anthropic"]["status"] == "never"


@BACKUPS_ARE_SQLITE
def test_cli_runs_against_the_test_database(tmp_path, capsys):
    assert ops.main(["backup", "--dir", str(tmp_path / "b")]) == 0
    assert ops.main(["restore-test", "--dir", str(tmp_path / "b")]) == 0
    assert os.path.dirname(config.DB_PATH) == str(tmp_path)  # never the real data/eva.db


@BACKUPS_ARE_SQLITE
def test_backup_is_named_by_the_utc_date_not_the_local_one(tmp_path, capsys, monkeypatch):
    # 22:30 UTC is already the next day in Athens (UTC+2): the file must carry the UTC date.
    late = datetime(2026, 12, 14, 22, 30, tzinfo=timezone.utc)
    monkeypatch.setattr(ops, "datetime", type("Late", (datetime,), {"now": staticmethod(lambda tz=None: late)}))
    folder = tmp_path / "backups"
    assert ops.backup(str(folder)) == 0
    assert [p.name for p in folder.glob("eva-*.db")] == ["eva-2026-12-14.db"]
