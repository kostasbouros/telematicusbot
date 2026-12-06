"""Staff page: tokens and estimated cost per model, history by day, and every conversation with timestamps.

Costs are estimates at the prices in config.MODELS when each call was made (frozen in usage_log).
Times are UTC. Customer-deleted chats stay here until RETENTION_DAYS purges them; their cost rows stay for good.
A customer's delete is a soft delete, not erasure: the "Erasure request" section at the end is the hard purge (S2).
"""
import csv
import io
import json
from datetime import datetime, timedelta, timezone

import streamlit as st

import db
import limits
from guardrails import safe_markdown
from staff import browser, reply_details, require_staff, staff_email, staff_nav

st.title("Usage & audit")
ROLE = require_staff()
staff_nav()
db.init_db()


def _money(value):
    return f"${value:,.4f}"


def _summary(start, end):
    by_model = db.usage_by_model(start, end)
    cost = sum(r["cost_usd"] for r in by_model)
    tokens = sum(r["input_tokens"] + r["output_tokens"] + r["cache_read_tokens"] + r["cache_write_tokens"]
                 for r in by_model)
    cost_col, tokens_col, calls_col = st.columns(3)
    cost_col.metric("Estimated cost", _money(cost))
    tokens_col.metric("Tokens", f"{tokens:,}")
    calls_col.metric("API calls", f"{sum(r['calls'] for r in by_model):,}")
    if not by_model:
        st.caption("No model calls in this period.")
        return
    st.subheader("Per model")
    st.dataframe([{"Provider": r["provider"], "Model": r["model"], "Calls": r["calls"],
                   "Input": r["input_tokens"], "Output": r["output_tokens"], "Cache read": r["cache_read_tokens"],
                   "Cache write": r["cache_write_tokens"], "Cost (USD)": round(r["cost_usd"], 4),
                   "Estimated rows": r["estimated_calls"]} for r in by_model], hide_index=True)
    st.caption("“Estimated rows”: the provider reported no token counts, so they were estimated from text length.")
    st.subheader("Cost per day")
    days = {}
    for r in db.usage_by_day(start, end):
        days.setdefault(r["day"], {})[r["model"]] = r["cost_usd"]
    st.bar_chart([{"day": day} | models for day, models in days.items()], x="day", y_label="USD")


def _csv(start, end):
    rows = db.usage_rows(start, end)
    if not rows:
        return
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    st.download_button("Download usage log (CSV)", out.getvalue(), f"eva-usage-{start}-{end}.csv", "text/csv",
                       icon=":material/download:")


def _block_text(block):
    if block.get("type") == "text":
        return block["text"]
    if block.get("type") == "tool_use":
        return f"🔧 **{block['name']}** `{json.dumps(block['input'], ensure_ascii=False)}`"
    if block.get("type") == "tool_result":
        return f"↩️ tool result `{block.get('content', '')}`"
    return ""  # thinking blocks: not shown


def _transcript(conversation):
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


def _conversations(start, end):
    st.subheader("Conversations")
    conversations = db.admin_conversations(start, end)
    if not conversations:
        st.caption("No conversations in this period.")
        return
    st.dataframe([{"#": c["id"], "Title": c["title"], "Started (UTC)": c["created_at"],
                   "Ended (UTC)": c["ended_at"], "Language": c["language"], "Outcome": c["outcome"] or "open",
                   "Deleted by customer": c["deleted_at"] or "", "IP": c["client_ip"] or "",
                   "Browser": browser(c["user_agent"]), "Messages": c["messages"], "Models": c["models"],
                   "Tokens": c["tokens"], "Cost (USD)": round(c["cost_usd"], 4)} for c in conversations],
                 hide_index=True)
    st.caption("“Deleted by customer” is a soft delete: the chat is hidden from them but kept here. It is not "
               "erasure; use “Erasure request” below.")
    by_id = {c["id"]: c for c in conversations}
    chosen = st.selectbox("Open a conversation", list(by_id), index=None, placeholder="Choose a conversation",
                          format_func=lambda cid: f"#{cid} · {by_id[cid]['created_at']} · {by_id[cid]['title']}")
    if chosen:
        _transcript(by_id[chosen])


