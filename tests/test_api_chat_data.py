"""API prompt 4, slice 2: the rest of the chat's data over HTTP (resume and device lookups, spend, audit rows, ratings, usage,
rate limits, budget alerts, takeover flag, content and lesson reads). Synthetic data only; the API runs in this process."""
import uuid

import pytest

import db
import store
from tests.differential.harness import CHAT_TOKEN, ApiSession
from tests.support import raw

pytestmark = pytest.mark.proofs_enforced  # these tests are the proof rule (D11): no existence-only bypass under EVA_TEST_DATA_ACCESS=api

HASH, OTHER = "resume-hash-for-tests-0001", "resume-hash-for-tests-0002"
DEVICE = "device-hash-for-tests-0001"


@pytest.fixture
def api(monkeypatch):
    session = ApiSession(monkeypatch)
    session.start()
    yield session
    session.stop()


def headers(proofs=(HASH,), key=None, device=None):
    out = {"Authorization": f"Bearer {CHAT_TOKEN}"}
    if proofs:
        out["X-Eva-Proofs"] = ",".join(proofs)
    if key:
        out["Idempotency-Key"] = key
    if device:
        out["X-Eva-Device-Hash"] = device
    return out


def chat(resume_hash=HASH):
    return db.create_conversation("synthetic", language="en", resume_hash=resume_hash)


def usage(conversation_id=None, **kwargs):
    return {"conversation_id": conversation_id, "provider": "anthropic", "model": "m", "purpose": "reply", "input_tokens": 10,
            "output_tokens": 5, "cache_read_tokens": 0, "cache_write_tokens": 0, "cost_usd": 0.01, "estimated": False, **kwargs}


def held(*proofs):
    return store.client.bind_proofs(list(proofs))


# --- proofs on every route that names a chat ------------------------------------------------------------------------------

def test_every_chat_data_route_that_names_a_chat_refuses_without_the_proof(api):
    cid = chat()
    mine = headers(key=uuid.uuid4().hex)
    theirs = headers(proofs=(OTHER,), key=uuid.uuid4().hex)
    calls = [("get", f"/v1/conversations/{cid}/spend", None), ("get", f"/v1/conversations/{cid}/latest-staff-message", None),
             ("get", f"/v1/conversations/{cid}/takeover", None),
             ("post", f"/v1/conversations/{cid}/tool-calls", {"tool": "t", "args_hash": "h", "status": "ok", "model": None}),
             ("put", f"/v1/conversations/{cid}/rating", {"value": 1, "comment": ""}),
             ("put", "/v1/messages/1/feedback", {"conversation_id": cid, "question": "q", "reply": "r", "value": 1}),
             ("post", "/v1/usage-records", {"rows": [usage(cid)]}),
             ("put", "/v1/device-conversations", {"conversation_ids": [cid]})]
    for method, path, body in calls:
        extra = {"device": DEVICE} if "device" in path else {}
        assert api.http.request(method.upper(), path, json=body, headers={**theirs, **({"X-Eva-Device-Hash": DEVICE} if extra else {})}).status_code == 404, path
    assert db.conversation_spend(cid) == 0 and db.list_tool_calls(cid) == [] and db.list_ratings() == []
    assert db.device_conversations(DEVICE) == [] and db.list_feedback() == []
    assert api.http.get(f"/v1/conversations/{cid}/spend", headers=mine).status_code == 200


def test_the_sidebar_lists_only_the_chats_the_proofs_open(api):
    mine, other = chat(), chat(OTHER)
    ids = f"{mine},{other},999999"
    body = api.http.get("/v1/conversations", params={"ids": ids}, headers=headers()).json()
    assert [c["id"] for c in body["items"]] == [mine] and body["items"][0]["client_ip"] is None
    assert api.http.get("/v1/conversations", params={"ids": ids}, headers=headers(proofs=())).json() == {"items": []}
    assert api.http.get("/v1/conversations", headers=headers()).status_code == 422
    assert api.http.get("/v1/conversations", params={"ids": "1,x"}, headers=headers()).status_code == 422
    assert api.http.get("/v1/conversations", params={"ids": ",".join(str(i) for i in range(201))}, headers=headers()).status_code == 422
    token = held(HASH)
    try:
        assert [c["id"] for c in store.list_conversations([mine, other])] == [mine]
        assert store.list_conversations([]) == [] and store.list_conversations([mine], limit=0) == []
    finally:
        store.client.reset_proofs(token)


# --- resume and device ----------------------------------------------------------------------------------------------------

def test_a_resume_lookup_is_a_post_and_finds_the_open_chat(api):
    cid = chat()
    r = api.http.post("/v1/resume-lookups", json={"resume_hash": HASH, "active_within_minutes": 60}, headers=headers(proofs=()))
    assert r.json() == {"conversation_id": cid}
    assert api.http.post("/v1/resume-lookups", json={"resume_hash": "nope", "active_within_minutes": 60}, headers=headers(proofs=())).json() == {"conversation_id": None}
    assert api.http.get("/v1/resume-lookups", headers=headers()).status_code == 405
    assert store.resumable_conversation(HASH, 60) == cid and store.resumable_conversation("nope", 60) is None


