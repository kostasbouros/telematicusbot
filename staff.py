"""Password gate shared by the staff pages (feedback review, content admin)."""
import hmac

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
