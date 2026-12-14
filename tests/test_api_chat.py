"""API prompt 4, slice 1: conversations, messages and tickets over HTTP, chat scope. Proofs, projections, idempotency,
append-only, the concurrent double POST. Synthetic data only; the API runs in this process on the test's database."""
import json
import uuid

import pytest

import config
import db
import store
from tests.differential.harness import ADMIN_TOKEN, CHAT_TOKEN, ApiSession
from tests.support import raw
from tests.support.race import race, results

pytestmark = pytest.mark.proofs_enforced  # these tests are the proof rule (D11): no existence-only bypass under EVA_TEST_DATA_ACCESS=api

HASH = "resume-hash-for-tests-0001"
OTHER = "resume-hash-for-tests-0002"


@pytest.fixture
def api(monkeypatch):
    session = ApiSession(monkeypatch)
    session.start()
    yield session
    session.stop()


def headers(proofs=(HASH,), key=None, token=CHAT_TOKEN):
    out = {"Authorization": f"Bearer {token}"}
    if proofs:
        out["X-Eva-Proofs"] = ",".join(proofs)
    if key:
        out["Idempotency-Key"] = key
    return out


def new_chat(resume_hash=HASH, **kwargs):
    return db.create_conversation("synthetic chat", language="en", client_ip="203.0.113.7", user_agent="UA/1.0",
                                  resume_hash=resume_hash, **kwargs)


def key():
    return uuid.uuid4().hex


# --- proofs: a chat is reachable only by whoever holds its hash ---------------------------------------------------

def test_a_chat_opens_only_with_its_own_proof_and_every_refusal_looks_the_same(api):
    cid, other = new_chat(), new_chat(OTHER)
    ok = api.http.get(f"/v1/conversations/{cid}", headers=headers())
    assert ok.status_code == 200 and ok.json()["id"] == cid
    refusals = [api.http.get(f"/v1/conversations/{cid}", headers=headers(proofs=p)) for p in ((), (OTHER,), ("nope-nope",))]
    refusals.append(api.http.get("/v1/conversations/999999", headers=headers()))  # does not exist
    refusals.append(api.http.get(f"/v1/conversations/{other}", headers=headers()))  # exists, someone else's
    assert {r.status_code for r in refusals} == {404}
    assert {r.json()["code"] for r in refusals} == {"not_found"}
    assert len({r.json()["detail"] if "detail" in r.json() else None for r in refusals}) == 1  # nothing tells them apart


def test_a_device_hash_is_a_proof_too(api):
    cid = new_chat(resume_hash=None)
    db.remember_device([cid], "device-hash-for-tests-1")
    assert api.http.get(f"/v1/conversations/{cid}", headers=headers(("device-hash-for-tests-1",))).status_code == 200


def test_more_than_fifty_or_malformed_proofs_are_a_bad_request(api):
    cid = new_chat()
    assert api.http.get(f"/v1/conversations/{cid}", headers=headers(["h%d" % i for i in range(51)])).status_code == 400
    assert api.http.get(f"/v1/conversations/{cid}", headers=headers(("has space",))).status_code == 400


def test_every_chat_route_that_names_a_chat_refuses_without_the_proof(api):
    cid = new_chat()
    t = db.create_ticket(cid, "request", {"reason": "r", "summary": "s"})
    paths = [("get", f"/v1/conversations/{cid}"), ("patch", f"/v1/conversations/{cid}"), ("delete", f"/v1/conversations/{cid}"),
             ("get", f"/v1/conversations/{cid}/messages"), ("post", f"/v1/conversations/{cid}/messages"),
             ("get", f"/v1/conversations/{cid}/tickets"), ("post", f"/v1/conversations/{cid}/tickets"),
             ("get", f"/v1/tickets/{t}/request-number")]
    bodies = {"patch": {"language": "en"}, "post": {"messages": [{"role": "user", "content": "x"}], "kind": "request", "fields": {}}}
    for method, path in paths:
        r = api.http.request(method.upper(), path, headers=headers(proofs=(OTHER,), key=key()),
                             json=bodies.get(method) if method in bodies else None)
        assert r.status_code in (404, 422), (method, path, r.status_code)  # 422: a body this route does not take, checked after auth
        if r.status_code == 422:
            r = api.http.request(method.upper(), path, headers=headers(proofs=(OTHER,), key=key()),
                                 json={"messages": [{"role": "user", "content": "x"}]} if path.endswith("messages") else
                                 {"kind": "request", "fields": {}})
            assert r.status_code == 404, (method, path)
    assert db.load_messages(cid) == [] and db.get_conversation(cid)["deleted_at"] is None  # nothing was done


# --- the chat scope sees only the chat projection ---------------------------------------------------------------------

