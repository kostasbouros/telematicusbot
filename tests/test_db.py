import json
import re
import sqlite3

import pytest
from pathlib import Path

import db
import dbcore
from fakes import live_lesson
from tests.support import raw


def _tables():
    with db.connect() as conn:
        return {r[0] for r in conn.execute(dbcore.pick(
            conn, sqlite="SELECT name FROM sqlite_master WHERE type = 'table'",
            postgres="SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()"))}


@pytest.mark.usefixtures("on_sqlite")  # SQLite's migration history: Postgres starts at baseline 28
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


@pytest.mark.usefixtures("on_sqlite")  # SQLite's migration history: Postgres starts at baseline 28
def test_init_db_concurrent_first_start(tmp_path, monkeypatch):
    import threading
    monkeypatch.setattr(db.config, "DB_PATH", str(tmp_path / "fresh.db"))
    barrier, errors = threading.Barrier(8), []

    def start():
        barrier.wait()
        try:
            db.init_db()
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=start) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    with db.connect() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)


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
    lesson_id = live_lesson("Do better.", feedback_id=db.list_feedback("new")[0]["id"])
    assert db.list_lessons()[0]["source_conversation_id"] == cid
    with raw.connect() as conn:  # retention purge is the only hard delete
        conn.execute("UPDATE conversations SET created_at = ? WHERE id = ?", (raw.ago(days=100), cid))
    db.purge_older_than(90)
    with db.connect() as conn:
        for query in ("SELECT COUNT(*) FROM messages", "SELECT COUNT(*) FROM handoff_tickets",
                      "SELECT COUNT(*) FROM ratings", "SELECT COUNT(*) FROM feedback"):
            assert conn.execute(query).fetchone()[0] == 0
    assert db.active_lessons() == [{"id": lesson_id, "text": "Do better."}]
    assert db.list_lessons()[0]["source_conversation_id"] is None  # SET NULL: the lesson outlives its source chat


@pytest.mark.usefixtures("on_sqlite")  # SQLite's migration history: Postgres starts at baseline 28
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


@pytest.mark.usefixtures("on_sqlite")  # SQLite's migration history: Postgres starts at baseline 28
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
    first = db.propose_lesson("one", "a@example.com", 1, feedback_id=fid)
    second = db.propose_lesson("two", "a@example.com", 1)
    assert db.get_feedback(fid)["status"] == "approved"  # handled: out of the review queue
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
    with raw.connect() as conn:
        conn.execute("UPDATE conversations SET created_at = ? WHERE id = ?", (raw.ago(days=100), cid))
    assert db.purge_older_than(90) == 1
    assert db.get_conversation(cid) is None


def _usage(cid, cost, model="claude-haiku-5-5"):
    return {"conversation_id": cid, "message_id": None, "provider": "anthropic", "model": model, "purpose": "reply",
            "input_tokens": 100, "output_tokens": 10, "cache_read_tokens": 0, "cache_write_tokens": 0,
            "cost_usd": cost, "estimated": False}


def test_soft_delete_hides_from_customer_but_not_from_staff():
    cid = db.create_conversation("mine")
    db.append_messages(cid, [{"role": "user", "content": "hi"}])
    db.delete_conversation(cid)
    assert db.list_conversations([cid]) == []
    today = db.admin_conversations("2000-01-01", "2999-12-31")
    assert today[0]["id"] == cid and today[0]["deleted_at"]
    assert len(db.message_timeline(cid)) == 1
    assert db.get_conversation(cid)["deleted_at"]  # S2: a soft delete is not erasure; the row stays until purge


def test_usage_summaries_and_purge_keeps_cost_history():
    a, b = db.create_conversation("a"), db.create_conversation("b")
    db.record_usage([_usage(a, 0.01), _usage(a, 0.02), _usage(b, 0.5, model="claude-sonnet-5-5")])
    by_model = {r["model"]: r for r in db.usage_by_model("2000-01-01", "2999-12-31")}
    assert by_model["claude-haiku-5-5"]["calls"] == 2
    assert by_model["claude-haiku-5-5"]["cost_usd"] == pytest.approx(0.03)
    assert sum(r["cost_usd"] for r in db.usage_by_day("2000-01-01", "2999-12-31")) == pytest.approx(0.53)
    assert re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}", db.usage_rows("2000-01-01", "2999-12-31")[0]["created_at"])

    with raw.connect() as conn:
        conn.execute("UPDATE conversations SET created_at = ? WHERE id = ?", (raw.ago(days=100), a))
    db.purge_older_than(90)
    rows = db.usage_rows("2000-01-01", "2999-12-31")
    assert len(rows) == 3 and [r["conversation_id"] for r in rows] == [None, None, b]


