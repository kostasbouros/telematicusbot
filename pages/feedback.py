"""Staff page: accuracy from customer feedback, and turning feedback into lessons for Eva.

Lessons reach every new conversation's prompt, so only staff may approve them: a customer comment
never reaches another customer's chat unreviewed.
"""
import hmac

import streamlit as st

import config
import db

st.title("Feedback review")
if not config.STAFF_PASSWORD:
    st.info("Set STAFF_PASSWORD in .env (or Streamlit secrets) to enable this page.")
    st.stop()
if not st.session_state.get("staff"):
    password = st.text_input("Staff password", type="password")
    if password and hmac.compare_digest(password.encode(), config.STAFF_PASSWORD.encode()):
        st.session_state.staff = True
        st.rerun()
    if password:
        st.error("Wrong password.")
    st.stop()

st.subheader("Accuracy (share of replies rated helpful)")
stats = db.accuracy_stats()
if not stats:
    st.caption("No reply ratings yet.")
for col, row in zip(st.columns(max(len(stats), 1)), stats):
    col.metric(row["model"], f"{row['accuracy']:.0%}", f"{row['ratings']} ratings", delta_color="off")
outcomes = db.outcome_stats()
st.caption("Conversations: " + ", ".join(f"{k} {v}" for k, v in sorted(outcomes.items())))

st.subheader("To review")
queue = db.list_feedback("new")
if not queue:
    st.caption("Nothing to review.")
for item in queue:
    with st.container(border=True):
        st.markdown(f"{'👍' if item['value'] > 0 else '👎'} · {item['model']} · {item['created_at']}")
        st.markdown(f"**Customer:** {item['question']}")
        st.markdown(f"**Eva:** {item['reply']}")
        if item["comment"]:
            st.markdown(f"**Comment:** {item['comment']}")
        lesson = st.text_area(
            "Lesson for Eva (an instruction new conversations will follow)",
            value=item["comment"],
            key=f"lesson_{item['id']}",
        )
        approve, dismiss = st.columns(2)
        if approve.button("Approve as lesson", key=f"approve_{item['id']}", disabled=not lesson.strip()):
            db.approve_feedback(item["id"], lesson.strip())
            st.rerun()
        if dismiss.button("Dismiss", key=f"dismiss_{item['id']}"):
            db.dismiss_feedback(item["id"])
            st.rerun()

st.subheader("Active lessons")
st.caption("Each new conversation receives these. Retiring one affects new conversations only.")
for lesson in db.active_lessons():
    text_col, button_col = st.columns([5, 1])
    text_col.markdown(f"- {lesson['text']}")
    if button_col.button("Retire", key=f"retire_{lesson['id']}"):
        db.retire_lesson(lesson["id"])
        st.rerun()

st.subheader("Support requests")
st.caption("Phone and plate are the customer's real details; every other field is redacted.")
tickets = db.list_tickets()
if tickets:
    st.dataframe(
        [{"request": f"REQ-{t['id']}", "created": t["created_at"], "kind": t["kind"], "type": t["request_type"],
          "urgency": t["urgency"], "plate": t["plate"], "phone": t["contact_phone"], "name": t["contact_name"],
          "call": t["preferred_contact_time"], "language": t["language"], "summary": t["summary"],
          "reason": t["reason"], "conversation": t["conversation_id"]} for t in tickets],
        hide_index=True,
    )
else:
    st.caption("No support requests yet.")

st.subheader("Conversation ratings")
for rating in db.list_ratings():
    st.markdown(f"{'👍' if rating['value'] > 0 else '👎'} conversation {rating['conversation_id']}"
                + (f": {rating['comment']}" if rating["comment"] else ""))