def test_the_chat_token_never_receives_audit_fields(api):
    cid = new_chat()
    row = api.http.get(f"/v1/conversations/{cid}", headers=headers()).json()
    assert row == {**db.get_conversation(cid), **{k: None for k in ("client_ip", "user_agent", "resume_hash", "device_hash",
                                                                 "verified_customer_id")}}
    assert db.get_conversation(cid)["client_ip"] == "203.0.113.7"  # it is stored, just never returned to the chat
    db.create_ticket(cid, "request", {"reason": "secret reason", "summary": "secret summary", "plate": "TST-0001",
                                      "contact_phone": "+30 6900 000001", "contact_name": "Test Customer",
                                      "payload": '{"a": 1}'}, idempotency_key="db-key")
    ticket = api.http.get(f"/v1/conversations/{cid}/tickets", headers=headers()).json()["items"][0]
    assert ticket["plate"] == "TST-0001" and ticket["contact_phone"] == "+30 6900 000001" and ticket["ref"]
    assert ticket["payload"] is None and ticket["idempotency_key"] is None and ticket["reason"] is None
    assert set(ticket) == set(db.list_tickets(cid)[0])  # same key set as db
    staff = db.append_messages(cid, [{"role": "assistant", "content": "hi"}])
    db.pickup(cid, "agent@example.com")
    db.staff_reply(cid, "agent@example.com", "We will call you.")
    messages = api.http.get(f"/v1/conversations/{cid}/messages", headers=headers()).json()["items"]
    assert staff and all("staff_actor" not in m for m in messages) and any(m["staff"] for m in messages)
    assert "agent@example.com" not in json.dumps(messages)


def test_the_chat_token_has_no_admin_routes(api):
    cid = new_chat()
    assert api.http.get("/openapi.json", headers=headers(proofs=())).status_code == 403
    assert api.http.get(f"/v1/conversations/{cid}", headers=headers(token=ADMIN_TOKEN)).status_code == 403  # admin has none of these yet
    with_actor = {**headers(), "X-Eva-Actor": "agent@example.com"}
    assert api.http.get(f"/v1/conversations/{cid}", headers=with_actor).json()["code"] == "actor_not_allowed"


# --- append-only ------------------------------------------------------------------------------------------------------

def test_messages_cannot_be_edited_or_deleted_over_http(api):
    cid = new_chat()
    mid = db.append_messages(cid, [{"role": "user", "content": "keep me"}])
    for method in ("PUT", "PATCH", "DELETE"):
        for path in (f"/v1/conversations/{cid}/messages", f"/v1/conversations/{cid}/messages/{mid}"):
            r = api.http.request(method, path, headers=headers(key=key()), json={"messages": []})
            assert r.status_code in (404, 405), (method, path, r.status_code)
            assert r.headers["content-type"].startswith("application/problem+json")
    assert [m["content"] for m in db.load_messages(cid)] == ["keep me"]
    assert api.http.request("PUT", f"/v1/conversations/{cid}/messages", headers=headers()).json()["code"] == "method_not_allowed"


def test_stored_history_equals_what_was_sent_byte_for_byte(api):
    """CLAUDE.md: stored history must equal what was sent, thinking blocks included, or replayed thinking is refused."""
    cid = new_chat()
    blocks = [{"type": "thinking", "thinking": "Ω" * 40, "signature": "sig/+=" * 800},
              {"type": "text", "text": "price 1.0 and 2.50 and 10 — \u2028 \"quoted\" \\ back", "cache_control": {"type": "ephemeral"}},
              {"type": "tool_use", "id": "toolu_01", "name": "lookup", "input": {"b": 1, "a": [1.0, 2, None, True], "z": {}}}]
    sent = [{"role": "user", "content": "Γειά σου 😀"}, {"role": "assistant", "content": blocks}]
    direct = new_chat(OTHER)
    db.append_messages(direct, sent, model="m")
    token = store.client.bind_proofs([HASH])
    try:
        store.append_messages(cid, sent, model="m")
    finally:
        store.client.reset_proofs(token)
    with raw.connect() as conn:
        texts = [[r["content_json"] for r in conn.execute("SELECT content_json FROM messages WHERE conversation_id = ? ORDER BY id",
                                                           (c,)).fetchall()] for c in (direct, cid)]
    assert texts[0] == texts[1] and texts[0][1] == json.dumps(blocks)
    assert json.loads(texts[1][1])[2]["input"]["a"][0] == 1.0 and isinstance(json.loads(texts[1][1])[2]["input"]["a"][0], float)


