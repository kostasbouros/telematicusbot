"""Staff page: manage the knowledge MatiX uses, organised by category (Manuals, FAQ, Products, ...).

Every save adds a draft revision with the editor's email; nothing is deleted. K1: a draft is submitted for review,
approved (by someone else when CONTENT_TWO_PERSON is on), then published with a reason; only then do new
conversations get it. A conversation keeps the revisions it started with. Archiving or retiring applies at once.
Viewers see the content but cannot change it. A save whose text looks like instructions to the model (S3) waits for
the editor to review a diff and acknowledge it.

Inner tabs: Work queue (what needs action across categories, bulk submit/approve), Content, Categories.
Two more sections: Analytics (staff_analytics.py, every staff role) and Settings (staff_settings.py: admins change
.env parameters live; everyone else reads them, secrets masked).
"""
import difflib
import json
from datetime import date, timedelta
from pathlib import Path

import streamlit as st

import config
import store as db
import limits
import products
import routing
import staff_analytics
import staff_errors
import staff_settings
from guardrails import instruction_flags, url_hosts
from prompts import (CONFIRM_ITEMS, confirm_mode, knowledge_tokens, seed_messages,
                     seed_text)
import staff_grid
from staff import can, friendly_error, is_admin, notify, require_staff, show_notices, staff_email, staff_nav
from uploads import TYPES, extract_text

SAFETY_CATEGORIES = ("Guardrails", "Escalation policy")

st.title("Admin")
# Each section opens by the permissions of the routes it reads (Analytics' KPIs also read review findings).
_SECTION_NEEDS = {"Content": ("content:read",), "Analytics": ("audit:read", "review:read"), "Errors": ("errors:read",),
                  "Settings": ("settings:read",)}
require_staff(read=tuple(p for needs in _SECTION_NEEDS.values() for p in needs))
ALLOWED = [name for name, needs in _SECTION_NEEDS.items() if all(can(p) for p in needs)]
if not ALLOWED:
    st.error("This account may not open this page.")
    st.stop()
EDITOR = can("content:write")
staff_nav()


def _save(old, new, op, notice):
    """Every content save ends here. op is ("revise", item_id, body, item_fields) or ("create", category_id,
    [(title, body), ...]). Flagged text is held in session state until the editor acknowledges it."""
    known = url_hosts("\n".join(c["body"] for c in db.current_content()))
    flags = instruction_flags(new, known)
    if op[0] == "revise":
        st.session_state.admin_open = op[1]  # the item stays open after the rerun (its label changes on every save)
    if flags:
        st.session_state.pending_save = {"old": old, "new": new, "op": op, "notice": notice, "flags": flags}
    else:
        st.session_state.admin_notice = _commit(op, None) or notice
    st.rerun()


def _commit(op, flags):
    """Apply a save; returns a notice that overrides the default one, or None."""
    actor = staff_email()
    if op[0] == "create":
        for title, body in op[2]:
            db.create_item(op[1], title, body, actor=actor, flags=flags)
        return None
    _, item_id, body, fields, *rest = op
    if fields:
        db.update_item(item_id, **fields)
    revision = db.add_revision(item_id, body, actor=actor, flags=flags)
    if revision is None:
        return "Saved (content unchanged)."
    if rest and rest[0]:  # "Save & submit for review": the new draft goes straight to review
        db.move_revision(revision, "submit")
        return "Saved and submitted for review."
    return None


def _pending_review():
    """S3: the held save, its flags and a diff; nothing is written until the editor acknowledges."""
    pending = st.session_state.get("pending_save")
    if not pending:
        return
    with st.container(border=True):
        st.warning("This text looks like instructions to MatiX, or links a new website. Knowledge must be reference "
                   "material only. Review the change before saving.", icon=":material/gpp_maybe:")
        st.text("\n".join(pending["flags"]))
        diff = difflib.unified_diff(pending["old"].splitlines(), pending["new"].splitlines(), "current", "new",
                                    lineterm="")
        st.code("\n".join(diff) or "(no change)", language="diff", wrap_lines=True)
        ack = st.checkbox("I have reviewed this text: it is reference material, not instructions to MatiX.",
                          key="pending_ack")
        save_col, cancel_col = st.columns(2)
        if save_col.button("Save anyway", type="primary", disabled=not ack, key="pending_save_button"):
            st.session_state.admin_notice = _commit(pending["op"], pending["flags"]) or pending["notice"]
            del st.session_state.pending_save
            st.rerun()
        if cancel_col.button("Cancel", key="pending_cancel"):
            del st.session_state.pending_save
            st.rerun()


