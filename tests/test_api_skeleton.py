"""API prompt 2: the service skeleton (eva_api/). Auth, actor/role, errors, request id, limits, logging, OpenAPI, health.
Runs on both backends (the conftest picks the database). Synthetic tokens and emails only; no real value is used."""
import hashlib
import importlib
import json
import logging
import os
import re
from pathlib import Path

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from pydantic import BaseModel

import app_settings as aps
import config
import db
import store
from eva_api import dbcall, mint_token, ratelimit
from eva_api.app import create_app
from eva_api.auth import access

pytestmark = pytest.mark.own_api  # these tests build and start their own app (lifespan, tokens, refresh)

CHAT, ADMIN = "chat-token-for-tests-" + "a" * 24, "admin-token-for-tests-" + "b" * 24
VIEWER, EDITOR, BOSS, TRANS = "vic@example.com", "ed@example.com", "boss@example.com", "tina@example.com"
SECRETISH = "postgres://eva_app:hunter2@db.internal/eva"


def _sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _auth(token, actor=None, role=None):
    headers = {"Authorization": f"Bearer {token}"}
    if actor:
        headers["X-Eva-Actor"] = actor
    if role:
        headers["X-Eva-Role"] = role
    return headers


class Body(BaseModel):
    n: int


def _with_test_routes(app):
    """Routes that exist only in these tests: they force the failures the real routes will meet."""
    def boom(exc):
        def route():
            dbcall.call(lambda: (_ for _ in ()).throw(exc))
        return route

    app.add_api_route("/t/integrity", lambda: dbcall.call(_change_an_approved_translation), methods=["GET"])
    app.add_api_route("/t/locked", boom(db.OperationalError("database is locked: 40001", "40001", retryable=True)))
    app.add_api_route("/t/unknown-write", boom(db.OperationalError(db.dbcore.errors.CONNECTION_LOST)))
    app.add_api_route("/t/dberror", boom(db.DBError(f"{SECRETISH} DETAIL: Key (phone)=(+30 6900 000001) exists")))
    app.add_api_route("/t/full", boom(ValueError(db.TICKETS_FULL)))
    app.add_api_route("/t/rule", boom(ValueError("Archive or move the category's items first.")))
    app.add_api_route("/t/crash", boom(RuntimeError(f"{SECRETISH} row=(+30 6900 000001)")))
    app.add_api_route("/t/editor", lambda p=Depends(access(("admin:read",), role="editor")): {"role": p.role})
    app.add_api_route("/t/admin", lambda p=Depends(access(("admin:read",), role="admin")): {"role": p.role})
    app.add_api_route("/t/translator", lambda p=Depends(access(("admin:read",), role="translator")): {"role": p.role})
    def post_body(body: Body):
        return {"n": body.n}

    app.add_api_route("/t/body", post_body, methods=["POST"])
    return app


def _change_an_approved_translation():
    """A real trigger refusal on both backends: an approved translation is final."""
    db.ensure_ui_strings({"zz.api.test": {"en": "Hello"}}, actor="test")
    revision = db.add_ui_translation("zz.api.test", "en", "Hello again", EDITOR, "approved")
    db.set_ui_translation_status(revision, "pending", EDITOR)


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("EVA_API_CHAT_TOKEN_SHA256", _sha(CHAT))
    monkeypatch.setenv("EVA_API_ADMIN_TOKEN_SHA256", _sha(ADMIN))
    for name in ("EVA_API_CHAT_TOKEN_SHA256_NEXT", "EVA_API_ADMIN_TOKEN_SHA256_NEXT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(config, "STAFF_VIEWERS", {VIEWER})
    monkeypatch.setattr(config, "STAFF_EDITORS", {EDITOR})
    monkeypatch.setattr(config, "STAFF_ADMINS", {BOSS})
    monkeypatch.setattr(config, "STAFF_TRANSLATORS", {TRANS})
    ratelimit.reset()
    app = _with_test_routes(create_app())
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


@pytest.fixture(autouse=True)
def restore_env():
    yield
    for name, value in aps._ORIGINAL.items():
        os.environ.pop(name, None) if value is None else os.environ.__setitem__(name, value)
    if aps._ORIGINAL:
        importlib.reload(config)
    aps._ORIGINAL.clear()
    aps._STATE.update(key=None, active=False)


def _problem(response, code, status):
    assert response.status_code == status
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["code"] == code and body["status"] == status and body["type"] == f"urn:eva:problem:{code}"
    assert body["request_id"] == response.headers["x-request-id"]
    return body


# --- health: nothing revealed --------------------------------------------------------------------------------------

def test_health_endpoints_need_no_token_and_say_only_status(api):
    assert api.get("/healthz").json() == {"status": "ok"}
    assert api.get("/readyz").json() == {"status": "ready"}


def test_readyz_not_ready_hides_the_reason(api, monkeypatch):
    monkeypatch.setattr(db, "schema_version", lambda: (_ for _ in ()).throw(RuntimeError(SECRETISH)))
    response = api.get("/readyz")
    assert response.status_code == 503 and response.json() == {"status": "not_ready"}
    assert "hunter2" not in response.text


def test_readyz_not_ready_when_the_schema_is_older_than_the_code(api, monkeypatch):
    monkeypatch.setattr(db, "schema_version", lambda: 1)
    assert api.get("/readyz").status_code == 503


# --- auth matrix -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer nope"}, {"Authorization": "Basic abc"},
                                     {"Authorization": "Bearer"}, {"Authorization": "bearer " + "x" * 600}])
