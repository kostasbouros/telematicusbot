"""Sign-in gate shared by the staff pages (content admin, usage & audit, feedback)."""
import hmac
import json
import re
import time

import streamlit as st
from streamlit.errors import StreamlitAPIException

import config
import db
from guardrails import safe_markdown


def require_staff():
    """S4: 'editor' or 'viewer', or stop the page. Checked on every run, so removing someone from the allowlist or
    an idle timeout takes effect on their next click, not when Streamlit's 30-day login cookie expires."""
    if config.STAFF_AUTH == "password":
        return _password_gate()
    if not st.user.get("is_logged_in"):  # Community Cloud without [auth]: st.user has no such key, so fail closed
        st.info("Staff pages need a company sign-in.")
        if st.button("Sign in", type="primary"):
            try:
                st.login()
            except Exception:  # no [auth] section in .streamlit/secrets.toml: fail closed
                st.error("Staff sign-in is not configured. See README, section “Staff sign-in”.")
        st.stop()
    email = (st.user.get("email") or "").lower()
    role = "editor" if email in config.STAFF_EDITORS else "viewer" if email in config.STAFF_VIEWERS else None
    if role is None:
        st.error("This account is not allowed to open the staff pages.")
        st.button("Sign out", on_click=st.logout)
        st.stop()
    db.init_db()  # the first page opened after a restart may meet an empty database
    if not db.staff_seen(email, config.STAFF_IDLE_MINUTES):
        st.logout()
        st.stop()
    return role


def staff_email():
    """The signed-in staff member's email (the actor recorded on content revisions), or None in password mode."""
    return _dev_editor() if config.STAFF_AUTH == "password" else (st.user.get("email") or "").lower() or None


def _dev_editor():
    """DEV_ONLINE: the single STAFF_EDITORS email that password mode acts as; None (read-only) otherwise."""
    return next(iter(config.STAFF_EDITORS)) if config.DEV_ONLINE and len(config.STAFF_EDITORS) == 1 else None


def _password_gate():
    """STAFF_AUTH=password: read-only and unattributed, or an editor acting as the one DEV_ONLINE editor."""
    if not config.STAFF_PASSWORD:
        st.info("Set STAFF_PASSWORD in .env to use the staff pages in password mode.")
        st.stop()
    seen, now = st.session_state.get("staff_seen"), time.time()
    if seen and now - seen > config.STAFF_IDLE_MINUTES * 60:
        st.session_state.staff_seen = None
        st.warning("Signed out after inactivity.")
    if st.session_state.get("staff_seen"):
        st.session_state.staff_seen = now
        return "editor" if _dev_editor() else "viewer"
    password = st.text_input("Staff password", type="password")
    if password and hmac.compare_digest(password.encode(), config.STAFF_PASSWORD.encode()):
        st.session_state.staff_seen = now
        st.rerun()
    if password:
        st.error("Wrong password.")
    st.stop()


_BROWSERS = [("Edge", r"Edg/"), ("Opera", r"OPR/"), ("Samsung Internet", r"SamsungBrowser/"),
             ("Chrome", r"(?:Chrome|CriOS)/"), ("Firefox", r"(?:Firefox|FxiOS)/"), ("Safari", r"Safari/")]
_SYSTEMS = [("iOS", r"iPhone|iPad"), ("Android", r"Android"), ("Windows", r"Windows"), ("macOS", r"Mac OS X"),
            ("Linux", r"Linux")]


def browser(user_agent):
    """'Chrome on Windows' from a User-Agent header; first match wins (Edge and Opera also say Chrome)."""
    if not user_agent:
        return "—"
    name = next((n for n, pattern in _BROWSERS if re.search(pattern, user_agent)), None)
    system = next((n for n, pattern in _SYSTEMS if re.search(pattern, user_agent)), None)
    if not name:
        return user_agent[:40]
    return f"{name} on {system}" if system else name


def reply_details(model, created_at, client_ip, user_agent, tokens, cost_usd, estimated, reason):
    """Caption for one reply on the staff pages: model, time, visitor IP and browser, tokens, cost, and why."""
    parts = [model or "unknown model", f"{created_at} UTC", f"IP {client_ip or '—'}", browser(user_agent)]
    if tokens:
        parts.append(f"{tokens:,} tokens{' (estimated)' if estimated else ''} · ${cost_usd:.4f}")
    st.caption(" · ".join(parts), help=user_agent or None)
    if reason:
        st.caption(f"**Why this model:** {reason}")


def staff_nav():
    """Links between the staff pages (the customer chat hides page navigation)."""
    for col, (page, label, icon) in zip(st.columns(5), [
        ("pages/admin.py", "Content admin", ":material/library_books:"),
        ("pages/audit.py", "Usage & audit", ":material/query_stats:"),
        ("pages/feedback.py", "Feedback", ":material/thumbs_up_down:"),
        ("pages/review.py", "Weekly review", ":material/fact_check:"),
        ("pages/lessons.py", "Lessons", ":material/school:"),
    ]):
        try:
            col.page_link(page, label=label, icon=icon)
        except StreamlitAPIException:  # page opened as its own entrypoint (AppTest): links need app.py as root
            return
    st.divider()


def _block_text(block):
    if block.get("type") == "text":
        return block["text"]
    if block.get("type") == "tool_use":
        return f"🔧 **{block['name']}** `{json.dumps(block['input'], ensure_ascii=False)}`"
    if block.get("type") == "tool_result":
        return f"↩️ tool result `{block.get('content', '')}`"
    return ""  # thinking blocks: not shown


def transcript(conversation):
    """A stored conversation for staff (audit and weekly review). Display only: stored text is never changed."""
    for m in db.message_timeline(conversation["id"]):
        content = m["content"]
        text = content if isinstance(content, str) else "\n\n".join(filter(None, map(_block_text, content)))
        if not text and not m["tokens"]:
            continue
        with st.container(border=True):
            if m["tokens"] or m["reason"]:  # the message a turn's usage is logged against
                reply_details(m["model"], m["created_at"], conversation["client_ip"], conversation["user_agent"],
                              m["tokens"], m["cost_usd"], m["estimated"], m["reason"])
            else:
                st.caption(" · ".join([m["created_at"] + " UTC", m["role"]] + ([m["model"]] if m["model"] else [])))
            if m["hidden"]:
                st.caption("Screened: not sent to the model.")
            st.markdown(safe_markdown(text))
