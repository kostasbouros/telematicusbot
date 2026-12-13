"""Admin page, Settings tab: the .env parameters, grouped, with hover help, inline checks and a confirm step.

Only admins (STAFF_ADMINS) change anything; app_settings re-checks that on every save. Secrets are never shown.
"""
import streamlit as st

import app_settings as aps
import store as db
from store import uidata
from staff import friendly_error

_SOURCE = {"override": ":material/edit: changed here", ".env": ":material/description: from .env",
           "default": ":material/settings_backup_restore: default"}


_WORDS = {"USD": "(USD)", "S": "(seconds)", "MB": "(MB)", "API": "API", "IP": "IP", "KPI": "KPI",
          "N": "N", "CTX": "context", "NUM": "", "TIER1": "tier 1", "TIER2": "tier 2", "OLLAMA": "Ollama",
          "GEMINI": "Gemini", "ANTHROPIC": "Anthropic", "DB": "database", "EVAL": "eval", "OIDC": "OIDC"}


def title(name):
    """MAX_TICKETS_PER_CONVERSATION -> 'Max tickets per conversation' (the env name stays visible beside it)."""
    words = [_WORDS.get(w, w.lower()) for w in name.replace("PER_MIN", "PER_MINUTE").split("_")]
    text = " ".join(w for w in words if w)
    return text[0].upper() + text[1:]


def _help(s, source, last):
    parts = [s.help]
    if s.lock:
        parts.append(s.lock)
    else:
        parts.append(f"Default: {s.default or '(empty)'}.")
        if s.lo is not None:
            parts.append(f"Allowed: {aps._num(s.lo)} to {aps._num(s.hi)}.")
    if source == "override" and last:
        parts.append(f"Last changed by {last['actor']} on {last['created_at'][:16]} UTC: “{last['reason']}”.")
    return "  \n".join(parts)


def _input(s, value, help_text, disabled, secret_hint=None):
    key = f"set_{s.name}"
    if s.kind == "bool":
        return "true" if st.toggle(title(s.name), value == "true", key=key, help=help_text, disabled=disabled) else "false"
    if s.kind == "choice" and not s.lock:
        options = list(s.choices) if value in s.choices else [value, *s.choices]
        return st.selectbox(title(s.name), options, options.index(value), key=key, help=help_text, disabled=disabled,
                            format_func=lambda o: o or "(empty: per tier)")
    if s.kind == "secret":
        return st.text_input(title(s.name), key=key, type="password", help=help_text, disabled=disabled,
                             placeholder=secret_hint or (aps.display(s.name, value) + (
                                 "" if s.lock else " – paste a new key to replace it")))
    return st.text_input(title(s.name), value, key=key, help=help_text, disabled=disabled)


def _is_pending(name):
    pending = st.session_state.get("settings_pending")
    return bool(pending) and pending["name"] == name


def _row(s, overrides, last, admin, secret_set):
    value, source = aps.current(s.name, overrides)
    secret_hint = "set in the data API; value hidden" if s.kind == "secret" and s.name in secret_set \
        and s.name not in overrides else None
    field, action = st.columns([3, 2], vertical_alignment="bottom", gap="medium")
    action.caption(f"`{s.name}` · " + (":material/lock: locked" if s.lock else _SOURCE[source]))
    with field:
        raw = _input(s, value, _help(s, source, last.get(s.name)), disabled=bool(s.lock) or not admin,
                     secret_hint=secret_hint)
    if s.lock or not admin:
        return
    changed = raw != value if s.kind != "secret" else bool(raw)
    if changed:
        normalised, error = aps.validate(s.name, raw)
        if error:
            field.error(error, icon=":material/error:")
        elif normalised != value or s.kind == "secret":
            pending = st.session_state.get("settings_pending")
            if not (pending and pending["name"] == s.name) and action.button("Review change", key=f"rev_{s.name}", type="primary"):
                st.session_state.settings_pending = {"name": s.name, "raw": raw}
                st.rerun()
    elif source == "override" and not _is_pending(s.name) and action.button("Use .env value", key=f"reset_{s.name}",
                                                help="Remove the change made here: the value from .env "
                                                     "(or the default) applies again."):
        st.session_state.settings_pending = {"name": s.name, "reset": True}
        st.rerun()


def _apply(pending, reason, actor):
    name = pending["name"]
    try:
        if pending.get("reset"):
            aps.reset(name, actor, reason, is_admin=True)
        else:
            aps.save(name, pending["raw"], actor, reason, is_admin=True)
    except Exception as exc:  # refused (ValueError, PermissionError) or database busy: say so, keep the page
        st.session_state.settings_error = friendly_error(exc)
    else:
        st.session_state.settings_notice = f"{name} updated. It applies from the next message, no restart needed."
    st.session_state.pop("settings_pending", None)
    st.session_state.pop(f"set_{name}", None)
    st.rerun()


