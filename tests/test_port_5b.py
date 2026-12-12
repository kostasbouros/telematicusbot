"""PostgreSQL prompt 5b: one regression test per behavioural difference found while porting content, lessons, evals,
reviews, feedback and scoring. Each runs on both backends (EVA_TEST_BACKEND) and must give the same answer on each."""
import pytest

import db

EDITOR, REVIEWER = "ed@example.com", "rev@example.com"


def _approved(category_id, title, expires_at=None, review_due=None):
    item = db.create_item(category_id, title, f"{title} body", actor=EDITOR)
    revision = db.list_revisions(item)[0]["id"]
    db.move_revision(revision, "submit")
    db.approve_revision(revision, REVIEWER, expires_at=expires_at, review_due=review_due)
    return revision


def test_list_feedback_groups_by_feedback_and_visitor_and_keeps_estimated_null_without_usage():
    """Postgres refuses c.client_ip under GROUP BY f.id alone, and has no MAX(boolean)."""
    cid = db.create_conversation(client_ip="203.0.113.7", user_agent="Mozilla/5.0 (synthetic)")
    with_usage = db.append_messages(cid, [{"role": "assistant", "content": "a"}])
    without = db.append_messages(cid, [{"role": "assistant", "content": "b"}])
    db.record_usage([{"conversation_id": cid, "message_id": with_usage, "provider": "anthropic", "model": "m",
                      "purpose": "reply", "input_tokens": 3, "output_tokens": 2, "cache_read_tokens": 0,
                      "cache_write_tokens": 0, "cost_usd": 0.5, "estimated": True}] * 2)
    db.save_feedback(with_usage, cid, "q1", "r1", "m", -1)
    db.save_feedback(without, cid, "q2", "r2", "m", 1)
    rows = db.list_feedback()
    assert [(r["message_id"], r["tokens"], r["cost_usd"], r["estimated"], r["client_ip"]) for r in rows] == [
        (without, None, None, None, "203.0.113.7"), (with_usage, 10, 1.0, 1, "203.0.113.7")]
    db.save_feedback(without, cid, "q2", "r2", "m", -1, "changed")  # re-rating updates the row and its time
    assert len(db.list_feedback()) == 2 and len(db.get_feedback(rows[0]["id"])["created_at"]) == 19


def test_accuracy_stats_counts_thumbs_up_without_a_boolean_sum():
    cid = db.create_conversation()
    for value in (1, 1, -1):
        mid = db.append_messages(cid, [{"role": "assistant", "content": "x"}])
        db.save_feedback(mid, cid, "q", "r", "claude-haiku-5-5", value)
    assert db.accuracy_stats() == [{"model": "claude-haiku-5-5", "ratings": 3, "up": 2, "accuracy": 2 / 3}]


@pytest.mark.parametrize("first, second", [("Ώρες λειτουργίας", "ΏΡΕΣ ΛΕΙΤΟΥΡΓΊΑΣ"), ("Hours", "HOURS"),
                                           ("Σίσυφος", "ΣΊΣΥΦΟΣ")])
def test_c1_category_names_clash_ignoring_case_greek_included(first, second):
    db.create_category(first)
    with pytest.raises(ValueError, match="already exists"):
        db.create_category(second)


def test_c1_rename_clashes_but_renaming_a_category_to_its_own_case_variant_is_allowed():
    hours = db.create_category("Hours")
    other = db.create_category("Ώρες")
    with pytest.raises(ValueError, match="already exists"):
        db.update_category(other, name="hours")
    db.update_category(hours, name="HOURS")
    assert "HOURS" in [c["name"] for c in db.list_categories()]
    assert db.create_category("ΩΡΕΣ")  # accents are not folded (O2: later)


def test_c2_a_date_only_due_or_expiry_reads_back_as_a_timestamp():
    category = db.create_category("C2")
    revision = _approved(category, "Dated", expires_at="2090-06-01", review_due="2089-01-31")
    row = next(r for r in db.list_revisions(db.list_items(category)[0]["id"]) if r["id"] == revision)
    assert (row["expires_at"], row["review_due"]) == ("2090-06-01 00:00:00", "2089-01-31 00:00:00")


def test_expiry_queue_orders_by_date_then_revision():
    category = db.create_category("Expiry")
    late = _approved(category, "Late", expires_at="2000-01-02 00:00:00")
    tie_a = _approved(category, "Tie A", expires_at="2000-01-01 00:00:00")
    tie_b = _approved(category, "Tie B", review_due="2000-01-01 00:00:00")
    queued = [r["revision_id"] for r in db.expiry_queue(now="2026-12-12 00:00:00") if r["category"] == "Expiry"]
    assert queued == [tie_a, tie_b, late]


def test_put_eval_result_overwrites_the_cached_result():
    db.put_eval_result("k", {"verdict": "fail"})
    db.put_eval_result("k", {"verdict": "pass"})
    assert db.get_eval_result("k") == {"verdict": "pass"}


def test_current_reviews_accepts_an_empty_list_and_a_double_correction_is_refused():
    cid = db.create_conversation()
    first = db.add_review({"conversation_id": cid, "week": "2026-W50", "sample_reason": "random",
                           "reviewer": REVIEWER, "tag": "good"})
    assert db.current_reviews([]) == []
    fix = {"conversation_id": cid, "week": "2026-W50", "sample_reason": "random", "reviewer": REVIEWER,
           "tag": "rating_noise", "supersedes": first}
    second = db.add_review(fix)
    with pytest.raises(ValueError, match="already corrected"):
        db.add_review(fix)
    assert [r["id"] for r in db.current_reviews([cid])] == [second]
    assert [r["current"] for r in db.review_history(cid)] == [False, True]


def test_score_spend_with_no_scores_is_int_zero():
    value = db.score_spend_since("2000-01-01")
    assert value == 0 and type(value) is int


def test_lesson_activation_sets_review_by_date_in_python(monkeypatch):
    monkeypatch.setattr(db.config, "LESSON_REVIEW_DAYS", 90)
    lesson = db.propose_lesson("Say the plate first.", EDITOR, 5)
    db.link_lesson_case(lesson, "golden-1")
    db.approve_lesson(lesson, REVIEWER)
    db.activate_lesson(lesson, REVIEWER, now="2026-12-12 10:00:00")
    row = next(x for x in db.list_lessons() if x["id"] == lesson)
    assert (row["activated_at"], row["expires_at"]) == ("2026-12-12 10:00:00", "2027-03-12 10:00:00")