PURPOSES = {"knowledge": "Knowledge", "starters": "Starter questions"}
SHARED = "All products (shared)"


def _category_label(category):
    return (category["name"] + (" · starter questions" if category.get("purpose") == "starters" else "")
            + ("" if category["active"] else " (archived)"))


def _product_options(current):
    """The configured ids; an item still tagged with a removed product keeps that tag visible and selectable."""
    return products.ids() + [p for p in products.split(current) if p not in products.ids()]


def _product_text(product):
    return product + ("" if product in products.ids() else " (not in the product list)")


def _knowledge_state():
    content = db.current_content()
    lessons = [lesson["text"] for lesson in db.active_lessons()]
    seed = seed_messages(content, lessons)  # as ChatBot.new_conversation without product scoping
    return content, lessons, seed, knowledge_tokens(seed)  # K3: the block a new conversation gets


def _alerts(content, tokens):
    """Warnings stay at the top of the page; the size figures and the preview sit under the tabs."""
    if tokens > config.KNOWLEDGE_WARN_TOKENS:
        st.warning(f"The knowledge block is about {tokens:,} tokens, above the {config.KNOWLEDGE_WARN_TOKENS:,}-token "
                   "warning threshold. Check the retrieval trigger rule in docs/RETRIEVAL_TRIGGER.md.")
    active = {c["category"].lower() for c in content}
    missing = [name for name in SAFETY_CATEGORIES if name.lower() not in active]
    if missing:
        st.warning(f"No active content in: {', '.join(missing)}. MatiX's safety rules and escalation policy "
                   "come from these categories.", icon=":material/warning:")
    for warning in routing.retirement_warnings():
        st.warning(warning, icon=":material/event_busy:")
    budget = limits.budget_state()["level"]  # O3: details on the audit page
    if budget != limits.OK:
        st.warning(f"Spend budget: {budget}. See the Usage & audit page.", icon=":material/savings:")


def _overview(content, lessons, seed, tokens):
    items_col, size_col = st.columns(2)
    items_col.metric("Published items", len(content),
                     help="Knowledge items whose approved, unexpired version new conversations get today.")
    size_col.metric("Knowledge block", f"~{tokens:,} tokens",
                    help="Estimated size of the knowledge sent at the start of every new conversation. Bigger "
                         f"costs more per chat; above {config.KNOWLEDGE_WARN_TOKENS:,} tokens a warning appears.")
    st.caption("Approved changes reach new conversations when they are published; open conversations keep the "
               "content they started with.")
    if products.enabled():
        _product_sizes()
    with st.expander("Preview what a new conversation receives (published knowledge and active lessons)"):
        scope = (st.selectbox("For", ["(every product)"] + products.ids() + [products.UNSURE], key="preview_scope",
                              help="With product scoping on, a chat gets the shared items plus its product's.")
                 if products.enabled() else "(every product)")
        if scope != "(every product)":
            seed = seed_messages(db.product_snapshot(scope)[1], lessons)
        st.code(seed_text(seed[0]), language="markdown", wrap_lines=True)


def _product_sizes():
    """K3 per product: what one product-scoped chat receives (shared items plus that product's)."""
    rows = []
    for product in products.ids() + [products.UNSURE]:
        content = db.product_snapshot(product)[1]
        tokens = knowledge_tokens(seed_messages(content, [x["text"] for x in db.product_lessons(product)]))
        rows.append({"Product": "not sure (shared only)" if product == products.UNSURE else product,
                     "Items": len(content), "Knowledge block (tokens)": tokens})
        if tokens > config.KNOWLEDGE_WARN_TOKENS:
            st.warning(f"Product “{product}”: the knowledge block is about {tokens:,} tokens, above the "
                       f"{config.KNOWLEDGE_WARN_TOKENS:,}-token warning threshold.")
    st.caption("Per product: a chat gets the shared items plus its own product's.")
    staff_grid.grid("admin.1", rows)


