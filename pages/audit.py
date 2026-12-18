"""Staff page: tokens and estimated cost per model, history by day, and every conversation with timestamps.

Costs are estimates at the prices in config.MODELS when each call was made (frozen in usage_log).
Times are UTC. Customer-deleted chats stay here until RETENTION_DAYS purges them; their cost rows stay for good.
A customer's delete is a soft delete, not erasure: the "Erasure request" section at the end is the hard purge (S2).
"""
import csv
import io
import json
import statistics
from datetime import datetime, timedelta, timezone

import streamlit as st

import store as db
import limits
import staff_grid
from staff import browser, can, contact, product_label, require_staff, sees_contact, staff_email, staff_nav, transcript

st.title("Usage & audit")
require_staff(read="audit:read")
staff_nav()


def _money(value):
    return f"${value:,.4f}"


def _summary(start, end):
    by_model = db.usage_by_model(start, end)
    cost = sum(r["cost_usd"] for r in by_model)
    tokens = sum(r["input_tokens"] + r["output_tokens"] + r["cache_read_tokens"] + r["cache_write_tokens"]
                 for r in by_model)
    cost_col, tokens_col, calls_col = st.columns(3)
    cost_col.metric("Estimated cost", _money(cost), help="Sum of the cost frozen on every model call in the period, "
                    "failed attempts included, at the prices in force when each call was made.")
    tokens_col.metric("Tokens", f"{tokens:,}", help="Input, output and cache tokens of every call, added up.")
    calls_col.metric("API calls", f"{sum(r['calls'] for r in by_model):,}",
                     help="Every model API attempt: screens, replies, retries and failures.")
    if not by_model:
        st.caption("No model calls in this period.")
        return
    st.subheader("Per model")
    staff_grid.grid("audit.1", [{"Provider": r["provider"], "Model": r["model"], "Calls": r["calls"],
                   "Input": r["input_tokens"], "Output": r["output_tokens"], "Cache read": r["cache_read_tokens"],
                   "Cache write": r["cache_write_tokens"], "Cost (USD)": round(r["cost_usd"], 4),
                   "Estimated rows": r["estimated_calls"]} for r in by_model])
    st.caption("“Estimated rows”: the provider reported no token counts, so they were estimated from text length.")
    st.subheader("Cost per day")
    days = {}
    for r in db.usage_by_day(start, end):
        days.setdefault(r["day"], {})[r["model"]] = r["cost_usd"]
    st.bar_chart([{"day": day} | models for day, models in days.items()], x="day", y_label="USD")


def _csv(rows, start, end):
    if not rows:
        return
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    st.download_button("Download usage log (CSV)", out.getvalue(), f"eva-usage-{start}-{end}.csv", "text/csv",
                       icon=":material/download:")


def _product_costs(conversations):
    """Cost per conversation, split by product (only when some chat has one): what each product's chats cost on average."""
    groups = {}
    for c in conversations:
        group = groups.setdefault(product_label(c.get("product")) or "no product", [0, 0.0])
        group[0] += 1
        group[1] += c["cost_usd"]
    if len(groups) > 1 or "no product" not in groups:
        st.markdown("**Cost by product** (the conversations above)")
        staff_grid.grid("audit.2", [{"Product": name, "Conversations": n, "Cost (USD)": round(cost, 4),
                       "Average per conversation (USD)": round(cost / n, 4)} for name, (n, cost) in sorted(groups.items())])


def _conversations(start, end):
    st.subheader("Conversations")
    conversations = db.admin_conversations(start, end)
    if not conversations:
        st.caption("No conversations in this period.")
        return
    staff_grid.grid("audit.3", [{"#": c["id"], "Title": c["title"], "Started (UTC)": c["created_at"],
                   "Ended (UTC)": c["ended_at"], "Language": c["language"], "Outcome": c["outcome"] or "open",
                   "Deleted by customer": c["deleted_at"] or "",
                   "IP": contact(c["client_ip"], redacted=not sees_contact()) or "",
                   "Browser": "hidden (editors only)" if not sees_contact() else browser(c["user_agent"]),
                   "Product": product_label(c.get("product")) or "", "Messages": c["messages"], "Models": c["models"],
                   "Knowledge tokens": c["knowledge_tokens"], "Tokens": c["tokens"], "Cost (USD)": round(c["cost_usd"], 4)} for c in conversations])
    _product_costs(conversations)
    st.caption("“Deleted by customer” is a soft delete: the chat is hidden from them but kept here. It is not "
               "erasure; use “Erasure request” below.")
    by_id = {c["id"]: c for c in conversations}
    chosen = st.selectbox("Open a conversation", list(by_id), index=None, placeholder="Choose a conversation",
                          format_func=lambda cid: f"#{cid} · {by_id[cid]['created_at']} · {by_id[cid]['title']}")
    if chosen:
        transcript(by_id[chosen], continuations=can("inbox:read"))


