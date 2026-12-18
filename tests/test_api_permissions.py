"""API routes gate on permissions (docs/decisions/0001-db-driven-rbac.md, step 1 of the migration off tiers): a person
passes when resolve_access gives them the route's permission, and nobody's access changes for the built-in tiers."""
import importlib
import pkgutil

import pytest

import config
import db
from eva_api import auth
from eva_api import routes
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


def _headers(actor, role="editor"):
    return {"Authorization": f"Bearer {ADMIN_TOKEN}", "X-Eva-Actor": actor, "X-Eva-Role": role}


def _person(email, tier, permissions):
    """A database user whose only role has one template of exactly `permissions`."""
    db.rbac_create_user(ROOT, email)
    role = db.rbac_create_role(ROOT, f"{email} role", tier)
    template = db.rbac_create_template(ROOT, f"{email} template", permissions)
    db.rbac_set_role_templates(ROOT, role, [template])
    db.rbac_set_user_roles(ROOT, email, [role])


def test_a_route_needs_its_permission_not_a_tier(api):
    _person("narrow@example.com", "editor", ["lessons:read"])  # an editor tier, but no translations permission
    _person("reader@example.com", "viewer", ["translations:read"])  # a viewer tier WITH it
    narrow = api.http.get("/v1/ui-translations", params={"lang": "en"}, headers=_headers("narrow@example.com"))
    assert (narrow.status_code, narrow.json()["code"]) == (403, "forbidden_role")
    assert api.http.get("/v1/ui-translations", params={"lang": "en"},
                        headers=_headers("reader@example.com", "viewer")).status_code == 200


def test_a_role_claim_caps_the_permissions_too(api):
    _person("wide@example.com", "admin", ["translations:read", "translations:write"])
    ok = api.http.get("/v1/ui-translations", params={"lang": "en"}, headers=_headers("wide@example.com", "admin"))
    assert ok.status_code == 200
    capped = api.http.get("/v1/ui-translations", params={"lang": "en"}, headers=_headers("wide@example.com", "viewer"))
    assert capped.status_code == 403  # claimed viewer: the viewer defaults have no translations permission (as before)


def _gates():
    """Every access() dependency with a permission that the app's routes use: [(legacy role, permission)]."""
    seen = {}
    for module in pkgutil.iter_modules(routes.__path__):
        router = getattr(importlib.import_module(f"eva_api.routes.{module.name}"), "router", None)
        for route in getattr(router, "routes", []):
            for dep in getattr(getattr(route, "dependant", None), "dependencies", []):
                if getattr(dep.call, "permission", None):
                    seen[(dep.call.legacy_role, dep.call.permission)] = True
    return list(seen)


def test_a_converted_gate_lets_in_exactly_the_tiers_its_old_role_did():
    gates = _gates()
    assert gates, "no route gates on a permission yet"
    for legacy_role, permission in gates:
        for tier in db.RBAC_TIER_ORDER:
            assert (tier in auth.ACCEPTS[legacy_role]) == (permission in db.RBAC_TIER_PERMISSIONS[tier]), \
                f"{permission} (was role={legacy_role}) changes access for the {tier} tier"


def test_the_lesson_list_follows_the_lessons_read_permission_not_the_tier(api):
    _person("tr@example.com", "translator", ["lessons:read"])  # a translator tier WITH it
    _person("desk@example.com", "editor", ["inbox:read"])  # an editor tier WITHOUT it
    allowed = api.http.get("/v1/lessons", params={"status": "all"}, headers=_headers("tr@example.com", "translator"))
    assert allowed.status_code == 200
    denied = api.http.get("/v1/lessons", params={"status": "all"}, headers=_headers("desk@example.com"))
    assert (denied.status_code, denied.json()["code"]) == (403, "forbidden_role")