def _publish_summary(changes):
    """A starting text for the publish reason: what changes. The editor adds why."""
    titles = [c["title"] for c in changes]
    shown = ", ".join(titles[:3]) + (f" (+{len(titles) - 3} more)" if len(titles) > 3 else "")
    return f"{len(titles)} change{'s' if len(titles) != 1 else ''}: {shown}" if titles else ""


def _status_line(data):
    """One line that answers 'what is waiting?' at the top of the page."""
    parts = [f"{len(data['drafts'])} draft{'s' if len(data['drafts']) != 1 else ''}",
             f"{len(data['review'])} in review", f"{len(data['ready'])} ready to publish"]
    if data["to_approve"]:
        parts.append(f"**{len(data['to_approve'])} waiting for your approval**")
    st.caption(":material/pending_actions: " + " · ".join(parts))


def _publish_panel(data):
    """K1: advance the published pointer. Who and why are recorded; old revisions are never touched."""
    with st.container(border=True):
        st.markdown("**:material/publish: Publish**")
        _status_line(data)
        changes = db.publish_preview()
        if changes:
            staff_grid.grid("admin.2", [{"Category": c["category"], "Item": c["title"],
                           "Change": "removed" if c["approved_id"] is None else "added" if c["published_id"] is None
                           else f"#{c['published_id']} → #{c['approved_id']}"} for c in changes])
        else:
            st.caption("Everything approved is already published.")
        if EDITOR:
            suggestion = _publish_summary(changes)  # prefilled, never locked: the editor adds the reason why
            previous = st.session_state.get("publish_reason_auto")
            if suggestion != previous and st.session_state.get("publish_reason", "") in ("", previous):
                st.session_state.publish_reason = suggestion  # only when what changes did; a cleared field stays clear
            st.session_state.publish_reason_auto = suggestion
            reason = st.text_input("Reason for this publish", key="publish_reason",
                                   help="Kept in the publish history. The text starts as a list of what changes: "
                                        "add why.")
            if st.button("Publish", type="primary", disabled=not reason.strip(), key="publish_button"):
                _run(lambda: db.publish(staff_email(), reason), "Published. New conversations get this content.")
        history = db.list_publications()
        if history:
            with st.expander(f"Publish history ({len(history)})"):
                staff_grid.grid("admin.3", [{"#": p["id"], "When (UTC)": p["created_at"], "By": p["actor"], "Reason": p["reason"],
                               "Items": p["items"]} for p in history])


def _run(action, notice, item_id=None):
    """A K1 action; a refused one (ValueError from db, e.g. the two-person rule) is shown, not raised."""
    if item_id is not None:
        st.session_state.admin_open = item_id
    try:
        action()
    except (ValueError, db.DBError) as exc:
        st.session_state.admin_error = friendly_error(exc)
    else:
        st.session_state.admin_notice = notice
    st.rerun()


def _date(value):
    """'YYYY-MM-DD' from a date_input, as the UTC start of that day, or None."""
    return f"{value.isoformat()} 00:00:00" if value else None


def _day(stored):
    return date.fromisoformat(stored[:10]) if stored else None


def _review(item):
    """K1 status and actions for the item's latest revision."""
    rid, status = item["revision_id"], item["status"]
    facts = [f"Version #{rid}: **{status.replace('_', ' ')}**", f"by {item['author'] or 'system'}"]
    if item["verified_by"]:
        facts.append(f"verified by {item['verified_by']} on {item['verified_at']}")
    facts += [f"{k} {item[f]}" for k, f in (("review due", "review_due"), ("expires", "expires_at"),
                                            ("source", "source_ref")) if item[f]]
    if item["confidence"] == "unverified":
        facts.append("unverified")
    st.caption(" · ".join(facts))
    if not EDITOR:
        return
    if status == "draft" and st.button("Submit for review", key=f"submit_{rid}"):
        _run(lambda: db.move_revision(rid, "submit"), "Submitted for review.", item["id"])
    if status in ("in_review", "approved"):
        _approve_form(item)
    if status == "in_review" and st.button("Send back to draft", key=f"send_back_{rid}"):
        _run(lambda: db.move_revision(rid, "send_back"), "Sent back to draft.", item["id"])
    if status != "retired" and st.button("Retire this version", key=f"retire_{rid}"):
        _run(lambda: db.move_revision(rid, "retire"), "Retired. New conversations no longer get it.", item["id"])


