"""Staff tables with a saved layout (2026-12-17): each staff person's column widths, order, hidden columns and sort are
kept per grid and come back on the next visit; "Reset layout" returns to the default.

One helper, `grid(grid_id, rows)`, replaces st.dataframe on the staff pages. The layout lives in the database behind the
API (store.grid_layout / save_grid_layout / reset_grid_layout, identity from the signed-in session). It holds column ids
and numbers only, never cell text. Cell text is shown as plain text (AG Grid does not render HTML unless a cell renderer
asks for it, and none does)."""
import logging

import streamlit as st

import staff
import store

log = logging.getLogger(__name__)
LAYOUT_EVENTS = [("columnResized", 600), "columnMoved", "columnVisible", "sortChanged"]
_KEEP = ("colId", "width", "hide", "sort", "sortIndex")


def normalise(state):
    """A column state as the API stores it: only colId, width (whole pixels), hide, sort and sortIndex, empty values
    dropped. None when it is not a usable list."""
    if not isinstance(state, list):
        return None
    out = []
    for col in state:
        if not isinstance(col, dict) or not isinstance(col.get("colId"), str):
            return None
        item = {k: col[k] for k in _KEEP if col.get(k) is not None}
        if "width" in item:
            item["width"] = int(round(item["width"]))
        out.append(item)
    return out


def needs_save(current, baseline):
    """True when the grid reports a layout that differs from the one we know (saved, or the first one seen)."""
    return current is not None and baseline is not None and current != baseline


USER_SOURCES = {"uiColumnResized", "uiColumnMoved", "uiColumnDragged", "uiColumnSorted", "columnMenu", "contextMenu",
                "toolPanelUi"}
LAYOUT_TYPES = {"columnResized", "columnMoved", "columnVisible", "sortChanged"}


def is_user_change(event):
    """True when the grid event is a layout change the person made. The grid also reports its own work (auto-fit when it
    loads, applying a saved order, API calls); saving those would store a default as if it were a choice. So only the
    sources of the person's own actions count, and a resize counts once the drag has ended."""
    if not isinstance(event, dict) or event.get("type") not in LAYOUT_TYPES or event.get("source") not in USER_SOURCES:
        return False
    return event.get("finished", True) is not False


def with_layout(options, layout):
    """Grid options with the saved layout in the column definitions. A saved layout also turns off the automatic fit to
    the grid width, which would otherwise resize the columns the person sized."""
    if not layout:
        return options
    out = dict(options, columnDefs=apply_layout(options["columnDefs"], layout))
    out.pop("autoSizeStrategy", None)
    return out


def apply_layout(column_defs, layout):
    """Column definitions with a saved layout built in: saved order (columns the layout does not know go last, ones it
    names that no longer exist are dropped), width, hidden and sort. The grid component applies `columns_state` only
    when it changes after the first draw, never on load, so the layout has to be in the definitions themselves."""
    if not layout:
        return column_defs
    by_id = {d["field"]: d for d in column_defs}
    ordered = []
    for col in layout:
        base = by_id.pop(col["colId"], None)
        if base is None:
            continue
        item = dict(base)
        if "width" in col:
            item["width"], item["suppressSizeToFit"] = col["width"], True  # keep the chosen width through auto-fit
        for key in ("hide", "sort", "sortIndex"):
            if key in col:
                item[key] = col[key]
        ordered.append(item)
    return ordered + [d for d in column_defs if d["field"] in by_id]


def pick_baseline(saved, seen, current):
    """The layout a change is measured against: the saved one, else the first one the grid reported this session
    (the default). The grid reports nothing on its first run, so an empty report must not become the baseline."""
    if saved is not None:
        return saved
    return seen if seen is not None else current


def _safe(call, *args):
    """A layout is a convenience: a failed load or save never breaks the page (log = exception class only)."""
    try:
        return call(*args)
    except Exception as exc:  # noqa: BLE001 - any failure here must leave the page working
        log.warning("grid layout %s failed: %s", call.__name__, type(exc).__name__)
        return None


def grid(grid_id, rows, *, height=420):
    """Show `rows` (a list of dicts, already masked for this viewer) with this person's saved layout."""
    from st_aggrid import AgGrid, GridOptionsBuilder  # imported here: the pages that never draw a grid do not pay for it
    import pandas as pd

    actor = staff.staff_email()
    ss = st.session_state
    generation = ss.get(f"gridgen:{grid_id}", 0)  # bumped by Reset so the browser drops its own column state too
    saved = _safe(store.grid_layout, actor, grid_id) if actor else None
    frame = pd.DataFrame(rows)
    ss.setdefault("staff_grid_frames", {})[grid_id] = frame  # what this run shows: AppTest cannot read a component
    builder = GridOptionsBuilder.from_dataframe(frame)  # one column definition per key of the rows
    builder.configure_default_column(sortable=True, resizable=True, filter=False)
    builder.configure_grid_options(domLayout="autoHeight" if len(rows) <= 10 else "normal")
    options = builder.build()
    options = with_layout(options, saved)
    result = AgGrid(frame.copy(), gridOptions=options, height=None if len(rows) <= 10 else height,
                    update_on=LAYOUT_EVENTS, key=f"grid:{grid_id}:{generation}", show_toolbar=False)
    current = normalise(result.columns_state)
    seen = ss.get(f"gridseen:{grid_id}")
    baseline = pick_baseline(saved, seen, current)
    if seen is None and saved is None and baseline is not None:
        ss[f"gridseen:{grid_id}"] = baseline  # remember the default the grid started with
    if actor and is_user_change(result.event_data) and needs_save(current, baseline):
        _safe(store.save_grid_layout, actor, grid_id, current)  # a failed save is retried on the next change
    if st.button("Reset layout", key=f"gridreset:{grid_id}", help="Back to the default columns, widths and sort."):
        _safe(store.reset_grid_layout, actor, grid_id)
        ss.pop(f"gridseen:{grid_id}", None)
        ss[f"gridgen:{grid_id}"] = generation + 1
        st.rerun()
    return result