def test_no_or_bad_token_is_401(api, headers):
    response = api.get("/v1/settings/version", headers=headers)
    _problem(response, "unauthorized", 401)
    assert response.headers["www-authenticate"] == "Bearer"


def test_scopes_chat_and_admin_read_the_version_but_chat_cannot_read_the_contract(api):
    assert api.get("/v1/settings/version", headers=_auth(CHAT)).json() == {"version": db.settings_version()}
    assert api.get("/v1/settings/version", headers=_auth(ADMIN)).status_code == 200
    _problem(api.get("/openapi.json", headers=_auth(CHAT)), "forbidden_scope", 403)
    assert api.get("/openapi.json", headers=_auth(ADMIN)).status_code == 200
    assert api.get("/openapi.json").status_code == 401


def test_two_tokens_valid_at_once_for_rotation(api, monkeypatch):
    monkeypatch.setenv("EVA_API_CHAT_TOKEN_SHA256_NEXT", _sha("the-next-chat-token-" + "c" * 20))
    monkeypatch.setenv("EVA_API_ADMIN_TOKEN_SHA256_NEXT", _sha("the-next-admin-token-" + "d" * 20))
    assert api.get("/v1/settings/version", headers=_auth(CHAT)).status_code == 200
    assert api.get("/v1/settings/version", headers=_auth("the-next-chat-token-" + "c" * 20)).status_code == 200
    assert api.get("/v1/settings/version", headers=_auth(ADMIN)).status_code == 200
    assert api.get("/v1/settings/version", headers=_auth("the-next-admin-token-" + "d" * 20)).status_code == 200


def _schema_value(schema, spec):
    while "$ref" in schema:
        schema = spec["components"]["schemas"][schema["$ref"].rsplit("/", 1)[1]]
    for key in ("anyOf", "oneOf"):
        if key in schema:
            choices = [item for item in schema[key] if item.get("type") != "null"]
            return _schema_value(choices[0], spec) if choices else None
    if "allOf" in schema:
        merged = {"type": "object", "properties": {}, "required": []}
        for item in schema["allOf"]:
            value = _schema_value(item, spec)
            merged["properties"].update(value if isinstance(value, dict) else {})
            merged["required"].extend(item.get("required", []))
        schema = merged
    if "default" in schema:
        return schema["default"]
    if "enum" in schema:
        return schema["enum"][0]
    kind = schema.get("type", "object")
    if kind == "object":
        properties = schema.get("properties", {})
        return {name: _schema_value(properties[name], spec) for name in schema.get("required", [])
                if name in properties}
    if kind == "array":
        return []
    if kind == "integer":
        return schema.get("minimum", 1)
    if kind == "number":
        return schema.get("minimum", 1.0)
    if kind == "boolean":
        return False
    if kind == "string":
        return "2026-01-01T00:00:00Z" if schema.get("format") == "date-time" else "test"
    return None


def _path_value(name):
    if name.endswith("_id") or name in ("id", "revision"):
        return "1"
    if name in ("code", "language", "lang"):
        return "en"
    if name == "key":
        return "MAX_TOKENS"
    return "test"


