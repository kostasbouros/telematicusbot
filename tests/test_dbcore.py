"""PostgreSQL prompt 3: the dbcore seam. Engine errors come out as db.* errors that staff.friendly_error still reads."""
import sqlite3

import pytest

import db
import staff
from dbcore import errors
from dbcore.sql import to_pyformat


def test_trigger_refusal_is_a_db_integrity_error_with_the_history_message():
    db.set_setting("MAX_TOOL_ROUNDS", "9", "5", "9", "boss@example.com", "x")
    with pytest.raises(db.IntegrityError, match="append-only") as caught, db.connect() as conn:
        conn.execute("DELETE FROM settings_revisions")
    assert not isinstance(caught.value, sqlite3.Error)
    assert staff.friendly_error(caught.value).startswith("History cannot be edited or deleted.")


def test_engine_errors_map_onto_db_classes_and_friendly_messages():
    locked = errors.from_sqlite(sqlite3.OperationalError("database is locked"))
    assert type(locked) is db.OperationalError
    assert staff.friendly_error(locked).startswith("The database is busy")
    other = errors.from_sqlite(sqlite3.DatabaseError("file is not a database: /secret/path"))
    assert type(other) is db.DBError and str(other) == "DatabaseError"  # the type only, never the engine text
    assert staff.friendly_error(db.IntegrityError("x")).startswith("The database refused this change (x)")


def test_a_ticket_ref_clash_is_recognised_by_constraint_name_and_drawn_again(monkeypatch):
    cid = db.create_conversation()
    refs = iter(["CLASH1", "CLASH1", "FRESH2"])
    monkeypatch.setattr(db, "_new_ref", lambda: next(refs))
    db.create_ticket(cid, "escalation", {})
    second = db.create_ticket(cid, "escalation", {})
    assert db.request_number(second) == "REQ-FRESH2"


@pytest.mark.parametrize("sql, expected", [
    ("SELECT a FROM t WHERE id = ? AND b = ?", "SELECT a FROM t WHERE id = %s AND b = %s"),
    ("VALUES (:conversation_id, :kind)", "VALUES (%(conversation_id)s, %(kind)s)"),
    ("SELECT x::date FROM t WHERE y LIKE '%a?' AND z = ?", "SELECT x::date FROM t WHERE y LIKE '%%a?' AND z = %s"),
    ("SELECT 5 % 2, \"col?\" FROM t -- why? :no\nWHERE a = :a", "SELECT 5 %% 2, \"col?\" FROM t -- why? :no\nWHERE a = %(a)s"),
    ("SELECT 'it''s ?' FROM t", "SELECT 'it''s ?' FROM t"),
])
def test_placeholders_translate_outside_quotes_and_comments(sql, expected):
    assert to_pyformat(sql) == expected
