"""pages/access.py: administrators manage staff users, roles, groups and ACL templates; nobody else sees it."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import config
import db
from tests.support.grids import grids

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