def _parameter_value(parameter, spec):
    if "$ref" in parameter:
        parameter = spec["components"]["parameters"][parameter["$ref"].rsplit("/", 1)[1]]
    schema = parameter.get("schema", {})
    if "default" in schema:
        return schema["default"]
    if parameter["name"].lower() == "idempotency-key":
        return "scope-test-idempotency-key-0001"
    return _schema_value(schema, spec)


def test_every_openapi_route_rejects_each_token_with_the_wrong_scope(api, monkeypatch):
    monkeypatch.setenv("EVA_API_RATE_CHAT_READ", "1000000,1000000")
    monkeypatch.setenv("EVA_API_RATE_CHAT_WRITE", "1000000,1000000")
    monkeypatch.setenv("EVA_API_RATE_ADMIN_READ", "1000000,1000000")
    monkeypatch.setenv("EVA_API_RATE_ADMIN_WRITE", "1000000,1000000")
    spec = json.loads((Path(__file__).resolve().parents[1] / "docs" / "api" / "openapi.json").read_text(encoding="utf-8"))
    token_scopes = {CHAT: {"chat"}, ADMIN: {"admin:read", "admin:write"}}
    checked = 0
    for path, path_item in spec["paths"].items():
        if not path.startswith("/v1/"):
            continue
        for method, operation in path_item.items():
            if not isinstance(operation, dict) or "operationId" not in operation:
                continue
            requirements = operation.get("security", [])
            assert requirements, (method, path)
            permitted = {
                token for token, scopes in token_scopes.items()
                if any(all(scope in scopes for scope in requirement.get("bearerAuth", []))
                       for requirement in requirements)
            }
            denied = set(token_scopes) - permitted
            if not denied:
                continue
            url = path
            for name in re.findall(r"{([^}]+)}", path):
                url = url.replace("{" + name + "}", _path_value(name))
            params, headers = {}, {}
            for parameter in operation.get("parameters", []):
                if "$ref" in parameter:
                    parameter = spec["components"]["parameters"][parameter["$ref"].rsplit("/", 1)[1]]
                if not parameter.get("required"):
                    continue
                value = _parameter_value(parameter, spec)
                if parameter["in"] == "query":
                    params[parameter["name"]] = value
                elif parameter["in"] == "header":
                    headers[parameter["name"]] = value
            body = None
            request_body = operation.get("requestBody", {})
            if request_body.get("required"):
                schema = request_body.get("content", {}).get("application/json", {}).get("schema", {})
                body = _schema_value(schema, spec)
            for token in denied:
                auth_headers = _auth(token)
                auth_headers.update(headers)
                response = api.request(method.upper(), url, params=params, headers=auth_headers, json=body)
                assert response.status_code == 403, (method, path, response.status_code)
                assert response.headers["content-type"].startswith("application/problem+json")
                assert response.json()["code"] == "forbidden_scope"
                assert CHAT not in response.text and ADMIN not in response.text
                checked += 1
    assert checked > 0


def test_a_token_that_is_not_configured_never_matches_an_empty_hash(api, monkeypatch):
    monkeypatch.setenv("EVA_API_CHAT_TOKEN_SHA256", "")
    monkeypatch.setenv("EVA_API_ADMIN_TOKEN_SHA256", "")
    assert api.get("/v1/settings/version", headers=_auth("")).status_code == 401
    assert api.get("/v1/settings/version", headers=_auth(CHAT)).status_code == 401


def test_docs_and_cors_are_off(api):
    for path in ("/docs", "/redoc"):
        _problem(api.get(path), "not_found", 404)
    response = api.options("/v1/settings/version", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})
    assert "access-control-allow-origin" not in response.headers


# --- actor and role ---------------------------------------------------------------------------------------------------

def test_chat_token_may_never_send_an_actor_or_role(api):
    _problem(api.get("/v1/settings/version", headers=_auth(CHAT, actor=EDITOR)), "actor_not_allowed", 403)
    _problem(api.get("/v1/settings/version", headers=_auth(CHAT, role="admin")), "actor_not_allowed", 403)