def test_the_device_hash_travels_in_a_header_never_in_a_url(api):
    cid = chat()
    assert api.http.put("/v1/device-conversations", json={"conversation_ids": [cid]}, headers=headers()).status_code == 422  # no header
    assert api.http.put("/v1/device-conversations", json={"conversation_ids": [cid]}, headers=headers(device=DEVICE)).status_code == 204
    assert api.http.get("/v1/device-conversations", headers=headers(proofs=(), device=DEVICE)).json() == {"conversation_ids": [cid]}
    assert api.http.get("/v1/device-conversations", params={"device_hash": DEVICE}, headers=headers(proofs=())).status_code == 422
    assert api.http.delete("/v1/device-conversations", headers=headers(proofs=(), device=DEVICE)).status_code == 204
    assert db.device_conversations(DEVICE) == []
    assert all(DEVICE not in path for _method, path in api.requests)
    token = held(HASH)
    try:
        store.remember_device([cid], DEVICE)
        assert store.device_conversations(DEVICE) == [cid]
        store.forget_device(DEVICE)
        assert store.device_conversations(DEVICE) == [] and store.remember_device([], DEVICE) is None
    finally:
        store.client.reset_proofs(token)
    assert all(DEVICE not in path for _method, path in api.requests)


def test_a_device_cannot_claim_a_chat_it_does_not_hold(api):
    mine, other = chat(), chat(OTHER)
    r = api.http.put("/v1/device-conversations", json={"conversation_ids": [mine, other]}, headers=headers(device=DEVICE))
    assert r.status_code == 404 and db.device_conversations(DEVICE) == []  # all or nothing


# --- reads and the takeover flag ------------------------------------------------------------------------------------------

def test_the_chat_scope_learns_that_a_person_holds_the_chat_but_not_who(api, monkeypatch):
    cid = chat()
    monkeypatch.setattr(db.config, "STAFF_IDLE_MINUTES", 60, raising=False)
    assert api.http.get(f"/v1/conversations/{cid}/takeover", headers=headers()).json() == {"holder": None}
    db.pickup(cid, "agent@example.com")
    body = api.http.get(f"/v1/conversations/{cid}/takeover", headers=headers()).json()
    assert body == {"holder": "staff"} and "agent@example.com" not in str(body)
    token = held(HASH)
    try:
        assert store.takeover_holder(cid) == "staff" and store.last_staff_message_id(cid) == db.last_staff_message_id(cid)
        assert store.conversation_spend(cid) == db.conversation_spend(cid)
    finally:
        store.client.reset_proofs(token)
    assert store.takeover_holder(999_999) is None and store.last_staff_message_id(999_999) == 0 and store.conversation_spend(999_999) == 0


# --- writes: audit, rating, feedback, usage ---------------------------------------------------------------------------------

def test_a_tool_call_is_audited_once_even_when_the_request_is_repeated(api):
    cid, key = chat(), uuid.uuid4().hex
    body = {"tool": "lookup_device", "args_hash": "h", "status": "ok", "model": "m"}
    first = api.http.post(f"/v1/conversations/{cid}/tool-calls", json=body, headers=headers(key=key))
    again = api.http.post(f"/v1/conversations/{cid}/tool-calls", json=body, headers=headers(key=key))
    assert first.status_code == 201 and again.status_code == 201 and again.headers["Idempotent-Replayed"] == "true"
    assert len(db.list_tool_calls(cid)) == 1
    assert api.http.post(f"/v1/conversations/{cid}/tool-calls", json=body, headers=headers()).status_code == 422  # no key


def test_ratings_and_feedback_are_upserts_through_put(api):
    cid = chat()
    for value in (1, -1):
        assert api.http.put(f"/v1/conversations/{cid}/rating", json={"value": value, "comment": "c"}, headers=headers()).status_code == 204
    assert len(db.list_ratings()) == 1 and db.list_ratings()[0]["value"] == -1
    message = db.append_messages(cid, [{"role": "assistant", "content": "r"}])
    body = {"conversation_id": cid, "question": "q", "reply": "r", "model": "m", "value": 1, "comment": ""}
    for _ in range(2):
        assert api.http.put(f"/v1/messages/{message}/feedback", json=body, headers=headers()).status_code == 204
    assert len(db.list_feedback()) == 1
    assert api.http.post(f"/v1/conversations/{cid}/rating", json={"value": 1}, headers=headers()).status_code == 405


def test_usage_is_one_row_per_attempt_never_doubled_by_a_repeat_and_capped_at_fifty(api):
    cid, key = chat(), uuid.uuid4().hex
    rows = [usage(cid, attempt_no=1, status="error"), usage(cid, attempt_no=2, status="ok")]
    for _ in range(2):
        assert api.http.post("/v1/usage-records", json={"rows": rows}, headers=headers(key=key)).status_code == 201
    assert len(db.usage_rows("2000-01-01", "2100-01-01")) == 2
    assert api.http.post("/v1/usage-records", json={"rows": [usage()] * 51}, headers=headers(key=uuid.uuid4().hex)).status_code == 422
    assert api.http.post("/v1/usage-records", json={"rows": []}, headers=headers(key=uuid.uuid4().hex)).status_code == 422
    assert api.http.post("/v1/usage-records", json={"rows": [{"surprise": 1}]}, headers=headers(key=uuid.uuid4().hex)).status_code == 422
    token = held(HASH)
    try:
        store.record_usage([usage(cid)] * 120)  # three requests (50, 50, 20), each with its own key
    finally:
        store.client.reset_proofs(token)
    assert len(db.usage_rows("2000-01-01", "2100-01-01")) == 122
    assert sum(1 for request in api.requests if request == ("POST", "/v1/usage-records")) == 2 + 3 + 3  # the two above, the refused ones, then 50+50+20


