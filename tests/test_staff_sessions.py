"""Staff sessions that survive a browser refresh (password sign-in): a random token in a cookie, only its hash stored."""
import hashlib
from datetime import timedelta

import pytest

import db
from tests.support import raw

TOKEN = hashlib.sha256(b"one").hexdigest()
OTHER = hashlib.sha256(b"two").hexdigest()


def test_a_created_session_resumes_to_its_person():
    db.create_staff_session("Ana@Example.com", TOKEN)
    assert db.resume_staff_session(TOKEN, 30) == "ana@example.com"


def test_an_unknown_token_resumes_nobody():
    assert db.resume_staff_session(OTHER, 30) is None


def test_a_session_idle_longer_than_the_limit_is_gone_for_good():
    db.create_staff_session("ana@example.com", TOKEN)
    with raw.connect() as conn:
        conn.execute("UPDATE staff_sessions SET last_seen = ?", (raw.ago(minutes=40),))
    assert db.resume_staff_session(TOKEN, 30) is None
    assert db.resume_staff_session(TOKEN, 120) is None  # deleted, not just refused once


def test_resuming_counts_as_activity():
    db.create_staff_session("ana@example.com", TOKEN)
    with raw.connect() as conn:
        conn.execute("UPDATE staff_sessions SET last_seen = ?", (raw.ago(minutes=25),))
    assert db.resume_staff_session(TOKEN, 30) == "ana@example.com"
    with raw.connect() as conn:
        conn.execute("UPDATE staff_sessions SET last_seen = ?", (raw.ago(minutes=25),))  # 25 min after the touch
    assert db.resume_staff_session(TOKEN, 30) == "ana@example.com"


def test_a_session_older_than_the_hard_cap_ends_even_when_active():
    db.create_staff_session("ana@example.com", TOKEN)
    with raw.connect() as conn:
        conn.execute("UPDATE staff_sessions SET created_at = ?", (raw.ago(days=db.STAFF_SESSION_MAX_DAYS + 1),))
    assert db.resume_staff_session(TOKEN, 30) is None


def test_ending_a_session_removes_only_that_persons_own_token():
    db.create_staff_session("ana@example.com", TOKEN)
    db.end_staff_session("bob@example.com", TOKEN)  # someone else's attempt
    assert db.resume_staff_session(TOKEN, 30) == "ana@example.com"
    db.end_staff_session("Ana@Example.com", TOKEN)
    assert db.resume_staff_session(TOKEN, 30) is None
    db.end_staff_session("ana@example.com", TOKEN)  # nothing left: not an error


@pytest.mark.parametrize("bad", ["", "abc", "x" * 64, "A" * 63, TOKEN + "0"])
def test_only_a_sha256_hex_digest_is_accepted(bad):
    with pytest.raises(ValueError):
        db.create_staff_session("ana@example.com", bad)
    assert db.resume_staff_session(bad, 30) is None  # a malformed token is simply nobody


def test_the_stored_row_holds_a_hash_and_no_secret():
    db.create_staff_session("ana@example.com", TOKEN)
    with raw.connect() as conn:
        row = conn.execute("SELECT token_hash, staff_email FROM staff_sessions").fetchall()
    assert [tuple(r) for r in row] == [(TOKEN, "ana@example.com")]
