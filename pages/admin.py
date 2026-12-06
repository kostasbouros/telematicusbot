"""Staff page: manage the knowledge Eva uses, organised by category (Manuals, FAQ, Products, ...).

Every save adds a revision; nothing is deleted. A conversation keeps the revisions it started with,
so edits reach new conversations only.
"""
from pathlib import Path

import streamlit as st

import db
import routing
from prompts import CONFIRM_ITEMS, confirm_mode, ensure_default_content, task_instructions
from staff import require_staff, staff_nav
from uploads import TYPES, extract_text

SAFETY_CATEGORIES = ("Guardrails", "Escalation policy")

st.title("Content admin")
require_staff()
staff_nav()
db.init_db()
ensure_default_content()


def _category_label(category):
    return category["name"] + ("" if category["active"] else " (archived)")


def _overview():
    content = db.current_content()
    rendered = task_instructions(content)
    items_col, size_col = st.columns(2)
    items_col.metric("Active items", len(content))
    size_col.metric("Prompt size", f"{len(rendered):,} characters", f"about {len(rendered) // 4:,} tokens",
                    delta_color="off")
    st.caption("Changes apply to new conversations; open conversations keep the content they started with.")
    active = {c["category"].lower() for c in content}
    missing = [name for name in SAFETY_CATEGORIES if name.lower() not in active]
    if missing:
        st.warning(f"No active content in: {', '.join(missing)}. Eva's safety rules and escalation policy "
                   "come from these categories.", icon=":material/warning:")
    for warning in routing.retirement_warnings():
        st.warning(warning, icon=":material/event_busy:")
    with st.expander("Preview the knowledge Eva receives"):
        st.code(rendered or "(empty)", language="markdown", wrap_lines=True)


def _item_editor(item, categories):
    status = "" if item["active"] else " · archived"
    with st.expander(f"{item['title']}{status} · updated {item['updated_at']}"):
        if item["title"] == CONFIRM_ITEMS:  # a setting read by code: a choice, and no rename that would hide it
            _confirm_setting(item)
        else:
            _item_form(item, categories)
        if st.button("Restore" if not item["active"] else "Archive", key=f"toggle_{item['id']}"):
            db.update_item(item["id"], active=not item["active"])
            st.rerun()
        _history(item)


def _confirm_setting(item):
    """C3: how [CONFIRM] text reaches the prompt. Saving adds a revision whose first line is the choice."""
    modes = {"exclude": "Leave lines marked [CONFIRM] out of Eva's prompt",
             "mark": "Send them with the marker; Eva says she will check and offers a colleague"}
    first, _, rest = item["body"].partition("\n")
    if "[CONFIRM" in first:
        st.caption("Not decided yet: the current value is a placeholder (docs/OPEN_ITEMS.md).")
    choice = st.radio("Unverified [CONFIRM] text", list(modes), index=list(modes).index(confirm_mode([item])),
                      format_func=modes.get, key=f"confirm_mode_{item['id']}")
    st.caption("Applies to new conversations. Archiving this item sends [CONFIRM] text with the marker.")
    if st.button("Save setting", key=f"confirm_save_{item['id']}", type="primary"):
        saved = db.add_revision(item["id"], f"{choice}\n{rest}".strip())
        st.session_state.admin_notice = "Saved a new version." if saved else "Saved (setting unchanged)."
        st.rerun()


def _item_form(item, categories):
    with st.form(f"item_{item['id']}"):
        title = st.text_input("Title", item["title"])
        body = st.text_area("Content (markdown)", item["body"], height=360)
        position_col, category_col = st.columns(2)
        position = position_col.number_input("Order", value=item["position"], step=1)
        ids = [c["id"] for c in categories]
        category_id = category_col.selectbox(
            "Category", ids, index=ids.index(item["category_id"]),
            format_func=lambda cid: _category_label(next(c for c in categories if c["id"] == cid)))
        if st.form_submit_button("Save", type="primary"):
            if not title.strip() or not body.strip():
                st.error("Title and content are required.")
            else:
                db.update_item(item["id"], title=title.strip(), position=int(position), category_id=category_id)
                saved = db.add_revision(item["id"], body.strip())
                st.session_state.admin_notice = "Saved a new version." if saved else "Saved (content unchanged)."
                st.rerun()