def _budget():
    """O3: today's and this month's spend against the global caps, and the recorded crossings."""
    st.subheader("Budget")
    state = limits.budget_state()
    for warning in limits.unset_budget_warnings():
        st.warning(warning, icon=":material/savings:")
    for p in state["periods"]:
        label = f"{p['period']}: {_money(p['spend'])} of {_money(p['cap'])} ({p['spend'] / p['cap']:.0%})"
        {"ok": st.caption, "alert": st.warning, "degraded": st.error}[p["level"]](label)
    if state["level"] == limits.DEGRADED:
        st.error("Degraded mode: no model answers. Customers get the static reply and a ticket is opened.")
    alerts = db.list_budget_alerts()
    if alerts:
        st.dataframe([{"When (UTC)": a["created_at"], "Period": a["period"], "Level": a["level"],
                       "Spend": round(a["spend_usd"], 4), "Cap": a["cap_usd"]} for a in alerts], hide_index=True)


def _thinking(start, end):
    """O3 (e): does thinking bill as output? Compare output_tokens with the estimated visible output."""
    rows = db.thinking_billing_stats(start, end)
    if not rows:
        return
    st.subheader("Thinking tokens (measurement)")
    st.dataframe([{"Model": r["model"], "Thinking blocks": "yes" if r["with_thinking"] else "no", "Calls": r["calls"],
                   "Avg output tokens": round(r["avg_output"] or 0), "Avg visible (est.)": round(r["avg_visible_est"] or 0),
                   "Avg gap": round(r["avg_gap"] or 0),
                   "Avg thinking (reported)": None if r["avg_thinking_reported"] is None
                   else round(r["avg_thinking_reported"])} for r in rows], hide_index=True)
    st.caption("A gap well above zero only on rows with thinking blocks means thinking is billed as output. "
               "Visible output is estimated at about 4 characters per token, so small gaps are noise.")


_budget()
today = datetime.now(timezone.utc).date()
picked = st.date_input("Period (UTC)", (today - timedelta(days=30), today), max_value=today)
if isinstance(picked, (tuple, list)) and len(picked) == 2:
    period = tuple(d.isoformat() for d in picked)
    _summary(*period)
    _thinking(*period)
    _csv(*period)
    _conversations(*period)
else:
    st.caption("Pick a start and an end date.")


def _erasure():
    """S2 DSAR: find a customer's conversations, export them, then erase them for good (editors only)."""
    st.subheader("Erasure request (DSAR)")
    if ROLE != "editor":
        st.info("Read-only: only editors (signed in with OIDC) can export or erase a customer's data.")
        return
    st.caption("Finds conversations by number, or by the phone, plate or name on their tickets (chat text is stored "
               "redacted). Export first, then erase. Usage and tool-audit rows stay, without text.")
    by = st.radio("Find by", ["Conversation #", "Phone, plate or name"], horizontal=True)
    query = st.text_input("Conversation number" if by == "Conversation #" else "Phone, plate or name").strip()
    if not query:
        return
    if by == "Conversation #":
        ids = db.find_conversations(conversation_id=int(query)) if query.isdigit() else []
    else:
        ids = db.find_conversations(contact=query)
    if not ids:
        st.caption("No conversations found.")
        return
    st.write("Conversations: " + ", ".join(f"#{i}" for i in ids))
    export = json.dumps(db.export_conversations(ids), ensure_ascii=False, indent=2, default=str)
    st.download_button("Download export (JSON)", export, "eva-dsar-export.json", "application/json",
                       icon=":material/download:")
    sure = st.checkbox(f"Erase these {len(ids)} conversation(s) permanently. This cannot be undone.")
    if st.button("Erase permanently", type="primary", disabled=not sure, icon=":material/delete_forever:"):
        counts = db.erase_conversations(ids, staff_email())
        st.success("Erased: " + ", ".join(f"{n} {table}" for table, n in counts.items()))


_erasure()
