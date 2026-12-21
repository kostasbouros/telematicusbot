"""Staff page: accuracy from customer feedback, and turning feedback into lessons for MatiX.

Lessons reach every new conversation's prompt, so an editor only proposes one here, in their own words; it then
needs a regression case, a second editor's approval and activation (pages/lessons.py, V3).
"""

import streamlit as st

import config
import store as db
import lesson_policy
import products
from guardrails import ECHOED, safe_markdown
import staff_grid
from staff import (can, contact, privacy_due, ticket_text, friendly_error, notify, reply_details, require_staff, run_signed_in, sees_contact, show_notices,
                   staff_email, staff_nav)

st.title("Feedback review")
require_staff(read="feedback:read")
PROPOSE = can("lessons:write")  # approving a lesson changes MatiX's prompt
DISMISS = can("feedback:write")
staff_nav()
show_notices()

if can("review:read"):
    st.subheader("Accuracy (share of replies rated helpful)")
    stats = db.accuracy_stats()
    if not stats:
        st.caption("No reply ratings yet.")
    for col, row in zip(st.columns(max(len(stats), 1)), stats):
        col.metric(row["model"], f"{row['accuracy']:.0%}", f"{row['ratings']} ratings", delta_color="off",
                   help="Share of this model's rated replies that customers marked helpful (thumbs-up).")
    outcomes = db.outcome_stats()
    st.caption("Conversations: " + ", ".join(f"{k} {v}" for k, v in sorted(outcomes.items())))

def _lesson_product(item):
    """Which product's chats the lesson is for: this chat's product by default, or all products. Fixed once approved."""
    if not products.enabled():
        return None
    chat = db.get_conversation(item["conversation_id"]) if item.get("conversation_id") else None
    own = (chat or {}).get("product")
    options = [None] + products.ids()
    index = options.index(own) if own in options else 0
    return st.selectbox("Lesson applies to", options, index=index, key=f"lesson_product_{item['id']}",
                        format_func=lambda p: "All products" if p is None else p,
                        help="A product lesson reaches only chats about that product. It cannot be changed after "
                             "approval: retire it and propose a new one.")


st.subheader("To review")
QUEUE_LIMIT, TICKET_LIMIT = 100, 200
queue = db.list_feedback("new", limit=QUEUE_LIMIT)
if not queue:
    st.caption("Nothing to review.")
elif (waiting := db.count_feedback("new")) > len(queue):
    st.caption(f"Showing the latest {len(queue)} of {waiting}. Dismiss or handle these to see older ones.")
for item in queue:
    with st.container(border=True):
        st.markdown("👍 Helpful" if item["value"] > 0 else "👎 Not helpful")
        reply_details(item["model"], item["created_at"], item["client_ip"], item["user_agent"], item["tokens"],
                      item["cost_usd"], item["estimated"], item["reason"])
        st.markdown(f"**Customer:** {safe_markdown(item['question'])}")
        st.markdown(f"**MatiX:** {safe_markdown(item['reply'])}")
        if item["comment"]:
            st.markdown(f"**Comment:** {safe_markdown(item['comment'])}")
        if not (PROPOSE or DISMISS):
            continue
        # V3: starts empty. A lesson is staff text; the customer's words never go into another customer's prompt.
        lesson, product, acknowledged = "", None, True
        if PROPOSE:
            lesson = st.text_area(
                "Lesson for MatiX (an instruction new conversations will follow once approved and activated)",
                key=f"lesson_{item['id']}",
                help="Write it in your own words. Never paste the customer's text or personal data.",
            )
            product = _lesson_product(item)
            flagged = lesson_policy.flags(lesson) if lesson.strip() else []
            acknowledged = True
            if flagged:
                st.warning("This reads like an instruction to the model: " + ", ".join(flagged))
                acknowledged = st.checkbox("I have read this and the wording is intended", key=f"ack_{item['id']}")
        approve, dismiss = st.columns(2)
        if PROPOSE and approve.button("Propose lesson", key=f"approve_{item['id']}",
                                      disabled=not lesson.strip() or not acknowledged):
            try:
                lesson_policy.propose(lesson, staff_email(), feedback_id=item["id"], product=product)
            except (ValueError, db.DBError) as exc:
                st.error(friendly_error(exc))
            else:
                notify("success", "Lesson proposed. A second editor approves it on the Lessons page.")
                st.rerun()
        if DISMISS and dismiss.button("Dismiss", key=f"dismiss_{item['id']}"):
            db.dismiss_feedback(item["id"])
            notify("success", "Feedback dismissed.")
            st.rerun()

