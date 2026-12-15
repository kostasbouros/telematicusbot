"""API prompt 7, resilience: API down, API slow (the answer is lost), database down behind the API. The chat must fail the way it
fails today when the database is gone, and a retry must never write twice. Synthetic data only."""
import socket

import httpx
import pytest

import db
import store
from store import client as sc
from tests import fakes
from tests.differential.harness import CHAT_TOKEN, ApiSession

HASH = "resume-hash-for-resilience-0001"


@pytest.fixture
def api(monkeypatch):
    session = ApiSession(monkeypatch)
    session.start()
    yield session
    session.stop()


class Lossy:
    """Stands between store and the API: the server does the work, then the answer is lost (what a slow API or a dropped
    connection looks like to the caller). `lose(method, path, n)` says which attempts lose their answer."""

    def __init__(self, inner, lose):
        self.inner, self.lose, self.attempts = inner, lose, 0

    def request(self, method, path, **kwargs):
        response = self.inner.request(method, path, **kwargs)
        self.attempts += 1
        if self.lose(method, path, self.attempts):
            raise httpx.ReadTimeout("answer lost")
        return response

    def close(self):
        pass


def lossy(api, lose):
    shim = Lossy(api.http, lose)
    previous = store.client.install(sc.Client(http=shim, token=CHAT_TOKEN, sleep=lambda _s: None))
    return shim, previous


def chat(api):
    return api.function("create_conversation")("synthetic resilience chat", language="en", resume_hash=HASH)


def test_a_lost_answer_to_a_keyed_write_is_retried_with_the_same_key_and_written_once(api):
    cid = chat(api)
    shim, previous = lossy(api, lambda method, path, n: path.endswith("/messages") and method == "POST" and n == 1)
    try:
        store.client.bind_proofs([HASH])
        ids = store.append_messages(cid, [{"role": "user", "content": "written once"}])
    finally:
        store.client.install(previous)
    posts = [r for r in api.requests if r == ("POST", f"/v1/conversations/{cid}/messages")]
    assert len(posts) == 2 and ids  # the server saw the request twice ...
    stored = db.load_messages(cid)
    assert [m["content"] for m in stored] == ["written once"]  # ... and kept one row


def test_a_lost_answer_to_a_conversation_create_makes_one_conversation(api):
    shim, previous = lossy(api, lambda method, path, n: method == "POST" and path == "/v1/conversations" and n == 1)
    try:
        first = store.create_conversation("synthetic lost answer", language="en", resume_hash=HASH)
    finally:
        store.client.install(previous)
    second = db.create_conversation("next one", language="en")
    assert second == first + 1  # the replay made no hidden second row (ids are consecutive)


def test_a_lost_answer_to_a_write_without_a_key_is_not_retried_and_spends_once(api):
    shim, previous = lossy(api, lambda method, path, n: path == "/v1/rate-limit-checks" and n == 1)
    try:
        with pytest.raises(db.OperationalError) as lost:
            store.take_token("session:resilience", 2, 0.00001)
        assert lost.value.retryable is False and "may not have been saved" in str(lost.value)
        assert store.take_token("session:resilience", 2, 0.00001) is True    # the lost call used one token, not two
        assert store.take_token("session:resilience", 2, 0.00001) is False   # the bucket held exactly two
    finally:
        store.client.install(previous)
    assert len([r for r in api.requests if r[1] == "/v1/rate-limit-checks"]) == 3  # lost, allowed, refused: no retry


def test_a_lost_answer_to_a_read_is_retried_once_and_then_gives_up(api):
    shim, previous = lossy(api, lambda method, path, n: method == "GET")
    try:
        with pytest.raises(db.OperationalError) as lost:
            store.get_conversation(1)
        assert lost.value.retryable is True
    finally:
        store.client.install(previous)
    assert shim.attempts == 2


# --- the chat degrades the way it does today -------------------------------------------------------------------------

def _start_chat():
    from chatbot import ChatBot
    return ChatBot(fakes.session(), client=fakes.FakeClient())


def _outcome(call):
    with pytest.raises(db.OperationalError) as raised:
        call()
    return type(raised.value), str(raised.value), raised.value.retryable


def _gone(*_args, **_kwargs):
    raise db.OperationalError(db.dbcore.errors.CONNECTION_LOST)


def test_the_chat_fails_the_same_way_with_the_database_gone_behind_the_api_or_with_the_api_down(monkeypatch):
    monkeypatch.setattr(db, "active_lessons", _gone)
    with pytest.raises(db.OperationalError) as raised:  # what db itself raises when the database is gone (no direct mode
        _gone()                                         # since API prompt 8: this is the text the chat was built around)
    direct = type(raised.value), str(raised.value), raised.value.retryable

    session = ApiSession(monkeypatch)
    session.start()
    try:
        behind_api = _outcome(_start_chat)  # the API is up, the database behind it is gone (a GET: retried once)
    finally:
        session.stop()

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    dead = httpx.Client(base_url=f"http://127.0.0.1:{port}")
    previous = store.client.install(sc.Client(http=dead, token=CHAT_TOKEN, sleep=lambda _s: None))
    try:
        api_down = _outcome(_start_chat)
    finally:
        store.client.install(previous)
        dead.close()

    assert direct[0] is behind_api[0] is api_down[0] is db.OperationalError
    assert direct[1] == behind_api[1] == api_down[1]  # the same words reach whoever shows them
    assert api_down[2] is True  # a read that can simply be tried again says so; nothing outside store/ reads the flag


@pytest.mark.proofs_enforced  # sends the real proof: the harness's "chat exists" shortcut would call the broken db itself
def test_a_database_outage_behind_the_api_is_a_503_problem_that_leaks_nothing(api, monkeypatch, caplog):
    secret = "postgres://eva_app:hunter2@db.internal/eva"

    driver_error = type("OperationalError", (Exception,), {})(f"could not connect to {secret} DETAIL: Key (phone)=(+30 6900 000001)")

    def broken(*_a, **_k):
        raise db.dbcore.errors.from_pg(driver_error)  # what db raises when the driver fails: the text is db's own, fixed
    monkeypatch.setattr(db, "get_conversation", broken)
    cid = chat(api)
    response = api.http.get(f"/v1/conversations/{cid}", headers={"Authorization": f"Bearer {CHAT_TOKEN}", "X-Eva-Proofs": HASH})
    assert response.status_code == 503
    assert response.headers["content-type"].startswith("application/problem+json")
    assert "hunter2" not in response.text and "db.internal" not in response.text and "6900" not in response.text
    assert "hunter2" not in caplog.text and "db.internal" not in caplog.text


def test_a_write_the_database_refuses_stores_nothing_and_the_next_attempt_is_clean(api, monkeypatch):
    cid = chat(api)
    store.client.bind_proofs([HASH])
    with monkeypatch.context() as refusing:  # scoped: the suite's own database settings stay in force
        refusing.setattr(db, "append_messages", _gone)
        with pytest.raises(db.OperationalError):
            store.append_messages(cid, [{"role": "user", "content": "never stored"}])
    assert db.load_messages(cid) == []
    store.append_messages(cid, [{"role": "user", "content": "stored now"}])
    assert [m["content"] for m in db.load_messages(cid)] == ["stored now"]