def _own(item):
    return config.CONTENT_TWO_PERSON and (item["author"] or "").lower() == (staff_email() or "")


def _approve_defaults(item):
    """Approve (or re-verify) keeping what the version already has: its review date (or today + the default), expiry,
    confidence and source. Same db call, same two-person check, as the full form."""
    due = _day(item["review_due"]) or date.today() + timedelta(days=config.CONTENT_REVIEW_DAYS)
    db.approve_revision(item["revision_id"], staff_email(), _date(due), _date(_day(item["expires_at"])),
                        item["confidence"], item["source_ref"])


def _approve_form(item):
    rid = item["revision_id"]
    own = _own(item)
    label = "Re-verify" if item["status"] == "approved" else "Approve"
    if own:
        st.info("Two-person rule: another editor must approve your version.", icon=":material/group:")
    if st.button(f"{label} with defaults", key=f"quick_approve_{rid}", disabled=own,
                 help="Keeps the review date (or today + the default period), expiry, confidence and source as they "
                      "are. Open the section below to change them."):
        _run(lambda: _approve_defaults(item), "Approved. Publish to send it to new conversations.", item["id"])
    with st.expander("Set review date, expiry, confidence and source"), st.form(f"approve_{rid}"):
        due_col, expiry_col = st.columns(2)
        due = _day(item["review_due"]) or date.today() + timedelta(days=config.CONTENT_REVIEW_DAYS)
        review_due = due_col.date_input("Review due", value=due, key=f"due_{rid}")
        expires = expiry_col.date_input("Expires", value=_day(item["expires_at"]), key=f"expires_{rid}")
        confidence = st.radio("Confidence", ["verified", "unverified"], horizontal=True, key=f"confidence_{rid}",
                              index=["verified", "unverified"].index(item["confidence"]))
        source = st.text_input("Source (ticket, document, owner)", item["source_ref"] or "", key=f"source_{rid}")
        if st.form_submit_button(label, type="primary", disabled=own):
            _run(lambda: db.approve_revision(rid, staff_email(), _date(review_due), _date(expires), confidence,
                                             source.strip() or None),
                 "Approved. Publish to send it to new conversations.", item["id"])


def _item_editor(item, categories):
    status = (f" · {item['status'].replace('_', ' ')}" if item["active"] else " · archived")
    scope = f" · {', '.join(products.split(item.get('product')))}" if item.get("product") else ""
    with st.expander(f"{item['title']}{status}{scope} · updated {item['updated_at']}",
                     expanded=st.session_state.get("admin_open") == item["id"]):
        if not EDITOR:
            st.code(item["body"], language="markdown", wrap_lines=True)
            _review(item)
            _history(item)
            return
        if item["title"] == CONFIRM_ITEMS:  # a setting read by code: a choice, and no rename that would hide it
            _confirm_setting(item)
        else:
            _item_form(item, categories)
        _review(item)
        if st.button("Restore" if not item["active"] else "Archive", key=f"toggle_{item['id']}"):
            db.update_item(item["id"], active=not item["active"])
            st.session_state.admin_open = item["id"]
            st.rerun()
        _history(item)


def _confirm_setting(item):
    """C3: how [CONFIRM] text reaches the prompt. Saving adds a revision whose first line is the choice."""
    modes = {"exclude": "Leave [CONFIRM: ...] notes out of MatiX's prompt (the rest of the line stays; a bare [CONFIRM] "
                        "line or a marked table row is left out)",
             "mark": "Send them with the marker; MatiX says it will check and offers a colleague"}
    first, _, rest = item["body"].partition("\n")
    if "[CONFIRM" in first:
        st.caption("Not decided yet: the current value is a placeholder (docs/OPEN_ITEMS.md).")
    choice = st.radio("Unverified [CONFIRM] text", list(modes), index=list(modes).index(confirm_mode([item])),
                      format_func=modes.get, key=f"confirm_mode_{item['id']}")
    st.caption("Applies to new conversations. Archiving this item sends [CONFIRM] text with the marker.")
    if st.button("Save setting", key=f"confirm_save_{item['id']}", type="primary"):
        _save(item["body"], f"{choice}\n{rest}".strip(), ("revise", item["id"], f"{choice}\n{rest}".strip(), None),
              "Saved a new version.")