def test_a_chat_token_cannot_spend_a_staff_login_bucket(api):
    ok = api.http.post("/v1/rate-limit-checks", json={"key": "session:abc", "capacity": 1, "per_second": 0.1, "now": 1000.0}, headers=headers(proofs=()))
    assert ok.json() == {"allowed": True}
    refused = api.http.post("/v1/rate-limit-checks", json={"key": "login:boss@example.com", "capacity": 1, "per_second": 0.1}, headers=headers(proofs=()))
    assert refused.status_code == 403 and refused.json()["code"] == "forbidden_scope"
    assert store.take_token("session:abc", 1, 0.1, now=1000.0) is False  # the bucket is the one db holds


def test_a_rate_limit_check_is_never_retried_because_it_spends_a_token(api, monkeypatch):
    attempts = []
    real = api.http.request

    def flaky(method, url, **kwargs):
        attempts.append(url)
        raise store.client.httpx.ConnectError("refused")
    monkeypatch.setattr(api.http, "request", flaky)
    with pytest.raises(db.OperationalError):
        store.take_token("session:abc", 1, 0.1)
    assert len(attempts) == 1
    attempts.clear()
    with pytest.raises(db.OperationalError):
        store.conversation_spend(1)  # a GET: one retry
    assert len(attempts) == 2
    monkeypatch.setattr(api.http, "request", real)


def test_a_budget_alert_is_created_only_the_first_time(api):
    body = {"period": "2026-12", "level": "alert", "spend_usd": 8.0, "cap_usd": 10.0}
    assert api.http.post("/v1/budget-alerts", json=body, headers=headers(proofs=())).json() == {"created": True}
    assert api.http.post("/v1/budget-alerts", json=body, headers=headers(proofs=())).json() == {"created": False}
    assert store.record_budget_alert("2026-12", "degraded", 10.0, 10.0) is True and store.record_budget_alert("2026-12", "degraded", 10.0, 10.0) is False


def test_spend_between_reads_the_ledger(api):
    db.record_usage([usage(None, cost_usd=0.25)])
    assert api.http.get("/v1/spend", params={"start": "2000-01-01", "end": "2100-01-01"}, headers=headers(proofs=())).json()["usd"] == pytest.approx(0.25)
    assert store.spend_between("2000-01-01", "2100-01-01") == pytest.approx(0.25)
    assert api.http.get("/v1/spend", headers=headers(proofs=())).status_code == 422


# --- what a new chat freezes ----------------------------------------------------------------------------------------------

def test_content_and_lesson_reads_equal_db(api):
    assert store.current_content() == db.current_content()
    assert store.published_snapshot() == db.published_snapshot()
    ids = [c["revision_id"] for c in db.current_content()][:3] if db.current_content() and "revision_id" in db.current_content()[0] else []
    assert store.content_by_revision_ids(ids) == db.content_by_revision_ids(ids)
    assert store.active_lessons() == db.active_lessons() and store.lessons_by_ids([]) == [] and store.content_by_revision_ids([]) == []
    assert api.http.get("/v1/lessons", params={"status": "all"}, headers=headers(proofs=())).status_code == 403
    assert api.http.get("/v1/content/revisions", params={"ids": "x"}, headers=headers(proofs=())).status_code == 422
    assert api.http.get("/v1/content/revisions", headers=headers(proofs=())).status_code == 422


def test_no_chat_data_route_has_an_unsafe_verb_that_edits_history(api):
    cid = chat()
    for path in (f"/v1/conversations/{cid}/spend", f"/v1/conversations/{cid}/takeover", "/v1/content/current", "/v1/spend"):
        for method in ("post", "put", "patch", "delete"):
            assert api.http.request(method.upper(), path, headers=headers()).status_code in (404, 405), (method, path)


def test_the_chat_token_still_has_no_admin_route(api):
    response = api.http.get("/v1/budget-alerts", headers=headers(proofs=()))
    assert response.status_code == 403 and response.json()["code"] == "forbidden_scope"
    assert raw is not None


def test_feedback_cannot_name_a_reply_of_another_chat(api):
    mine, other = chat(), chat(OTHER)
    theirs = db.append_messages(other, [{"role": "assistant", "content": "r"}])
    body = {"conversation_id": mine, "question": "q", "reply": "r", "model": "m", "value": 1, "comment": ""}
    assert api.http.put(f"/v1/messages/{theirs}/feedback", json=body, headers=headers()).status_code == 404
    assert db.list_feedback() == []
