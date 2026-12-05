"""Password gate shared by the staff pages (feedback review, content admin)."""
import hmac
import re

import streamlit as st
from streamlit.errors import StreamlitAPIException

import config


def require_staff():
    """Stop the page unless STAFF_PASSWORD is set and this session has entered it."""
    if not config.STAFF_PASSWORD:
        st.info("Set STAFF_PASSWORD in .env (or Streamlit secrets) to enable this page.")
        st.stop()
    if st.session_state.get("staff"):
        return
    password = st.text_input("Staff password", type="password")
    if password and hmac.compare_digest(password.encode(), config.STAFF_PASSWORD.encode()):
        st.session_state.staff = True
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
    for col, (page, label, icon) in zip(st.columns(3), [
        ("pages/admin.py", "Content admin", ":material/library_books:"),
        ("pages/audit.py", "Usage & audit", ":material/query_stats:"),
        ("pages/feedback.py", "Feedback", ":material/thumbs_up_down:"),
    ]):
        try:
            col.page_link(page, label=label, icon=icon)
        except StreamlitAPIException:  # page opened as its own entrypoint (AppTest): links need app.py as root
            return
    st.divider()
