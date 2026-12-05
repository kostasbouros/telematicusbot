import re
from pathlib import Path

import db


def _tables():
    with db.connect() as conn:
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def test_schema_and_migrations():
    assert {"conversations", "messages", "handoff_tickets", "ratings", "feedback", "lessons"} <= _tables()
    assert not {"customers", "orders"} & _tables()
    with db.connect() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    for number, migration in enumerate(db.MIGRATIONS, start=1):
        assert f"PRAGMA user_version = {number};" in migration
    db.init_db()  # idempotent


def test_json_round_trip_with_tool_blocks():
    cid = db.create_conversation("t")
    turn = [
        {"role": "user", "content": "quote?"},
        {"role": "assistant", "content": [{"type": "tool_use", "id": "x", "name": "escalate_to_human", "input": {"urgency": "high"}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "x", "content": "{\"request_number\": \"REQ-1\"}", "is_error": False}]},
        {"role": "assistant", "content": [{"type": "text", "text": "Αίτημα REQ-1 ✓"}]},
    ]
    db.append_messages(cid, turn)
    assert [{"role": m["role"], "content": m["content"]} for m in db.load_messages(cid)] == turn


def test_append_is_atomic():
    cid = db.create_conversation("t")
    bad = [{"role": "user", "content": "ok"}, {"role": "system", "content": "violates CHECK"}]
    try:
        db.append_messages(cid, bad)
    except Exception:
        pass
    assert db.load_messages(cid) == []


def test_cascade_delete_keeps_lessons():
    cid = db.create_conversation("t")
    message_id = db.append_messages(cid, [{"role": "assistant", "content": "hi"}], model="m")
    db.create_ticket(cid, "escalation", {"reason": "r", "summary": "s", "urgency": "low"})
    db.save_rating(cid, 1, "great")
    db.save_feedback(message_id, cid, "q", "hi", "m", -1, "wrong")
    lesson_id = db.approve_feedback(db.list_feedback("new")[0]["id"], "Do better.")
    db.delete_conversation(cid)
    with db.connect() as conn:
        for query in ("SELECT COUNT(*) FROM messages", "SELECT COUNT(*) FROM handoff_tickets",
                      "SELECT COUNT(*) FROM ratings", "SELECT COUNT(*) FROM feedback"):
            assert conn.execute(query).fetchone()[0] == 0
    assert db.active_lessons() == [{"id": lesson_id, "text": "Do better."}]


def test_migration_from_version_1(tmp_path, monkeypatch):
    import config
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "old.db"))
    with db.connect() as conn:
        conn.executescript(db.MIGRATIONS[0])
    with db.connect(write=True) as conn:
        conn.execute("INSERT INTO conversations (title) VALUES (?)", ("from v1",))
    db.init_db()
    assert db.list_conversations()[0]["title"] == "from v1"
    assert db.get_conversation(1)["lesson_ids"] == []


def test_migration_3_from_version_2_drops_demo_tables_keeps_tickets(tmp_path, monkeypatch):
    import config
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "v2.db"))
    with db.connect() as conn:
        conn.executescript(db.MIGRATIONS[0])
        conn.executescript(db.MIGRATIONS[1])
    with db.connect(write=True) as conn:
        conn.execute("INSERT INTO customers (id, name, email) VALUES (?, ?, ?)", ("C1", "n", "e"))
        conn.execute("INSERT INTO orders (id, customer_id, kind, status, updated) VALUES (?, ?, ?, ?, ?)",
                     ("O1", "C1", "k", "s", "u"))
        cid = conn.execute("INSERT INTO conversations (title) VALUES (?)", ("from v2",)).lastrowid
        conn.execute("INSERT INTO handoff_tickets (conversation_id, reason, summary, urgency) VALUES (?, ?, ?, ?)",
                     (cid, "old", "old ticket", "low"))
    db.init_db()
    assert not {"customers", "orders"} & _tables()
    old = db.list_tickets(cid)[0]
    assert (old["summary"], old["kind"], old["plate"]) == ("old ticket", "escalation", None)
    new = db.create_ticket(cid, "request", {"request_type": "battery", "plate": "[PLATE]", "language": "el"})
    assert db.list_tickets(cid)[0]["id"] == new and db.list_tickets(cid)[0]["request_type"] == "battery"


def test_feedback_upsert_and_lessons_by_ids():
    cid = db.create_conversation("t", lesson_ids=[2, 1])
    mid = db.append_messages(cid, [{"role": "assistant", "content": "a"}])
    db.save_feedback(mid, cid, "q", "a", "m", 1)
    db.save_feedback(mid, cid, "q", "a", "m", -1, "actually wrong")
    assert [(f["value"], f["comment"]) for f in db.list_feedback("new")] == [(-1, "actually wrong")]
    fid = db.list_feedback("new")[0]["id"]
    first = db.approve_feedback(fid, "one")
    second = db.approve_feedback(fid, "two")
    assert db.get_conversation(cid)["lesson_ids"] == [2, 1]
    assert db.lessons_by_ids([second, first]) == ["two", "one"]


def test_parameterized_queries_resist_injection():
    evil = "x'); DROP TABLE messages; --"
    cid = db.create_conversation(evil)
    assert db.get_conversation(cid)["title"] == evil
    assert "messages" in _tables()
    tid = db.create_ticket(cid, "request", {"summary": evil, "plate": "'; DELETE FROM handoff_tickets; --"})
    assert db.list_tickets(cid)[0]["id"] == tid and db.list_tickets(cid)[0]["summary"] == evil
    assert "handoff_tickets" in _tables()


def test_no_string_built_sql_in_db_module():
    source = Path(db.__file__).read_text(encoding="utf-8")
    assert not re.search(r"execute\w*\(\s*f[\"']", source)
    assert ".format(" not in source


def test_ratings_outcomes_and_purge():
    cid = db.create_conversation("t")
    db.save_rating(cid, 1)
    db.save_rating(cid, -1)  # upsert: one rating per conversation
    db.end_conversation(cid, "resolved")
    db.create_conversation("open one")
    assert db.outcome_stats() == {"resolved": 1, "open": 1}
    with db.connect(write=True) as conn:
        conn.execute("UPDATE conversations SET created_at = datetime('now', '-100 days') WHERE id = ?", (cid,))
    assert db.purge_older_than(90) == 1
    assert db.get_conversation(cid) is None
