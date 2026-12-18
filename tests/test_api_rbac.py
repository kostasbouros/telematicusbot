"""The /v1/rbac routes (docs/decisions/0001-db-driven-rbac.md): admin only, thin wrappers over db.rbac_*."""
import pytest

import config
import db
from tests.differential.harness import ADMIN_TOKEN, ApiSession

ROOT = "root@example.com"


@pytest.fixture
def api(monkeypatch):
    for name in ("STAFF_EDITORS", "STAFF_VIEWERS", "STAFF_TRANSLATORS", "STAFF_TRANSLATION_ADMINS"):
        monkeypatch.setattr(config, name, set())
    monkeypatch.setattr(config, "STAFF_ADMINS", {ROOT})
    session = ApiSession(monkeypatch)
    session.start()
    yield session
    session.stop()


def headers(actor=ROOT, role="admin", key=None):
    result = {"Authorization": f"Bearer {ADMIN_TOKEN}", "X-Eva-Actor": actor, "X-Eva-Role": role}
    if key:
        result["Idempotency-Key"] = key
    return result


def test_only_an_administrator_may_use_the_rbac_routes(api, monkeypatch):
    monkeypatch.setattr(config, "STAFF_EDITORS", {"ed@example.com"})
    assert api.http.get("/v1/rbac/users", headers=headers()).status_code == 200
    denied = api.http.get("/v1/rbac/users", headers=headers("ed@example.com", "editor"))
    assert (denied.status_code, denied.json()["code"]) == (403, "forbidden_role")
    assert api.http.post("/v1/rbac/users", json={"email": "x@example.com"},
                         headers=headers("ed@example.com", "editor")).status_code == 403
    assert db.rbac_users() == []


def test_build_users_roles_templates_and_groups_over_http_and_resolve_them(api):
    http = api.http
    role = http.post("/v1/rbac/roles", json={"name": "Support", "tier": "editor"}, headers=headers(key="key-role-1")).json()["id"]
    template = http.post("/v1/rbac/templates", json={"name": "Desk", "permissions": ["inbox:read", "inbox:write"]},
                         headers=headers(key="key-template-1")).json()["id"]
    group = http.post("/v1/rbac/groups", json={"name": "Night"}, headers=headers(key="key-group-1")).json()["id"]
    assert http.post("/v1/rbac/users", json={"email": "Ana@Example.com", "display_name": "Ana"},
                     headers=headers(key="key-user-1")).json() == {"email": "ana@example.com"}
    for url, body in ((f"/v1/rbac/roles/{role}/templates", {"ids": [template]}),
                      (f"/v1/rbac/groups/{group}/members", {"emails": ["ana@example.com"]}),
                      (f"/v1/rbac/groups/{group}/roles", {"ids": [role]})):
        assert http.put(url, json=body, headers=headers()).status_code == 204
    access = http.get("/v1/rbac/access", params={"email": "ana@example.com"}, headers=headers()).json()
    assert access == {"tier": "editor", "permissions": ["inbox:read", "inbox:write"]}
    assert http.patch("/v1/rbac/users/ana@example.com", json={"status": "disabled"}, headers=headers()).status_code == 204
    assert http.get("/v1/rbac/access", params={"email": "ana@example.com"}, headers=headers()).json() == {
        "tier": None, "permissions": []}
    assert [r["name"] for r in http.get("/v1/rbac/roles", headers=headers()).json()["items"]] == ["Support"]
    assert http.get("/v1/rbac/events", headers=headers()).json()["items"][0]["action"] == "disable"


def test_a_refusal_reaches_the_caller_with_its_message(api, monkeypatch):
    monkeypatch.setattr(config, "STAFF_ADMINS", {ROOT, "root2@example.com"})
    db.rbac_create_user(ROOT, "ana@example.com")
    url = "/v1/rbac/users/root@example.com/roles"
    env_admin = api.http.put(url, json={"ids": []}, headers=headers("root2@example.com"))
    assert (env_admin.status_code, env_admin.json()["code"]) == (409, "business_rule_refused")
    assert "environment" in env_admin.json()["detail"]
    own = api.http.put(url, json={"ids": []}, headers=headers(ROOT))
    assert (own.status_code, "your own" in own.json()["detail"]) == (409, True)


def test_a_creating_post_with_the_same_key_creates_once(api):
    first = api.http.post("/v1/rbac/users", json={"email": "ana@example.com"}, headers=headers(key="key-the-same"))
    again = api.http.post("/v1/rbac/users", json={"email": "ana@example.com"}, headers=headers(key="key-the-same"))
    assert (first.status_code, again.status_code, again.json()) == (201, 201, {"email": "ana@example.com"})
    assert len(db.rbac_users()) == 1


def test_import_from_env_over_http(api, monkeypatch):
    monkeypatch.setattr(config, "STAFF_VIEWERS", {"vi@example.com"})
    assert api.http.post("/v1/rbac/seed", headers=headers()).json() == {"users": 1, "roles": 4, "templates": 4}
    assert api.http.post("/v1/rbac/seed", headers=headers()).status_code == 409


def test_the_store_client_round_trips_values_and_rebuilds_refusals_as_valueerror(api):
    import store
    bound = store.client.bind_staff(ROOT, "admin")
    try:
        role = store.rbac_create_role(ROOT, "Support", "viewer")
        template = store.rbac_create_template(ROOT, "Desk", ["inbox:read"])
        store.rbac_set_role_templates(ROOT, role, [template])
        assert store.rbac_create_user(ROOT, "Ana@Example.com") == "ana@example.com"
        store.rbac_set_user_roles(ROOT, "ana@example.com", [role])
        assert store.rbac_users()[0]["role_ids"] == [role]
        assert store.rbac_roles()[0]["template_ids"] == [template]
        assert store.resolve_access("ana@example.com") == ("viewer", frozenset({"inbox:read"}))
        assert store.resolve_access("ghost@example.com") == (None, frozenset())
        with pytest.raises(ValueError, match="your own"):
            store.rbac_set_user_roles(ROOT, ROOT, [])
        with pytest.raises(ValueError, match="already"):
            store.rbac_create_role(ROOT, "support", "editor")
    finally:
        store.client.reset_staff(bound)


def test_a_database_administrator_who_is_on_no_env_list_may_use_the_routes_until_disabled(api):
    db.rbac_create_user(ROOT, "ad@example.com")
    db.rbac_set_user_roles(ROOT, "ad@example.com", [db.rbac_create_role(ROOT, "Admins", "admin")])
    db.rbac_create_user(ROOT, "two@example.com")
    db.rbac_set_user_roles(ROOT, "two@example.com", [db.rbac_create_role(ROOT, "Admins too", "admin")])
    assert api.http.get("/v1/rbac/users", headers=headers("ad@example.com")).status_code == 200
    db.rbac_update_user(ROOT, "ad@example.com", status="disabled")
    assert api.http.get("/v1/rbac/users", headers=headers("ad@example.com")).status_code == 403
