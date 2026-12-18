"""Staff pages follow permissions, not tiers (docs/decisions/0001-db-driven-rbac.md, phase 2): a person opens a page with
its read permission and gets its action buttons with its write permission, whatever the tier of their role."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import config
import db
import lesson_policy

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
