"""pages/access.py: administrators manage staff users, roles, groups and ACL templates; nobody else sees it."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import config
import db
from tests.support.grids import grids, pick

PAGE = str(Path(__file__).parent.parent / "pages" / "access.py")
ADMIN = "root@example.com"


@pytest.fixture(autouse=True)
def env(monkeypatch):
    for name in ("STAFF_EDITORS", "STAFF_VIEWERS", "STAFF_TRANSLATORS", "STAFF_TRANSLATION_ADMINS"):
        monkeypatch.setattr(config, name, set())
    monkeypatch.setattr(config, "STAFF_ADMINS", {ADMIN})


def _open(email=ADMIN, sign_in=None):
    sign_in(email, role=None)
    at = AppTest.from_file(PAGE).run(timeout=30)
    assert not at.exception, [e.value for e in at.exception]
    return at


def test_an_administrator_sees_the_five_tabs_and_their_tables(sign_in):
    at = _open(sign_in=sign_in)
    assert [t.label for t in at.tabs] == ["Users", "Roles", "Groups", "Templates", "Audit"]
    assert {g.grid_id for g in grids(at)} >= {"access.users", "access.roles", "access.groups", "access.templates"}


def test_an_editor_is_refused(sign_in, monkeypatch):
    monkeypatch.setattr(config, "STAFF_EDITORS", {"ed@example.com"})
    at = _open("ed@example.com", sign_in)
    assert [e.value for e in at.error] == ["Only administrators manage access."]
    assert not at.tabs


def test_creating_a_user_through_the_form_adds_them(sign_in):
    at = _open(sign_in=sign_in)
    at.text_input(key="access_user_email").set_value("New@Example.com")
    at.button(key="access_user_create").click().run(timeout=30)
    assert not at.exception and not at.error
    assert [u["email"] for u in db.rbac_users()] == ["new@example.com"]


def test_a_refused_change_shows_its_reason_and_changes_nothing(sign_in):
    at = _open(sign_in=sign_in)
    at.text_input(key="access_user_email").set_value(ADMIN)  # an environment administrator
    at.button(key="access_user_create").click().run(timeout=30)
    assert len(at.error) == 1 and "environment" in at.error[0].value.lower()
    assert db.rbac_users() == []


def test_the_import_button_turns_the_env_lists_into_users(sign_in, monkeypatch):
    monkeypatch.setattr(config, "STAFF_VIEWERS", {"vi@example.com"})
    at = _open(sign_in=sign_in)
    at.button(key="access_seed").click().run(timeout=30)
    assert not at.exception and not at.error
    assert [u["email"] for u in db.rbac_users()] == ["vi@example.com"]


def _two_users():
    role_a = db.rbac_create_role(ADMIN, "Alpha role", "editor")
    role_b = db.rbac_create_role(ADMIN, "Beta role", "viewer")
    for email, role in (("a@example.com", role_a), ("b@example.com", role_b)):
        db.rbac_create_user(ADMIN, email, "")
        db.rbac_set_user_roles(ADMIN, email, [role])
    return role_a, role_b


def test_switching_user_shows_that_users_roles_not_the_previous_ones(sign_in):
    role_a, role_b = _two_users()
    at = _open(sign_in=sign_in)
    pick(at, "access.users", "a@example.com").run(timeout=30)
    assert next(m for m in at.multiselect if m.label == "Roles").value == [role_a]
    pick(at, "access.users", "b@example.com").run(timeout=30)
    assert next(m for m in at.multiselect if m.label == "Roles").value == [role_b]


def test_nothing_opens_until_a_row_is_clicked(sign_in):
    _two_users()
    at = _open(sign_in=sign_in)
    assert not [b for b in at.button if b.key in ("access_user_save_roles", "access_role_arch")]


def test_the_clicked_role_is_the_one_archived_and_restored(sign_in):
    role_a, role_b = _two_users()
    db.rbac_set_user_roles(ADMIN, "b@example.com", [])
    archived = lambda: {r["id"]: bool(r["archived_at"]) for r in db.rbac_roles()}
    at = _open(sign_in=sign_in)
    pick(at, "access.roles", role_b).run(timeout=30)
    at.button(key="access_role_arch").click().run(timeout=30)
    assert not at.exception and not at.error
    assert archived()[role_b] is True and archived()[role_a] is False
    at.button(key="access_role_arch").click().run(timeout=30)  # the row stays open: the button is now Restore
    assert archived()[role_b] is False