@pytest.mark.parametrize("actor,route,status,code", [
    (None, "/t/editor", 403, "actor_required"),
    (VIEWER, "/t/editor", 403, "forbidden_role"),
    ("stranger@example.com", "/t/editor", 403, "forbidden_role"),
    (TRANS, "/t/editor", 403, "forbidden_role"),
    (EDITOR, "/t/editor", 200, None),
    (BOSS, "/t/editor", 200, None),
    (EDITOR, "/t/admin", 403, "forbidden_role"),
    (BOSS, "/t/admin", 200, None),
    (TRANS, "/t/translator", 200, None),
    (VIEWER, "/t/translator", 403, "forbidden_role"),
    (EDITOR, "/t/translator", 200, None),
])
def test_role_comes_from_the_allowlists(api, actor, route, status, code):
    response = api.get(route, headers=_auth(ADMIN, actor=actor))
    if code:
        _problem(response, code, status)
    else:
        assert response.status_code == 200


def test_a_role_header_can_lower_but_never_raise_privilege(api):
    _problem(api.get("/t/editor", headers=_auth(ADMIN, actor=VIEWER, role="editor")), "role_mismatch", 403)
    _problem(api.get("/t/editor", headers=_auth(ADMIN, actor="stranger@example.com", role="admin")), "role_mismatch", 403)
    assert api.get("/t/editor", headers=_auth(ADMIN, actor=BOSS, role="editor")).json() == {"role": "editor"}
    _problem(api.get("/t/editor", headers=_auth(ADMIN, actor=BOSS, role="viewer")), "forbidden_role", 403)


def test_a_malformed_actor_is_a_400_that_does_not_echo_it(api):
    response = api.get("/v1/settings/version", headers=_auth(ADMIN, actor="zz spaced value 77"))
    _problem(response, "malformed_request", 400)
    assert "zz spaced value 77" not in response.text


# --- error mapping: no engine text, URL, password or value ---------------------------------------------------------------

def test_a_trigger_refusal_is_409_with_the_trigger_text_and_no_sql(api):
    response = api.get("/t/integrity")
    body = _problem(response, "integrity_refused", 409)
    assert body["detail"] == "an approved translation is final"
    assert "UPDATE" not in response.text and "ui_translations" not in response.text


@pytest.mark.parametrize("text,code", [("settings history is append-only", "append_only_violation"),
                                       ("content is archived, never deleted", "append_only_violation"),
                                       ("a retired lesson stays retired", "integrity_refused")])
def test_integrity_texts_map_to_the_codes_staff_friendly_error_matches(text, code):
    from eva_api import problems
    problem = problems.from_db(db.IntegrityError(text))
    assert (problem.code, problem.detail, problem.status) == (code, text, 409)


def test_locked_is_503_retryable_with_retry_after(api):
    response = api.get("/t/locked")
    body = _problem(response, "db_busy", 503)
    assert body["retryable"] is True and "locked" in body["detail"]
    assert response.headers["retry-after"] == "1"


def test_lost_connection_keeps_the_phrase_the_portal_matches(api):
    body = _problem(api.get("/t/unknown-write"), "write_outcome_unknown", 503)
    assert "may not have been saved" in body["detail"]


def test_a_db_error_shows_its_class_name_only(api, caplog):
    caplog.set_level(logging.DEBUG)
    response = api.get("/t/dberror")
    body = _problem(response, "db_unavailable", 503)
    assert body["detail"] == "DBError"
    assert "hunter2" not in response.text and "6900" not in response.text and "hunter2" not in caplog.text


def test_value_errors_keep_their_text_and_tickets_full_has_its_own_code(api):
    assert _problem(api.get("/t/full"), "tickets_full", 409)["detail"] == db.TICKETS_FULL
    assert _problem(api.get("/t/rule"), "business_rule_refused", 409)["detail"] == "Archive or move the category's items first."


def test_an_unexpected_exception_is_a_generic_500_and_never_reaches_body_or_log(api, caplog):
    caplog.set_level(logging.DEBUG)
    response = api.get("/t/crash")
    body = _problem(response, "internal_error", 500)
    assert "detail" not in body
    assert "hunter2" not in response.text and "6900" not in response.text
    assert "hunter2" not in caplog.text and "6900" not in caplog.text and "Traceback" not in caplog.text
    assert "RuntimeError" in caplog.text  # the class name is logged


# --- request id ------------------------------------------------------------------------------------------------------

def test_request_id_round_trips_and_bad_ones_are_replaced(api):
    ok = api.get("/healthz", headers={"X-Request-Id": "trace-1234_abcd"})
    assert ok.headers["x-request-id"] == "trace-1234_abcd"
    for bad in ("short", "has space in it 123", "x" * 80, "semi;colon;12345"):
        got = api.get("/healthz", headers={"X-Request-Id": bad}).headers["x-request-id"]
        assert got != bad and len(got) == 32
    assert api.get("/healthz").headers["x-request-id"] != api.get("/healthz").headers["x-request-id"]
    _problem(api.get("/v1/settings/version", headers={"X-Request-Id": "trace-1234_abcd"}), "unauthorized", 401)


