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
    result = AgGrid(frame, gridOptions=options, height=None if len(rows) <= 10 else height, columns_state=saved,
                    update_on=LAYOUT_EVENTS, key=f"grid:{grid_id}:{generation}", show_toolbar=False)
    current = normalise(result.columns_state)
    baseline = saved if saved is not None else ss.setdefault(f"gridseen:{grid_id}", current)
    if actor and needs_save(current, baseline):
        if _safe(store.save_grid_layout, actor, grid_id, current) is None:
            pass  # a failed save is retried on the next change; the page keeps working
        ss[f"gridseen:{grid_id}"] = current
    if st.button("Reset layout", key=f"gridreset:{grid_id}", help="Back to the default columns, widths and sort."):
        _safe(store.reset_grid_layout, actor, grid_id)
        ss.pop(f"gridseen:{grid_id}", None)
        ss[f"gridgen:{grid_id}"] = generation + 1
        st.rerun()
    return result
