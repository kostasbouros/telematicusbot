"""The RBAC CRUD in db.py (docs/decisions/0001-db-driven-rbac.md). Nothing is deleted: users are disabled, roles,
templates and groups archived; every change writes one rbac_events row in the same transaction."""
import pytest

import config
import db

BOSS = "boss@example.com"


@pytest.fixture(autouse=True)
def no_env_staff(monkeypatch):
    for name in ("STAFF_ADMINS", "STAFF_EDITORS", "STAFF_VIEWERS", "STAFF_TRANSLATORS", "STAFF_TRANSLATION_ADMINS"):
        monkeypatch.setattr(config, name, set())


def events():
    """Oldest first (db.rbac_events returns the newest first, for the page)."""
    return [(e["actor"], e["action"], e["target_type"], e["target_id"]) for e in reversed(db.rbac_events(limit=50))]


# --- users ------------------------------------------------------------------------------------------------------

def test_create_a_user_lowercases_the_email_lists_it_and_records_who_did_it():
    assert db.rbac_create_user(BOSS, "  Ana@Example.COM ", "Ana A.") == "ana@example.com"
    [user] = db.rbac_users()
    assert (user["email"], user["display_name"], user["status"], user["created_by"]) == (
        "ana@example.com", "Ana A.", "active", BOSS)
    assert user["role_ids"] == []
    assert events() == [(BOSS, "create", "user", "ana@example.com")]


@pytest.mark.parametrize("bad", ["", "not-an-email", "a@b", "two@@example.com", "spa ce@example.com", None])
def test_a_user_needs_an_email_address(bad):
    with pytest.raises(ValueError, match="email"):
        db.rbac_create_user(BOSS, bad)
    assert db.rbac_users() == [] and events() == []


def test_the_same_email_cannot_be_added_twice_even_in_another_case():
    db.rbac_create_user(BOSS, "ana@example.com")
    with pytest.raises(ValueError, match="already"):
        db.rbac_create_user(BOSS, "ANA@example.com")
    assert len(db.rbac_users()) == 1


def test_disable_and_re_enable_a_user_and_rename_them():
    db.rbac_create_user(BOSS, "ana@example.com", "Ana")
    db.rbac_update_user(BOSS, "ana@example.com", status="disabled")
    assert db.rbac_users()[0]["status"] == "disabled"
    db.rbac_update_user(BOSS, "ana@example.com", display_name="Ana Alexiou", status="active")
    [user] = db.rbac_users()
    assert (user["display_name"], user["status"]) == ("Ana Alexiou", "active")
    assert [e[1] for e in events()] == ["create", "disable", "update", "enable"]  # a name change is logged before a status change


def test_a_status_must_be_active_or_disabled_and_an_unknown_user_is_refused():
    db.rbac_create_user(BOSS, "ana@example.com")
    with pytest.raises(ValueError, match="status"):
        db.rbac_update_user(BOSS, "ana@example.com", status="deleted")
    with pytest.raises(ValueError, match="No such user"):
        db.rbac_update_user(BOSS, "ghost@example.com", display_name="x")


def test_an_env_admin_is_managed_in_the_environment_and_cannot_be_added_or_changed_here(monkeypatch):
    monkeypatch.setattr(config, "STAFF_ADMINS", {"root@example.com"})
    with pytest.raises(ValueError, match="environment"):
        db.rbac_create_user(BOSS, "root@example.com")
    assert db.rbac_users() == []


def test_a_user_who_later_became_an_env_admin_cannot_be_disabled_here(monkeypatch):
    db.rbac_create_user(BOSS, "root@example.com")
    monkeypatch.setattr(config, "STAFF_ADMINS", {"root@example.com"})
    with pytest.raises(ValueError, match="environment"):
        db.rbac_update_user(BOSS, "root@example.com", status="disabled")
    assert db.rbac_users()[0]["status"] == "active"


# --- roles ------------------------------------------------------------------------------------------------------

def test_create_a_role_with_a_tier_and_list_it():
    role = db.rbac_create_role(BOSS, "  Night support ", "viewer")
    [row] = db.rbac_roles()
    assert (row["id"], row["name"], row["tier"], row["created_by"], row["archived_at"]) == (
        role, "Night support", "viewer", BOSS, None)
    assert row["template_ids"] == [] and events() == [(BOSS, "create", "role", str(role))]


@pytest.mark.parametrize("name, tier, message", [("", "viewer", "name"), ("x" * 101, "viewer", "name"),
                                                 ("Boss", "superuser", "tier"), ("Boss", None, "tier")])