if can("review:read"):
    st.subheader("Unsupported figures")
    st.caption("Replies that state an amount or duration found in neither MatiX's knowledge nor a tool result. "
               "The customer saw the reply as written; nothing here changes it. \"The customer said it\" figures are "
               "usually an echo (\"you paid €50\"), but can be MatiX confirming a claim the knowledge doesn't support.")
    flagged = db.list_grounding_flags()
    if st.checkbox("Hide replies whose only figures the customer said", key="hide_echo_only"):
        flagged = [i for i in flagged if not all(f.startswith(ECHOED) for f in i["grounding_flags"])]
    if not flagged:
        st.caption("Nothing to review.")
    for item in flagged:
        with st.container(border=True):
            st.caption(f"Conversation {item['conversation_id']} · {item['language']} · {item['model']} · "
                       f"{item['created_at']}")
            echoed = [f[len(ECHOED):] for f in item["grounding_flags"] if f.startswith(ECHOED)]
            invented = [f for f in item["grounding_flags"] if not f.startswith(ECHOED)]
            if invented:
                st.markdown("**Not in the knowledge:** " + ", ".join(invented))
            if echoed:
                st.markdown("**The customer said it:** " + ", ".join(echoed))
            reply = item["content"] if isinstance(item["content"], str) else "".join(
                b.get("text", "") for b in item["content"] if b.get("type") == "text")
            st.text(reply)  # plain text: model output is never rendered as markdown or HTML here
            if can("review:write"):  # a callback, not st.rerun() mid-script: the row is gone on the very next run
                st.button("Reviewed", key=f"grounding_{item['id']}", on_click=run_signed_in,
                          args=(db.mark_grounding_reviewed, item["id"]), kwargs={"permission": "review:write"})

if can("lessons:read"):
    st.subheader("Lessons")
    active, tokens = db.lesson_usage()
    st.caption(f"{active} of {config.LESSON_MAX_ACTIVE} active lessons, ~{tokens} of {config.LESSON_MAX_TOKENS} tokens. "
               "Review, approve, activate and retire them on the Lessons page.")

if can("inbox:read"):
    st.subheader("Support requests")
    st.caption("Phone, plate, name and the tokens in summary and reason are the customer's real details; the handoff payload stays redacted."
               if sees_contact() else "Phone, plate and name are hidden: only editors see a customer's real details.")
    tickets = db.list_tickets(limit=TICKET_LIMIT)
    if tickets and (total := db.count_tickets()) > len(tickets):
        st.caption(f"Showing the latest {len(tickets)} of {total} support requests.")
    privacy = [t for t in tickets if t["request_type"] == "privacy_request"]
    tickets = [t for t in tickets if t["request_type"] != "privacy_request"]  # their own queue below
    if tickets:
        staff_grid.grid("feedback.1", [{"request": f"REQ-{t['ref']}", "created": t["created_at"], "kind": t["kind"], "type": t["request_type"],
              "urgency": t["urgency"], "plate": contact(t["plate"], redacted=not sees_contact()),
              "phone": contact(t["contact_phone"], redacted=not sees_contact()),
              "name": contact(t["contact_name"], redacted=not sees_contact()),
              "email": contact(t["contact_email"], redacted=not sees_contact()),
              "call": contact(t["preferred_contact_time"], redacted=not sees_contact()),
              "language": t["language"], "summary": ticket_text(t, "summary"),
              "reason": ticket_text(t, "reason"), "conversation": t["conversation_id"],
              "handoff payload": contact(t["payload"], redacted=not sees_contact())} for t in tickets])
    elif not privacy:
        st.caption("No support requests yet.")
    if privacy:
        st.subheader("Privacy requests")
        st.caption("Access and deletion requests: the privacy contact verifies identity, then answers within one month "
                   "of the received time. MatiX never confirms whether data exists.")
        staff_grid.grid("feedback.privacy", [{"request": f"REQ-{t['ref']}", "type": t["request_type"], "received": t["created_at"],
              "due": privacy_due(t["created_at"]), "language": t["language"],
              "phone": contact(t["contact_phone"], redacted=not sees_contact()),
              "name": contact(t["contact_name"], redacted=not sees_contact()),
              "email": contact(t["contact_email"], redacted=not sees_contact()),
              "summary": ticket_text(t, "summary"), "conversation": t["conversation_id"]} for t in privacy])

st.subheader("Conversation ratings")
for rating in db.list_ratings():
    st.markdown(f"{'👍' if rating['value'] > 0 else '👎'} conversation {rating['conversation_id']}"
                + (f": {safe_markdown(rating['comment'])}" if rating["comment"] else ""))
