"""db.export_datasets: the rows an editor's export gets, the window, the cap and the audit row."""
import pytest

import db
from tests.support import raw


def _usage_at(created_at, model="haiku"):
    """A usage_log row written at an exact time (the owner connection may backdate; the app cannot)."""
    with raw.connect() as conn:
        conn.execute("INSERT INTO usage_log (created_at, provider, model, purpose) VALUES (?, 'anthropic', ?, 'reply')",
                     (created_at, model))


def _export(datasets, start="2026-12-01 00:00:00", end="2026-12-02 00:00:00", **kw):
    return db.export_datasets(datasets, start, end, "ana@example.com", "csv", **kw)


def _models(result):
    return [r["model"] for r in result["Usage"]]


def test_window_includes_from_and_excludes_to():
    _usage_at("2026-11-30 23:59:59", "before")
    _usage_at("2026-12-01 00:00:00", "at-from")
    _usage_at("2026-12-01 23:59:59", "last-second")
    _usage_at("2026-12-02 00:00:00", "at-to")
    assert _models(_export(["statistics"])) == ["at-from", "last-second"]


def test_conversations_dataset_never_carries_hashes_or_internal_ids():
    cid = db.create_conversation("t", resume_hash="r" * 64)
    db.append_messages(cid, [{"role": "user", "content": "hi"}])
    result = db.export_datasets(["conversations"], "2000-01-01 00:00:00", "2100-01-01 00:00:00", "ana@example.com", "csv")
    assert set(result) == {"Conversations", "Messages", "Tickets", "Tool calls", "Errors"}
    columns = {c for rows in result.values() for row in rows for c in row}
    assert not columns & {"resume_hash", "device_hash", "verified_customer_id", "content_json", "idempotency_key",
                          "args_hash"}
    assert result["Conversations"][0]["id"] == cid


def test_messages_are_readable_text_and_thinking_is_left_out():
    cid = db.create_conversation("t")
    db.append_messages(cid, [{"role": "user", "content": "hello there"},
                             {"role": "assistant", "content": [{"type": "thinking", "thinking": "secret", "signature": "s"},
                                                               {"type": "text", "text": "Hi!"}]}])
    rows = db.export_datasets(["conversations"], "2000-01-01 00:00:00", "2100-01-01 00:00:00", "a@x.gr", "csv")["Messages"]
    assert [r["text"] for r in rows] == ["hello there", "Hi!"]
    assert "secret" not in str(rows)


def test_editors_get_real_ticket_details_and_the_token_map_to_resolve_text():
    cid = db.create_conversation("t")
    db.create_ticket(cid, "request", {"summary": "call [PHONE_1]", "contact_phone": "+30 691 234 5678",
                                      "token_map": '{"[PHONE_1]": "+30 691 234 5678"}'})
    [ticket] = db.export_datasets(["conversations"], "2000-01-01 00:00:00", "2100-01-01 00:00:00", "a@x.gr", "csv")["Tickets"]
    assert ticket["contact_phone"] == "+30 691 234 5678" and ticket["summary"] == "call [PHONE_1]"
    assert ticket["token_map"]


def test_privacy_requests_are_their_own_sheet_not_in_tickets():
    cid = db.create_conversation("t")
    db.create_ticket(cid, "request", {"summary": "erase me", "request_type": "privacy_request"})
    result = db.export_datasets(["conversations", "feedback"], "2000-01-01 00:00:00", "2100-01-01 00:00:00",
                                "a@x.gr", "csv")
    assert [r["summary"] for r in result["Privacy requests"]] == ["erase me"]
    assert result["Tickets"] == []


def test_feedback_dataset_has_reply_feedback_and_chat_ratings():
    cid = db.create_conversation("t")
    mid = db.append_messages(cid, [{"role": "user", "content": "q"}, {"role": "assistant", "content": "a"}])
    db.save_feedback(mid, cid, "q", "a", "m", 1, "nice")
    db.save_rating(cid, -1, "meh")
    result = db.export_datasets(["feedback"], "2000-01-01 00:00:00", "2100-01-01 00:00:00", "a@x.gr", "csv")
    assert [r["comment"] for r in result["Reply feedback"]] == ["nice"]
    assert [r["comment"] for r in result["Chat ratings"]] == ["meh"]


def test_content_has_revisions_in_the_window_and_the_published_snapshot_whatever_the_window():
    db.init_db()
    result = db.export_datasets(["content"], "2000-01-01 00:00:00", "2000-01-02 00:00:00", "a@x.gr", "csv")
    assert set(result) == {"Revisions", "Published now"}
    assert result["Revisions"] == []  # nothing was saved in the year 2000
    assert result["Published now"], "the first-run knowledge is published"
    assert {"category", "title", "body"} <= set(result["Published now"][0])


def test_revisions_say_whether_they_are_published():
    result = db.export_datasets(["content"], "2000-01-01 00:00:00", "2100-01-01 00:00:00", "a@x.gr", "csv")
    flags = {r["published"] for r in result["Revisions"]}
    assert flags <= {0, 1} and 1 in flags


def test_over_the_row_cap_is_refused_and_not_audited():
    for second in range(3):
        _usage_at(f"2026-12-01 10:00:0{second}")
    with pytest.raises(ValueError, match="Usage.*narrow"):
        _export(["statistics"], limit=2)
    assert db.list_export_events() == []


def test_exactly_the_cap_is_allowed():
    for second in range(2):
        _usage_at(f"2026-12-01 10:00:0{second}")
    assert len(_export(["statistics"], limit=2)["Usage"]) == 2


def test_unknown_dataset_is_refused():
    with pytest.raises(ValueError, match="dataset"):
        _export(["secrets"])


def test_an_export_writes_one_audit_row_with_counts_and_no_data():
    _usage_at("2026-12-01 10:00:00")
    db.export_datasets(["statistics", "feedback"], "2026-12-01 00:00:00", "2026-12-02 00:00:00", "ana@example.com", "xlsx")
    [event] = db.list_export_events()
    assert event["actor"] == "ana@example.com" and event["format"] == "xlsx"
    assert event["datasets"] == "statistics,feedback"
    assert (event["window_start"], event["window_end"]) == ("2026-12-01 00:00:00", "2026-12-02 00:00:00")
    assert event["row_counts"] == {"Usage": 1, "Reply feedback": 0, "Chat ratings": 0, "Privacy requests": 0}
    assert "haiku" not in str(event)


def test_audit_rows_cannot_be_changed_or_deleted():
    _usage_at("2026-12-01 10:00:00")
    _export(["statistics"])
    for sql in ("UPDATE export_events SET actor = 'x'", "DELETE FROM export_events"):
        with pytest.raises(db.IntegrityError), raw.connect() as conn:
            conn.execute(sql)


def test_an_empty_dataset_list_is_refused():
    with pytest.raises(ValueError):
        _export([])


def test_the_window_must_be_in_order():
    with pytest.raises(ValueError):
        _export(["statistics"], start="2026-12-02 00:00:00", end="2026-12-01 00:00:00")