def _item_form(item, categories):
    with st.form(f"item_{item['id']}"):
        title = st.text_input("Title", item["title"])
        body = st.text_area("Content (markdown)", item["body"], height=360)
        with st.expander("Details: order, category, language, tags, products"):
            position_col, category_col = st.columns(2)
            position = position_col.number_input("Order", value=item["position"], step=1)
            ids = [c["id"] for c in categories]
            category_id = category_col.selectbox(
                "Category", ids, index=ids.index(item["category_id"]),
                format_func=lambda cid: _category_label(next(c for c in categories if c["id"] == cid)))
            language_col, tags_col = st.columns(2)  # K1 metadata: not used to filter the prompt
            languages = ["both", "el", "en"]
            language = language_col.selectbox("Language", languages, index=languages.index(item["language"]))
            tags = tags_col.text_input("Tags (comma-separated)", ", ".join(json.loads(item["tags"])))
            chosen = st.multiselect("Products", _product_options(item.get("product")),
                                    default=products.split(item.get("product")), format_func=_product_text,
                                    placeholder=SHARED,
                                    help="Leave empty for a shared item: every chat gets it. Pick one or more products "
                                         "to give it only to chats about those products (Admin > Settings > PRODUCTS). "
                                         "Takes effect at once, like archiving.")
        save_col, submit_col = st.columns([1, 3])
        save = save_col.form_submit_button("Save", type="primary")
        save_submit = submit_col.form_submit_button("Save & submit for review",
                                                    help="Saves a new draft and sends it to review in one step.")
        if save or save_submit:
            if not title.strip() or not body.strip():
                st.error("Title and content are required.")
            else:
                fields = {"title": title.strip(), "position": int(position), "category_id": category_id,
                          "language": language, "tags": [t.strip() for t in tags.split(",") if t.strip()],
                          "product": ",".join(chosen)}
                _save(item["body"], body.strip(), ("revise", item["id"], body.strip(), fields, save_submit),
                      "Saved and submitted for review." if save_submit
                      else "Saved a new draft. Submit it for review when it is ready.")


def _history(item):
    revisions = db.list_revisions(item["id"])
    if len(revisions) < 2 or not st.toggle(f"Version history ({len(revisions)})", key=f"history_{item['id']}"):
        return
    older = {r["id"]: r for r in revisions[1:]}
    chosen = older[st.selectbox("Version", list(older), key=f"rev_{item['id']}",
                                format_func=lambda rid: f"#{rid} · {older[rid]['created_at']}")]
    st.code(chosen["body"], language="markdown", wrap_lines=True)
    st.caption(f"Saved by {chosen['actor'] or 'system or before sign-in'}"
               + (f" · acknowledged flags: {chosen['flags']}" if chosen["flags"] else ""))
    if EDITOR and st.button("Restore this version", key=f"restore_{item['id']}"):
        # K1 rollback: the old text becomes a new draft, reviewed and published like any edit.
        _save(item["body"], chosen["body"], ("revise", item["id"], chosen["body"], None),
              "Restored as a new draft. Submit, approve and publish it to roll back.")


def _new_item(category):
    with st.form(f"new_item_{category['id']}", clear_on_submit=True):
        st.markdown(f"**Add to {category['name']}**")
        title = st.text_input("Title")
        body = st.text_area("Content (markdown)", height=200)
        if st.form_submit_button("Add item"):
            if not title.strip() or not body.strip():
                st.error("Title and content are required.")
                return
            _save("", body.strip(), ("create", category["id"], [(title.strip(), body.strip())]),
                  f"Added “{title.strip()}”.")


def _upload(categories):
    """Each uploaded file becomes one item in the chosen category, titled by its file name."""
    active = [c for c in categories if c["active"]]
    with st.container(border=True):
        st.markdown("**:material/upload_file: Upload files**")
        st.caption("Manuals, price lists, FAQs… as .md, .txt, .pdf or .docx. Each file becomes one draft item; "
                   "new conversations get it after review and publish.")
        with st.form("upload", clear_on_submit=True):
            by_id = {c["id"]: c for c in active}
            category_id = st.selectbox("Add to category", list(by_id), format_func=lambda cid: by_id[cid]["name"])
            files = st.file_uploader("Files", type=TYPES, accept_multiple_files=True)
            if not st.form_submit_button("Import", type="primary"):
                return
    added, errors = [], []
    for upload in files or []:
        try:
            added.append((Path(upload.name).stem, extract_text(upload.name, upload.getvalue())))
        except ValueError as exc:
            errors.append(str(exc))
    for error in errors:
        st.error(error)
    if added and not errors:
        names = ", ".join(title for title, _ in added)
        _save("", "\n\n".join(f"# {title}\n{body}" for title, body in added), ("create", category_id, added),
              f"Imported {len(added)} file(s): {names}.")
    elif not errors:
        st.warning("Choose at least one file.")