def _confirm(pending, actor):
    """The diff, a required reason, Apply / Cancel. A value that fails a cross-check never gets an Apply button."""
    name, s = pending["name"], aps.SETTINGS[pending["name"]]
    with st.container(border=True):
        st.markdown(f"**Confirm change to `{name}`**")
        try:
            if pending.get("reset"):
                old, new = aps.display(name, aps.current(name)[0]), "the value from .env (or the default)"
            else:
                _, old, new = aps.preview(name, pending["raw"])
        except ValueError as exc:
            st.error(friendly_error(exc), icon=":material/error:")
            if st.button("Back to the settings"):
                st.session_state.pop("settings_pending", None)
                st.rerun()
            return
        before, after = st.columns(2)
        before.text_input("Now", old, disabled=True, key="conf_old")
        after.text_input("After", new, disabled=True, key="conf_new")
        if s.warn:
            st.warning(s.warn, icon=":material/warning:")
        reason = st.text_input("Reason (kept in the history)", key="conf_reason",
                               placeholder="e.g. too many customers hit the limit at lunchtime")
        apply_col, cancel_col = st.columns([1, 5])
        if apply_col.button("Apply", type="primary", disabled=not reason.strip(),
                            help="Add a reason first." if not reason.strip() else None):
            _apply(pending, reason, actor)
        if cancel_col.button("Cancel"):
            st.session_state.pop("settings_pending", None)
            st.session_state.pop(f"set_{name}", None)
            st.rerun()


def _history(admin):
    rows = db.settings_history()
    st.subheader("History", help="Every change made here, newest first. Secrets appear only masked. "
                                 "Nothing is ever deleted from this list.")
    if not rows:
        st.caption("No changes yet: every value comes from .env or the default.")
        return
    st.dataframe([{"When (UTC)": r["created_at"], "Setting": r["name"], "From": r["old_display"],
                   "To": r["new_display"], "By": r["actor"], "Reason": r["reason"]} for r in rows], hide_index=True)
    revertible = [r for r in rows if aps.SETTINGS.get(r["name"]) and aps.SETTINGS[r["name"]].kind != "secret"
                  and not aps.SETTINGS[r["name"]].lock and r["old_display"] is not None]
    if not admin or not revertible:
        return
    pick = st.selectbox("Revert a change", revertible, index=None, placeholder="Pick a change to undo",
                        format_func=lambda r: f"{r['created_at'][:16]} {r['name']}: back to {r['old_display']}",
                        help="Sets the value it had before that change. This is a new change with its own reason; "
                             "the history keeps both. Secrets cannot be reverted: paste the old key instead.")
    if pick and st.button("Review revert"):
        raw = "" if pick["old_display"] == "(empty)" else pick["old_display"]
        st.session_state.settings_pending = {"name": pick["name"], "raw": raw}
        st.rerun()


def render(admin, actor):
    if notice := st.session_state.pop("settings_notice", None):
        st.success(notice, icon=":material/check_circle:")
    if error := st.session_state.pop("settings_error", None):
        st.error(error, icon=":material/error:")
    if admin:
        st.caption("Changes apply from the next customer message, without a restart. Hover a setting's ⓘ for "
                   "what it does, its default and its allowed range.")
    else:
        st.info("Read-only: only administrators can change settings. Ask someone listed in STAFF_ADMINS.",
                icon=":material/visibility:")
    pending = st.session_state.get("settings_pending")
    query = st.text_input("Find a setting", placeholder="e.g. budget, rate, gemini", key="set_query").strip().lower()
    overrides = db.settings_overrides()
    secret_set = uidata.settings_secret_set()
    last = {}
    for r in reversed(db.settings_history()):
        last[r["name"]] = r
    for group in aps.GROUPS:
        items = [s for s in aps.SETTINGS.values() if s.group == group
                 and (not query or query in s.name.lower() or query in s.help.lower()
                      or (pending and s.name == pending["name"]))]
        if not items:
            continue
        changed = sum(s.name in overrides for s in items)
        title = f"{group} ({len(items)})" + (f" · {changed} changed here" if changed else "")
        holds_pending = bool(pending) and any(s.name == pending["name"] for s in items)
        with st.expander(title, expanded=bool(query) or holds_pending, icon=":material/lock:" if group == "Locked" else None):
            for s in items:
                _row(s, overrides, last, admin, secret_set)
                if holds_pending and s.name == pending["name"]:
                    _confirm(pending, actor)  # right under the row that was changed, not at the top of the page
    _history(admin)