def _budget():
    """O3: today's and this month's spend against the global caps, and the recorded crossings."""
    st.subheader("Budget")
    state = limits.budget_state()
    for warning in limits.unset_budget_warnings():
        st.warning(warning, icon=":material/savings:")
    for p in state["periods"]:
        kind, _, when = p["period"].partition(":")  # "day:2026-12-08" / "month:2026-12"
        name = {"day": "Today", "month": "This month"}.get(kind, kind)
        label = f"{name} ({when}, UTC): {_money(p['spend'])} of {_money(p['cap'])} ({p['spend'] / p['cap']:.0%})"
        {"ok": st.caption, "alert": st.warning, "degraded": st.error}[p["level"]](label)
    if state["level"] == limits.DEGRADED:
        st.error("Degraded mode: no model answers. Customers get the static reply and a ticket is opened.")
    alerts = db.list_budget_alerts()
    if alerts:
        staff_grid.grid("audit.4", [{"When (UTC)": a["created_at"], "Period": a["period"], "Level": a["level"],
                       "Spend": round(a["spend_usd"], 4), "Cap": a["cap_usd"]} for a in alerts])


def _thinking(start, end):
    """O3 (e): does thinking bill as output? Compare output_tokens with the estimated visible output."""
    rows = db.thinking_billing_stats(start, end)
    if not rows:
        return
    st.subheader("Thinking tokens (measurement)")
    staff_grid.grid("audit.5", [{"Model": r["model"], "Thinking blocks": "yes" if r["with_thinking"] else "no", "Calls": r["calls"],
                   "Avg output tokens": round(r["avg_output"] or 0), "Avg visible (est.)": round(r["avg_visible_est"] or 0),
                   "Avg gap": round(r["avg_gap"] or 0),
                   "Avg thinking (reported)": None if r["avg_thinking_reported"] is None
                   else round(r["avg_thinking_reported"])} for r in rows])
    st.caption("A gap well above zero only on rows with thinking blocks means thinking is billed as output. "
               "Visible output is estimated at about 4 characters per token, so small gaps are noise.")


def _p(values, p95=False):
    """Median, or p95 (inclusive: never above the slowest call), of the non-NULL values; None if there are none."""
    values = [v for v in values if v is not None]
    if not values:
        return None
    if p95 and len(values) > 1:
        return round(statistics.quantiles(values, n=20, method="inclusive")[-1])
    return round(statistics.median(values))


ANSWERED = ("ok", "loop_guard")


def _turn_latency(rows):
    """{model: [(ttft_ms, total_ms) per answered turn]}: what the customer waited, across failed attempts and tool
    rounds. A turn belongs to the model of its last reply row and counts only if that row answered."""
    turns, out = {}, {}
    for r in rows:
        if r["purpose"] == "reply" and r["turn_id"]:
            turns.setdefault(r["turn_id"], []).append(r)
    for rs in turns.values():
        if rs[-1]["status"] not in ANSWERED:
            continue
        before, ttft = 0, None
        for r in rs:
            if r["ttft_ms"] is not None:
                ttft = before + r["ttft_ms"]
                break
            before += r["total_ms"] or 0
        out.setdefault(rs[-1]["model"], []).append((ttft, sum(r["total_ms"] or 0 for r in rs)))
    return out