def test_a_role_needs_a_name_and_one_of_the_four_tiers(name, tier, message):
    with pytest.raises(ValueError, match=message):
        db.rbac_create_role(BOSS, name, tier)
    assert db.rbac_roles() == []


def test_role_names_are_unique_ignoring_case():
    db.rbac_create_role(BOSS, "Support", "viewer")
    with pytest.raises(ValueError, match="already"):
        db.rbac_create_role(BOSS, "support", "editor")


def test_rename_a_role_change_its_tier_then_archive_and_restore_it():
    role = db.rbac_create_role(BOSS, "Support", "viewer")
    db.rbac_update_role(BOSS, role, name="Support team", tier="editor")
    assert (db.rbac_roles()[0]["name"], db.rbac_roles()[0]["tier"]) == ("Support team", "editor")
    db.rbac_update_role(BOSS, role, archived=True)
    assert db.rbac_roles()[0]["archived_at"] is not None
    assert db.rbac_roles(include_archived=False) == []
    db.rbac_update_role(BOSS, role, archived=False)
    assert db.rbac_roles()[0]["archived_at"] is None
    assert [e[1] for e in events()] == ["create", "update", "archive", "restore"]


def test_updating_an_unknown_role_or_to_a_taken_name_is_refused():
    first, second = db.rbac_create_role(BOSS, "One", "viewer"), db.rbac_create_role(BOSS, "Two", "viewer")
    with pytest.raises(ValueError, match="No such role"):
        db.rbac_update_role(BOSS, 999, name="x")
    with pytest.raises(ValueError, match="already"):
        db.rbac_update_role(BOSS, second, name="one")
    assert db.rbac_roles()[0]["name"] == "One" and db.rbac_roles()[1]["name"] == "Two" and first != second


# --- ACL templates ----------------------------------------------------------------------------------------------

def test_create_a_template_with_permissions_and_list_them_sorted():
    template = db.rbac_create_template(BOSS, "Ticket desk", ["inbox:write", "inbox:read"])
    [row] = db.rbac_templates()
    assert (row["id"], row["name"], row["permissions"], row["archived_at"]) == (
        template, "Ticket desk", ["inbox:read", "inbox:write"], None)
    assert events() == [(BOSS, "create", "template", str(template))]


def test_a_template_may_only_grant_permissions_from_the_catalogue():
    with pytest.raises(ValueError, match="permission"):
        db.rbac_create_template(BOSS, "Bad", ["inbox:read", "inbox:delete"])
    assert db.rbac_templates() == []


def test_replace_a_templates_permissions_and_archive_it():
    template = db.rbac_create_template(BOSS, "Desk", ["inbox:read"])
    db.rbac_set_template_permissions(BOSS, template, ["lessons:read", "lessons:write", "lessons:read"])
    assert db.rbac_templates()[0]["permissions"] == ["lessons:read", "lessons:write"]
    db.rbac_update_template(BOSS, template, name="Lessons desk", archived=True)
    row = db.rbac_templates()[0]
    assert (row["name"], row["archived_at"] is not None) == ("Lessons desk", True)
    assert [e[1] for e in events()] == ["create", "set_permissions", "update", "archive"]


def test_template_names_are_unique_ignoring_case_and_unknown_templates_are_refused():
    db.rbac_create_template(BOSS, "Desk", [])
    with pytest.raises(ValueError, match="already"):
        db.rbac_create_template(BOSS, "DESK", [])
    with pytest.raises(ValueError, match="No such template"):
        db.rbac_set_template_permissions(BOSS, 999, [])


# --- groups -----------------------------------------------------------------------------------------------------

def test_create_rename_archive_and_restore_a_group():
    group = db.rbac_create_group(BOSS, " Night shift ")
    [row] = db.rbac_groups()
    assert (row["id"], row["name"], row["archived_at"], row["member_emails"], row["role_ids"]) == (
        group, "Night shift", None, [], [])
    db.rbac_update_group(BOSS, group, name="Evening shift")
    db.rbac_update_group(BOSS, group, archived=True)
    assert db.rbac_groups()[0]["archived_at"] is not None and db.rbac_groups(include_archived=False) == []
    db.rbac_update_group(BOSS, group, archived=False)
    assert [e[1] for e in events()] == ["create", "update", "archive", "restore"]
    with pytest.raises(ValueError, match="already"):
        db.rbac_create_group(BOSS, "evening SHIFT")
    with pytest.raises(ValueError, match="No such group"):
        db.rbac_update_group(BOSS, 999, name="x")


# --- the links: user roles, group members, group roles, role templates -------------------------------------------

