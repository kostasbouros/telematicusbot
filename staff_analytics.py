"""Admin page, Analytics tab: KPI cards with hover help and deltas, then trends per area (analytics.py)."""
from datetime import date, datetime, timedelta, timezone

import altair as alt
import streamlit as st

import analytics
import config

_PERIODS = {"Last 7 days": 7, "Last 30 days": 30, "Last 90 days": 90, "Custom": None}


def _today():
    """The UTC date, as the labels say (the server's local date can differ around midnight)."""
    return datetime.now(timezone.utc).date()


def _period():
    choice = st.segmented_control("Period", list(_PERIODS), default="Last 30 days", key="an_period",
                                  help="Days are UTC and include today. Every number is compared with the period "
                                       "of the same length just before it.")
    today = _today()
    if _PERIODS.get(choice):
        return today - timedelta(days=_PERIODS[choice] - 1), today
    picked = st.date_input("From – to", (today - timedelta(days=29), today), max_value=today, key="an_range")
    if len(picked) != 2:
        st.info("Pick an end date to see the numbers.", icon=":material/date_range:")
        st.stop()
    return picked


def _pct(metric):
    if metric["value"] is None:
        return "–"
    return f"{metric['value']:.0%}" + (" ·low n" if metric["low_n"] else "")


def _rate_help(text, metric):
    n = f"{metric['num']} of {metric['den']}"
    low = f" Fewer than {config.KPI_MIN_N} cases: too few to compare, so no change is shown." if metric["low_n"] else ""
    return f"{text} This period: {n}.{low}"


def _cards(now, before):
    k, p = now["kpi"], before["kpi"]
    cols = st.columns(4)
    cols[0].metric("Conversations", f"{now['chats']:,}", analytics.delta(now["chats"], before["chats"]),
                   help="Chats in which the customer wrote at least one message, customer-deleted ones included.",
                   border=True)
    cols[1].metric("Confirmed resolved", _pct(k["confirmed_resolved"]),
                   analytics.delta(k["confirmed_resolved"], p["confirmed_resolved"]), border=True,
                   help=_rate_help("Share of chats where the customer answered “yes, solved” at End chat.",
                                   k["confirmed_resolved"]))
    cols[2].metric("Handoff rate", _pct(k["handoff"]), analytics.delta(k["handoff"], p["handoff"]),
                   delta_color="inverse", border=True,
                   help=_rate_help("Share of chats handed to a person (button, request, escalation or ticket). "
                                   "Lower is better only if thumbs-down and repeat contact do not rise.", k["handoff"]))
    cost, prev = now["cost"]["per_chat"], before["cost"]["per_chat"]
    cols[3].metric("Cost per conversation", "–" if cost is None else f"${cost:,.4f}",
                   analytics.delta(cost, prev, money=True), delta_color="inverse", border=True,
                   help="Estimated model cost of the chats in this period divided by their number, at the prices "
                        "frozen when each call was made. Failed attempts are included.")


def _chart(data, mark, x, y, color=None, tooltip=(), height=240):
    if not data:
        st.caption("Nothing in this period yet.")
        return
    chart = getattr(alt.Chart(alt.Data(values=data)), mark)().encode(x=x, y=y, tooltip=list(tooltip))
    if color:
        chart = chart.encode(color=color)
    st.altair_chart(chart.properties(height=height), width="stretch")


def _volume(now):
    v = now["volume"]
    st.subheader("Volume & engagement", help="How many chats start, in which language, and when.")
    left, right = st.columns(2)
    with left:
        st.markdown("**Conversations per day**")
        rows = [{"day": r["day"], "language": lang, "chats": r[key]} for r in v["per_day"]
                for key, lang in (("el", "Greek"), ("en", "English"))]
        _chart(rows if now["chats"] else [], "mark_bar", "day:T", alt.Y("chats:Q", title="Chats"), "language:N",
               ("day:T", "language:N", "chats:Q"))
    with right:
        st.markdown("**Busiest hours (UTC)**")
        _chart(v["hours"] if now["chats"] else [], "mark_bar", alt.X("hour:O", title="Hour of day"),
               alt.Y("chats:Q", title="Chats"), tooltip=("hour:O", "chats:Q"))
    mpc = v["messages_per_chat"]
    st.metric("Customer messages per chat", "–" if mpc is None else f"{mpc:.1f}",
              help="Average number of messages the customer typed per chat. Very low can mean quick answers or "
                   "people giving up; compare with the outcome mix below.")