def test_sql_injection_style_message_is_stored_verbatim_as_data(api):
    cid = new_chat()
    value = "x'); DROP TABLE messages; --"
    response = api.http.post(f"/v1/conversations/{cid}/messages", headers=headers(key=key()),
                             json={"messages": [{"role": "user", "content": value}]})
    assert response.status_code == 201
    messages = db.load_messages(cid)
    if len(messages) != 1 or messages[0]["content"] != value:
        raise AssertionError("SQL-injection-style message was not stored verbatim")


# --- idempotency ------------------------------------------------------------------------------------------------------

def test_a_repeat_with_the_same_key_replays_the_first_answer_and_writes_nothing_more(api):
    cid, k = new_chat(), key()
    body = {"messages": [{"role": "user", "content": "once"}]}
    first = api.http.post(f"/v1/conversations/{cid}/messages", headers=headers(key=k), json=body)
    again = api.http.post(f"/v1/conversations/{cid}/messages", headers=headers(key=k), json=body)
    assert first.status_code == again.status_code == 201 and first.json() == again.json()
    assert again.headers["idempotent-replayed"] == "true" and "idempotent-replayed" not in first.headers
    assert len(db.load_messages(cid)) == 1


def test_the_same_key_with_another_body_is_refused_and_a_missing_key_too(api):
    cid, k = new_chat(), key()
    api.http.post(f"/v1/conversations/{cid}/messages", headers=headers(key=k), json={"messages": [{"role": "user", "content": "a"}]})
    other = api.http.post(f"/v1/conversations/{cid}/messages", headers=headers(key=k),
                          json={"messages": [{"role": "user", "content": "b"}]})
    assert other.status_code == 422 and other.json()["code"] == "idempotency_key_mismatch"
    for bad in (None, "short", "has space in it!"):
        r = api.http.post(f"/v1/conversations/{cid}/messages", headers=headers(key=bad),
                          json={"messages": [{"role": "user", "content": "c"}]})
        assert r.status_code == 422 and r.json()["code"] == "validation_failed"
    assert len(db.load_messages(cid)) == 1


def test_a_key_belongs_to_one_route_and_one_request_including_its_path(api):
    """DESIGN 5: the scope is the token scope plus the route template; the path parameters are part of the request hash."""
    a, b, k = new_chat(), new_chat(OTHER), key()
    body = {"messages": [{"role": "user", "content": "same"}]}
    assert api.http.post(f"/v1/conversations/{a}/messages", headers=headers(key=k), json=body).status_code == 201
    other_chat = api.http.post(f"/v1/conversations/{b}/messages", headers=headers((OTHER,), key=k), json=body)
    assert other_chat.status_code == 422 and other_chat.json()["code"] == "idempotency_key_mismatch"
    other_route = api.http.post(f"/v1/conversations/{b}/tickets", headers=headers((OTHER,), key=k),
                                json={"kind": "request", "fields": {}})  # another route template: its own key space
    assert other_route.status_code == 201
    assert len(db.load_messages(a)) == 1 and db.load_messages(b) == []


def test_a_refused_write_gives_its_key_back(api):
    cid, k = new_chat(), key()
    body = {"kind": "request", "fields": {"reason": "r"}, "max_tickets": 1}
    assert api.http.post(f"/v1/conversations/{cid}/tickets", headers=headers(key=key()), json=body).status_code == 201
    full = api.http.post(f"/v1/conversations/{cid}/tickets", headers=headers(key=k), json=body)
    assert full.status_code == 409 and full.json()["code"] == "tickets_full" and full.json()["detail"] == db.TICKETS_FULL
    assert db.idempotency_begin("chat:POST /v1/conversations/{conversation_id}/tickets", k, "x")[0] == "new"  # not left claimed


def test_two_concurrent_posts_with_one_key_make_one_ticket(api):
    cid, k = new_chat(), key()
    body = {"kind": "request", "fields": {"reason": "r", "summary": "s"}, "idempotency_key": "db-key-1"}

    def post():
        return api.http.post(f"/v1/conversations/{cid}/tickets", headers=headers(key=k), json=body)

    out = results(race([post, post]))
    assert sorted(r.status_code for r in out) in ([201, 201], [201, 409])  # replay, or "still running: retry"
    assert [r.json()["code"] for r in out if r.status_code == 409] in ([], ["idempotency_in_progress"])
    assert len(db.list_tickets(cid)) == 1


def test_two_concurrent_posts_with_different_keys_but_db_s_own_key_make_one_ticket(api):
    cid = new_chat()
    body = {"kind": "request", "fields": {"reason": "r", "summary": "s"}, "idempotency_key": "db-key-2"}

    def post():
        return api.http.post(f"/v1/conversations/{cid}/tickets", headers=headers(key=key()), json=body)

    out = results(race([post, post, post]))
    assert {r.status_code for r in out} == {201} and len({r.json()["id"] for r in out}) == 1
    assert len(db.list_tickets(cid)) == 1


