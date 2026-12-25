"""Admin page, Errors section: critical and functional failures (errorlog.py). Informational events are never stored.

A row has a severity, a source, a fixed code, class names and ids: never message text, an exception message or a
traceback. Every staff role can read the list; editors acknowledge an error with a note (final, append-only). Rows are
deleted with the conversations after RETENTION_DAYS. Times are UTC.
"""
from datetime import datetime, timedelta, timezone

import streamlit as st

import config
import store as db
import staff_grid
from staff import friendly_error

_PERIODS = {"Today (UTC)": 1, "Last 7 days": 7, "Last 30 days": 30, "Last 90 days": 90}
_SEVERITY = {"critical": ":material/error: critical", "functional": ":material/warning: functional"}
_SOURCES = {"chat": "Chat app", "api": "Data API", "model": "Model replies", "tool": "Tools", "mail": "Handoff email",
            "data": "Data layer"}
LIMIT = 500


def _filters():
    """The period (UTC days, today included) and the three filters."""
    first, second, third, fourth = st.columns(4)
    days = _PERIODS[first.selectbox("Period", list(_PERIODS), index=1, key="err_period",
                                    help="Whole UTC days, today included. The Last 24 hours card ignores this.")]
    severity = second.selectbox("Severity", [None, *_SEVERITY], format_func=lambda v: "All" if v is None else v,
                                key="err_severity")
    source = third.selectbox("Source", [None, *_SOURCES], format_func=lambda v: "All" if v is None else _SOURCES[v],
                             key="err_source")
    status = fourth.selectbox("Status", ["open", "acknowledged", None], key="err_status",
                              format_func=lambda v: "Open and acknowledged" if v is None else v.capitalize())
    today = datetime.now(timezone.utc).date()
    return (today - timedelta(days=days - 1)).isoformat(), today.isoformat(), severity, source, status


def _utc(value):
    """A stored time as an aware UTC datetime, whichever backend wrote it: '2026-12-16 18:42:12.123' (SQLite) or
    '2026-12-16T18:42:12.123+00:00' (PostgreSQL through the API)."""
    when = datetime.fromisoformat(str(value).replace(" ", "T", 1))
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def recent_count(rows, now, hours=24):
    """How many rows were created in the `hours` before `now` (compared as times, not as text)."""
    cutoff = now - timedelta(hours=hours)
    return sum(_utc(r["created_at"]) >= cutoff for r in rows)


def _cards(start, end):
    """Open counts over the period whatever the other filters say, so the cards do not move when a filter does. The
    24-hour card is its own window: it does not depend on the period either."""
    rows = db.list_errors(start, end, limit=1000)
    open_rows = [r for r in rows if not r["acknowledged_at"]]
    now = datetime.now(timezone.utc)
    recent = db.list_errors((now - timedelta(days=1)).date().isoformat(), now.date().isoformat(), limit=1000)
    one, two, three = st.columns(3)
    one.metric("Open critical", sum(r["severity"] == "critical" for r in open_rows),
               help="Service-level failures nobody has acknowledged yet: an unhandled API error, a start-up failure.")
    two.metric("Open functional", sum(r["severity"] == "functional" for r in open_rows),
               help="A feature failed for someone: a reply, a tool call, a handoff email.")
    three.metric("Last 24 hours", recent_count(recent, now),
                 help="Every error recorded in the last 24 hours, acknowledged or not, whatever the period.")


def _table(rows, is_editor):
    """The errors; an editor ticks rows. Returns the ticked ones that are still open."""
    table = [{"#": r["id"], "When (UTC)": str(r["created_at"])[:19], "Severity": r["severity"],
                   "Source": _SOURCES.get(r["source"], r["source"]), "Code": r["code"], "Class": r["error_class"] or "",
                   "Conversation": r["conversation_id"], "Request id": r["request_id"] or "",
                   "Status": "acknowledged" if r["acknowledged_at"] else "open",
                   "Acknowledged by": r["acknowledged_by"] or "", "Note": r["ack_note"] or ""} for r in rows]
    ticked = staff_grid.tick("errors.1", table, [r["id"] for r in rows]) if is_editor else []
    if not is_editor:
        staff_grid.grid("errors.1", table)
    if len(rows) >= LIMIT:
        st.caption(f"Showing the newest {LIMIT}. Narrow the period or the filters to see older ones.")
    return [r["id"] for r in rows if r["id"] in ticked and not r["acknowledged_at"]]


def _acknowledge(chosen, actor):
    """Editors only. The note is staff's own words about what was done."""
    st.caption("Selected: " + ", ".join(f"#{i}" for i in chosen) if chosen else "Tick the open errors to acknowledge.")
    with st.form("err_ack", clear_on_submit=True):
        note = st.text_input("Note (what you did or found; no customer details)", max_chars=500, key="err_ack_note")
        if st.form_submit_button("Acknowledge selected", disabled=not chosen, icon=":material/check:") and chosen:
            try:
                done = sum(db.acknowledge_error(i, actor, note) for i in chosen)
            except Exception as exc:  # noqa: BLE001  shown as a sentence, never the raw error
                st.error(friendly_error(exc))
            else:
                st.success(f"Acknowledged {done} error(s).")
                st.rerun()


def render(is_editor, actor):
    start, end, severity, source, status = _filters()
    _cards(start, end)
    rows = db.list_errors(start, end, severity, source, status, LIMIT)
    chosen = []
    if not rows:
        st.info("No errors match. Only critical and functional failures are recorded here, never informational "
                "events.", icon=":material/check_circle:")
    else:
        chosen = _table(rows, is_editor)
    if is_editor:
        if any(not r["acknowledged_at"] for r in rows):
            _acknowledge(chosen, actor)
    else:
        st.caption("Read-only access: editors can acknowledge errors.")
    st.caption(f"Each row holds a code and class names only: no customer text, no exception message, no traceback. "
               f"Rows are deleted after {config.RETENTION_DAYS} days.")