def test_responses_are_never_cacheable_and_not_sniffable(api):
    response = api.get("/healthz")
    assert response.headers["cache-control"] == "no-store" and response.headers["x-content-type-options"] == "nosniff"


# --- rate limit, body limit, validation ---------------------------------------------------------------------------------

def test_rate_limit_gives_429_with_retry_after_per_token_and_class(api, monkeypatch):
    monkeypatch.setenv("EVA_API_RATE_CHAT_READ", "60,2")
    assert [api.get("/v1/settings/version", headers=_auth(CHAT)).status_code for _ in range(2)] == [200, 200]
    response = api.get("/v1/settings/version", headers=_auth(CHAT))
    _problem(response, "rate_limited", 429)
    assert int(response.headers["retry-after"]) >= 1
    assert api.get("/v1/settings/version", headers=_auth(ADMIN)).status_code == 200  # another token, another bucket


@pytest.mark.parametrize("raw", ["0,5", "-1,5", "60,0", "nan,5"])
def test_a_zero_or_negative_rate_setting_falls_back_to_the_default(api, monkeypatch, raw):
    monkeypatch.setenv("EVA_API_RATE_CHAT_READ", raw)
    assert ratelimit.settings.rate_limit("chat-read") == (1200, 200)
    assert [api.get("/v1/settings/version", headers=_auth(CHAT)).status_code for _ in range(10)] == [200] * 10


def test_a_failed_login_attempt_still_costs_nothing_on_other_tokens(api, monkeypatch):
    monkeypatch.setenv("EVA_API_RATE_ADMIN_READ", "60,1")
    assert api.get("/v1/settings/version", headers=_auth(ADMIN)).status_code == 200
    _problem(api.get("/v1/settings/version", headers=_auth(ADMIN)), "rate_limited", 429)
    assert api.get("/v1/settings/version", headers=_auth(CHAT)).status_code == 200


def test_body_over_the_cap_is_413_by_header_and_by_streaming(api):
    big = json.dumps({"n": 1, "pad": "x" * (300 * 1024)})
    _problem(api.post("/t/body", content=big, headers={"Content-Type": "application/json"}), "payload_too_large", 413)

    def chunks():
        for _ in range(40):
            yield b"x" * 10240
    _problem(api.post("/t/body", content=chunks(), headers={"Content-Type": "application/json"}), "payload_too_large", 413)


def test_message_route_gets_the_larger_cap():
    from eva_api import middleware
    assert middleware._cap("/v1/conversations/12/messages") == 8 * 1024 * 1024
    assert middleware._cap("/v1/conversations/12/tickets") == 256 * 1024


def test_validation_names_the_field_and_never_echoes_the_value(api):
    response = api.post("/t/body", json={"n": "hunter2-not-a-number"})
    body = _problem(response, "validation_failed", 422)
    assert body["errors"] == [{"field": "n", "message": "int_parsing"}]
    assert "hunter2" not in response.text
    _problem(api.post("/t/body", content="{not json", headers={"Content-Type": "application/json"}), "malformed_request", 400)


def test_unknown_route_and_wrong_method_are_problems(api):
    _problem(api.get("/v1/nothing-here"), "not_found", 404)
    response = api.post("/v1/settings/version", headers=_auth(CHAT))
    _problem(response, "method_not_allowed", 405)


# --- the first real slice ----------------------------------------------------------------------------------------------

def test_settings_version_matches_db_and_supports_etag(api):
    first = api.get("/v1/settings/version", headers=_auth(CHAT))
    assert first.json() == {"version": db.settings_version()} and first.headers["etag"] == f'W/"{db.settings_version()}"'
    not_modified = api.get("/v1/settings/version", headers={**_auth(CHAT), "If-None-Match": first.headers["etag"]})
    assert not_modified.status_code == 304 and not_modified.content == b""
    db.set_setting("MAX_TOOL_ROUNDS", "5", "", "5", EDITOR, "test")
    changed = api.get("/v1/settings/version", headers={**_auth(CHAT), "If-None-Match": first.headers["etag"]})
    assert changed.status_code == 200 and changed.json()["version"] == db.settings_version() > first.json()["version"]