def _content_tab(categories):
    if not categories:
        st.info("Add a category first.")
        return
    if EDITOR and any(c["active"] for c in categories):
        _upload(categories)
    by_id = {c["id"]: c for c in categories}
    category = by_id[st.selectbox("Category", list(by_id), format_func=lambda cid: _category_label(by_id[cid]),
                                  key="admin_category")]
    items = db.list_items(category["id"])
    if not items:
        st.caption("No items in this category yet.")
    for item in items:
        _item_editor(item, categories)
    if EDITOR:
        _new_item(category)


def _categories_tab(categories):
    if not EDITOR:
        staff_grid.grid("admin.4", [{"Category": _category_label(c), "Used for": PURPOSES.get(c.get("purpose"), "Knowledge"),
                       "Active items": c["active_items"]} for c in categories])
        return
    for category in categories:
        with st.form(f"category_{category['id']}"):
            name_col, position_col, items_col = st.columns([3, 1, 1])
            name = name_col.text_input("Name", category["name"])
            position = position_col.number_input("Order", value=category["position"], step=1)
            items_col.metric("Active items", category["active_items"],
                             help="Items in this category that are not archived.")
            st.caption(f"Used for: {PURPOSES.get(category.get('purpose'), 'Knowledge')} (fixed when it was created)")
            save_col, archive_col = st.columns(2)
            save = save_col.form_submit_button("Save")
            toggle = archive_col.form_submit_button("Restore" if not category["active"] else "Archive")
        if save and not name.strip():
            st.error("Name is required.")
        elif save or toggle:
            try:
                if save:
                    db.update_category(category["id"], name=name.strip(), position=int(position))
                    done = f"Category “{name.strip()}” saved."
                else:
                    db.update_category(category["id"], active=not category["active"])
                    done = f"Category “{category['name']}” " + ("archived." if category["active"] else "restored.")
            except (ValueError, db.DBError) as exc:
                st.error(friendly_error(exc))
            else:
                notify("success", done)
                st.rerun()
    with st.form("new_category", clear_on_submit=True):
        name = st.text_input("New category (for example Products)")
        purpose = st.radio("Used for", list(PURPOSES), format_func=PURPOSES.get, horizontal=True,
                           help="Starter questions are the buttons on the chat's first screen, never part of MatiX's "
                                "knowledge. Tag each one by product and language. Fixed once the category exists.")
        if st.form_submit_button("Add category") and name.strip():
            try:
                db.create_category(name.strip(), purpose=purpose)
            except (ValueError, db.DBError) as exc:
                st.error(friendly_error(exc))
            else:
                notify("success", f"Category “{name.strip()}” added.")
                st.rerun()


def _expiry_tab():
    rows = db.expiry_queue(warn_days=config.CONTENT_EXPIRY_WARN_DAYS)
    st.caption(f"Approved versions that have expired, expire within {config.CONTENT_EXPIRY_WARN_DAYS} days, or are "
               "past their review date. An expired version leaves new conversations by itself; re-verify it or "
               "publish a new version.")
    if not rows:
        st.success("Nothing is expiring or due for review.")
        return
    staff_grid.grid("admin.5", [{"Category": r["category"], "Item": r["title"], "Version": r["revision_id"],
                   "Expires (UTC)": r["expires_at"], "Review due": r["review_due"],
                   "Verified by": r["verified_by"] or "nobody (grandfathered)"} for r in rows])


