"""Erasure and retention (prompt 7; docs/postgres/DESIGN.md 8): an erased or purged chat is in no table and in no export,
whichever backend. Tables are enumerated from the database, so a table added later is checked without a code change."""
import json

import dbcore
import db
from tests.support import raw
from tests.test_db import MARKER, _customer_chat

PERSONAL = ("Μαρια Παπαδοπουλου", "Μαρία Παπαδοπούλου", "ΙΚΧ-1234", "6912345678", MARKER)


def _every_row(conn):
    """(table, row dict) for every row of every table of this database."""
    tables = [r[0] for r in conn.execute(dbcore.pick(
        conn, sqlite="SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'",
        postgres="SELECT tablename FROM pg_tables WHERE schemaname = current_schema()"))]
    assert {"messages", "usage_log", "tool_audit", "erasure_log", "handoff_tickets"} <= set(tables)
    for table in tables:
        for row in conn.execute(f"SELECT * FROM {table}").fetchall():  # a table name from the catalogue, no value
            yield table, dict(row)


def _assert_gone(cid):
    with raw.connect() as conn:
        for table, row in _every_row(conn):
            text = json.dumps(row, ensure_ascii=False, default=str)
            assert row.get("conversation_id") != cid, (table, "still points at the chat")
            assert row.get("source_conversation_id") != cid, (table, "lesson still points at the chat")
            assert not any(p in text for p in PERSONAL), (table, "still holds the customer's text")
    assert db.export_conversations([cid]) == []
    assert db.find_conversations(conversation_id=cid) == []
    assert db.find_conversations(contact="6912345678") == [] and db.find_conversations(contact="IKX-1234") == []


def test_an_erased_chat_is_in_no_table_and_not_in_an_export():
    cid = _customer_chat()
    assert db.export_conversations([cid])  # it is there before
    db.erase_conversations([cid], actor="ana@example.com")
    _assert_gone(cid)
    [log] = db.list_erasures()  # the audit row keeps counts and the actor, no text
    assert json.loads(log["conversation_ids"]) == [cid] and MARKER not in json.dumps(log)


def test_a_purged_chat_is_in_no_table_and_not_in_an_export():
    cid = _customer_chat()
    with raw.connect() as conn:
        conn.execute("UPDATE conversations SET created_at = ? WHERE id = ?", (raw.ago(days=120), cid))
    assert db.purge_older_than(90) == 1
    _assert_gone(cid)


def test_erasing_one_chat_leaves_the_other_whole():
    keep, gone = _customer_chat(phone="6999999999"), _customer_chat()
    db.erase_conversations([gone])
    assert [c["conversation"]["id"] for c in db.export_conversations([keep, gone])] == [keep]


def test_postgres_vacuums_the_erasure_tables_quickly():
    """DESIGN 8.1: deleted rows are reclaimed within minutes, not after 20% of the table has churned."""
    import pytest
    with db.connect() as conn:
        if conn.dialect != "postgres":
            pytest.skip("PostgreSQL storage parameters")
        rows = conn.execute("SELECT relname, reloptions FROM pg_class WHERE relnamespace = current_schema()::regnamespace "
                            "AND relname IN ('conversations', 'messages', 'handoff_tickets', 'feedback', 'ratings')").fetchall()
    assert len(rows) == 5
    for name, options in rows:
        assert "autovacuum_vacuum_scale_factor=0.02" in (options or []), name
