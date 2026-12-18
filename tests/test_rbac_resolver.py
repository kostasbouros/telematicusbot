"""db.resolve_access(email) -> (tier, permissions): the one place that turns a staff email into what they may do
(docs/decisions/0001-db-driven-rbac.md). Fails closed: an unknown, disabled or role-less person gets (None, empty)."""
import pytest

import config
import db
from tests.support import raw

NOBODY = (None, frozenset())


@pytest.fixture(autouse=True)
def allowlists(monkeypatch):
    for name in ("STAFF_ADMINS", "STAFF_EDITORS", "STAFF_VIEWERS", "STAFF_TRANSLATORS", "STAFF_TRANSLATION_ADMINS"):
        monkeypatch.setattr(config, name, set())


def test_with_no_rbac_users_the_env_allowlists_decide(monkeypatch):
    monkeypatch.setattr(config, "STAFF_EDITORS", {"ed@example.com"})
    monkeypatch.setattr(config, "STAFF_VIEWERS", {"vi@example.com"})
    monkeypatch.setattr(config, "STAFF_TRANSLATORS", {"tr@example.com"})
    assert db.resolve_access("ed@example.com")[0] == "editor"
    assert db.resolve_access("vi@example.com")[0] == "viewer"
    assert db.resolve_access("tr@example.com")[0] == "translator"
    assert db.resolve_access("stranger@example.com") == NOBODY


def _user(email, status="active"):
    with raw.connect() as conn:
        conn.execute("INSERT INTO staff_users (email, status, created_by) VALUES (?, ?, 'seed@example.com')", (email, status))


def _role(name, tier, templates=()):
    """A role with the given tier; templates = {template name: [permissions]} it points at. Returns the role id."""
    with raw.connect() as conn:
        role = conn.execute("INSERT INTO rbac_roles (name, tier, created_by) VALUES (?, ?, 'seed@example.com') RETURNING id",
                            (name, tier)).fetchone()[0]
        for template, permissions in dict(templates).items():
            found = conn.execute("SELECT id FROM rbac_templates WHERE name = ?", (template,)).fetchone()
            if found is None:
                found = conn.execute("INSERT INTO rbac_templates (name, created_by) VALUES (?, 'seed@example.com') "
                                     "RETURNING id", (template,)).fetchone()
                for permission in permissions:
                    conn.execute("INSERT INTO rbac_template_perms (template_id, permission) VALUES (?, ?)",
                                 (found[0], permission))
            conn.execute("INSERT INTO rbac_role_templates (role_id, template_id) VALUES (?, ?)", (role, found[0]))
        return role


def _grant(email, role):
    with raw.connect() as conn:
        conn.execute("INSERT INTO rbac_user_roles (email, role_id) VALUES (?, ?)", (email, role))


def test_once_a_staff_user_exists_the_database_decides_and_env_editors_are_ignored(monkeypatch):
    monkeypatch.setattr(config, "STAFF_EDITORS", {"ed@example.com"})
    _user("someone@example.com")
    assert db.resolve_access("ed@example.com") == NOBODY


def test_a_break_glass_admin_is_admin_with_every_permission_even_when_disabled_or_unknown(monkeypatch):
    monkeypatch.setattr(config, "STAFF_ADMINS", {"root@example.com"})
    _user("someone@example.com")
    _user("root@example.com", status="disabled")
    assert db.resolve_access("root@example.com") == ("admin", db.RBAC_PERMISSIONS)
    monkeypatch.setattr(config, "STAFF_ADMINS", {"other-root@example.com"})  # in no table at all
    assert db.resolve_access("other-root@example.com") == ("admin", db.RBAC_PERMISSIONS)


def test_a_user_gets_the_tier_and_template_permissions_of_their_roles():
    _user("ana@example.com")
    role = _role("Support", "viewer", {"Tickets": ["inbox:read", "inbox:write"], "Lessons": ["lessons:read"]})
    _grant("ana@example.com", role)
    assert db.resolve_access("ANA@example.com ") == ("viewer", frozenset({"inbox:read", "inbox:write", "lessons:read"}))


def test_a_disabled_user_gets_nothing_even_with_roles():
    _user("gone@example.com", status="disabled")
    _grant("gone@example.com", _role("Support", "editor", {"Tickets": ["inbox:read"]}))
    assert db.resolve_access("gone@example.com") == NOBODY


def _group(name, members=(), roles=(), archived=False):
    with raw.connect() as conn:
        group = conn.execute("INSERT INTO rbac_groups (name, created_by, archived_at) VALUES (?, 'seed@example.com', ?) "
                             "RETURNING id", (name, raw.ago(minutes=1) if archived else None)).fetchone()[0]
        for email in members:
            conn.execute("INSERT INTO rbac_group_members (group_id, email) VALUES (?, ?)", (group, email))
        for role in roles:
            conn.execute("INSERT INTO rbac_group_roles (group_id, role_id) VALUES (?, ?)", (group, role))
        return group


def test_roles_come_from_direct_grants_and_from_groups_together():
    _user("ana@example.com")
    direct = _role("Reader", "viewer", {"Lessons": ["lessons:read"]})
    via_group = _role("Replier", "editor", {"Tickets": ["inbox:write"]})
    _grant("ana@example.com", direct)
    _group("Night shift", members=["ana@example.com"], roles=[via_group])
    assert db.resolve_access("ana@example.com") == ("editor", frozenset({"lessons:read", "inbox:write"}))


def _archive(table, name):
    with raw.connect() as conn:
        conn.execute(f"UPDATE {table} SET archived_at = ? WHERE name = ?", (raw.ago(minutes=1), name))


def test_archived_roles_templates_and_groups_stop_granting():
    _user("ana@example.com")
    gone_role = _role("Old role", "admin", {"Everything": ["settings:write"]})
    kept = _role("Kept", "viewer", {"Lessons": ["lessons:read"], "Old template": ["errors:read"]})
    via_group = _role("Group role", "editor", {"Tickets": ["inbox:write"]})
    _grant("ana@example.com", gone_role)
    _grant("ana@example.com", kept)
    _group("Old group", members=["ana@example.com"], roles=[via_group], archived=True)
    _archive("rbac_roles", "Old role")
    _archive("rbac_templates", "Old template")
    assert db.resolve_access("ana@example.com") == ("viewer", frozenset({"lessons:read"}))


def test_the_highest_tier_wins_and_translator_is_the_lowest():
    _user("ana@example.com")
    for name, tier in (("T", "translator"), ("V", "viewer")):
        _grant("ana@example.com", _role(name, tier, {name: ["translations:read"]}))
    assert db.resolve_access("ana@example.com")[0] == "viewer"  # known limit: viewer + translator is a viewer (ADR 0001)
    _grant("ana@example.com", _role("E", "editor"))
    assert db.resolve_access("ana@example.com")[0] == "editor"


def test_a_role_with_no_template_grants_its_tier_defaults_and_one_with_templates_grants_only_those():
    _user("ana@example.com")
    _grant("ana@example.com", _role("Plain viewer", "viewer"))
    assert db.resolve_access("ana@example.com") == ("viewer", db.RBAC_TIER_PERMISSIONS["viewer"])
    _user("bo@example.com")
    _grant("bo@example.com", _role("Narrow", "editor", {"Just lessons": ["lessons:read"]}))
    assert db.resolve_access("bo@example.com") == ("editor", frozenset({"lessons:read"}))
    _archive("rbac_templates", "Just lessons")  # archiving the only template must not widen the role to its tier
    assert db.resolve_access("bo@example.com") == ("editor", frozenset())
