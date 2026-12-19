"""Migration 37: the RBAC tables (staff users, roles, ACL templates, groups, their links and the audit trail).
Roles, templates, groups and users are archived or disabled, never deleted; the audit trail is append-only."""
import pytest

import db
from tests.support import raw


def _role(conn, name="Support", tier="viewer"):
    conn.execute("INSERT INTO rbac_roles (name, tier, created_by) VALUES (?, ?, ?)", (name, tier, "ana@example.com"))


def test_schema_is_at_39():
    assert db.schema_version() == 39


def test_a_role_has_one_of_the_four_tiers():
    with raw.connect() as conn:
        _role(conn, "ok", "translator")
    with pytest.raises(db.IntegrityError):
        with raw.connect() as conn:
            _role(conn, "bad", "superuser")


def test_role_names_are_unique():
    with raw.connect() as conn:
        _role(conn, "Support")
    with pytest.raises(db.IntegrityError):
        with raw.connect() as conn:
            _role(conn, "Support", "editor")


@pytest.mark.parametrize("table, insert", [
    ("rbac_roles", "INSERT INTO rbac_roles (name, tier, created_by) VALUES ('r', 'viewer', 'a@b.c')"),
    ("rbac_templates", "INSERT INTO rbac_templates (name, created_by) VALUES ('t', 'a@b.c')"),
    ("rbac_groups", "INSERT INTO rbac_groups (name, created_by) VALUES ('g', 'a@b.c')"),
    ("staff_users", "INSERT INTO staff_users (email, created_by) VALUES ('x@b.c', 'a@b.c')"),
    ("rbac_events", "INSERT INTO rbac_events (actor, action, target_type, target_id) VALUES ('a@b.c', 'create', 'role', '1')"),
])
def test_rows_are_never_deleted(table, insert):
    with raw.connect() as conn:
        conn.execute(insert)
    with pytest.raises(db.IntegrityError):
        with raw.connect() as conn:
            conn.execute(f"DELETE FROM {table}")


def test_the_audit_trail_cannot_be_edited():
    with raw.connect() as conn:
        conn.execute("INSERT INTO rbac_events (actor, action, target_type, target_id) VALUES ('a@b.c', 'create', 'role', '1')")
    with pytest.raises(db.IntegrityError):
        with raw.connect() as conn:
            conn.execute("UPDATE rbac_events SET action = 'archive'")
