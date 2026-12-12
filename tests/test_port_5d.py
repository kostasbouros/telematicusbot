"""PostgreSQL prompt 5d: one regression test per behavioural difference found while porting settings, translations,
DSAR export/erase, retention purge and the health hooks. Each runs on both backends (EVA_TEST_BACKEND)."""
import re

import pytest

import db
from tests.support import raw


def test_purge_cutoff_is_computed_in_python_and_keeps_newer_chats():
    """datetime('now', '-N days') became a UTC parameter: a chat one day inside the window stays."""
    old, recent = db.create_conversation("old"), db.create_conversation("recent")
    with raw.connect() as conn:
        conn.execute("UPDATE conversations SET created_at = ? WHERE id = ?", (raw.ago(days=91), old))
        conn.execute("UPDATE conversations SET created_at = ? WHERE id = ?", (raw.ago(days=89), recent))
    assert db.purge_older_than(90) == 1
    assert db.get_conversation(old) is None and db.get_conversation(recent)


def test_health_write_keeps_milliseconds():
    """strftime('%f') became a Python value; Postgres reads timestamptz(3) back in the same text format."""
    assert db.health_write()
    with db.connect() as conn:
        checked = conn.execute("SELECT checked_at FROM health_check WHERE id = 1").fetchone()[0]
    assert re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}", checked)


def test_export_and_erase_take_a_list_of_ids():
    """json_each(?) became = ANY(?) with a list; export order and erase counts are unchanged."""
    a, b = db.create_conversation("a"), db.create_conversation("b")
    db.append_messages(b, [{"role": "user", "content": "hi"}])
    assert [c["conversation"]["id"] for c in db.export_conversations([b, a])] == [a, b]
    counts = db.erase_conversations([b, b, a], actor="ana@example.com")
    assert counts["conversations"] == 2 and counts["messages"] == 1
    assert db.export_conversations([]) == db.export_conversations([999999])


def test_adding_an_existing_language_is_refused_by_the_insert():
    """The check-then-insert became INSERT ... ON CONFLICT DO NOTHING: same ValueError, no race."""
    db.add_ui_language("fr", "Français", "French", "ana@example.com")
    with pytest.raises(ValueError):
        db.add_ui_language("fr", "Français", "French", "ana@example.com")
    with pytest.raises(ValueError):
        db.add_ui_language("el", "Ελληνικά", "Greek", "ana@example.com")  # seeded by the migrations on both


def test_setting_updated_at_is_a_utc_second():
    db.set_setting("RETENTION_DAYS", "30", "90", "30", "ana@example.com", "test")
    with db.connect() as conn:
        updated = conn.execute("SELECT updated_at FROM settings_values WHERE name = 'RETENTION_DAYS'").fetchone()[0]
    assert re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", updated)
