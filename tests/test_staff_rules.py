"""Staff pages back in line with CLAUDE.md: no SQL outside db.py, no module shadowed by a page, live inbox refresh
that never extends a session, bounded lists, and a knowledge preview that matches what a new chat receives."""
from tests.support.grids import grids
import re
import sys
import time
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import config
import db
import lesson_policy
from fakes import live_lesson
from tests.support import raw

ROOT = Path(__file__).parent.parent
PAGES = ROOT / "pages"


def _open(name, sign_in, role="editor", email="ana@example.com"):
    sign_in(email, role)
    at = AppTest.from_file(str(PAGES / f"{name}.py")).run(timeout=30)
    assert not at.exception, [e.value for e in at.exception]
    return at


def test_staff_pages_run_no_sql():
    sql = re.compile(r"\.execute\(|\bconnect\(|\b(SELECT|INSERT|UPDATE|DELETE) .+ (FROM|INTO|SET)\b")
    offenders = [f"{p.name}:{n}" for p in PAGES.glob("*.py")
                 for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if sql.search(line)]
    assert not offenders


def test_verified_customer_ids():
    a, b, c = (db.create_conversation(f"c{i}") for i in range(3))
    with raw.connect() as conn:
        conn.execute("UPDATE conversations SET verified_customer_id = ? WHERE id IN (?, ?)", ("cust-1", a, b))
    assert db.verified_customer_ids([a, b, c]) == {"cust-1"}
    assert db.verified_customer_ids([c]) == set() and db.verified_customer_ids([]) == set()


def test_no_page_file_shadows_a_root_module():
    roots = {p.stem for p in ROOT.glob("*.py")}
    assert not roots & {p.stem for p in PAGES.glob("*.py")}


def test_feedback_page_alone_as_viewer(sign_in):
    sys.modules.pop("lessons", None)  # nothing may import a module named after a page
    at = _open("feedback", sign_in, role="viewer")
    assert at.title[0].value == "Feedback review" and len(at.title) == 1  # the Lessons page did not run inside it


def test_staff_idle_is_read_only():
    assert db.staff_seen("ana@example.com", 30)
    with raw.connect() as conn:
        conn.execute("UPDATE staff_activity SET last_seen = ?", (raw.ago(minutes=40),))
    assert db.staff_idle("ana@example.com", 30) and db.staff_idle("ana@example.com", 30)  # still idle: nothing recorded
    assert not db.staff_idle("ana@example.com", 60)


def test_session_active_stops_for_removed_or_idle_staff(monkeypatch):
    import streamlit as st

    import staff
    monkeypatch.setattr(config, "STAFF_AUTH", "password")
    monkeypatch.setattr(config, "STAFF_EDITORS", {"ana@example.com"})
    monkeypatch.setattr(st, "session_state", {"staff_user": "ana@example.com", "staff_seen": time.time()})
    assert staff.session_active()
    st.session_state["staff_seen"] = time.time() - config.STAFF_IDLE_MINUTES * 60 - 1
    assert not staff.session_active()
    st.session_state["staff_seen"] = time.time()
    monkeypatch.setattr(config, "STAFF_EDITORS", set())
    assert not staff.session_active()


def test_inbox_renders_with_live_refresh(sign_in):
    cid = db.create_conversation("handoff")
    db.append_messages(cid, [{"role": "user", "content": "help"}, {"role": "assistant", "content": "ok"}])
    db.create_ticket(cid, "handoff", {"reason": "button", "summary": "s", "urgency": "high"})
    db.set_handoff_reason(cid, "customer_button")
    at = _open("inbox", sign_in)
    assert any("Updates every" in c.value for c in at.caption)
    assert any(m.value == "help" for m in at.markdown)  # the transcript fragment ran


def test_feedback_lists_are_bounded(sign_in):
    cid = db.create_conversation("t")
    for n in range(3):
        db.create_ticket(cid, "request", {"summary": f"s{n}"})
    assert [t["summary"] for t in db.list_tickets(limit=2)] == ["s2", "s1"] and db.count_tickets() == 3
    assert len(db.list_tickets()) == 3  # no limit by default (chat code and tests rely on it)


def test_admin_preview_shows_active_lessons(sign_in):
    live_lesson("When alerts stop, ask for the app version first.")
    at = _open("admin", sign_in)
    preview = next(e for e in at.expander if e.label.startswith("Preview what a new conversation receives"))
    assert any("ask for the app version first" in c.value for c in preview.code)


def test_lesson_policy_is_the_proposal_module():
    assert callable(lesson_policy.propose) and callable(lesson_policy.flags)


def _customer_with_ticket():
    cid = db.create_conversation("c", client_ip="203.0.113.7", user_agent="Mozilla/5.0 (Windows NT 10.0) Chrome/120")
    mid = db.append_messages(cid, [{"role": "user", "content": "q"}, {"role": "assistant", "content": "a"}])
    db.save_feedback(mid, cid, "q", "a", "claude-sonnet-5-5", -1)
    db.create_ticket(cid, "request", {"summary": "call me", "plate": "IKX1234", "contact_phone": "6912345678",
                                      "contact_name": "Nikos"})
    return cid


def _shown(at):
    texts = [c.value for c in at.caption] + [str(d.value.to_dict()) for d in grids(at)]
    return " ".join(texts)


