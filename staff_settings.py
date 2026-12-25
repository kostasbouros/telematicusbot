"""Admin page, Settings tab: the .env parameters, grouped, with hover help, inline checks and a confirm step.

Only admins (STAFF_ADMINS) change anything; app_settings re-checks that on every save. Secrets are never shown.
"""
import streamlit as st

import app_settings as aps
import store as db
from store import uidata
import staff_grid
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


def _staged():
    """The changes waiting for one reason: name -> {"raw": text} or {"reset": True}, in the order they were added."""
    return st.session_state.setdefault("settings_staged", {})


def _stage(name, change):
    staged = _staged()
    staged.pop(name, None)  # re-adding moves it last: the panel opens under the newest row
    staged[name] = change
    st.rerun()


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
            if _staged().get(s.name, {}).get("raw") != raw and action.button(
                    "Review change", key=f"rev_{s.name}", type="primary",
                    help="Adds it to the changes below; several can be applied together with one reason."):
                _stage(s.name, {"raw": raw})
    elif source == "override" and s.name not in _staged() and action.button(
            "Use .env value", key=f"reset_{s.name}",
            help="Remove the change made here: the value from .env (or the default) applies again."):
        _stage(s.name, {"reset": True})


def _apply_all(reason, actor):
    """Apply the staged changes in order, one history row each, all with the same reason. A change that fails stays
    staged and is reported; the ones before it are already saved."""
    staged, done, failed = _staged(), [], []
    for name, change in list(staged.items()):
        try:
            if change.get("reset"):
                aps.reset(name, actor, reason, is_admin=True)
            else:
                aps.save(name, change["raw"], actor, reason, is_admin=True)
        except Exception as exc:  # refused (ValueError, PermissionError) or database busy: say so, keep the page
            failed.append(f"{name}: {friendly_error(exc)}")
            continue
        done.append(name)
        staged.pop(name)
        st.session_state.pop(f"set_{name}", None)
    if len(done) == 1:
        st.session_state.settings_notice = f"{done[0]} updated. It applies from the next message, no restart needed."
    elif done:
        st.session_state.settings_notice = (f"{len(done)} settings updated ({', '.join(done)}). They apply from the "
                                            "next message, no restart needed.")
    if failed:
        st.session_state.settings_error = "Not applied (still listed): " + " · ".join(failed)
    st.rerun()


def _diff(name, change):
    """(old, new) for the confirm list, or raises ValueError with the friendly message."""
    if change.get("reset"):
        return aps.display(name, aps.current(name)[0]), "the value from .env (or the default)"
    _, old, new = aps.preview(name, change["raw"])
    return old, new


def _confirm(actor):
    """Every staged change with its diff, one required reason, Apply / Cancel. A change that fails a cross-check shows
    its message and a Remove button, and nothing is applied until it is gone."""
    staged = _staged()
    with st.container(border=True):
        st.markdown("**Confirm " + (f"change to `{next(iter(staged))}`" if len(staged) == 1
                                    else f"{len(staged)} changes") + "**")
        blocked = False
        for name in list(staged):
            s = aps.SETTINGS[name]
            try:
                old, new = _diff(name, staged[name])
            except ValueError as exc:
                blocked = True
                st.error(f"`{name}`: {friendly_error(exc)}", icon=":material/error:")
            else:
                label_col, old_col, new_col = st.columns([2, 3, 3], vertical_alignment="bottom")
                label_col.markdown(f"`{name}`" if len(staged) > 1 else "")
                old_col.text_input("Now", old, disabled=True, key=f"conf_old_{name}")
                new_col.text_input("After", new, disabled=True, key=f"conf_new_{name}")
                if s.warn:
                    st.warning(s.warn, icon=":material/warning:")
            if len(staged) > 1 or blocked:
                if st.button(f"Remove {name} from this list", key=f"conf_drop_{name}"):
                    staged.pop(name)
                    st.rerun()
        reason = st.text_input("Reason (kept in the history of every change)", key="conf_reason",
                               placeholder="e.g. too many customers hit the limit at lunchtime")
        apply_col, cancel_col = st.columns([1, 5])
        ready = bool(reason.strip()) and not blocked
        if apply_col.button("Apply" if len(staged) == 1 else f"Apply all {len(staged)}", type="primary",
                            disabled=not ready,
                            help=None if ready else "Add a reason first." if not blocked else "Remove the change "
                                                                                              "that cannot be applied."):
            _apply_all(reason, actor)
        if cancel_col.button("Cancel"):
            for name in staged:
                st.session_state.pop(f"set_{name}", None)
            staged.clear()
            st.rerun()


def _history(admin):
    rows = db.settings_history()
    st.subheader("History", help="Every change made here, newest first. Secrets appear only masked. "
                                 "Nothing is ever deleted from this list.")
    if not rows:
        st.caption("No changes yet: every value comes from .env or the default.")
        return
    table = [{"When (UTC)": r["created_at"], "Setting": r["name"], "From": r["old_display"],
              "To": r["new_display"], "By": r["actor"], "Reason": r["reason"]} for r in rows]
    if not admin:
        staff_grid.grid("settings.1", table)
        return
    chosen = staff_grid.pick("settings.1", table, [r["id"] for r in rows])
    if chosen is None:
        return
    change = next(r for r in rows if r["id"] == chosen)
    st.markdown(f"**{change['name']}**, changed {change['created_at'][:16]} UTC")
    if blocked := _not_revertible(change):
        st.caption(blocked)
        return
    if st.button("Review revert", help="Sets the value it had before that change. This is a new change with its own "
                                       "reason; the history keeps both."):
        _stage(change["name"], {"raw": "" if change["old_display"] == "(empty)" else change["old_display"]})
    st.text(f"Goes back to: {change['old_display']}")


def _not_revertible(change):
    """Why this change cannot be undone here, or None."""
    setting = aps.SETTINGS.get(change["name"])
    if setting is None:
        return "This setting no longer exists."
    if setting.kind == "secret":
        return "Secrets cannot be reverted: paste the old key instead."
    if setting.lock:
        return "This setting is locked: it cannot be changed here."
    if change["old_display"] is None:
        return "No earlier value was recorded for this change."
    return None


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
    staged = _staged()
    worked_in = st.session_state.setdefault("settings_worked_in", set())  # groups the person has staged a change in
    newest = next(reversed(staged), None)  # the confirm list opens under the row that was added last
    query = st.text_input("Find a setting", placeholder="e.g. budget, rate, gemini", key="set_query").strip().lower()
    overrides = db.settings_overrides()
    secret_set = uidata.settings_secret_set()
    last = {}
    for r in reversed(db.settings_history()):
        last[r["name"]] = r
    for group in aps.GROUPS:
        items = [s for s in aps.SETTINGS.values() if s.group == group
                 and (not query or query in s.name.lower() or query in s.help.lower()
                      or s.name in staged)]
        if not items:
            continue
        changed = sum(s.name in overrides for s in items)
        title = f"{group} ({len(items)})" + (f" · {changed} changed here" if changed else "")
        if any(s.name in staged for s in items):
            worked_in.add(group)  # stays open after Apply too: the person is still working here
        # A fixed key: the title changes after an apply ("· 1 changed here") and a new title would rebuild the group closed.
        with st.expander(title, expanded=bool(query) or group in worked_in, key=f"settings_group_{group}",
                         icon=":material/lock:" if group == "Locked" else None):
            for s in items:
                _row(s, overrides, last, admin, secret_set)
                if s.name == newest:
                    _confirm(actor)  # right under the row that was changed last, not at the top of the page
    _history(admin)