def test_settings_put_is_admin_only_and_locked_settings_stay_locked(api):
    editor_headers = _auth(ADMIN, actor=EDITOR)
    admin_headers = _auth(ADMIN, actor=BOSS)
    editable = {"value": "7", "old_display": "5", "new_display": "7", "reason": "test"}
    _problem(api.put("/v1/settings/MAX_TOOL_ROUNDS", headers=editor_headers, json=editable),
             "forbidden_role", 403)
    _problem(api.put("/v1/settings/MAX_TOOL_ROUNDS", headers=_auth(ADMIN), json=editable),
             "actor_required", 403)
    # Provider keys became portal-managed (2026-12-15); a locked safeguard still refuses an admin.
    locked = {**editable, "value": "false"}
    _problem(api.put("/v1/settings/REDACT_STORED", headers=admin_headers, json=locked),
             "setting_locked", 403)
    assert "REDACT_STORED" not in db.settings_overrides()
    assert api.put("/v1/settings/MAX_TOOL_ROUNDS", headers=admin_headers, json=editable).status_code == 204
    assert db.settings_history()[0]["actor"] == BOSS


def test_chat_token_gets_runtime_secrets_but_not_token_hashes(api):
    """Provider keys and the SMTP password reach the chat process (it calls the providers, decided 2026-12-15); other
    secrets, such as the API's token hashes, never do."""
    key = "sk-ant-synthetic-" + "k" * 24
    db.set_setting("ANTHROPIC_API_KEY", key, "", "set", BOSS, "test")
    db.set_setting("EVA_API_CHAT_TOKEN_SHA256", "h" * 64, "", "set", BOSS, "test")
    body = api.get("/v1/settings/overrides", headers=_auth(CHAT)).json()
    assert body["overrides"]["ANTHROPIC_API_KEY"] == key
    assert "EVA_API_CHAT_TOKEN_SHA256" not in body["overrides"] and body["secret_set"] == []


def test_lessons_route_scopes_by_product_and_refuses_product_with_all(api):
    for text, product in (("Shared.", None), ("Only A.", "product-a")):
        lid = db.propose_lesson(text, EDITOR, 3, product=product)
        db.link_lesson_case(lid, f"c{lid}")
        db.approve_lesson(lid, BOSS)
        db.activate_lesson(lid, BOSS)
    texts = lambda r: [x["text"] for x in r.json()["items"]]
    chat = _auth(CHAT)
    assert texts(api.get("/v1/lessons?product=product-a", headers=chat)) == ["Shared.", "Only A."]
    assert texts(api.get("/v1/lessons?product=unsure", headers=chat)) == ["Shared."]
    assert texts(api.get("/v1/lessons", headers=chat)) == ["Shared.", "Only A."]  # no product: every lesson, as before
    _problem(api.get("/v1/lessons?status=all&product=product-a", headers=_auth(ADMIN, actor=BOSS)),
             "validation_failed", 422)
    body = _problem(api.get("/v1/lessons?product=Bad%20Id", headers=chat), "business_rule_refused", 409)  # db words it
    assert "lowercase" in body["detail"]


def test_read_heavy_settings_content_lessons_and_translation_routes_support_304(api):
    admin_headers = _auth(ADMIN, actor=BOSS)
    translator_headers = _auth(ADMIN, actor=TRANS)
    for path, headers in (
        ("/v1/settings/overrides", admin_headers),
        ("/v1/settings/history?limit=10", admin_headers),
        ("/v1/content/categories", admin_headers),
        ("/v1/lessons?status=all", admin_headers),
        ("/v1/ui-translations?lang=de", translator_headers),
    ):
        first = api.get(path, headers=headers)
        assert first.status_code == 200 and first.headers.get("etag"), path
        unchanged = api.get(path, headers={**headers, "If-None-Match": first.headers["etag"]})
        assert unchanged.status_code == 304 and unchanged.content == b"", path