def _ticket_with_tokens():
    cid = db.create_conversation("c")
    db.create_ticket(cid, "request", {"summary": "Customer [NAME_1] on [PLATE_1]", "reason": "[NAME_1] angry",
                                      "token_map": '{"[NAME_1]": "Maria Test", "[PLATE_1]": "ZZZ9876"}'})


def test_editors_read_ticket_text_with_real_values_and_viewers_keep_the_tokens(sign_in):
    _ticket_with_tokens()
    editor = _shown(_open("feedback", sign_in, role="editor"))
    assert "Customer Maria Test on ZZZ9876" in editor and "Maria Test angry" in editor and "[NAME_1]" not in editor
    viewer = _shown(_open("feedback", sign_in, role="viewer", email="vera@example.com"))
    assert "Customer [NAME_1] on [PLATE_1]" in viewer and "Maria Test" not in viewer and "ZZZ9876" not in viewer


def test_viewers_see_no_customer_contact_details_or_ip(sign_in):
    _customer_with_ticket()
    for page in ("feedback", "audit"):
        shown = _shown(_open(page, sign_in, role="viewer"))
        assert not any(v in shown for v in ("IKX1234", "6912345678", "Nikos", "203.0.113.7")), page
        assert "hidden (editors only)" in shown, page


def test_editors_still_see_customer_contact_details_and_ip(sign_in):
    _customer_with_ticket()
    shown = _shown(_open("feedback", sign_in))
    assert all(v in shown for v in ("IKX1234", "6912345678", "Nikos", "203.0.113.7"))
    assert "203.0.113.7" in _shown(_open("audit", sign_in))


def test_a_transcript_of_a_chat_that_is_gone_says_so_instead_of_crashing():
    """The Inbox's live transcript refreshes by itself: a chat the retention purge removed (or a stale selection) made
    db.get_conversation return None and the page died with "'NoneType' object has no attribute 'get'"."""
    def page():
        import staff
        staff.transcript(None)

    at = AppTest.from_function(page).run(timeout=30)
    assert not at.exception
    assert [i.value for i in at.info] == ["This chat is no longer available: it may have been deleted or purged. Click Refresh."]


@pytest.mark.staff_identity_enforced
def test_a_button_callback_runs_as_the_signed_in_editor(monkeypatch):
    """A Streamlit on_click callback runs BEFORE the page script, so require_staff() has not bound the signed-in person
    yet and a staff API call failed with "staff data API is not configured" (the Feedback page's Reviewed button).
    run_signed_in re-checks the person and binds them for that one call only."""
    import streamlit as st

    import staff
    import store
    monkeypatch.setattr(config, "STAFF_AUTH", "password")
    monkeypatch.setattr(config, "STAFF_EDITORS", {"ana@example.com"})
    monkeypatch.setattr(config, "STAFF_ADMINS", set())
    monkeypatch.setattr(st, "session_state", {"staff_user": "ana@example.com", "staff_seen": time.time()})
    store.client.clear_staff()  # the state a callback starts in
    seen = []
    assert staff.run_signed_in(lambda *a: seen.append((store.client.staff_identity(), a)) or "done", 7) == "done"
    assert seen == [(("ana@example.com", "editor"), (7,))]
    assert store.client.staff_identity() is None  # bound for the one call only

    st.session_state["staff_seen"] = time.time() - config.STAFF_IDLE_MINUTES * 60 - 1  # idle: nothing runs
    assert staff.run_signed_in(lambda *a: seen.append("ran")) is None and seen[-1] != "ran"
    st.session_state["staff_seen"] = time.time()
    monkeypatch.setattr(config, "STAFF_EDITORS", set())  # removed from the allowlist: nothing runs
    assert staff.run_signed_in(lambda *a: seen.append("ran")) is None and seen[-1] != "ran"


def test_a_fragment_refresh_that_passes_session_active_keeps_the_person_bound_for_its_data_call(monkeypatch):
    """st.fragment auto-refreshes skip require_staff, so session_active() is the only place that can bind the signed-in
    person before the fragment's own staff API call (the Inbox queue)."""
    import streamlit as st

    import staff
    import store
    monkeypatch.setattr(config, "STAFF_AUTH", "password")
    monkeypatch.setattr(config, "STAFF_EDITORS", {"ana@example.com"})
    monkeypatch.setattr(st, "session_state", {"staff_user": "ana@example.com", "staff_seen": time.time()})
    store.client.clear_staff()
    assert staff.session_active()
    assert store.client.staff_identity() == ("ana@example.com", "editor")
    store.client.clear_staff()


def test_a_fragment_refresh_that_fails_session_active_binds_nobody(monkeypatch):
    import streamlit as st

    import staff
    import store
    monkeypatch.setattr(config, "STAFF_AUTH", "password")
    monkeypatch.setattr(config, "STAFF_EDITORS", set())  # removed from the allowlist
    monkeypatch.setattr(st, "session_state", {"staff_user": "ana@example.com", "staff_seen": time.time()})
    store.client.clear_staff()
    assert not staff.session_active()
    assert store.client.staff_identity() is None


def test_session_active_for_oidc_also_leaves_the_person_bound(sign_in):
    import staff
    import store
    sign_in("ana@example.com", "editor")
    db.staff_seen("ana@example.com", 30)
    store.client.clear_staff()
    assert staff.session_active()
    assert store.client.staff_identity() == ("ana@example.com", "editor")
    store.client.clear_staff()
