"""Password sign-in survives a browser refresh: the browser keeps a random token in a cookie, the database keeps only
its SHA-256. A refresh opens a new Streamlit session with no staff_user; the gate resumes from the cookie."""
import hashlib
from pathlib import Path

from streamlit.testing.v1 import AppTest

import config
import db
import staff

PAGE = str(Path(__file__).parent.parent / "pages" / "admin.py")
PASSWORD = "correct horse battery"
TOKEN = "t" * 43


def _sha(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _password_mode(monkeypatch, **lists):
    monkeypatch.setattr(config, "STAFF_AUTH", "password")
    monkeypatch.setattr(config, "STAFF_PASSWORD_HASHES", {"ana@example.com": staff.hash_password(PASSWORD)})
    for name, emails in lists.items():
        monkeypatch.setattr(config, name, emails)


def _cookie(monkeypatch, token):
    monkeypatch.setattr(staff, "_cookie_token", lambda: token)


def _sign_in(at):
    at.text_input[0].set_value("ana@example.com")
    at.text_input[1].set_value(PASSWORD)
    next(b for b in at.button if b.label == "Sign in").click().run(timeout=30)
    return at


def test_signing_in_remembers_the_person_under_the_hash_of_a_fresh_token(monkeypatch):
    _password_mode(monkeypatch, STAFF_EDITORS={"ana@example.com"})
    _cookie(monkeypatch, None)
    at = _sign_in(AppTest.from_file(PAGE).run(timeout=30))
    assert at.tabs and not at.exception
    stored = at.session_state["staff_token_hash"]
    assert len(stored) == 64 and db.resume_staff_session(stored, 60) == "ana@example.com"


def test_a_refresh_with_a_valid_cookie_stays_signed_in_without_the_login_form(monkeypatch):
    _password_mode(monkeypatch, STAFF_EDITORS={"ana@example.com"})
    db.create_staff_session("ana@example.com", _sha(TOKEN))
    _cookie(monkeypatch, TOKEN)
    at = AppTest.from_file(PAGE).run(timeout=30)  # a brand-new session: nothing in session_state
    assert not at.exception and at.tabs and "Username" not in [t.label for t in at.text_input]
    assert at.session_state.staff_user == "ana@example.com"


def test_an_unknown_cookie_shows_the_login_form(monkeypatch):
    _password_mode(monkeypatch, STAFF_EDITORS={"ana@example.com"})
    _cookie(monkeypatch, TOKEN)  # never stored
    at = AppTest.from_file(PAGE).run(timeout=30)
    assert [t.label for t in at.text_input] == ["Username", "Password"] and not at.tabs


def test_a_valid_cookie_of_someone_no_longer_on_the_allowlists_stays_closed(monkeypatch):
    _password_mode(monkeypatch)  # ana is in no allowlist
    db.create_staff_session("ana@example.com", _sha(TOKEN))
    _cookie(monkeypatch, TOKEN)
    at = AppTest.from_file(PAGE).run(timeout=30)
    assert not at.tabs and [t.label for t in at.text_input] == ["Username", "Password"]


def test_signing_out_ends_the_stored_session_so_the_cookie_no_longer_works(monkeypatch):
    _password_mode(monkeypatch, STAFF_EDITORS={"ana@example.com"})
    _cookie(monkeypatch, None)
    at = _sign_in(AppTest.from_file(PAGE).run(timeout=30))
    stored = at.session_state["staff_token_hash"]
    next(b for b in at.button if b.label == "Sign out").click().run(timeout=30)
    assert db.resume_staff_session(stored, 60) is None
    assert not at.tabs and [t.label for t in at.text_input] == ["Username", "Password"]