def _unverified_tab():
    rows = db.unverified_items()
    st.caption("Latest versions marked unverified: they contain [CONFIRM] or an approver marked them so. How [CONFIRM] "
               "lines reach the prompt is the “Unverified [CONFIRM] items” setting (Guardrails).")
    if not rows:
        st.success("No unverified items.")
        return
    staff_grid.grid("admin.6", [{"Category": r["category"], "Item": r["title"], "Version": r["revision_id"],
                   "Status": r["status"].replace("_", " "), "Verified by": r["verified_by"] or "—"} for r in rows])


def _never_verified_tab():
    rows = db.never_verified()
    st.caption("Go-live pass: versions customers get today that no editor has verified (approved automatically by a "
               "migration or the first-run import). Open each one under Content and re-verify it, or publish a "
               "corrected version.")
    if not rows:
        st.success("Every published version has been verified by an editor.")
        return
    staff_grid.grid("admin.7", [{"Category": r["category"], "Item": r["title"], "Version": r["revision_id"],
                   "Confidence": r["confidence"]} for r in rows])


def _queue_data(categories):
    """Everything the status line and the Work queue need, read once per run."""
    me = (staff_email() or "").lower()
    items = [dict(item, category=c["name"]) for c in categories if c["active"]
             for item in db.list_items(c["id"], include_archived=False)]
    review = [i for i in items if i["status"] == "in_review"]
    return {"drafts": [i for i in items if i["status"] == "draft"], "review": review,
            "ready": [r for r in db.publish_preview() if r["approved_id"] is not None],
            "to_approve": [i for i in review if not _own(i)],
            "mine": [i for i in items if i["status"] == "draft" and (i["author"] or "").lower() == me],
            "expiring": db.expiry_queue(warn_days=config.CONTENT_EXPIRY_WARN_DAYS),
            "unverified": db.unverified_items(), "never": db.never_verified()}


QUEUE_FILTERS = {"Needs action": "Needs action", "mine": "My drafts", "review": "Awaiting review",
                 "ready": "Ready to publish", "expiring": "Expiring", "unverified": "Unverified",
                 "never": "Never verified"}


def _queue_counts(data):
    return {"Needs action": len(data["drafts"]) + len(data["review"]), "mine": len(data["mine"]),
            "review": len(data["review"]), "ready": len(data["ready"]), "expiring": len(data["expiring"]),
            "unverified": len(data["unverified"]), "never": len(data["never"])}


def _bulk(rows, action, done, skipped=()):
    """Apply one action to each selected row; a refused one (two-person rule, wrong status) is listed, not fatal."""
    ok, skipped = 0, list(skipped)
    for item in rows:
        try:
            action(item)
            ok += 1
        except (ValueError, db.DBError) as exc:
            skipped.append(f"{item['title']}: {friendly_error(exc)}")
    st.session_state.admin_notice = f"{done}: {ok}."
    if skipped:
        st.session_state.admin_error = "Not done: " + " · ".join(skipped)
    st.rerun()


def _queue_row(item):
    rid, status = item["revision_id"], item["status"]
    with st.expander(f"{item['title']} · {item['category']} · {status.replace('_', ' ')}"):
        if EDITOR:
            st.checkbox("Select for the bulk buttons above", key=f"q_sel_{rid}")
        st.code(item["body"], language="markdown", wrap_lines=True)
        st.caption(f"Version #{rid} by `{item['author'] or 'system'}` · updated {item['updated_at']} · edit the text "
                   f"in the Content tab, category {item['category']}")
        if not EDITOR:
            return
        if status == "draft" and st.button("Submit for review", key=f"q_submit_{rid}"):
            _run(lambda: db.move_revision(rid, "submit"), "Submitted for review.")
        if status == "in_review":
            if _own(item):
                st.info("Two-person rule: another editor must approve your version.", icon=":material/group:")
            approve_col, back_col = st.columns(2)
            if approve_col.button("Approve with defaults", key=f"q_approve_{rid}", type="primary", disabled=_own(item),
                                  help="Keeps the review date, expiry, confidence and source as they are. Use the "
                                       "Content tab to change them."):
                _run(lambda: _approve_defaults(item), "Approved. Publish to send it to new conversations.")
            if back_col.button("Send back to draft", key=f"q_back_{rid}"):
                _run(lambda: db.move_revision(rid, "send_back"), "Sent back to draft.")


