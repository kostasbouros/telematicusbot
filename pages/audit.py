"""Staff page: tokens and estimated cost per model, history by day, and every conversation with timestamps.

Costs are estimates at the prices in config.MODELS when each call was made (frozen in usage_log).
Times are UTC. Customer-deleted chats stay here until RETENTION_DAYS purges them; their cost rows stay for good.
"""
import csv
import io
import json
from datetime import datetime, timedelta, timezone

import streamlit as st

import db
from guardrails import safe_markdown
from staff import browser, reply_details, require_staff, staff_nav

st.title("Usage & audit")
require_staff()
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
    by_id = {c["id"]: c for c in conversations}
    chosen = st.selectbox("Open a conversation", list(by_id), index=None, placeholder="Choose a conversation",
                          format_func=lambda cid: f"#{cid} · {by_id[cid]['created_at']} · {by_id[cid]['title']}")
    if chosen:
        _transcript(by_id[chosen])


today = datetime.now(timezone.utc).date()
picked = st.date_input("Period (UTC)", (today - timedelta(days=30), today), max_value=today)
if isinstance(picked, (tuple, list)) and len(picked) == 2:
    period = tuple(d.isoformat() for d in picked)
    _summary(*period)
    _csv(*period)
    _conversations(*period)
else:
    st.caption("Pick a start and an end date.")