def test_list_feedback_joins_visitor_tokens_cost_and_reason():
    cid = db.create_conversation("t", client_ip="94.66.12.34", user_agent="Mozilla/5.0 Firefox/133.0")
    message_id = db.append_messages(cid, [{"role": "assistant", "content": "hi"}], model="claude-haiku-5-5")
    db.record_usage([_usage(cid, 0.002) | {"message_id": message_id, "reason": "Screen: simple → tier 1 needed."}])
    db.save_feedback(message_id, cid, "q", "hi", "claude-haiku-5-5", 1)
    old = db.create_conversation("before the audit columns")  # no IP, UA or usage rows
    db.save_feedback(db.append_messages(old, [{"role": "assistant", "content": "x"}]), old, "q", "x", None, -1)
    new, legacy = db.list_feedback()[1], db.list_feedback()[0]
    assert (new["client_ip"], new["user_agent"], new["tokens"], new["reason"]) == (
        "94.66.12.34", "Mozilla/5.0 Firefox/133.0", 110, "Screen: simple → tier 1 needed.")
    assert new["cost_usd"] == pytest.approx(0.002)
    assert (legacy["client_ip"], legacy["tokens"], legacy["reason"]) == (None, None, None)


# --- S2 (d): erasure ------------------------------------------------------------------------------------------
MARKER = "ERASE-ME-7f3a91"


def _customer_chat(phone="+30 691 234 5678"):
    cid = db.create_conversation(f"title {MARKER}")
    mid = db.append_messages(cid, [{"role": "user", "content": f"hi {MARKER}"},
                                   {"role": "assistant", "content": [{"type": "thinking", "thinking": "x",
                                                                       "signature": "s"},
                                                                      {"type": "text", "text": "Hello"}]}])
    db.create_ticket(cid, "request", {"summary": MARKER, "contact_phone": phone, "plate": "ΙΚΧ-1234",
                                      "contact_name": "Μαρία Παπαδοπούλου"})
    db.save_rating(cid, 1, MARKER)
    db.save_feedback(mid, cid, MARKER, "Hello", "m", 1)
    db.record_usage([_usage(cid, 0.25) | {"message_id": mid}])
    db.record_tool_call(cid, "create_support_request", "abc", "ok", "m")
    return cid


def test_find_conversations_by_id_or_ticket_contact():
    cid, other = _customer_chat(), _customer_chat(phone="6999999999")
    db.delete_conversation(cid)  # customer-deleted chats are still found
    assert db.find_conversations(conversation_id=cid) == [cid]
    assert db.find_conversations(contact="6912345678") == [cid]  # without +30 and spaces
    assert db.find_conversations(contact="0030 6999999999") == [other]  # stored without the prefix
    assert db.find_conversations(contact="ικχ 1234") == [other, cid]
    assert db.find_conversations(contact="IKX-1234") == [other, cid]  # C5: Latin look-alikes match a Greek plate
    assert db.find_conversations(contact="IKX/1234") == [other, cid]  # any punctuation, as for phones and names
    assert db.find_conversations(contact="ABG-1234") == []
    assert db.find_conversations(contact="μαρια παπαδοπουλου") == [other, cid]  # accents and case ignored
    assert db.find_conversations(contact="1234") == [] and db.find_conversations(contact=" ") == []


def test_export_is_readable_and_complete():
    cid = _customer_chat()
    [export] = db.export_conversations([cid])
    assert export["conversation"]["id"] == cid
    assert [m["text"] for m in export["messages"]] == [f"hi {MARKER}", "Hello"]  # thinking left out
    assert export["tickets"][0]["contact_phone"] == "+30 691 234 5678"
    assert export["ratings"][0]["comment"] == MARKER and export["feedback"][0]["question"] == MARKER