def _history(item):
    revisions = db.list_revisions(item["id"])
    if len(revisions) < 2 or not st.toggle(f"Version history ({len(revisions)})", key=f"history_{item['id']}"):
        return
    older = {r["id"]: r for r in revisions[1:]}
    chosen = older[st.selectbox("Version", list(older), key=f"rev_{item['id']}",
                                format_func=lambda rid: f"#{rid} · {older[rid]['created_at']}")]
    st.code(chosen["body"], language="markdown", wrap_lines=True)
    if st.button("Restore this version", key=f"restore_{item['id']}"):
        db.add_revision(item["id"], chosen["body"])
        st.session_state.admin_notice = "Restored as a new version."
        st.rerun()


def _new_item(category):
    with st.form(f"new_item_{category['id']}", clear_on_submit=True):
        st.markdown(f"**Add to {category['name']}**")
        title = st.text_input("Title")
        body = st.text_area("Content (markdown)", height=200)
        if st.form_submit_button("Add item"):
            if not title.strip() or not body.strip():
                st.error("Title and content are required.")
                return
            db.create_item(category["id"], title.strip(), body.strip())
            st.session_state.admin_notice = f"Added “{title.strip()}”."
            st.rerun()


def _upload(categories):
    """Each uploaded file becomes one item in the chosen category, titled by its file name."""
    active = [c for c in categories if c["active"]]
    with st.container(border=True):
        st.markdown("**:material/upload_file: Upload files**")
        st.caption("Manuals, price lists, FAQs… as .md, .txt, .pdf or .docx. Each file becomes one item; "
                   "new conversations use it straight away.")
        with st.form("upload", clear_on_submit=True):
            by_id = {c["id"]: c for c in active}
            category_id = st.selectbox("Add to category", list(by_id), format_func=lambda cid: by_id[cid]["name"])
            files = st.file_uploader("Files", type=TYPES, accept_multiple_files=True)
            if not st.form_submit_button("Import", type="primary"):
                return
    added, errors = [], []
    for upload in files or []:
        try:
            body = extract_text(upload.name, upload.getvalue())
        except ValueError as exc:
            errors.append(str(exc))
            continue
        db.create_item(category_id, Path(upload.name).stem, body)
        added.append(Path(upload.name).stem)
    for error in errors:
        st.error(error)
    if added:
        st.session_state.admin_notice = f"Imported {len(added)} file(s): {', '.join(added)}."
        if not errors:
            st.rerun()
    elif not errors:
        st.warning("Choose at least one file.")


def _content_tab(categories):
    if not categories:
        st.info("Add a category first.")
        return
    if any(c["active"] for c in categories):
        _upload(categories)
    by_id = {c["id"]: c for c in categories}
    category = by_id[st.selectbox("Category", list(by_id), format_func=lambda cid: _category_label(by_id[cid]),
                                  key="admin_category")]
    items = db.list_items(category["id"])
    if not items:
        st.caption("No items in this category yet.")
    for item in items:
        _item_editor(item, categories)
    _new_item(category)


def _categories_tab(categories):
    for category in categories:
        with st.form(f"category_{category['id']}"):
            name_col, position_col, items_col = st.columns([3, 1, 1])
            name = name_col.text_input("Name", category["name"])
            position = position_col.number_input("Order", value=category["position"], step=1)
            items_col.metric("Active items", category["active_items"])
            save_col, archive_col = st.columns(2)
            save = save_col.form_submit_button("Save")
            toggle = archive_col.form_submit_button("Restore" if not category["active"] else "Archive")
        if save or toggle:
            try:
                if save:
                    db.update_category(category["id"], name=name.strip() or None, position=int(position))
                else:
                    db.update_category(category["id"], active=not category["active"])
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.rerun()
    with st.form("new_category", clear_on_submit=True):
        name = st.text_input("New category (for example Products)")
        if st.form_submit_button("Add category") and name.strip():
            try:
                db.create_category(name.strip())
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.rerun()


if notice := st.session_state.pop("admin_notice", None):
    st.success(notice)
_overview()
all_categories = db.list_categories()
content_tab, categories_tab = st.tabs(["Content", "Categories"])
with content_tab:
    _content_tab(all_categories)
with categories_tab:
    _categories_tab(all_categories)
