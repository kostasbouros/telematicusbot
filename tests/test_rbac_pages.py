"""Staff pages follow permissions, not tiers (docs/decisions/0001-db-driven-rbac.md, phase 2): a person opens a page with
its read permission and gets its action buttons with its write permission, whatever the tier of their role."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import config
import db
import i18n
import lesson_policy
import store

BOSS = "boss@example.com"
LESSONS = str(Path(__file__).parent.parent / "pages" / "lessons.py")


@pytest.fixture(autouse=True)
def empty_env_lists(monkeypatch):
    for name in ("STAFF_ADMINS", "STAFF_EDITORS", "STAFF_VIEWERS", "STAFF_TRANSLATORS", "STAFF_TRANSLATION_ADMINS"):
        monkeypatch.setattr(config, name, set())


def _person(email, tier, permissions):
    """A database user whose only role has the given tier and one template of exactly `permissions`."""
    db.rbac_create_user(BOSS, email)
    role = db.rbac_create_role(BOSS, f"{email} role", tier)
    template = db.rbac_create_template(BOSS, f"{email} template", permissions)
    db.rbac_set_role_templates(BOSS, role, [template])
    db.rbac_set_user_roles(BOSS, email, [role])


def _open(page, email, sign_in):
    sign_in(email, role=None)
    at = AppTest.from_file(page).run(timeout=30)
    assert not at.exception, [e.value for e in at.exception]
    return at


def _actions(at):
    return [b.key for b in at.button if b.key and b.key.startswith(("approve_", "reject_", "link_"))]


def test_lessons_open_with_the_read_permission_even_for_a_translator_tier_role(sign_in):
    lesson_id = lesson_policy.propose("Mention the mobile app when asked about alerts.", "author@example.com")
    _person("tr@example.com", "translator", ["lessons:read"])
    at = _open(LESSONS, "tr@example.com", sign_in)
    assert not at.error and any(f"L{lesson_id}" in m.value for m in at.markdown)
    assert _actions(at) == []  # read only


def test_lesson_actions_follow_the_write_permission_not_the_viewer_tier(sign_in):
    lesson_policy.propose("Mention the mobile app when asked about alerts.", "author@example.com")
    _person("writer@example.com", "viewer", ["lessons:read", "lessons:write"])
    assert _actions(_open(LESSONS, "writer@example.com", sign_in))  # a viewer tier, yet it may act


def test_lessons_refuse_a_person_without_the_read_permission(sign_in):
    lesson_policy.propose("Mention the mobile app when asked about alerts.", "author@example.com")
    _person("desk@example.com", "editor", ["inbox:read", "inbox:write"])  # an editor tier, but no lessons permission
    at = _open(LESSONS, "desk@example.com", sign_in)
    assert [e.value for e in at.error] == ["This account may not open this page."]
    assert not at.markdown or not any("L1" in m.value for m in at.markdown)


REVIEW = str(Path(__file__).parent.parent / "pages" / "review.py")


def test_review_with_only_review_read_shows_the_judge_scores_and_nothing_that_needs_audit(sign_in):
    _person("judge@example.com", "translator", ["review:read"])  # no audit:read: no week, sample or KPIs
    at = _open(REVIEW, "judge@example.com", sign_in)
    assert not at.error and [t.label for t in at.tabs] == ["Judge scores"]


def test_review_reads_a_conversation_without_inbox_or_lessons_permissions(sign_in):
    from tests.test_reviews import _conv  # the same sample the review tests build
    cid = _conv("en", 2, outcome="not_solved", rating=-1)
    _person("reader@example.com", "viewer", ["review:read", "audit:read"])
    at = _open(REVIEW, "reader@example.com", sign_in)
    at.selectbox(key="review_conversation").set_value(cid).run(timeout=30)
    assert not at.exception
    assert not any(b.key == f"save_{cid}_new" for b in at.button)
    assert "Only editors can record findings." in [c.value for c in at.caption]


def test_review_findings_follow_the_write_permission_not_the_tier(sign_in):
    from tests.test_reviews import _conv
    cid = _conv("en", 2, outcome="not_solved", rating=-1)
    _person("writer@example.com", "viewer", ["review:read", "review:write", "audit:read"])
    at = _open(REVIEW, "writer@example.com", sign_in)
    at.selectbox(key="review_conversation").set_value(cid).run(timeout=30)
    at.selectbox(key=f"tag_{cid}_new").set_value("good").run(timeout=30)
    at.button(key=f"save_{cid}_new").click().run(timeout=30)
    assert not at.exception
    [row] = db.current_reviews([cid])
    assert (row["tag"], row["reviewer"]) == ("good", "writer@example.com")


def test_review_refuses_a_person_without_review_read(sign_in):
    _person("desk@example.com", "editor", ["inbox:read", "audit:read"])
    at = _open(REVIEW, "desk@example.com", sign_in)
    assert [e.value for e in at.error] == ["This account may not open this page."]


FEEDBACK = str(Path(__file__).parent.parent / "pages" / "feedback.py")


def _rated_reply():
    """One thumbs-down on a reply; returns the feedback row id."""
    cid = db.create_conversation(language="en")
    message_id = db.append_messages(cid, [{"role": "assistant", "content": "hi"}], model="claude-haiku-5-5")
    db.save_feedback(message_id, cid, "q", "hi", "claude-haiku-5-5", -1, "wrong")
    return db.list_feedback("new")[0]["id"]


def _subheaders(at):
    return [s.value for s in at.subheader]


def test_feedback_with_only_feedback_read_shows_just_its_own_sections(sign_in):
    item = _rated_reply()
    _person("rater@example.com", "translator", ["feedback:read"])
    at = _open(FEEDBACK, "rater@example.com", sign_in)
    assert not at.error and _subheaders(at) == ["To review", "Conversation ratings"]
    assert not [b for b in at.button if b.key in (f"dismiss_{item}", f"approve_{item}")]


def test_dismissing_follows_feedback_write_and_proposing_follows_lessons_write(sign_in):
    item = _rated_reply()
    _person("dismisser@example.com", "viewer", ["feedback:read", "feedback:write"])
    at = _open(FEEDBACK, "dismisser@example.com", sign_in)
    keys = [b.key for b in at.button]
    assert f"dismiss_{item}" in keys and f"approve_{item}" not in keys  # a viewer tier, yet it may dismiss
    at.button(key=f"dismiss_{item}").click().run(timeout=30)
    assert not at.exception and db.list_feedback("new") == []


def test_proposing_a_lesson_needs_lessons_write(sign_in):
    item = _rated_reply()
    _person("teacher@example.com", "viewer", ["feedback:read", "lessons:write"])
    keys = [b.key for b in _open(FEEDBACK, "teacher@example.com", sign_in).button]
    assert f"approve_{item}" in keys and f"dismiss_{item}" not in keys


def test_feedback_shows_the_other_sections_with_their_own_permissions(sign_in):
    _person("lead@example.com", "viewer", ["feedback:read", "review:read", "lessons:read", "inbox:read"])
    at = _open(FEEDBACK, "lead@example.com", sign_in)
    assert not at.exception and _subheaders(at) == [
        "Accuracy (share of replies rated helpful)", "To review", "Unsupported figures", "Lessons", "Support requests",
        "Conversation ratings"]


def test_feedback_refuses_a_person_without_feedback_read(sign_in):
    _person("desk@example.com", "editor", ["inbox:read", "review:read"])
    at = _open(FEEDBACK, "desk@example.com", sign_in)
    assert [e.value for e in at.error] == ["This account may not open this page."]


def test_marking_a_figure_reviewed_works_with_review_write_on_a_viewer_tier(sign_in):
    cid = db.create_conversation("t")
    db.append_messages(cid, [{"role": "assistant", "content": [{"type": "text", "text": "It costs €89."}]}],
                       grounding_flags=["€89"])
    _person("checker@example.com", "viewer", ["feedback:read", "review:read", "review:write"])
    at = _open(FEEDBACK, "checker@example.com", sign_in)
    next(b for b in at.button if b.label == "Reviewed").click().run(timeout=30)
    assert not at.exception and db.list_grounding_flags() == []  # the callback ran, it did not silently do nothing


INBOX = str(Path(__file__).parent.parent / "pages" / "inbox.py")


def _handoff():
    from tests.test_takeover import _handed_off  # a chat with one customer turn and an open handoff ticket
    return _handed_off()[0].conversation_id


def test_inbox_with_only_inbox_read_shows_the_editors_only_notice(sign_in):
    _handoff()
    _person("watcher@example.com", "translator", ["inbox:read"])
    at = _open(INBOX, "watcher@example.com", sign_in)
    assert not at.error and "Editors only" in at.info[0].value
    assert not [b for b in at.button if b.key in ("pickup", "handback")]


def test_inbox_lets_a_viewer_tier_with_inbox_write_pick_up_and_reply(sign_in):
    cid = _handoff()
    _person("agent@example.com", "viewer", ["inbox:read", "inbox:write", "audit:read"])
    at = _open(INBOX, "agent@example.com", sign_in)
    at.button(key="pickup").click().run(timeout=30)
    assert not at.exception and db.takeover_holder(cid) == "agent@example.com"
    at.text_area(key="reply_text").set_value("Hello, Ana here.")
    next(b for b in at.button if b.label == "Send").click().run(timeout=30)
    assert not at.exception
    assert [e["action"] for e in db.takeover_events(cid)] == ["pickup", "reply"]


def test_inbox_without_audit_read_says_the_chat_cannot_be_shown_and_does_not_fail(sign_in):
    _handoff()
    _person("blind@example.com", "viewer", ["inbox:read", "inbox:write"])  # may reply, may not read the audit timeline
    at = _open(INBOX, "blind@example.com", sign_in)
    assert not at.exception and not at.error
    assert any("audit" in c.value.lower() for c in at.caption)


def test_inbox_refuses_a_person_without_inbox_read(sign_in):
    _handoff()
    _person("desk@example.com", "editor", ["feedback:read", "feedback:write"])
    at = _open(INBOX, "desk@example.com", sign_in)
    assert [e.value for e in at.error] == ["This account may not open this page."]


AUDIT = str(Path(__file__).parent.parent / "pages" / "audit.py")


def _chat():
    cid = db.create_conversation(language="en")
    db.append_messages(cid, [{"role": "user", "content": "Hello"}])
    return cid


def test_audit_with_only_audit_read_is_read_only_and_reads_a_chat_without_inbox_read(sign_in):
    cid = _chat()
    _person("auditor@example.com", "translator", ["audit:read"])
    at = _open(AUDIT, "auditor@example.com", sign_in)
    assert not at.error and "Read-only" in [i.value for i in at.info][0]
    assert not [b for b in at.button if b.label == "Erase permanently"]
    next(s for s in at.selectbox if s.label == "Open a conversation").set_value(cid).run(timeout=30)
    assert not at.exception  # no inbox:read: the "continued in chat" links are skipped, not an error


def test_audit_erasure_needs_both_audit_write_and_inbox_write(sign_in):
    _person("half@example.com", "viewer", ["audit:read", "audit:write"])  # the contact lookup is an inbox route
    assert "Read-only" in _open(AUDIT, "half@example.com", sign_in).info[0].value
    _person("full@example.com", "viewer", ["audit:read", "audit:write", "inbox:write"])
    at = _open(AUDIT, "full@example.com", sign_in)
    assert not any("Read-only" in i.value for i in at.info)
    assert any(t.label == "Conversation number" or t.label.startswith("Phone") for t in at.text_input)


def test_audit_refuses_a_person_without_audit_read(sign_in):
    _person("desk@example.com", "editor", ["inbox:read", "inbox:write", "audit:write"])
    at = _open(AUDIT, "desk@example.com", sign_in)
    assert [e.value for e in at.error] == ["This account may not open this page."]


ADMIN = str(Path(__file__).parent.parent / "pages" / "admin.py")


def _sections(at):
    return list(at.segmented_control(key="admin_section").options)


def test_admin_offers_only_the_sections_the_permissions_allow(sign_in):
    _person("errors@example.com", "translator", ["errors:read"])
    at = _open(ADMIN, "errors@example.com", sign_in)
    assert not at.error and _sections(at) == [":material/error: Errors"]
    _person("some@example.com", "viewer", ["content:read", "audit:read", "settings:read"])  # audit alone is not enough
    assert _sections(_open(ADMIN, "some@example.com", sign_in)) == [
        ":material/library_books: Content", ":material/tune: Settings"]
    _person("all@example.com", "viewer", ["content:read", "audit:read", "review:read", "errors:read", "settings:read"])
    assert len(_sections(_open(ADMIN, "all@example.com", sign_in))) == 4


def test_admin_content_is_read_only_without_content_write_and_editable_with_it(sign_in):
    _person("reader@example.com", "viewer", ["content:read"])
    at = _open(ADMIN, "reader@example.com", sign_in)
    assert "Read-only access" in at.info[0].value
    assert not [t for t in at.text_input if t.key == "publish_reason"]
    _person("writer@example.com", "viewer", ["content:read", "content:write"])  # a viewer tier, yet it may publish
    at = _open(ADMIN, "writer@example.com", sign_in)
    assert [t for t in at.text_input if t.key == "publish_reason"]


def test_admin_settings_and_errors_sections_open_without_exceptions(sign_in):
    _person("ops@example.com", "viewer", ["settings:read", "errors:read"])
    at = _open(ADMIN, "ops@example.com", sign_in)
    for section in ("Errors", "Settings"):
        at.segmented_control(key="admin_section").set_value(section).run(timeout=30)
        assert not at.exception, section


def test_admin_refuses_a_person_with_none_of_its_permissions(sign_in):
    _person("desk@example.com", "editor", ["inbox:read", "inbox:write"])
    at = _open(ADMIN, "desk@example.com", sign_in)
    assert [e.value for e in at.error] == ["This account may not open this page."]


TRANSLATIONS = str(Path(__file__).parent.parent / "pages" / "translations.py")


def test_translations_refuses_a_person_without_translations_read_instead_of_crashing(sign_in):
    _person("view@example.com", "viewer", ["lessons:read"])  # the viewer tier has no translations routes
    at = _open(TRANSLATIONS, "view@example.com", sign_in)
    assert [e.value for e in at.error] == ["This account may not open this page."]
    _person("desk@example.com", "editor", ["inbox:read"])
    at = _open(TRANSLATIONS, "desk@example.com", sign_in)
    assert [e.value for e in at.error] == ["This account may not open this page."]


def test_translations_opens_read_only_with_translations_read_on_any_tier(sign_in):
    _person("reader@example.com", "viewer", ["translations:read"])
    at = _open(TRANSLATIONS, "reader@example.com", sign_in)
    assert not at.error and "Read only" in at.info[0].value


@pytest.fixture
def signed_in_as():
    """The page binds the person's own role to the API; calling i18n directly must do the same (the harness would guess)."""
    tokens = []

    def bind(email, role):
        tokens.append(store.client.bind_staff(email, role))
    yield bind
    for token in reversed(tokens):
        store.client.reset_staff(token)


def test_translating_follows_translations_write_whatever_the_tier(sign_in, signed_in_as):
    _person("ed@example.com", "editor", ["translations:read", "translations:write"])
    signed_in_as("ed@example.com", "editor")
    assert i18n.save("new", "el", "Νέο", "ed@example.com")
    _person("ro@example.com", "editor", ["translations:read"])  # an editor tier is not enough by itself
    with pytest.raises(PermissionError):
        i18n.save("new", "el", "Νέο", "ro@example.com")
    _person("tv@example.com", "viewer", ["translations:read", "translations:write"])  # a viewer tier may, by permission
    at = _open(TRANSLATIONS, "tv@example.com", sign_in)
    assert not any("Read only" in i.value for i in at.info)


def test_a_plain_editor_translates_and_a_plain_viewer_does_not(monkeypatch, signed_in_as):
    monkeypatch.setattr(config, "STAFF_EDITORS", {"e@example.com"})
    monkeypatch.setattr(config, "STAFF_VIEWERS", {"v@example.com"})
    signed_in_as("e@example.com", "editor")
    assert i18n.save("new", "el", "Νέο", "e@example.com")  # the editor defaults include translations:write
    with pytest.raises(PermissionError):
        i18n.save("new", "el", "Νέο", "v@example.com")
