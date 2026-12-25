"""Staff page (A05/C02): the live inbox of handed-off chats.

An editor picks a chat up, replies inside the customer's chat and hands it back to MatiX. While someone holds a chat
MatiX does not answer it, and nobody else can pick it up. Every pickup, reply and hand-back is a takeover_events row
(append-only). A holder idle for STAFF_IDLE_MINUTES releases the chat by itself (db.takeover_holder).
"""
import streamlit as st

import config
import store as db
from guardrails import redact_pii
import staff_grid
from staff import (can, friendly_error, notify, require_staff, session_active, show_notices, staff_email, staff_nav,
                   transcript)

REFRESH_S = 15  # the queue and the open chat refresh by themselves; typing in the reply box is never lost
TOPICS = ["general", *config.REQUEST_TYPES]
LANGUAGES = ["both", "el", "en"]

QUEUE = "inbox.1"
wanted = staff_grid.take_action(QUEUE)  # a Pick up clicked in the table; read before sign-in so it never outlives one

st.title("Inbox")
require_staff(read="inbox:read")
staff_nav()
show_notices()
if not can("inbox:write"):
    st.info("Editors only: replying to customers needs editor rights.")
    st.stop()

me = staff_email()


@st.fragment(run_every=REFRESH_S)
def _queue():
    """The open handoffs, re-read every REFRESH_S seconds without rerunning the page."""
    if not session_active(permission="inbox:write"):
        st.warning("Auto-refresh paused: click Refresh to continue.")
        return
    rows = db.open_handoffs()
    if not rows:
        st.info("No open handoffs.")
        return
    staff_grid.clickable(QUEUE, [{"request": f"REQ-{h['ref']}", "urgency": ("🔴 " if h["urgency"] == "urgent" else "")
                   + h["urgency"], "waiting since": f"{h['since']} UTC", "reason": h["reason"],
                   "language": h["language"], "held by": h["holder"] or "nobody",
                   "action": "" if h["holder"] else "Pick up"} for h in rows],
                         [h["conversation_id"] for h in rows], action="action")
    if staff_grid.take_click(QUEUE):
        st.rerun()  # the click reran this table only: the page draws the chat. After the table, or the browser rebuilds it
    st.caption(f"Updates every {REFRESH_S} seconds. Click a row to open the chat below.")


@st.fragment(run_every=REFRESH_S)
def _live_transcript(conversation_id):
    if session_active(permission="inbox:write"):
        if can("audit:read"):  # the messages are read through the audit timeline route
            transcript(db.get_conversation(conversation_id))  # stored text: customer words are already redacted
        else:
            st.caption("Reading the chat needs the audit permission: ask an administrator to add it to your role.")
    else:
        st.warning("Auto-refresh paused: click Refresh to continue.")


def _pick_up(conversation_id):
    if db.pickup(conversation_id, me):
        notify("success", "You picked this chat up.")
    else:
        notify("error", "Someone else picked this chat up first.")
    st.rerun()


st.button("Refresh", icon=":material/refresh:", key="inbox_refresh")
handoffs = db.open_handoffs()
if wanted in [h["conversation_id"] for h in handoffs]:
    _pick_up(wanted)
chosen = staff_grid.choose(QUEUE, [h["conversation_id"] for h in handoffs], first=True)
_queue()
if not handoffs:
    st.stop()
current = next(h for h in handoffs if h["conversation_id"] == chosen)
st.subheader(f"REQ-{current['ref']} · {current['urgency']}")
holder = db.takeover_holder(chosen)

pick_col, back_col = st.columns(2)
if holder == me:
    st.success("You hold this chat: MatiX does not answer it until you hand it back.")
    if back_col.button("Hand back to MatiX", icon=":material/smart_toy:", key="handback"):
        db.handback(chosen, me)
        notify("success", "Handed back to MatiX.")
        st.rerun()
elif pick_col.button("Pick up" if holder is None else f"Held by {holder}", type="primary", key="pickup",
                     disabled=holder is not None, icon=":material/support_agent:"):
    _pick_up(chosen)

_live_transcript(chosen)