def _outcomes(now):
    k = now["kpi"]
    st.subheader("Outcomes", help="How chats ended. Confirmed and assumed resolutions are never added together.")
    cols = st.columns(4)
    for col, (key, label, text) in zip(cols, [
        ("not_solved", "Not solved", "Customer said the problem was not solved."),
        ("escalated", "Escalated", "Chat ended in an escalation to a person."),
        ("no_outcome", "No outcome", "Customer closed the tab without ending the chat."),
        ("thumbs_down", "Thumbs-down", "Share of rated chats with a thumbs-down on the chat or any reply."),
    ]):
        col.metric(label, _pct(k[key]), help=_rate_help(text, k[key]))
    left, right = st.columns(2)
    with left:
        st.markdown("**Outcome per day**")
        _chart(now["outcomes"], "mark_bar", "day:T", alt.Y("chats:Q", title="Chats"), "outcome:N",
               ("day:T", "outcome:N", "chats:Q"))
    with right:
        st.markdown("**Why chats were handed off**")
        _chart(now["handoff_by_cause"], "mark_bar", alt.X("chats:Q", title="Chats"), alt.Y("cause:N", sort="-x"),
               tooltip=("cause:N", "chats:Q", alt.Tooltip("share:Q", format=".0%")))


def _cost(now):
    c = now["cost"]
    st.subheader("Cost & models", help="Every model attempt, failed ones too, from the usage log.")
    cols = st.columns(4)
    cols[0].metric("Estimated cost", f"${c['total']:,.4f}", help="Sum of the cost frozen on each model call.")
    cols[1].metric("Model calls", f"{c['calls']:,}", help="Screens and replies, retries and failures included.")
    cols[2].metric("Error rate", _pct(c["errors"]),
                   help=_rate_help("Share of model calls that did not finish normally.", c["errors"]))
    cols[3].metric("Fallback calls", f"{c['fallbacks']:,}",
                   help="Calls made because another model failed first (the backup answered).")
    left, right = st.columns(2)
    with left:
        st.markdown("**Cost per day, by model**")
        _chart(c["per_day"], "mark_bar", "day:T", alt.Y("cost_usd:Q", title="USD"), "model:N",
               ("day:T", "model:N", alt.Tooltip("cost_usd:Q", format="$.4f")))
    with right:
        st.markdown("**Model mix (calls)**")
        _chart(c["models"], "mark_arc", alt.Theta("calls:Q"), alt.Color("model:N"), tooltip=("model:N", "calls:Q"))
    if c["reasons"]:
        st.markdown("**Why the router picked the model** (top 10)")
        st.dataframe(c["reasons"], hide_index=True, column_config={
            "reason": st.column_config.TextColumn("Routing reason", help="routing.explain text stored on each reply."),
            "replies": st.column_config.NumberColumn("Replies")})


def _content(now):
    c = now["content"]
    st.subheader("Content & tools", help="Which knowledge the replies cite, and what the model did with tools.")
    cols = st.columns(3)
    cols[0].metric("Replies without a source", _pct(c["no_source"]),
                   help=_rate_help("Checked replies that cited no knowledge item. These go to the review queue: "
                                   "a rising share can mean missing knowledge.", c["no_source"]))
    cols[1].metric("Tool calls", f"{sum(t['calls'] for t in c['tools']):,}",
                   help="Support requests and handoffs the model tried, whatever the outcome.")
    cols[2].metric("Chats with a ticket", f"{c['tickets']:,}", help="Chats where a support request was opened.")
    left, right = st.columns(2)
    with left:
        st.markdown("**Most-cited knowledge**")
        if c["top"]:
            st.dataframe(c["top"], hide_index=True, column_config={
                "item": st.column_config.TextColumn("Item"), "category": st.column_config.TextColumn("Category"),
                "revision": st.column_config.TextColumn("Version", help="Content revision id cited as [sources: r…]."),
                "citations": st.column_config.ProgressColumn("Citations", format="%d",
                                                             max_value=max(t["citations"] for t in c["top"]))})
        else:
            st.caption("No cited replies in this period yet.")
    with right:
        st.markdown("**Tool calls by outcome**")
        _chart(c["tools"], "mark_bar", alt.X("calls:Q", title="Calls"), alt.Y("tool:N"), "status:N",
               ("tool:N", "status:N", "calls:Q"))


def render():
    first, last = _period()
    now = analytics.overview(first, last)
    before = analytics.overview(*analytics.previous(first, last))
    st.caption(f"{first:%d %b %Y} – {last:%d %b %Y} (UTC), compared with the {(last - first).days + 1} days before. "
               "Hover the ⓘ next to any number for what it counts.")
    if not now["chats"]:
        st.info("No conversations in this period yet. Pick a longer period, or come back once customers have "
                "chatted.", icon=":material/insights:")
    _cards(now, before)
    _volume(now)
    _outcomes(now)
    _cost(now)
    _content(now)