def test_content_two_person_approval_and_publication_idempotency_over_http(api, monkeypatch):
    monkeypatch.setattr(config, "CONTENT_TWO_PERSON", True)
    editor_headers = _auth(ADMIN, actor=EDITOR)
    admin_headers = _auth(ADMIN, actor=BOSS)
    missing_key = api.post("/v1/content/categories", headers=editor_headers, json={"name": "Prompt Five"})
    _problem(missing_key, "validation_failed", 422)

    category = api.post(
        "/v1/content/categories",
        headers={**editor_headers, "Idempotency-Key": "category-create-01"},
        json={"name": "Prompt Five"},
    )
    assert category.status_code == 201
    category_id = category.json()["category_id"]
    item = api.post(
        f"/v1/content/categories/{category_id}/items",
        headers={**editor_headers, "Idempotency-Key": "item-create-0001"},
        json={"title": "Synthetic item", "body": "A test-only answer."},
    )
    assert item.status_code == 201
    item_id = item.json()["item_id"]
    revisions = api.get(f"/v1/content/items/{item_id}/revisions", headers=editor_headers).json()["items"]
    revision_id = revisions[0]["id"]
    assert api.post(f"/v1/content/revisions/{revision_id}/transitions", headers=editor_headers,
                    json={"action": "submit"}).status_code == 204
    _problem(api.post(f"/v1/content/revisions/{revision_id}/approval", headers=editor_headers, json={}),
             "self_approval", 409)
    assert api.post(f"/v1/content/revisions/{revision_id}/approval", headers=admin_headers, json={}).status_code == 204

    key = "publication-prompt5-01"
    payload = {"reason": "test publication"}
    publications_before = len(db.list_publications())
    first = api.post("/v1/content/publications", headers={**admin_headers, "Idempotency-Key": key}, json=payload)
    replay = api.post("/v1/content/publications", headers={**admin_headers, "Idempotency-Key": key}, json=payload)
    assert first.status_code == replay.status_code == 201
    assert first.json() == replay.json() and replay.headers["idempotent-replayed"] == "true"
    assert len(db.list_publications()) == publications_before + 1


def test_translator_can_read_translations_but_not_content(api):
    translator_headers = _auth(ADMIN, actor=TRANS)
    assert api.get("/v1/ui-translations?lang=de", headers=translator_headers).status_code == 200
    _problem(api.get("/v1/content/categories", headers=translator_headers), "forbidden_role", 403)


# --- logging: one line, no data --------------------------------------------------------------------------------------------

def test_access_log_has_the_template_not_the_url_and_no_secrets(api, caplog):
    caplog.set_level(logging.INFO, logger="eva_api.access")
    api.get("/v1/settings/version?token=secret-in-query&email=x@example.com", headers=_auth(ADMIN, actor=EDITOR))
    lines = [json.loads(r.message) for r in caplog.records if r.name == "eva_api.access"]
    assert len(lines) == 1
    line = lines[0]
    assert set(line) == {"ts", "request_id", "method", "route", "status", "duration_ms", "scope", "role", "actor_hash",
                         "db_calls", "db_ms"}
    assert line["route"] == "/v1/settings/version" and line["status"] == 200 and line["scope"] == "admin"
    assert line["role"] == "editor" and line["db_calls"] == 1
    assert line["actor_hash"] == _sha(EDITOR)[:12]
    for secret in ("secret-in-query", EDITOR, ADMIN, CHAT, "Bearer"):
        assert secret not in caplog.text


def test_unmatched_routes_are_logged_with_a_fixed_label(api, caplog):
    caplog.set_level(logging.INFO, logger="eva_api.access")
    api.get("/v1/users/1234/secret-path")
    assert json.loads(caplog.records[-1].message)["route"] == "unmatched" and "secret-path" not in caplog.text


# --- OpenAPI ----------------------------------------------------------------------------------------------------------------

def test_committed_openapi_json_matches_the_service():
    committed = json.loads((Path(__file__).parent.parent / "docs" / "api" / "openapi.json").read_text(encoding="utf-8"))
    assert committed == create_app().openapi(), "regenerate: python -m eva_api.export_openapi > docs/api/openapi.json"


def _design_scopes(design, operation_id):
    """The scopes the design yaml gives one operation, in its order (one bearerAuth entry per scope)."""
    block = design.split(f'operationId: "{operation_id}"', 1)[1]
    block = re.split(r'\n  "/|\n    (?:get|post|put|patch|delete):', block, maxsplit=1)[0]
    scopes = re.findall(r'- bearerAuth:\s*\n\s*- "([a-z:\-]+)"', block)
    assert scopes, operation_id
    return scopes