def _health(rows):
    """O1/O2 trace columns per model: failures, retries, fallback turns, turn latency, cache reads."""
    if not rows:
        return
    st.subheader("Reliability")
    by_model, last, retries, first_reply, last_reply = {}, {}, set(), {}, {}
    for r in rows:  # id order: a retry follows an 'error' on the same (turn, model, purpose); a tool round follows 'ok'
        by_model.setdefault(r["model"], []).append(r)
        key = (r["turn_id"], r["model"], r["purpose"])
        if r["turn_id"] and last.get(key) == "error":
            retries.add(r["id"])
        last[key] = r["status"]
        if r["purpose"] == "reply" and r["turn_id"]:
            first_reply.setdefault(r["turn_id"], r)
            last_reply[r["turn_id"]] = r
    # chatbot.retry_turn starts a new turn; its reason begins "Manual retry" (pinned in test_resilience)
    manual = {r["id"] for r in first_reply.values() if (r["reason"] or "").startswith("Manual retry")}
    latency = _turn_latency(rows)
    # A fallback turn is one whose last reply row (as in _turn_latency) answered after an earlier model failed:
    # an escalated tool round that is followed by an error is not a takeover.
    fallback = [r["model"] for r in last_reply.values() if r["status"] in ANSWERED and r["escalated_from"]]
    table = []
    for model, rs in by_model.items():
        replies = [r for r in rs if r["purpose"] == "reply"]
        prompt = sum((r["input_tokens"] or 0) + (r["cache_read_tokens"] or 0) + (r["cache_write_tokens"] or 0)
                     for r in replies)
        count = lambda status: sum(r["status"] == status for r in rs)
        turns = latency.get(model, [])
        table.append({"Model": model, "Calls": len(rs), "Errors": count("error"), "Partial": count("partial"),
                      "Cancelled": count("cancelled"), "Loop guard": count("loop_guard"),
                      "Retries": sum(r["id"] in retries for r in rs),
                      "Manual retries": sum(r["id"] in manual for r in rs),
                      "Fallback turns": fallback.count(model),
                      "Answered turns": len(turns),
                      "Median TTFT ms (turn)": _p([t for t, _ in turns]),
                      "p95 turn ms": _p([total for _, total in turns], p95=True),
                      "Cache-read share": f"{sum(r['cache_read_tokens'] or 0 for r in replies) / prompt:.0%}"
                      if prompt else None})
    staff_grid.grid("audit.6", table)
    st.caption("Errors are failed provider calls; Cancelled means the customer left; Loop guard hit the tool-round "
               "cap. Retries follow an error on the same model in the same turn; Manual retries are the customer's "
               "retry button. Fallback turns: turns this model answered after an earlier model failed. Turn latency "
               "is per answered turn, across failed attempts and tool rounds, without the waits between retries; "
               "it counts under the model that answered. Cache share is replies only. Rows from before trace "
               "logging (O1) count as calls only.")


_budget()
today = datetime.now(timezone.utc).date()
picked = st.date_input("Period (UTC)", (today - timedelta(days=30), today), max_value=today)
if isinstance(picked, (tuple, list)) and len(picked) == 2:
    period = tuple(d.isoformat() for d in picked)
    _summary(*period)
    _thinking(*period)
    usage = db.usage_rows(*period)
    _health(usage)
    _csv(usage, *period)
    _conversations(*period)
else:
    st.caption("Pick a start and an end date.")


def _erasure():
    """S2 DSAR: find a customer's conversations, export them, then erase them for good (editors only)."""
    st.subheader("Erasure request (DSAR)")
    if not (can("audit:write") and can("inbox:write")):  # the contact search is an inbox route
        st.info("Read-only: only editors can export or erase a customer's data.")
        return
    st.caption("Finds conversations by number, or by the phone, plate or name on their tickets (chat text is stored "
               "redacted). Export first, then erase. Usage and tool-audit rows stay, without text.")
    by = st.radio("Find by", ["Conversation #", "Phone, plate or name"], horizontal=True)
    query = st.text_input("Conversation number" if by == "Conversation #" else "Phone, plate or name").strip()
    if not query:
        return
    if by == "Conversation #":
        ids = db.find_conversations(conversation_id=int(query)) if query.isdigit() else []
        customer_id = None
    else:
        ids = db.find_conversations(contact=query)
        # Verify all found conversations belong to the same customer (prevents cross-customer erasure)
        if ids:
            customers = db.verified_customer_ids(ids)
            if len(customers) > 1:
                st.error(f"Contact info found in {len(customers)} different customer accounts. Cannot proceed.")
                return
            customer_id = customers.pop() if customers else None
            ids = db.find_conversations(contact=query, customer_id=customer_id) if customer_id else ids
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