def test_set_a_users_roles_replaces_them_and_resolves_through_the_resolver():
    db.rbac_create_user(BOSS, "ana@example.com")
    reader = db.rbac_create_role(BOSS, "Reader", "viewer")
    editor = db.rbac_create_role(BOSS, "Editor", "editor")
    template = db.rbac_create_template(BOSS, "Desk", ["inbox:read"])
    db.rbac_set_role_templates(BOSS, reader, [template])
    db.rbac_set_user_roles(BOSS, "ana@example.com", [reader, editor])
    assert db.rbac_users()[0]["role_ids"] == sorted([reader, editor])
    # Editor has no template, so it grants the editor defaults (decided 2026-12-18); Reader's inbox:read is inside them.
    assert db.resolve_access("ana@example.com") == ("editor", db.RBAC_TIER_PERMISSIONS["editor"])
    db.rbac_set_user_roles(BOSS, "ana@example.com", [reader])
    assert db.resolve_access("ana@example.com")[0] == "viewer"
    assert {r["id"]: r["template_ids"] for r in db.rbac_roles()} == {reader: [template], editor: []}
    assert [e[1] for e in events()][-3:] == ["set_templates", "set_roles", "set_roles"]


def test_group_members_and_roles_reach_the_member_through_the_resolver():
    db.rbac_create_user(BOSS, "ana@example.com")
    role = db.rbac_create_role(BOSS, "Replier", "editor")
    group = db.rbac_create_group(BOSS, "Night shift")
    db.rbac_set_group_members(BOSS, group, ["ANA@example.com", "ana@example.com"])
    db.rbac_set_group_roles(BOSS, group, [role])
    [row] = db.rbac_groups()
    assert (row["member_emails"], row["role_ids"]) == (["ana@example.com"], [role])
    assert db.resolve_access("ana@example.com")[0] == "editor"
    db.rbac_set_group_members(BOSS, group, [])
    assert db.resolve_access("ana@example.com") == (None, frozenset())


def test_links_refuse_unknown_and_archived_things():
    db.rbac_create_user(BOSS, "ana@example.com")
    role = db.rbac_create_role(BOSS, "Reader", "viewer")
    group = db.rbac_create_group(BOSS, "Team")
    db.rbac_update_role(BOSS, role, archived=True)
    with pytest.raises(ValueError, match="role"):
        db.rbac_set_user_roles(BOSS, "ana@example.com", [role])      # archived
    with pytest.raises(ValueError, match="role"):
        db.rbac_set_user_roles(BOSS, "ana@example.com", [999])       # unknown
    with pytest.raises(ValueError, match="No such user"):
        db.rbac_set_user_roles(BOSS, "ghost@example.com", [])
    with pytest.raises(ValueError, match="user"):
        db.rbac_set_group_members(BOSS, group, ["ghost@example.com"])
    with pytest.raises(ValueError, match="No such group"):
        db.rbac_set_group_roles(BOSS, 999, [])
    with pytest.raises(ValueError, match="template"):
        db.rbac_set_role_templates(BOSS, db.rbac_create_role(BOSS, "Other", "viewer"), [999])
    assert db.rbac_users()[0]["role_ids"] == []


# --- nobody grants themselves rights; an administrator always remains ------------------------------------------------

def _admin(email="root@example.com"):
    db.rbac_create_user(BOSS, email)
    role = db.rbac_create_role(BOSS, "Administrator", "admin")
    db.rbac_set_user_roles(BOSS, email, [role])
    return role


def test_you_cannot_change_your_own_roles_or_your_own_group_membership():
    role = _admin("root@example.com")
    db.rbac_create_user(BOSS, "ana@example.com")
    group = db.rbac_create_group(BOSS, "Team")
    db.rbac_set_group_members(BOSS, group, ["ana@example.com"])
    with pytest.raises(ValueError, match="your own"):
        db.rbac_set_user_roles("root@example.com", "root@example.com", [])
    with pytest.raises(ValueError, match="your own"):
        db.rbac_set_group_members("ana@example.com", group, [])       # removes themselves
    with pytest.raises(ValueError, match="your own"):
        db.rbac_set_group_roles("ana@example.com", group, [role])     # changes what their group grants them
    assert db.resolve_access("root@example.com")[0] == "admin"