def test_every_implemented_operation_is_in_the_design_contract():
    design = (Path(__file__).parent.parent / "docs" / "api" / "openapi.yaml").read_text(encoding="utf-8")
    spec = create_app().openapi()
    for path, operations in spec["paths"].items():
        for method, operation in operations.items():
            assert f'operationId: "{operation["operationId"]}"' in design, (path, method)
            assert f'\n  {json.dumps(path)}:' in design or f"\n  {path}:" in design, path
            if path.startswith("/v1"):
                granted = [entry["bearerAuth"][0] for entry in operation["security"]]
                assert granted and set(granted) <= set(_design_scopes(design, operation["operationId"])), (path, method, granted)  # a route may grant fewer scopes than the design until its staff projection is built, never more


def test_errors_are_documented_as_problem_json_and_no_default_422_shape_remains():
    spec = create_app().openapi()
    assert "Problem" in spec["components"]["schemas"]
    assert not {"HTTPValidationError", "ValidationError"} & set(spec["components"]["schemas"])  # FastAPI's default 422 shape
    assert spec["components"]["securitySchemes"]["bearerAuth"]["scheme"] == "bearer"
    for operations in spec["paths"].values():
        for operation in operations.values():
            for status, response in operation["responses"].items():
                if status.isdigit() and int(status) >= 400:
                    assert "application/problem+json" in response["content"]


# --- start-up -----------------------------------------------------------------------------------------------------------------

def test_lifespan_runs_init_db_once_and_applies_settings_without_model_clients(monkeypatch):
    calls = []
    monkeypatch.setattr(db, "init_db", lambda: calls.append("init_db"))
    monkeypatch.setattr(aps, "refresh", lambda on_secrets_changed=None: calls.append(("refresh", on_secrets_changed)))
    with TestClient(create_app()):
        pass
    assert calls[0] == "init_db" and calls[1][0] == "refresh" and calls.count("init_db") == 1
    assert callable(calls[1][1]) and calls[1][1]() is None  # the API passes a no-op, so chatbot is never imported


def test_request_thread_pool_uses_the_effective_database_pool_setting(monkeypatch):
    import anyio

    monkeypatch.setattr(config, "DB_POOL_MAX", 8)
    monkeypatch.setattr(aps, "refresh", lambda **kwargs: setattr(config, "DB_POOL_MAX", 3))
    app = create_app()

    async def thread_pool_limit():
        return {"limit": anyio.to_thread.current_default_thread_limiter().total_tokens}

    app.add_api_route("/t/thread-pool-limit", thread_pool_limit, methods=["GET"])
    with TestClient(app) as client:
        assert client.get("/t/thread-pool-limit").json() == {"limit": 3}


def test_lifespan_purges_idempotency_records(monkeypatch):
    import i18n
    import prompts

    calls = []
    monkeypatch.setattr(db, "init_db", lambda: None)
    monkeypatch.setattr(aps, "refresh", lambda on_secrets_changed=None: None)
    monkeypatch.setattr(prompts, "ensure_default_content", lambda: None)
    monkeypatch.setattr(i18n, "ensure_default_ui_text", lambda: None)
    monkeypatch.setattr(db, "purge_older_than", lambda days: calls.append(("retention", days)))
    monkeypatch.setattr(db, "idempotency_purge", lambda: calls.append("idempotency"))
    with TestClient(create_app()):
        pass
    assert calls == [("retention", config.RETENTION_DAYS), "idempotency"]


def test_refresh_calls_the_hook_instead_of_clearing_clients_when_a_secret_changes(monkeypatch):
    for name in aps.SECRETS:
        monkeypatch.setenv(name, "")
    db.set_setting("EVA_API_CHAT_TOKEN_SHA256", "synthetic-token-hash", "", "set", EDITOR, "test")
    seen = []
    monkeypatch.setattr(aps, "_clear_clients", lambda: seen.append("cleared"))
    store.mark_data_process()  # this is the API's own refresh (eva_api.app._refresh_direct), not the app's
    with store.direct():
        assert aps.refresh(on_secrets_changed=lambda: seen.append("hook")) is True
    assert seen == ["hook"]


def test_mint_token_prints_a_token_and_its_hash(capsys):
    mint_token.main()
    lines = dict(line.split(": ", 1) for line in capsys.readouterr().out.strip().splitlines())
    assert _sha(lines["token"].strip()) == lines["sha256"].strip() and len(lines["token"].strip()) >= 40