def test_erasure_removes_every_row_keeps_cost_and_truncates_the_wal(tmp_path):
    keep = _customer_chat(phone="6999999999")
    cid = _customer_chat()
    db.delete_conversation(cid)
    assert db.get_conversation(cid)  # soft-deleted: still there until erased
    cost_before = sum(r["cost_usd"] for r in db.usage_by_model("2000-01-01", "2999-12-31"))
    reader = sqlite3.connect(db.config.DB_PATH)  # an idle reader keeps the -wal file open, as Streamlit threads do
    reader.execute("SELECT 1").fetchone()
    try:
        counts = db.erase_conversations([cid], actor="ana@example.com")
        wal = Path(db.config.DB_PATH + "-wal")
        assert not wal.exists() or wal.stat().st_size == 0  # wal_checkpoint(TRUNCATE) ran
    finally:
        reader.close()
    assert counts == {"conversations": 1, "messages": 2, "handoff_tickets": 1, "ratings": 1, "feedback": 1}
    with db.connect() as conn:
        for table in ("messages", "handoff_tickets", "ratings", "feedback"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table} WHERE conversation_id = ?", (cid,)).fetchone()[0] == 0
        tables = [r[0] for r in conn.execute(dbcore.pick(  # Postgres: every table and index name of the schema
            conn, sqlite="SELECT sql FROM sqlite_master WHERE sql IS NOT NULL",
            postgres="SELECT relname FROM pg_class WHERE relnamespace = current_schema()::regnamespace"))]
    assert not any("fts" in t.lower() or "vec" in t.lower() for t in tables)  # no search index to purge as well
    assert db.get_conversation(cid) is None and db.get_conversation(keep)
    assert sum(r["cost_usd"] for r in db.usage_by_model("2000-01-01", "2999-12-31")) == cost_before
    assert [r["conversation_id"] for r in db.list_tool_calls()] == [keep, None]
    [log] = db.list_erasures()
    assert (log["actor"], json.loads(log["conversation_ids"])) == ("ana@example.com", [cid])
    assert MARKER not in log["row_counts"]
    db.erase_conversations([keep])
    raw = b"".join(p.read_bytes() for p in tmp_path.glob("eva.db*"))
    assert MARKER.encode() not in raw  # secure_delete: not left in free pages either


def test_purge_checkpoints_the_wal(monkeypatch):
    calls = []
    monkeypatch.setattr(db, "checkpoint", lambda: calls.append(1))
    assert db.purge_older_than(90) == 0 and calls == []
    cid = db.create_conversation("old")
    with raw.connect() as conn:
        conn.execute("UPDATE conversations SET created_at = ? WHERE id = ?", (raw.ago(days=100), cid))
    assert db.purge_older_than(90) == 1 and calls == [1]


@pytest.mark.usefixtures("on_sqlite")  # SQLite's migration history: Postgres starts at baseline 28
def test_migration_12_adds_trace_columns_once_and_leaves_old_usage_rows_unchanged(tmp_path, monkeypatch):
    """O1: ALTER TABLE ADD COLUMN only; user_version goes up by exactly one; running init_db again is a no-op."""
    import config
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "v11.db"))
    with db.connect() as conn:
        for migration in db.MIGRATIONS[:11]:
            conn.executescript(migration)
    with db.connect(write=True) as conn:
        conn.execute("INSERT INTO usage_log (provider, model, purpose, input_tokens, output_tokens, cache_read_tokens, "
                     "cache_write_tokens, cost_usd, estimated, reason) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     ("anthropic", "claude-haiku-5-5", "reply", 10, 2, 3, 4, 0.0012, 0, "old reason"))
    with db.connect() as conn:
        before = dict(conn.execute("SELECT * FROM usage_log").fetchone())
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 11
    for _ in range(2):  # idempotent: the second run applies nothing and raises nothing
        db.init_db()
        with db.connect() as conn:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)  # 12 and every later one
            after = dict(conn.execute("SELECT * FROM usage_log").fetchone())
        assert {k: after[k] for k in before} == before
        assert set(after) - set(before) == set(db.USAGE_FIELDS[12:])
        assert all(after[k] is None for k in db.USAGE_FIELDS[12:])
    with db.connect(write=True) as conn, pytest.raises(db.IntegrityError):
        conn.execute("INSERT INTO usage_log (provider, model, purpose, status) VALUES (?, ?, ?, ?)",
                     ("anthropic", "m", "reply", "weird"))