def test_the_last_administrator_cannot_be_removed_by_any_route_and_nothing_is_changed():
    role = _admin()
    for attempt in (lambda: db.rbac_update_user(BOSS, "root@example.com", status="disabled"),
                    lambda: db.rbac_update_role(BOSS, role, tier="editor"),
                    lambda: db.rbac_update_role(BOSS, role, archived=True),
                    lambda: db.rbac_set_user_roles(BOSS, "root@example.com", [])):
        with pytest.raises(ValueError, match="at least one administrator"):
            attempt()
    assert db.resolve_access("root@example.com")[0] == "admin" and db.rbac_roles()[0]["tier"] == "admin"
    assert db.rbac_roles()[0]["archived_at"] is None and db.rbac_users()[0]["status"] == "active"


def test_a_second_administrator_makes_removing_the_first_fine():
    role = _admin("root@example.com")
    db.rbac_create_user(BOSS, "two@example.com")
    db.rbac_set_user_roles(BOSS, "two@example.com", [role])
    db.rbac_update_user(BOSS, "root@example.com", status="disabled")
    assert db.resolve_access("root@example.com") == (None, frozenset())
    with pytest.raises(ValueError, match="at least one administrator"):
        db.rbac_update_user(BOSS, "two@example.com", status="disabled")


def test_an_administrator_reached_through_a_group_counts_and_is_protected_too():
    role = db.rbac_create_role(BOSS, "Administrator", "admin")
    db.rbac_create_user(BOSS, "root@example.com")
    group = db.rbac_create_group(BOSS, "Admins")
    db.rbac_set_group_members(BOSS, group, ["root@example.com"])
    db.rbac_set_group_roles(BOSS, group, [role])
    with pytest.raises(ValueError, match="at least one administrator"):
        db.rbac_update_group(BOSS, group, archived=True)
    with pytest.raises(ValueError, match="at least one administrator"):
        db.rbac_set_group_members(BOSS, group, [])


def test_an_env_admin_cannot_be_given_or_stripped_of_roles_here(monkeypatch):
    db.rbac_create_user(BOSS, "root@example.com")
    role = db.rbac_create_role(BOSS, "Reader", "viewer")
    monkeypatch.setattr(config, "STAFF_ADMINS", {"root@example.com"})
    with pytest.raises(ValueError, match="environment"):
        db.rbac_set_user_roles(BOSS, "root@example.com", [role])


def test_you_cannot_add_yourself_to_a_group():
    db.rbac_create_user(BOSS, "ana@example.com")
    group = db.rbac_create_group(BOSS, "Team")
    with pytest.raises(ValueError, match="your own"):
        db.rbac_set_group_members("ana@example.com", group, ["ana@example.com"])
    assert db.rbac_groups()[0]["member_emails"] == []


# --- the one-time import from the env allowlists ------------------------------------------------------------------

def test_importing_the_env_lists_keeps_everyones_tier_and_leaves_env_admins_alone(monkeypatch):
    monkeypatch.setattr(config, "STAFF_ADMINS", {"root@example.com"})
    monkeypatch.setattr(config, "STAFF_EDITORS", {"root@example.com", "ed@example.com"})  # admins count as editors today
    monkeypatch.setattr(config, "STAFF_VIEWERS", {"vi@example.com", "ed@example.com"})   # the higher tier wins
    monkeypatch.setattr(config, "STAFF_TRANSLATORS", {"tr@example.com"})
    before = {e: db.resolve_access(e)[0] for e in ("root@example.com", "ed@example.com", "vi@example.com",
                                                   "tr@example.com", "nobody@example.com")}
    assert db.rbac_seed_from_env(BOSS) == {"users": 3, "roles": 4, "templates": 4}
    assert {u["email"] for u in db.rbac_users()} == {"ed@example.com", "vi@example.com", "tr@example.com"}
    after = {e: db.resolve_access(e)[0] for e in before}
    assert after == before == {"root@example.com": "admin", "ed@example.com": "editor", "vi@example.com": "viewer",
                               "tr@example.com": "translator", "nobody@example.com": None}
    assert db.resolve_access("ed@example.com")[1] == db.RBAC_TIER_PERMISSIONS["editor"]
    assert sorted(r["name"] for r in db.rbac_roles()) == ["Administrator", "Editor", "Translator", "Viewer"]
    assert events()[-1] == (BOSS, "seed", "env", "staff")


def test_the_import_runs_once_and_needs_something_to_import(monkeypatch):
    with pytest.raises(ValueError, match="Nothing to import"):
        db.rbac_seed_from_env(BOSS)
    monkeypatch.setattr(config, "STAFF_VIEWERS", {"vi@example.com"})
    db.rbac_seed_from_env(BOSS)
    with pytest.raises(ValueError, match="already"):
        db.rbac_seed_from_env(BOSS)
