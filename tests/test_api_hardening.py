"""API prompt 7, security: every route that takes a body is attacked from openapi.json (malformed, unknown field, oversized),
and injection-style strings are stored as data. Synthetic data only; no value from a response is printed by an assertion."""
import json
import uuid
from pathlib import Path

import pytest

import config
import db
from tests.differential.harness import ADMIN_TOKEN, CHAT_TOKEN, ApiSession
from tests.test_api_skeleton import _parameter_value, _path_value, _schema_value

SPEC = json.loads((Path(__file__).resolve().parents[1] / "docs" / "api" / "openapi.json").read_text(encoding="utf-8"))
BOSS = "boss-hardening@example.com"
HASH = "resume-hash-for-hardening-0001"
UNKNOWN = "zz_unexpected_field"
INJECTION = "x'); DROP TABLE messages; -- \" OR 1=1 /* ${jndi:ldap://x} {{7*7}} <script>1</script>"


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setattr(config, "STAFF_ADMINS", {BOSS})
    session = ApiSession(monkeypatch)
    session.start()
    yield session
    session.stop()


def _body_operations():
    for path, item in SPEC["paths"].items():
        for method, operation in item.items():
            if isinstance(operation, dict) and operation.get("requestBody", {}).get("required"):
                yield method.upper(), path, operation


OPERATIONS = list(_body_operations())
IDS = [f"{method} {path}" for method, path, _ in OPERATIONS]


def _scopes(operation):
    return [set(requirement.get("bearerAuth", [])) for requirement in operation.get("security", [])]


def _world():
    """A real chat (owned by HASH) and message, so a chat-scope request gets past the proof check to body validation."""
    cid = db.create_conversation("synthetic hardening chat", language="en", resume_hash=HASH)
    mid = db.append_messages(cid, [{"role": "assistant", "content": "synthetic"}])
    return cid, mid


def _request(api, method, path, operation, world, body, raw=None):
    cid, mid = world
    url = path
    for name in ("id", "code", "key", "name"):
        if "{" + name + "}" in url:
            value = (mid if path.startswith("/v1/messages/") else cid if path.startswith("/v1/conversations/")
                     else _path_value(name))
            url = url.replace("{" + name + "}", str(value))
    admin = any(scope <= {"admin:read", "admin:write"} for scope in _scopes(operation))
    headers = {"Authorization": f"Bearer {ADMIN_TOKEN if admin else CHAT_TOKEN}", "Content-Type": "application/json"}
    if admin:
        headers.update({"X-Eva-Actor": BOSS, "X-Eva-Role": "admin"})
    else:
        headers["X-Eva-Proofs"] = HASH
    for parameter in operation.get("parameters", []):
        if parameter.get("in") == "header" and parameter.get("required"):
            headers[parameter["name"]] = _parameter_value(parameter, SPEC) if parameter["name"].lower() != "idempotency-key" \
                else uuid.uuid4().hex
    query = {p["name"]: _parameter_value(p, SPEC) for p in operation.get("parameters", [])
             if p.get("in") == "query" and p.get("required")}
    kwargs = {"content": raw} if raw is not None else {"content": json.dumps(body)}
    return api.http.request(method, url, params=query, headers=headers, **kwargs)


def _base_body(operation):
    schema = operation["requestBody"]["content"]["application/json"]["schema"]
    body = _schema_value(schema, SPEC)
    return body if isinstance(body, dict) else {}


def test_the_generated_cases_cover_every_route_with_a_body():
    assert len(OPERATIONS) >= 38  # a route added without a body test would shrink nothing; a removed one is a deliberate change


@pytest.mark.parametrize("method,path,operation", OPERATIONS, ids=IDS)
def test_a_malformed_body_is_a_400_problem_that_echoes_nothing(api, method, path, operation):
    response = _request(api, method, path, operation, _world(), None, raw='{"secret-marker": hunter2, ')
    assert response.status_code == 400, response.status_code
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"] == "malformed_request"
    assert "hunter2" not in response.text and "secret-marker" not in response.text


@pytest.mark.parametrize("method,path,operation", OPERATIONS, ids=IDS)
def test_an_unknown_field_is_refused_by_name_and_never_echoed(api, method, path, operation):
    body = _base_body(operation) | {UNKNOWN: "hunter2-unknown-value"}
    response = _request(api, method, path, operation, _world(), body)
    assert response.status_code == 422, response.status_code
    assert response.headers["content-type"].startswith("application/problem+json")
    problem = response.json()
    assert problem["code"] == "validation_failed"
    assert UNKNOWN in [error["field"] for error in problem["errors"]]
    assert "hunter2" not in response.text


@pytest.mark.parametrize("method,path,operation", OPERATIONS, ids=IDS)
def test_an_oversized_body_is_a_413_problem(api, method, path, operation):
    from eva_api import middleware
    cap = middleware._cap(path.replace("{id}", "1"))
    huge = '{"pad": "' + "x" * (cap + 16) + '"}'
    response = _request(api, method, path, operation, _world(), None, raw=huge)
    assert response.status_code == 413, response.status_code
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"] == "payload_too_large"
    assert "xxxxxxxx" not in response.text


def test_an_unknown_field_stores_nothing(api):
    cid, _ = _world()
    before = len(db.load_messages(cid))
    response = api.http.post(f"/v1/conversations/{cid}/messages", content=json.dumps(
        {"messages": [{"role": "user", "content": "kept out"}], UNKNOWN: 1}),
        headers={"Authorization": f"Bearer {CHAT_TOKEN}", "X-Eva-Proofs": HASH, "Content-Type": "application/json",
                 "Idempotency-Key": uuid.uuid4().hex})
    assert response.status_code == 422
    assert len(db.load_messages(cid)) == before


def _contains(value, needle):
    if isinstance(value, str):
        return value == needle or needle in value
    if isinstance(value, dict):
        return any(_contains(v, needle) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(_contains(v, needle) for v in value)
    return False


def test_injection_style_strings_are_stored_verbatim_through_the_api(api):
    cid = api.function("create_conversation")(INJECTION, language="en", resume_hash=HASH)
    api.function("save_rating")(cid, -1, INJECTION)
    api.function("create_ticket")(cid, "request", {"summary": INJECTION})
    assert db.get_conversation(cid)["title"] == INJECTION
    assert _contains(db.list_tickets(cid), INJECTION)
    assert _contains(db.list_ratings(), INJECTION)
    assert db.load_messages(cid) == []  # and the tables are still there


def test_a_path_parameter_with_sql_is_a_plain_404_or_422_and_leaks_nothing(api):
    cid, _ = _world()
    for evil in ("1;DROP TABLE messages", "1 OR 1=1", "-1", "0x10", "1' --"):
        response = api.http.get(f"/v1/conversations/{evil}", headers={"Authorization": f"Bearer {CHAT_TOKEN}",
                                                                      "X-Eva-Proofs": HASH})
        assert response.status_code in (404, 422), response.status_code
        assert response.headers["content-type"].startswith("application/problem+json")
        assert "DROP" not in response.text and "sqlite" not in response.text.lower() and "psycopg" not in response.text.lower()
    assert db.get_conversation(cid) is not None
