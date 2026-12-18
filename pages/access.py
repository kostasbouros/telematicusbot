"""Staff page (administrators only): who may sign in and what they may do.

Staff users get roles (a tier + ACL templates); groups hand roles to their members. Nothing here is ever deleted:
users are disabled, roles / groups / templates archived. Every change is an audit row (Audit tab). The environment
administrators (STAFF_ADMINS) always stay administrators and are managed in the environment, not here.
"""
import streamlit as st

import staff_grid
import store as db
from staff import friendly_error, is_rbac_admin, require_staff, staff_email, staff_nav

st.title("Access")
require_staff()
staff_nav()
if not is_rbac_admin():
    st.error("Only administrators manage access.")
    st.stop()
ME = staff_email()


def _run(call, done):
    """Run a change; a refused one (ValueError from db) is shown as its message, never raised."""
    try:
        call()
    except (ValueError, db.DBError) as exc:
        st.error(friendly_error(exc))
        return
    st.session_state.access_notice = done
    st.rerun()


if st.session_state.get("access_notice"):
    st.success(st.session_state.pop("access_notice"))

users, roles = db.rbac_users(), db.rbac_roles()
templates, groups = db.rbac_templates(), db.rbac_groups()
role_name = {r["id"]: r["name"] + (" (archived)" if r["archived_at"] else "") for r in roles}
live_roles = [r["id"] for r in roles if not r["archived_at"]]
live_templates = [t["id"] for t in templates if not t["archived_at"]]
template_name = {t["id"]: t["name"] for t in templates}
group_name = {g["id"]: g["name"] for g in groups}
tab_users, tab_roles, tab_groups, tab_templates, tab_audit = st.tabs(["Users", "Roles", "Groups", "Templates", "Audit"])


def _archive_row(kind, rows, update):
    """One select + button to archive or restore a role, group or template."""
    if not rows:
        return
    picked = st.selectbox(f"Archive or restore a {kind}", [r["id"] for r in rows], key=f"access_{kind}_arch_pick",
                          format_func=lambda i: next(r["name"] for r in rows if r["id"] == i))
    archived = next(r["archived_at"] for r in rows if r["id"] == picked)
    if st.button("Restore" if archived else "Archive", key=f"access_{kind}_arch"):
        _run(lambda: update(ME, picked, archived=not archived), f"{kind.capitalize()} {'restored' if archived else 'archived'}.")


with tab_users:
    if not users:
        st.info("No staff users yet: sign-in follows the STAFF_* lists in the environment. Import them to manage "
                "them here. Once there is a user, the database decides who may sign in.")
        if st.button("Import users from the environment lists", key="access_seed"):
            _run(lambda: db.rbac_seed_from_env(ME), "Imported the environment lists as users, roles and templates.")
    staff_grid.grid("access.users", [{"Email": u["email"], "Name": u["display_name"], "Status": u["status"],
                                      "Roles": ", ".join(role_name[i] for i in u["role_ids"] if i in role_name)}
                                     for u in users])
    with st.form("access_user_form", clear_on_submit=True):
        email = st.text_input("Email", key="access_user_email")
        name = st.text_input("Display name (optional)", key="access_user_name")
        if st.form_submit_button("Add user", key="access_user_create"):
            _run(lambda: db.rbac_create_user(ME, email, name), "User added. Give them a role so they can sign in.")
    if users:
        picked = st.selectbox("Change a user", [u["email"] for u in users], key="access_user_pick")
        user = next(u for u in users if u["email"] == picked)
        chosen = st.multiselect("Roles", [i for i in live_roles + user["role_ids"] if i in role_name], key="access_user_roles",
                                default=user["role_ids"], format_func=role_name.get)
        if st.button("Save roles", key="access_user_save_roles"):
            _run(lambda: db.rbac_set_user_roles(ME, picked, chosen), "Roles saved.")
        disabled = user["status"] == "disabled"
        if st.button("Enable user" if disabled else "Disable user", key="access_user_status"):
            _run(lambda: db.rbac_update_user(ME, picked, status="active" if disabled else "disabled"),
                 "User enabled." if disabled else "User disabled.")

