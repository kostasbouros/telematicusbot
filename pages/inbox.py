"""Staff page (A05/C02): the live inbox of handed-off chats.

An editor picks a chat up, replies inside the customer's chat and hands it back to Eva. While someone holds a chat
Eva does not answer it, and nobody else can pick it up. Every pickup, reply and hand-back is a takeover_events row
(append-only). A holder idle for STAFF_IDLE_MINUTES releases the chat by itself (db.takeover_holder).
"""
import streamlit as st

import config
import store as db
from guardrails import redact_pii
from staff import notify, require_staff, session_active, show_notices, staff_email, staff_nav, transcript

REFRESH_S = 15  # the queue and the open chat refresh by themselves; typing in the reply box is never lost

st.title("Inbox")
EDITOR = require_staff() == "editor"
staff_nav()
show_notices()
if not EDITOR:
    st.info("Editors only: replying to customers needs editor rights.")
    st.stop()

me = staff_email()


@st.fragment(run_every=REFRESH_S)
def _queue():
    """The open handoffs, re-read every REFRESH_S seconds without rerunning the page."""
    if not session_active():
        st.warning("Auto-refresh paused: click Refresh to continue.")
        return
    rows = db.open_handoffs()
    if not rows:
        st.info("No open handoffs.")
        return
    st.dataframe([{"request": f"REQ-{h['ref']}", "urgency": ("🔴 " if h["urgency"] == "urgent" else "")
                   + h["urgency"], "waiting since": f"{h['since']} UTC", "reason": h["reason"],
                   "language": h["language"], "held by": h["holder"] or "nobody"} for h in rows], hide_index=True)
    st.caption(f"Updates every {REFRESH_S} seconds. Click Refresh to open a chat that arrived since.")


@st.fragment(run_every=REFRESH_S)
def _live_transcript(conversation_id):
    if session_active():
        transcript(db.get_conversation(conversation_id))  # stored text: customer words are already redacted
    else:
        st.warning("Auto-refresh paused: click Refresh to continue.")


st.button("Refresh", icon=":material/refresh:", key="inbox_refresh")
_queue()
handoffs = db.open_handoffs()
if not handoffs:
    st.stop()
label = {h["conversation_id"]: f"REQ-{h['ref']} · {h['urgency']} · {h['holder'] or 'free'}" for h in handoffs}
chosen = st.selectbox("Open chat", list(label), format_func=label.get, key="inbox_chat")
holder = db.takeover_holder(chosen)

pick_col, back_col = st.columns(2)
if holder == me:
    st.success("You hold this chat: Eva does not answer it until you hand it back.")
    if back_col.button("Hand back to Eva", icon=":material/smart_toy:", key="handback"):
        db.handback(chosen, me)
        notify("success", "Handed back to Eva.")
        st.rerun()
elif pick_col.button("Pick up" if holder is None else f"Held by {holder}", type="primary", key="pickup",
                     disabled=holder is not None, icon=":material/support_agent:"):
    if db.pickup(chosen, me):
        notify("success", "You picked this chat up.")
    else:
        notify("error", "Someone else picked this chat up first.")
    st.rerun()

_live_transcript(chosen)

if holder == me:
    with st.form("reply_form", clear_on_submit=True):
        text = st.text_area("Reply to the customer", key="reply_text", max_chars=config.MAX_INPUT_CHARS,
                            help="Do not type personal data. Phone numbers, Greek plates, emails, card numbers and IBANs are "
                                 "redacted; a name only after a phrase like “my name is”.")
        if st.form_submit_button("Send", type="primary", icon=":material/send:") and text.strip():
            if db.staff_reply(chosen, me, redact_pii(text.strip())) is None:
                st.error("You no longer hold this chat: it was handed back or you were idle too long.")
            else:
                notify("success", "Reply sent.")
                st.rerun()

with st.expander("Takeover audit"):
    st.dataframe(db.takeover_events(chosen), hide_index=True)
