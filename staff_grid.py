"""Staff tables with a saved layout (2026-12-17): each staff person's column widths, order, hidden columns and sort are
kept per grid and come back on the next visit; "Reset layout" returns to the default.

One helper, `grid(grid_id, rows)`, replaces st.dataframe on the staff pages. The layout lives in the database behind the
API (store.grid_layout / save_grid_layout / reset_grid_layout, identity from the signed-in session). It holds column ids
and numbers only, never cell text. Cell text is shown as plain text (AG Grid does not render HTML unless a cell renderer
asks for it, and none does).

A table can also be the picker of the page (2026-12-25): `pick` opens the clicked row, `take_action` reports a click on a
button cell, `tick` returns the ticked rows. The open row is known by its record key, never by the grid's own selection:
the grid numbers rows by position, so after a refresh its selection would sit on another record."""
import hashlib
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
        if col["colId"].startswith("ag-Grid-"):
            continue  # the grid's own tick-box column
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


OPEN_HINT = "Click a row to open it (or press Space on it)."
_SPACE_ONLY = {"mode": "singleRow", "checkboxes": False, "enableClickSelection": False}
_TICK_BOXES = {"mode": "multiRow", "checkboxes": True, "headerCheckbox": True, "enableClickSelection": False}


def read_click(event, selected, keys, action):
    """(record key, was the button clicked) for a grid event; (None, False) when it opens nothing. `selected` holds the
    `_key` of the rows the grid has selected: only the Space key selects. The browser's key counts only if that row is
    in `keys`."""
    if not isinstance(event, dict):
        return None, False
    if event.get("type") == "cellClicked":
        sent = (event.get("data") or {}).get("_key")
    elif event.get("type") == "selectionChanged" and event.get("source") == "spaceKey" and selected:
        sent = selected[0]
    else:
        return None, False
    key = {str(k): k for k in keys}.get(sent)
    button = (key is not None and action is not None and event["type"] == "cellClicked" and bool(event.get("value"))
              and (event.get("colDef") or {}).get("field") == action)
    return key, button


def still_open(key, keys, first):
    """The open record: the one already open while it is listed, else the first one (`first`) or none."""
    if key is not None and key in keys:
        return key
    return keys[0] if first and keys else None


def marked(rows, keys, opened):
    """The rows as sent to the browser, with two values no column shows: the record key and whether it is open."""
    import pandas as pd
    return pd.DataFrame(rows).assign(_key=[str(k) for k in keys], _open=[k == opened for k in keys])


def signature(rows, keys):
    """Changes whenever a row does; a tick table is keyed by it, so a tick can never move to another record."""
    return hashlib.sha256(repr((keys, rows)).encode()).hexdigest()[:16]


def ticked_keys(result):
    """The `_key` of every selected row, as the browser reported them."""
    chosen = result.selected_rows
    return [] if chosen is None else list(chosen["_key"])


def table_height(count, limit):
    """Pixels for a table of `count` rows, at most `limit`: header, rows and a sideways scrollbar. The grid's own auto
    height is not used: Streamlit keeps the frame at 0 pixels when the component is given no height."""
    return min(limit, 35 + 29 * max(count, 2) + 18)


def _css():
    accent = st.get_option("theme.primaryColor") or "#D7141C"
    return {".ag-row": {"cursor": "pointer"},
            ".ag-row.eva-open": {"background-color": "rgba(215, 20, 28, 0.12) !important", "font-weight": "600"},
            ".ag-row.ag-row-selected::before": {"background": "none !important"},  # Space's own selection: by position
            ".ag-cell.eva-button": {"background-color": f"{accent} !important", "color": "#FFFFFF !important",
                                    "font-weight": "600", "text-align": "center", "border-radius": "12px",
                                    "max-width": "84px", "height": "22px", "line-height": "20px", "top": "3px",
                                    "margin-left": "6px"}}


def grid(grid_id, rows, *, height=420):
    """Show `rows` (a list of dicts, already masked for this viewer) with this person's saved layout."""
    return _draw(grid_id, rows, height=height)


def choose(grid_id, keys, *, first=False):
    """The key of the record open in this table (see still_open), remembered for the session."""
    ss = st.session_state
    ss[f"gridpick:{grid_id}"] = opened = still_open(ss.get(f"gridpick:{grid_id}"), keys, first)
    return opened


def clickable(grid_id, rows, keys, *, action=None):
    """Draw a table whose rows open on click, the open one highlighted. `keys` = one record key per row; `action` = the
    column whose non-empty cells act as buttons. The callback only notes the click: callbacks run before
    require_staff(), so data calls belong in the page (take_action)."""
    ss = st.session_state

    def note(response):
        event = response.event_data
        key, button = read_click(event, ticked_keys(response), keys, action)
        if key is not None:
            ss[f"gridpick:{grid_id}"] = key
            ss[f"gridclick:{grid_id}"] = True
            if button:
                ss[f"gridact:{grid_id}"] = key

    options = {"rowSelection": _SPACE_ONLY, "rowClassRules": {"eva-open": "data._open"}}
    return _draw(grid_id, rows, sent=marked(rows, keys, ss.get(f"gridpick:{grid_id}")), extra=options, action=action,
                 events=["cellClicked", "selectionChanged"], callback=note, custom_css=_css())


def pick(grid_id, rows, keys, *, first=False, action=None):
    """Draw a clickable table and return the open record's key, or None."""
    opened = choose(grid_id, keys, first=first)
    clickable(grid_id, rows, keys, action=action)
    if opened is None and keys:
        st.caption(OPEN_HINT)
    return opened


def take_click(grid_id):
    """True once after a row was clicked: a table inside a fragment must then rerun the whole page."""
    return st.session_state.pop(f"gridclick:{grid_id}", False)


def take_action(grid_id):
    """The key of the row whose button was clicked, once. Call it before require_staff(): a click that meets an expired
    session must be dropped, not carried out after the next sign-in."""
    return st.session_state.pop(f"gridact:{grid_id}", None)


def tick(grid_id, rows, keys):
    """Draw a table with tick boxes and return the ticked records' keys. Any change of the rows clears the ticks."""
    result = _draw(grid_id, rows, sent=marked(rows, keys, None), extra={"rowSelection": _TICK_BOXES},
                   events=["selectionChanged"], version=signature(rows, keys))
    ticked = set(ticked_keys(result))
    return [k for k in keys if str(k) in ticked]


def _draw(grid_id, rows, *, height=420, sent=None, extra=None, action=None, events=(), version="", **component):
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
    builder.configure_grid_options(domLayout="normal", **(extra or {}))
    if action and rows:
        builder.configure_column(action, cellClassRules={"eva-button": "!!value"})
    options = builder.build()
    options = with_layout(options, saved)
    result = AgGrid(frame.copy() if sent is None else sent, gridOptions=options, height=table_height(len(rows), height),
                    update_on=[*LAYOUT_EVENTS, *events], show_toolbar=False,
                    key=f"grid:{grid_id}:{generation}" + (f":{version}" if version else ""), **component)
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