with tab_roles:
    staff_grid.grid("access.roles", [{"Name": r["name"], "Tier": r["tier"], "Templates": ", ".join(
        template_name[i] for i in r["template_ids"] if i in template_name), "Archived": bool(r["archived_at"])}
        for r in roles])
    with st.form("access_role_form", clear_on_submit=True):
        name = st.text_input("Role name", key="access_role_name")
        tier = st.selectbox("Tier (the staff role every existing page checks)", db.RBAC_TIER_ORDER, key="access_role_tier")
        if st.form_submit_button("Add role", key="access_role_create"):
            _run(lambda: db.rbac_create_role(ME, name, tier), "Role added.")
    if roles:
        picked = st.selectbox("Change a role", [r["id"] for r in roles], key="access_role_pick", format_func=role_name.get)
        role = next(r for r in roles if r["id"] == picked)
        chosen = st.multiselect("ACL templates", [i for i in live_templates + role["template_ids"] if i in template_name],
                                key="access_role_templates", default=role["template_ids"], format_func=template_name.get)
        if st.button("Save templates", key="access_role_save_templates"):
            _run(lambda: db.rbac_set_role_templates(ME, picked, chosen), "Templates saved.")
        new_name = st.text_input("Rename", value=role["name"], key="access_role_rename")
        if st.button("Rename role", key="access_role_rename_go"):
            _run(lambda: db.rbac_update_role(ME, picked, name=new_name), "Role renamed.")
        _archive_row("role", roles, db.rbac_update_role)

with tab_groups:
    staff_grid.grid("access.groups", [{"Name": g["name"], "Members": ", ".join(g["member_emails"]), "Roles": ", ".join(
        role_name[i] for i in g["role_ids"] if i in role_name), "Archived": bool(g["archived_at"])} for g in groups])
    with st.form("access_group_form", clear_on_submit=True):
        name = st.text_input("Group name", key="access_group_name")
        if st.form_submit_button("Add group", key="access_group_create"):
            _run(lambda: db.rbac_create_group(ME, name), "Group added.")
    if groups:
        picked = st.selectbox("Change a group", [g["id"] for g in groups], key="access_group_pick", format_func=group_name.get)
        group = next(g for g in groups if g["id"] == picked)
        members = st.multiselect("Members", [u["email"] for u in users], key="access_group_members",
                                 default=group["member_emails"])
        if st.button("Save members", key="access_group_save_members"):
            _run(lambda: db.rbac_set_group_members(ME, picked, members), "Members saved.")
        chosen = st.multiselect("Roles the group grants", [i for i in live_roles + group["role_ids"] if i in role_name],
                                key="access_group_roles", default=group["role_ids"], format_func=role_name.get)
        if st.button("Save group roles", key="access_group_save_roles"):
            _run(lambda: db.rbac_set_group_roles(ME, picked, chosen), "Group roles saved.")
        new_name = st.text_input("Rename", value=group["name"], key="access_group_rename")
        if st.button("Rename group", key="access_group_rename_go"):
            _run(lambda: db.rbac_update_group(ME, picked, name=new_name), "Group renamed.")
        _archive_row("group", groups, db.rbac_update_group)

with tab_templates:
    staff_grid.grid("access.templates", [{"Name": t["name"], "Permissions": ", ".join(sorted(t["permissions"])),
                                          "Archived": bool(t["archived_at"])} for t in templates])
    permissions = sorted(db.RBAC_PERMISSIONS)
    with st.form("access_template_form", clear_on_submit=True):
        name = st.text_input("Template name", key="access_template_name")
        perms = st.multiselect("Permissions (resource:action)", permissions, key="access_template_perms")
        if st.form_submit_button("Add template", key="access_template_create"):
            _run(lambda: db.rbac_create_template(ME, name, perms), "Template added.")
    if templates:
        picked = st.selectbox("Change a template", [t["id"] for t in templates], key="access_template_pick",
                              format_func=template_name.get)
        template = next(t for t in templates if t["id"] == picked)
        chosen = st.multiselect("Permissions", permissions, key="access_template_edit_perms", default=sorted(template["permissions"]))
        if st.button("Save permissions", key="access_template_save_perms"):
            _run(lambda: db.rbac_set_template_permissions(ME, picked, chosen), "Permissions saved.")
        new_name = st.text_input("Rename", value=template["name"], key="access_template_rename")
        if st.button("Rename template", key="access_template_rename_go"):
            _run(lambda: db.rbac_update_template(ME, picked, name=new_name), "Template renamed.")
        _archive_row("template", templates, db.rbac_update_template)

with tab_audit:
    staff_grid.grid("access.audit", [{"When (UTC)": e["created_at"], "Who": e["actor"], "Action": e["action"],
                                      "Target": f"{e['target_type']} {e['target_id']}"} for e in db.rbac_events()])
