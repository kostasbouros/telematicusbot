"""Staff page: export whole datasets (content, statistics, feedback, conversations and tickets) as CSV or Excel.

The window is entered in Athens time and converted to UTC for the query; every timestamp inside the file is UTC, as stored.
Editors only: tickets carry the customer's real phone, plate and name. Each export is recorded (who, what, window,
row counts, never the rows) in export_events by the API.
"""
from datetime import datetime, timedelta

import streamlit as st

import exporter
import store as db
from staff import friendly_error, require_staff, staff_email, staff_nav

st.title("Export data")
require_staff(read="audit:write")
staff_nav()

DATASETS = {
    "Content": "content",
    "Statistics (usage and cost)": "statistics",
    "Feedback and ratings": "feedback",
    "Conversations and tickets": "conversations",
}
FORMATS = {"Excel (.xlsx)": "xlsx", "CSV": "csv"}
RESULT = "export_result"


def _rows(count):
    return f"{count:,} row" + ("" if count == 1 else "s")


def _prepare(names, fmt, start, end):
    """Fetch, build and keep the file for the download button. Anything that refuses says so and keeps no file."""
    st.session_state.pop(RESULT, None)
    if not names:
        st.warning("Choose at least one dataset.")
        return
    try:
        utc_start, utc_end = exporter.window_to_utc(start, end)
        tables = db.export_datasets([DATASETS[n] for n in names], utc_start, utc_end, staff_email(), FORMATS[fmt])
        name, mime, data = exporter.build(exporter.finish(tables), FORMATS[fmt], start.strftime("%Y-%m-%d"),
                                          end.strftime("%Y-%m-%d"))
    except (ValueError, PermissionError, db.DBError) as exc:
        st.error(friendly_error(exc))
        return
    st.session_state[RESULT] = {"name": name, "mime": mime, "data": data,
                                "counts": {table: len(rows) for table, rows in tables.items()}}


now = datetime.now(exporter.ATHENS).replace(second=0, microsecond=0, tzinfo=None)
st.info("The file holds **real customer details** (phone, plate, name, visitor IP, chat text). Handle it as personal "
        "data. Each export is recorded with your name, the datasets, the window and the row counts.", icon=":material/lock:")
names = st.multiselect("Data to export", list(DATASETS), key="export_datasets",
                       help="Content: every revision saved in the window plus what is published now. Statistics: one row "
                            "per model call. Feedback: reply ratings, chat ratings, privacy requests. Conversations: "
                            "chats, messages, support tickets, tool calls, errors.")
from_date, from_time, to_date, to_time = st.columns(4)
start = datetime.combine(from_date.date_input("From (Athens time)", (now - timedelta(days=7)).date(),
                                              key="export_from_date"),
                         from_time.time_input("From time", now.replace(hour=0, minute=0).time(), key="export_from_time"))
end = datetime.combine(to_date.date_input("To (Athens time)", now.date(), key="export_to_date"),
                       to_time.time_input("To time", (now + timedelta(minutes=1)).time(), key="export_to_time"))
st.caption("Included from the first moment to just before the last. Times inside the file are UTC, as stored "
           "(Athens is UTC+2 in winter, UTC+3 in summer).")
fmt = st.radio("Format", list(FORMATS), key="export_format", horizontal=True,
               help="Excel: one workbook, one sheet per table. CSV: one file, or one zip of CSV files when several "
                    "tables are chosen.")

if st.button("Prepare export", type="primary"):
    _prepare(names, fmt, start, end)

result = st.session_state.get(RESULT)
if result:
    for table, count in result["counts"].items():
        st.caption(f"{table}: {_rows(count)}")
    st.download_button(f"Download {result['name']}", result["data"], result["name"], result["mime"],
                       on_click="ignore", icon=":material/download:")