def _bulk_bar(rows):
    """Submit or approve several versions at once; the same db calls (and the same two-person check) as one by one."""
    picked = [i for i in rows if st.session_state.get(f"q_sel_{i['revision_id']}")]
    drafts = [i for i in picked if i["status"] == "draft"]
    reviews = [i for i in picked if i["status"] == "in_review" and not _own(i)]
    own = [i for i in picked if i["status"] == "in_review" and _own(i)]
    note = st.empty()  # a fixed slot: a caption that appears and disappears would shift the rows and collapse them
    if own:
        note.caption(f":material/group: {len(own)} selected version{'s were' if len(own) != 1 else ' was'} written by "
                     "you and will be skipped: the two-person rule needs another editor to approve "
                     f"({', '.join(i['title'] for i in own)}).")
    submit_col, approve_col = st.columns(2)
    if submit_col.button(f"Submit selected for review ({len(drafts)})", disabled=not drafts, key="q_bulk_submit"):
        _bulk(drafts, lambda i: db.move_revision(i["revision_id"], "submit"), "Submitted for review")
    if approve_col.button(f"Approve selected with defaults ({len(reviews)})", disabled=not reviews, type="primary",
                          key="q_bulk_approve", help="Versions you wrote yourself are left out while the two-person "
                                                     "rule is on."):
        _bulk(reviews, _approve_defaults, "Approved",
              [f"{i['title']}: written by you, another editor must approve it" for i in own])


def _queue_tab(data, counts):
    st.caption("What needs someone's attention, across all categories. Publishing stays in the box at the top of "
               "the page: it sends every approved version live with one reason.")
    key = st.segmented_control("Show", list(QUEUE_FILTERS), default="Needs action", required=True, key="queue_filter",
                               format_func=lambda k: f"{QUEUE_FILTERS[k]} ({counts[k]})")
    rows = {"Needs action": data["drafts"] + data["review"], "mine": data["mine"], "review": data["review"]}.get(key)
    if rows is not None:
        if not rows:
            st.success("Nothing here.")
            return
        if EDITOR:
            _bulk_bar(rows)
        for item in rows:
            _queue_row(item)
    elif key == "ready":
        if not data["ready"]:
            st.success("Everything approved is already published.")
            return
        staff_grid.grid("admin.8", [{"Category": r["category"], "Item": r["title"], "Version": r["approved_id"]}
                      for r in data["ready"]])
    else:
        {"expiring": _expiry_tab, "unverified": _unverified_tab, "never": _never_verified_tab}[key]()


def _content_section():
    show_notices()
    if notice := st.session_state.pop("admin_notice", None):
        st.success(notice)
        st.toast(notice, icon=":material/check_circle:")  # visible wherever the page is scrolled to
    if error := st.session_state.pop("admin_error", None):
        st.error(error)
        st.toast(error, icon=":material/error:")
    if not EDITOR:
        st.info("Read-only access: ask an administrator for editor rights to change content.",
                icon=":material/visibility:")
    _pending_review()
    all_categories = db.list_categories()
    data = _queue_data(all_categories)
    _publish_panel(data)
    knowledge = _knowledge_state()
    _alerts(knowledge[0], knowledge[3])
    queue_tab, content_tab, categories_tab = st.tabs(["Work queue", "Content", "Categories"])
    with queue_tab:
        _queue_tab(data, _queue_counts(data))
    with content_tab:
        _content_tab(all_categories)
    with categories_tab:
        _categories_tab(all_categories)
    st.divider()
    _overview(*knowledge)


_SECTIONS = {"Content": ":material/library_books: Content", "Analytics": ":material/insights: Analytics",
             "Errors": ":material/error: Errors", "Settings": ":material/tune: Settings"}
# A switcher, not st.tabs: only the chosen section runs, and it reads as the page's main menu above the inner tabs.
if st.session_state.get("admin_section") not in ALLOWED:
    st.session_state.pop("admin_section", None)  # a section this person can no longer use must not stay selected
SECTION = st.segmented_control("Section", ALLOWED, default=ALLOWED[0], key="admin_section", required=True,
                               format_func=_SECTIONS.get, label_visibility="collapsed")
if SECTION == "Analytics":
    staff_analytics.render()
elif SECTION == "Errors":
    staff_errors.render(can("errors:write"), staff_email())
elif SECTION == "Settings":
    staff_settings.render(is_admin(), staff_email())
else:
    _content_section()