# --- the other rules ----------------------------------------------------------------------------------------------------

def test_patch_takes_exactly_one_known_field_and_bodies_take_no_unknown_ones(api):
    cid = new_chat()
    for body in ({}, {"language": "en", "outcome": "solved"}, {"language": None}, {"nope": 1}):
        r = api.http.patch(f"/v1/conversations/{cid}", headers=headers(), json=body)
        assert r.status_code == 422 and r.json()["code"] == "validation_failed", body
    assert api.http.patch(f"/v1/conversations/{cid}", headers=headers(), json={"language": "el"}).status_code == 200
    assert db.get_conversation(cid)["language"] == "el"
    r = api.http.post("/v1/conversations", headers=headers(proofs=(), key=key()), json={"title": "x", "is_admin": True})
    assert r.status_code == 422 and "is_admin" in json.dumps(r.json()["errors"])
    assert "is_admin" not in json.dumps({k: v for k, v in r.json().items() if k != "errors"})


def test_the_first_handoff_reason_wins_and_delete_is_soft_and_repeatable(api):
    cid = new_chat()
    for reason in ("angry", "later"):
        assert api.http.patch(f"/v1/conversations/{cid}", headers=headers(), json={"handoff_reason": reason}).status_code == 200
    assert db.get_conversation(cid)["handoff_reason"] == "angry"
    assert [api.http.delete(f"/v1/conversations/{cid}", headers=headers()).status_code for _ in range(2)] == [204, 204]
    assert db.get_conversation(cid)["deleted_at"]


def test_create_returns_location_and_a_replayed_create_makes_one_chat(api):
    k, before = key(), len(db.list_conversations())
    body = {"title": "once", "resume_hash": HASH, "lesson_ids": [3], "seed_renderer_version": 4}
    first = api.http.post("/v1/conversations", headers=headers(proofs=(), key=k), json=body)
    again = api.http.post("/v1/conversations", headers=headers(proofs=(), key=k), json=body)
    assert first.status_code == 201 and again.json() == first.json()
    assert first.headers["location"] == f"/v1/conversations/{first.json()['id']}"
    assert len(db.list_conversations()) == before + 1
    assert db.get_conversation(first.json()["id"])["lesson_ids"] == [3]


# --- through store/ -------------------------------------------------------------------------------------------------------

def test_store_raises_what_db_raises_for_a_missing_or_unproven_chat(api):
    assert store.get_conversation(999_999) is None and store.load_messages(999_999) == []
    assert store.ticket_by_key(999_999, "k") is None and store.list_tickets(999_999) == [] and store.request_number(999_999) is None
    store.set_conversation_language(999_999, "en")  # an UPDATE of a missing id does nothing: neither does this
    for call in (lambda: store.append_messages(999_999, [{"role": "user", "content": "x"}]),
                 lambda: store.create_ticket(999_999, "request", {})):
        with pytest.raises(db.IntegrityError):
            call()
    cid = new_chat()  # exists, but this session holds no proof
    assert store.get_conversation(cid) is None and store.load_messages(cid) == []


def test_the_ticket_cap_and_idempotent_ticket_through_store(api, monkeypatch):
    cid = new_chat()
    token = store.client.bind_proofs([HASH])
    try:
        first = store.create_ticket(cid, "request", {"reason": "a", "summary": "s"}, idempotency_key="k1", max_tickets=2)
        assert store.create_ticket(cid, "request", {"reason": "a", "summary": "s"}, idempotency_key="k1", max_tickets=2) == first
        assert store.ticket_by_key(cid, "k1") == first and store.ticket_by_key(cid, "other") is None
        store.create_ticket(cid, "request", {"reason": "b", "summary": "s"}, max_tickets=2)
        with pytest.raises(ValueError) as full:
            store.create_ticket(cid, "request", {"reason": "c", "summary": "s"}, max_tickets=2)
        assert str(full.value) == db.TICKETS_FULL
        assert store.request_number(first) == db.request_number(first) and len(store.list_tickets(cid)) == 2
    finally:
        store.client.reset_proofs(token)


def test_the_staff_ticket_list_uses_the_api(api, monkeypatch):
    cid = new_chat()
    db.create_ticket(cid, "request", {"reason": "r", "summary": "s"})
    actor = "editor@example.com"
    monkeypatch.setattr(config, "STAFF_EDITORS", {actor})
    token = store.client.bind_staff(actor, "editor")
    before = len(api.requests)
    try:
        assert [t["id"] for t in store.list_tickets()] == [t["id"] for t in db.list_tickets()]
    finally:
        store.client.reset_staff(token)
    assert len(api.requests) > before
