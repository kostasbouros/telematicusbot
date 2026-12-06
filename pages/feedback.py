"""Staff page: accuracy from customer feedback, and turning feedback into lessons for Eva.

Lessons reach every new conversation's prompt, so only staff may approve them: a customer comment
never reaches another customer's chat unreviewed.
"""
import streamlit as st

import db
from guardrails import safe_markdown
from staff import reply_details, require_staff, staff_nav

st.title("Feedback review")
EDITOR = require_staff() == "editor"  # approving a lesson changes Eva's prompt: editors only
staff_nav()
db.init_db()  # this page may be the first one opened after a restart (empty database)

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
        st.markdown("👍 Helpful" if item["value"] > 0 else "👎 Not helpful")
        reply_details(item["model"], item["created_at"], item["client_ip"], item["user_agent"], item["tokens"],
                      item["cost_usd"], item["estimated"], item["reason"])
        st.markdown(f"**Customer:** {safe_markdown(item['question'])}")
        st.markdown(f"**Eva:** {safe_markdown(item['reply'])}")
        if item["comment"]:
            st.markdown(f"**Comment:** {safe_markdown(item['comment'])}")
        if not EDITOR:
            continue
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

st.subheader("Unsupported figures")
st.caption("Replies that state an amount or duration found in neither Eva's knowledge nor a tool result. "
           "The customer saw the reply as written; nothing here changes it.")
flagged = db.list_grounding_flags()
if not flagged:
    st.caption("Nothing to review.")
for item in flagged:
    with st.container(border=True):
        st.caption(f"Conversation {item['conversation_id']} · {item['language']} · {item['model']} · "
                   f"{item['created_at']}")
        st.markdown("**Not in the knowledge:** " + ", ".join(item["grounding_flags"]))
        reply = item["content"] if isinstance(item["content"], str) else "".join(
            b.get("text", "") for b in item["content"] if b.get("type") == "text")
        st.text(reply)  # plain text: model output is never rendered as markdown or HTML here
        if EDITOR and st.button("Reviewed", key=f"grounding_{item['id']}"):
            db.mark_grounding_reviewed(item["id"])
            st.rerun()

st.subheader("Active lessons")
st.caption("Each new conversation receives these. Retiring one affects new conversations only.")
for lesson in db.active_lessons():
    text_col, button_col = st.columns([5, 1])
    text_col.markdown(f"- {safe_markdown(lesson['text'])}")
    if EDITOR and button_col.button("Retire", key=f"retire_{lesson['id']}"):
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
          "reason": t["reason"], "conversation": t["conversation_id"],
          "handoff payload": t["payload"]} for t in tickets],  # set on button and code-triggered handoffs
        hide_index=True,
    )
else:
    st.caption("No support requests yet.")

st.subheader("Conversation ratings")
for rating in db.list_ratings():
    st.markdown(f"{'👍' if rating['value'] > 0 else '👎'} conversation {rating['conversation_id']}"
                + (f": {safe_markdown(rating['comment'])}" if rating["comment"] else ""))
