"""Operator feedback on the staff pages: notices after actions, the Settings confirm step, wording, UTC, week labels."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

from streamlit.testing.v1 import AppTest

import config
import db
import kpi
import lesson_policy
import staff_analytics
from tests.support import raw
from tests.support.grids import pick

PAGES = Path(__file__).parent.parent / "pages"
ADMIN, LESSONS, REVIEW, AUDIT = (str(PAGES / f"{n}.py") for n in ("admin", "lessons", "review", "audit"))


def _open(path, sign_in, email="ana@example.com", role="editor"):
    sign_in(email, role)
    at = AppTest.from_file(path).run(timeout=30)
    assert not at.exception
    return at


def _categories(at):
    return next(b for b in at.button if b.label == "Add category")  # the form lives in the Categories tab


def test_blank_category_name_is_refused_with_a_message(sign_in):
    at = _open(ADMIN, sign_in)
    before = db.list_categories()[0]
    name = next(t for t in at.text_input if t.label == "Name")
    name.set_value("   ")
    next(b for b in at.button if b.label == "Save" and b.key and b.key.startswith("FormSubmitter:category_")).click()
    at.run(timeout=30)
    assert any(e.value == "Name is required." for e in at.error)
    assert db.list_categories()[0]["name"] == before["name"]


def test_category_actions_say_what_happened(sign_in):
    at = _open(ADMIN, sign_in)
    next(t for t in at.text_input if t.label.startswith("New category")).set_value("Pricing notes")
    _categories(at).click()
    at.run(timeout=30)
    assert any("Category “Pricing notes” added." in s.value for s in at.success)
    assert "staff_notices" not in at.session_state or not at.session_state["staff_notices"]  # shown once


def test_settings_confirm_step_sits_under_the_changed_row_and_hides_its_review_button(sign_in, monkeypatch):
    sign_in("boss@example.com", "viewer")
    monkeypatch.setattr(config, "STAFF_ADMINS", {"boss@example.com"})
    at = AppTest.from_file(ADMIN).run(timeout=30)
    at.segmented_control(key="admin_section").set_value("Settings").run(timeout=30)
    at.text_input(key="set_MAX_TOOL_ROUNDS").set_value("7").run(timeout=30)
    next(b for b in at.button if b.label == "Review change").click().run(timeout=30)
    group = next(e for e in at.expander if e.label.startswith("Models & replies") or any(
        t.key == "set_MAX_TOOL_ROUNDS" for t in e.text_input))
    assert any(t.key == "conf_reason" for t in group.text_input)  # inside the group, next to the row
    assert not [b for b in at.button if b.label == "Review change"]  # one pending change at a time
    next(b for b in at.button if b.label == "Cancel").click().run(timeout=30)
    assert not any(t.key == "conf_reason" for t in at.text_input)


def test_lessons_actions_report_success(sign_in):
    lesson_id = lesson_policy.propose("Ask for the plate first.", "author@example.com")
    at = _open(LESSONS, sign_in, email="approver@example.com")
    at.selectbox(key=f"case_{lesson_id}").select(lesson_policy.case_ids()[0]).run(timeout=30)
    next(b for b in at.button if b.key == f"link_{lesson_id}").click().run(timeout=30)
    assert any("Linked case" in s.value for s in at.success)
    next(b for b in at.button if b.key == f"approve_{lesson_id}").click().run(timeout=30)
    assert any(f"L{lesson_id} approved" in s.value for s in at.success)
    next(b for b in at.button if b.key == f"activate_{lesson_id}").click().run(timeout=30)
    assert any("is active" in s.value for s in at.success)


def test_analytics_today_is_the_utc_date(monkeypatch):
    instant = datetime(2026, 12, 8, 23, 30, tzinfo=timezone.utc)  # already 9 Dec in Athens, still 8 Dec in UTC

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz) if tz else instant.astimezone().replace(tzinfo=None)

    monkeypatch.setattr(staff_analytics, "datetime", Clock)
    assert staff_analytics._today().isoformat() == "2026-12-08"


def test_review_week_options_are_labelled_and_an_empty_week_points_to_one_with_data(sign_in):
    this = kpi.week_of(datetime.now(timezone.utc))
    cid = db.create_conversation("busy")
    db.append_messages(cid, [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}])
    at = _open(REVIEW, sign_in)
    options = at.selectbox(key="review_week").options
    assert "this week, in progress" in options[0] and "last week" in options[1]
    assert any(f"Conversations exist in {this}" in i.value for i in at.info)  # default is last week: empty


def test_audit_budget_lines_use_plain_period_names(sign_in, monkeypatch):
    monkeypatch.setattr(config, "DAILY_BUDGET_USD", 10.0)
    monkeypatch.setattr(config, "MONTHLY_BUDGET_USD", 100.0)
    at = _open(AUDIT, sign_in)
    text = " ".join(c.value for c in at.caption)
    assert "Today (" in text and "This month (" in text and "day:" not in text


def _review_form_for(sign_in, **conversation):
    """A chat in last week's sample (abandoned: a customer message, no outcome), opened in the review form."""
    cid = db.create_conversation("busy", **conversation)
    db.append_messages(cid, [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"},
                             {"role": "user", "content": "again"}, {"role": "assistant", "content": "ok"}])
    moved = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
    with raw.connect() as conn:  # test-only: put the chat in last week, the page's default
        conn.execute("UPDATE conversations SET created_at = ? WHERE id = ?", (moved, cid))
        conn.execute("UPDATE messages SET created_at = ? WHERE conversation_id = ?", (moved, cid))
    at = _open(REVIEW, sign_in)
    pick(at, "review.2", cid).run(timeout=30)
    assert not at.exception
    return at, cid


def test_review_links_are_pickers_with_instructions_not_typed_ids(sign_in):
    lesson = db.propose_lesson("Ask for the plate first.", "ana@example.com", 10)
    item = db.create_item(db.list_categories()[0]["id"], "Reset a password", "Body text")
    rev = db.list_revisions(item)[0]["id"]
    at, cid = _review_form_for(sign_in, lesson_ids=[lesson], content_revision_ids=[rev])
    key = f"{cid}_new"
    assert not any(n.label in ("Lesson id", "Content revision id") for n in at.number_input)
    case = at.selectbox(key=f"case_{key}")
    assert case.options[0] and lesson_policy.case_ids()[0] in case.options[0]
    lesson_box = at.selectbox(key=f"lesson_{key}")
    assert any("Ask for the plate first." in o for o in lesson_box.options)
    rev_box = at.selectbox(key=f"rev_{key}")
    assert any("Reset a password" in o for o in rev_box.options)
    assert any("Leave a link empty" in c.value for c in at.caption)


def test_review_saves_the_ids_behind_the_picked_names(sign_in):
    lesson = db.propose_lesson("Ask for the plate first.", "ana@example.com", 10)
    at, cid = _review_form_for(sign_in, lesson_ids=[lesson])
    key = f"{cid}_new"
    at.selectbox(key=f"tag_{key}").select("good").run(timeout=30)
    at.selectbox(key=f"lesson_{key}").select(lesson).run(timeout=30)
    at.selectbox(key=f"case_{key}").select(lesson_policy.case_ids()[0]).run(timeout=30)
    next(b for b in at.button if b.key == f"save_{key}").click().run(timeout=30)
    row = db.review_history(cid)[0]
    assert row["linked_lesson_id"] == lesson and row["linked_case_id"] == lesson_policy.case_ids()[0]
    assert row["linked_revision_id"] is None
