"""Streamlit UI. Generation goes through chatbot.ChatBot only."""
import streamlit as st

import config
import db
from chatbot import ChatBot
from guardrails import redact_pii

SCREENED_REPLY = ("Συγγνώμη, μπορώ να βοηθήσω μόνο με θέματα υποστήριξης του συστήματος εντοπισμού. "
                  "/ Sorry, I can only help with support for our tracking service.")
TITLE = "Eva, virtual support assistant"
MODEL_NAMES = {config.FAST_MODEL: "Haiku", config.MODEL: "Sonnet"}


@st.cache_resource
def _init_db():
    db.init_db()
    db.purge_older_than(config.RETENTION_DAYS)


def _save_reply_feedback(entry, question):
    """Thumbs (and optional comment) on one reply -> the staff review queue."""
    ss = st.session_state
    key = f"fb_{entry['message_id']}"
    if ss.get(key) is None:
        return
    db.save_feedback(entry["message_id"], ss.conversation_id, redact_pii(question), redact_pii(entry["content"]),
                     entry.get("model"), 1 if ss[key] == 1 else -1, redact_pii(ss.get(f"{key}_comment", "")))


def _save_rating():
    ss = st.session_state
    key = f"rating_{ss.conversation_id}"
    if ss.get(key) is not None:
        db.save_rating(ss.conversation_id, 1 if ss[key] == 1 else -1, redact_pii(ss.get(f"{key}_comment", "")))


_init_db()
st.set_page_config(page_title="Eva | Support")
st.title(TITLE)
ss = st.session_state
bot = ChatBot(ss)  # seeds ss.messages with seed_messages() on first run; they are never displayed

with st.sidebar:
    if st.button("New chat"):
        bot.new_conversation()
        st.rerun()

    st.subheader("Past conversations")
    for conversation in db.list_conversations():
        cid = conversation["id"]
        open_col, delete_col = st.columns([5, 1])
        label = conversation["title"] or f"Conversation {cid}"
        if open_col.button(label, key=f"open_{cid}", type="primary" if cid == ss.conversation_id else "secondary"):
            bot.load_conversation(cid)
            st.rerun()
        if delete_col.button("🗑️", key=f"delete_{cid}", help="Delete this conversation"):
            db.delete_conversation(cid)
            if cid == ss.conversation_id:
                bot.new_conversation()
            st.rerun()

    if ss.conversation_id:
        st.divider()
        st.caption("How was this conversation?")
        rating_key = f"rating_{ss.conversation_id}"
        st.feedback("thumbs", key=rating_key, on_change=_save_rating)
        st.text_input("Anything we should improve?", key=f"{rating_key}_comment", on_change=_save_rating)
        if st.button("End chat"):
            db.end_conversation(ss.conversation_id, "escalated" if ss.handoff_ticket else "resolved")
            bot.new_conversation()
            st.rerun()

if ss.handoff_ticket:
    ticket = db.list_tickets(ss.conversation_id)[0]
    details = " · ".join(filter(None, [
        ticket["plate"] and f"Πινακίδα / Plate: **{ticket['plate']}**",
        ticket["contact_phone"] and f"Τηλέφωνο / Phone: **{ticket['contact_phone']}**",
    ]))
    st.info(f"Αριθμός αιτήματος / Request number: **REQ-{ss.handoff_ticket}**. " + (details + ". " if details else "")
            + "Ένας συνάδελφος θα επικοινωνήσει μαζί σας. / A colleague will contact you.")

for i, entry in enumerate(ss.display):
    with st.chat_message(entry["role"]):
        st.markdown(entry["content"])
        if entry.get("message_id"):
            question = ss.display[i - 1]["content"] if i else ""
            key = f"fb_{entry['message_id']}"
            st.caption(f"Answered by {MODEL_NAMES.get(entry.get('model'), entry.get('model'))}. Was this helpful?")
            st.feedback("thumbs", key=key, on_change=_save_reply_feedback, args=(entry, question))
            if ss.get(key) is not None:
                st.text_input("What was right or wrong? (optional)", key=f"{key}_comment",
                              on_change=_save_reply_feedback, args=(entry, question))

if prompt := st.chat_input("Γράψτε το μήνυμά σας / Type your message", max_chars=config.MAX_INPUT_CHARS):
    ss.display.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)
    with st.chat_message("assistant"):
        placeholder = st.empty()
        try:
            model = bot.route(prompt)
            if model:
                with placeholder.container():
                    streamed = st.write_stream(bot.stream_reply(prompt, model))
                reply = bot.last_reply
                if reply != streamed:  # display filters changed the text (or rounds were joined)
                    placeholder.markdown(reply)
                ss.display.append({"role": "assistant", "content": reply,
                                   "message_id": bot.last_message_id, "model": model})
            else:
                reply = SCREENED_REPLY
                bot.save_hidden_turn(prompt, reply)
                placeholder.markdown(reply)
                ss.display.append({"role": "assistant", "content": reply})
        except Exception:
            # ChatBot already rolled ss.messages back; undo the displayed user turn too.
            ss.display.pop()
            placeholder.error("Sorry, Eva is unavailable right now. Please try again in a moment.")
            st.stop()
    st.rerun()  # refresh the sidebar list, the handoff banner and the feedback widgets