REPLY_KEY = f"reply_text_{chosen}"  # one box per chat: a draft for one customer never shows up in another's


def _fill_reply(text):
    """Callback of every Use button: only puts the text in the reply box. It makes no data call (callbacks run before
    require_staff() binds the signed-in person), and nothing is sent until the agent presses Send."""
    st.session_state[REPLY_KEY] = text


def _suggestions(conversation_id):
    """Pre-set answers for this chat's topic and language: the library, then how colleagues replied before."""
    tickets = db.list_tickets(conversation_id)
    topic = (tickets[0]["request_type"] if tickets else None) or "other"
    chat = db.get_conversation(conversation_id) or {}
    language = chat.get("language") or "el"
    with st.expander(f"Suggested replies · {topic} · {language}", expanded=True):
        st.caption("Click Use to put a reply in the box below. Edit it, then press Send: nothing is sent by itself.")
        for template in db.reply_templates(topic, language):
            text_col, use_col, archive_col = st.columns([7, 1, 1], vertical_alignment="center")
            text_col.text(f"{template['title']}\n{template['body']}")  # plain text: staff words are never rendered as markup
            use_col.button("Use", key=f"use_tpl_{template['id']}", on_click=_fill_reply, args=(template["body"],))
            if archive_col.button("Archive", key=f"archive_tpl_{template['id']}",
                                  help="Takes it out of the suggestions. Templates are never deleted."):
                db.archive_reply_template(template["id"], me)
                notify("success", "Template archived.")
                st.rerun()
        past = db.past_staff_replies(topic, language, conversation_id)
        if past:
            st.markdown("**How colleagues replied to similar chats**")
        for n, reply in enumerate(past):
            text_col, use_col, save_col = st.columns([7, 1, 2], vertical_alignment="center")
            text_col.text(reply["text"])
            text_col.caption(f"used {reply['uses']} times" if reply["uses"] != 1 else "used once")
            use_col.button("Use", key=f"use_past_{n}", on_click=_fill_reply, args=(reply["text"],))
            if save_col.button("Save as template", key=f"save_past_{n}"):
                try:
                    db.add_reply_template(me, topic, language, reply["text"][:60], reply["text"])
                    notify("success", "Saved as a template.")
                    st.rerun()
                except ValueError as exc:
                    st.error(friendly_error(exc))
        with st.container(border=True):
            st.markdown("**Add a template**")
            first, second = st.columns(2)
            template_topic = first.selectbox("Topic", TOPICS, index=TOPICS.index(topic) if topic in TOPICS else 0, key="tpl_topic")
            template_language = second.selectbox("Language", LANGUAGES, key="tpl_language",
                                                 index=LANGUAGES.index(language) if language in LANGUAGES else 0)
            template_title = st.text_input("Title", key="tpl_title", max_chars=80)
            template_text = st.text_area("Text", key="tpl_text", max_chars=config.MAX_INPUT_CHARS,
                                         help="Do not type personal data: it is redacted when saved.")
            if st.button("Add template", key="tpl_add"):
                try:
                    db.add_reply_template(me, template_topic, template_language, template_title, template_text)
                    for key in ("tpl_title", "tpl_text"):
                        st.session_state.pop(key, None)
                    notify("success", "Template added.")
                    st.rerun()
                except ValueError as exc:
                    st.error(friendly_error(exc))


if holder == me:
    _suggestions(chosen)
    with st.form("reply_form", clear_on_submit=True):
        text = st.text_area("Reply to the customer", key=REPLY_KEY, max_chars=config.MAX_INPUT_CHARS,
                            help="Do not type personal data. Phone numbers, Greek plates, emails, card numbers and IBANs are "
                                 "redacted; a name only after a phrase like “my name is”.")
        if st.form_submit_button("Send", type="primary", icon=":material/send:") and text.strip():
            if db.staff_reply(chosen, me, redact_pii(text.strip())) is None:
                st.error("You no longer hold this chat: it was handed back or you were idle too long.")
            else:
                notify("success", "Reply sent.")
                st.rerun()

with st.expander("Takeover audit"):
    staff_grid.grid("inbox.2", db.takeover_events(chosen))
