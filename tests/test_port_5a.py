"""PostgreSQL prompt 5a: one regression test per behavioural difference found while porting the chat domain.
Each runs on both backends (EVA_TEST_BACKEND) and must give the same answer on each."""
from datetime import datetime, timedelta, timezone

import db


def _usage(cid, cost, estimated=False, model="claude-haiku-5-5", message_id=None):
    return {"conversation_id": cid, "message_id": message_id, "provider": "anthropic", "model": model,
            "purpose": "reply", "input_tokens": 10, "output_tokens": 5, "cache_read_tokens": 0,
            "cache_write_tokens": 0, "cost_usd": cost, "estimated": estimated}


def _day(offset=0):
    """A UTC date, like created_at."""
    return (datetime.now(timezone.utc) + timedelta(days=offset)).date().isoformat()


def test_empty_sums_are_int_zero():
    """Postgres sums an empty double precision column to 0.0; the contract (spend_between.json) says int 0."""
    cid = db.create_conversation()
    for value in (db.spend_between("2000-01-01", "2000-01-02"), db.conversation_spend(cid)):
        assert value == 0 and type(value) is int


def test_admin_and_timeline_costs_without_usage_are_int_zero():
    cid = db.create_conversation(title="no usage")
    db.append_messages(cid, [{"role": "user", "content": "hi"}])
    row = next(r for r in db.admin_conversations(_day(-1), _day(1)) if r["id"] == cid)
    assert row["cost_usd"] == 0 and type(row["cost_usd"]) is int and row["models"] is None
    (message,) = db.message_timeline(cid)
    assert message["cost_usd"] == 0 and type(message["cost_usd"]) is int


def test_timeline_estimated_is_null_without_usage_and_0_or_1_with_it():
    """MAX(boolean) does not exist on Postgres; the CASE keeps SQLite's NULL / 0 / 1."""
    cid = db.create_conversation()
    plain = db.append_messages(cid, [{"role": "user", "content": "a"}])
    exact = db.append_messages(cid, [{"role": "assistant", "content": "b"}])
    guessed = db.append_messages(cid, [{"role": "assistant", "content": "c"}])
    db.record_usage([_usage(cid, 0.5, message_id=exact), _usage(cid, 0.25, estimated=True, message_id=guessed)])
    assert [m["estimated"] for m in db.message_timeline(cid)] == [None, 0, 1]
    assert plain


def test_usage_by_model_counts_estimated_booleans_and_includes_the_end_day():
    cid = db.create_conversation()
    db.record_usage([_usage(cid, 1.0, estimated=True), _usage(cid, 2.0), _usage(cid, 0.5, estimated=True,
                                                                               model="claude-sonnet-5-5")])
    rows = db.usage_by_model(_day(), _day())  # start == end: the whole day is in range
    assert [(r["model"], r["calls"], r["estimated_calls"], r["cost_usd"]) for r in rows] == [
        ("claude-haiku-5-5", 2, 1, 3.0), ("claude-sonnet-5-5", 1, 1, 0.5)]
    assert db.usage_by_model("2000-01-01", "2000-01-01") == []
    assert [r["day"] for r in db.usage_by_day(_day(), _day())] == [_day(), _day()]
    assert len(db.usage_rows(_day(), _day())) == 3


def test_list_tickets_default_limit_returns_every_ticket():
    """limit=-1 means "no limit" on SQLite; Postgres refuses LIMIT -1 and reads LIMIT NULL that way."""
    cid = db.create_conversation()
    for n in range(3):
        db.create_ticket(cid, "request", {"summary": f"s{n}"})
    assert len(db.list_tickets()) == 3
    assert len(db.list_tickets(limit=2)) == 2


def test_conversation_id_lists_accept_an_empty_list():
    cid = db.create_conversation()
    assert db.list_conversations(ids=[]) == []
    db.remember_device([], "device-1")
    assert db.device_conversations("device-1") == []
    db.remember_device([cid], "device-1")
    assert db.device_conversations("device-1") == [cid]
    assert [c["id"] for c in db.list_conversations(ids=[cid, 999_999])] == [cid]


def test_resumable_conversation_cutoff_is_computed_in_python(monkeypatch):
    cid = db.create_conversation(resume_hash="h1")
    assert db.resumable_conversation("h1", 30) == cid
    assert db.resumable_conversation("h1", 0.5) == cid  # fractional minutes, as SQLite's '-0.5 minutes' took them
    # Ten minutes from now, the chat has been idle for ten minutes.
    real = db._utcnow
    monkeypatch.setattr(db, "_utcnow", lambda minus=timedelta(): real(minus - timedelta(minutes=10)))
    assert db.resumable_conversation("h1", 5) is None
    assert db.resumable_conversation("h1", 15) == cid


def test_ratings_and_soft_delete_write_utc_seconds():
    cid = db.create_conversation()
    db.save_rating(cid, 1, "ok")
    db.save_rating(cid, -1, "changed")
    (rating,) = db.list_ratings()
    assert (rating["value"], rating["comment"]) == (-1, "changed") and len(rating["created_at"]) == 19
    db.delete_conversation(cid)
    db.end_conversation(cid, "solved")
    row = db.get_conversation(cid)
    assert len(row["deleted_at"]) == len(row["ended_at"]) == 19 and row["outcome"] == "solved"
