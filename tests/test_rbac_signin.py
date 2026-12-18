"""Sign-in and API access for people who exist only in the RBAC tables (docs/decisions/0001-db-driven-rbac.md):
nothing on the STAFF_* env lists, yet the staff pages and the API follow what the database says."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import config
import db

PAGES = Path(__file__).parent.parent / "pages"
BOSS = "boss@example.com"


@pytest.fixture(autouse=True)
def empty_env_lists(monkeypatch):
    for name in ("STAFF_ADMINS", "STAFF_EDITORS", "STAFF_VIEWERS", "STAFF_TRANSLATORS", "STAFF_TRANSLATION_ADMINS"):
        monkeypatch.setattr(config, name, set())


def _staff(email, tier, status="active"):
    db.rbac_create_user(BOSS, email)
    db.rbac_set_user_roles(BOSS, email, [db.rbac_create_role(BOSS, f"{tier} role", tier)])
    if status == "disabled":
        db.rbac_update_user(BOSS, email, status="disabled")


def _open(page, email, sign_in):
    """The page is drawn before require_staff() runs, so judge the run by the role it stored and the errors it showed."""
    sign_in(email, role=None)
    at = AppTest.from_file(str(PAGES / f"{page}.py")).run(timeout=30)
    assert not at.exception, [e.value for e in at.exception]
    return at


def test_a_database_viewer_opens_a_staff_page(sign_in):
    _staff("vi@example.com", "viewer")
    at = _open("feedback", "vi@example.com", sign_in)
    assert not at.error and at.session_state["staff_role"] == "viewer"


def test_a_database_admin_counts_as_an_editor_on_the_pages(sign_in):
    _staff("ad@example.com", "admin")
    at = _open("feedback", "ad@example.com", sign_in)
    assert not at.error and at.session_state["staff_role"] == "editor"


def test_a_disabled_or_unknown_person_is_refused(sign_in):
    _staff("gone@example.com", "viewer", status="disabled")
    for email in ("gone@example.com", "stranger@example.com"):
        at = _open("feedback", email, sign_in)
        assert [e.value for e in at.error] == ["This account is not allowed to open the staff pages."], email
        assert "staff_role" not in at.session_state


def test_translating_follows_the_translator_tier_in_the_database_and_the_env_list_while_it_is_empty(monkeypatch):
    import i18n
    monkeypatch.setattr(config, "STAFF_TRANSLATORS", {"env-tr@example.com"})
    assert i18n.can_translate("env-tr@example.com") and not i18n.can_translate("db-tr@example.com")  # tables empty: env decides
    _staff("db-tr@example.com", "translator")
    _staff("db-vi@example.com", "viewer")
    assert i18n.can_translate("db-tr@example.com")
    assert not i18n.can_translate("db-vi@example.com")
    assert not i18n.can_translate("env-tr@example.com")  # the database decides now
    assert not i18n.can_review("db-tr@example.com")  # approving stays with STAFF_TRANSLATION_ADMINS / STAFF_ADMINS