@pytest.mark.usefixtures("on_sqlite")  # SQLite's migration history: Postgres starts at baseline 28
def test_migration_14_adds_o3_tables_and_columns_without_touching_old_rows(tmp_path, monkeypatch):
    import config
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "v13.db"))
    with db.connect() as conn:
        for migration in db.MIGRATIONS[:13]:
            conn.executescript(migration)
    with db.connect(write=True) as conn:
        conn.execute("INSERT INTO usage_log (provider, model, purpose, cost_usd, status) VALUES (?, ?, ?, ?, ?)",
                     ("anthropic", "claude-haiku-5-5", "reply", 0.5, "ok"))
    with db.connect() as conn:
        before = dict(conn.execute("SELECT * FROM usage_log").fetchone())
    for _ in range(2):
        db.init_db()
        with db.connect() as conn:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)  # 14 and every later one
            after = dict(conn.execute("SELECT * FROM usage_log").fetchone())
        assert {k: after[k] for k in before} == before
        assert set(after) - set(before) == {"thinking_blocks", "visible_output_est", "thinking_tokens"}
    assert db.take_token("k", 1, 0, now=1.0) and not db.take_token("k", 1, 0, now=2.0)
    assert db.record_budget_alert("day:2026-12-06", "alert", 8.0, 10.0)
    assert not db.record_budget_alert("day:2026-12-06", "alert", 9.0, 10.0)  # once per period and level
    with pytest.raises(db.IntegrityError):
        db.record_budget_alert("day:2026-12-06", "weird", 1.0, 10.0)


@pytest.mark.usefixtures("on_sqlite")  # SQLite's migration history: Postgres starts at baseline 28
def test_new_requests_get_a_random_reference_and_old_ones_keep_their_number(tmp_path, monkeypatch, real_refs):
    """Audit F13: REQ numbers were the row id (REQ-1, REQ-2...): guessable and a count of requests. New tickets get a
    random 6-character reference without look-alike characters; tickets from before migration 28 keep their number,
    which customers were already told."""
    import config
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "v27.db"))
    with db.connect() as conn:
        for migration in db.MIGRATIONS[:27]:
            conn.executescript(migration)
    with db.connect(write=True) as conn:
        conn.execute("INSERT INTO conversations (title) VALUES ('old')")
        conn.execute("INSERT INTO handoff_tickets (conversation_id, reason, summary, urgency) VALUES (1, 'r', 's', 'medium')")
    db.init_db()
    cid = db.create_conversation("new")
    new = [db.create_ticket(cid, "request", {"summary": f"s{i}"}) for i in range(20)]
    refs = {t["id"]: t["ref"] for t in db.list_tickets()}
    assert refs[1] == "1"
    assert len({refs[i] for i in new}) == 20
    assert all(len(refs[i]) == 6 and set(refs[i]) <= set(db.REF_ALPHABET) for i in new)
    assert not set(db.REF_ALPHABET) & set("0O1IL")
    assert db.request_number(new[0]) == f"REQ-{refs[new[0]]}"


def test_a_reference_clash_draws_again_and_gives_up_after_five_draws(monkeypatch):
    # Value: protects=a new request still files when its random ref collides; fails_when=the IntegrityError retry
    # misses the ref clash or loops forever; why_new=no test forces a clash; seam=none; no_claim=real draw randomness
    cid = db.create_conversation("c")
    draws = iter(["AAAAAA", "AAAAAA", "BBBBBB"])
    monkeypatch.setattr(db, "_new_ref", lambda: next(draws))
    first = db.create_ticket(cid, "request", {"summary": "a"})
    second = db.create_ticket(cid, "request", {"summary": "b"})  # first draw clashes, the second is used
    assert (db.request_number(first), db.request_number(second)) == ("REQ-AAAAAA", "REQ-BBBBBB")
    calls = []
    monkeypatch.setattr(db, "_new_ref", lambda: calls.append(1) or "AAAAAA")
    with pytest.raises(db.IntegrityError):
        db.create_ticket(cid, "request", {"summary": "c"})
    assert len(calls) == 5 and len(db.list_tickets(cid)) == 2  # five draws, then the error; nothing half-written
    assert db.request_number(999) is None
