"""staff_grid: which column states are worth saving, and when a save is needed."""
import staff_grid

SAVED = [{"colId": "key", "width": 200, "sort": "asc", "sortIndex": 0}, {"colId": "by", "hide": True}]


def test_only_the_layout_fields_are_kept_and_empty_ones_dropped():
    state = [{"colId": "key", "width": 200.4, "hide": False, "sort": "asc", "sortIndex": 0, "pinned": None, "flex": None},
             {"colId": "by", "width": 80, "hide": True, "sort": None, "sortIndex": None, "aggFunc": "x"}]
    assert staff_grid.normalise(state) == [{"colId": "key", "width": 200, "hide": False, "sort": "asc", "sortIndex": 0},
                                           {"colId": "by", "width": 80, "hide": True}]


def test_a_missing_or_garbled_state_is_no_layout():
    assert staff_grid.normalise(None) is None
    assert staff_grid.normalise("x") is None
    assert staff_grid.normalise([{"width": 3}]) is None


def test_a_save_is_needed_only_when_the_layout_changed():
    assert staff_grid.needs_save(SAVED, SAVED) is False
    assert staff_grid.needs_save([{"colId": "key", "width": 300}], SAVED) is True
    assert staff_grid.needs_save(None, SAVED) is False  # the grid reported nothing yet
    assert staff_grid.needs_save(SAVED, None) is False  # no baseline yet: the first report is the default, not a change


def test_the_baseline_is_the_first_layout_the_grid_reports_not_an_empty_first_run():
    first, later = [{"colId": "key", "width": 100}], [{"colId": "key", "width": 300}]
    assert staff_grid.pick_baseline(None, None, None) is None            # the grid has not reported yet
    assert staff_grid.pick_baseline(None, None, first) == first          # the first report becomes the baseline
    assert staff_grid.pick_baseline(None, first, later) == first         # a later change is compared with it
    assert staff_grid.pick_baseline(SAVED, first, later) == SAVED        # a saved layout always wins


def test_only_a_change_the_user_made_is_worth_saving():
    fit = {"type": "columnResized", "finished": True, "source": "sizeColumnsToFit"}  # the grid fitting itself on load
    assert staff_grid.is_user_change(fit) is False
    assert staff_grid.is_user_change({"type": "columnResized", "source": "flex"}) is False
    assert staff_grid.is_user_change({"type": "columnResized", "finished": True, "source": "uiColumnResized"}) is True
    assert staff_grid.is_user_change({"type": "columnMoved", "source": "uiColumnMoved"}) is True
    assert staff_grid.is_user_change({"type": "sortChanged", "source": "uiColumnSorted"}) is True
    assert staff_grid.is_user_change({"type": "sortChanged"}) is False  # no source: not known to be the person's click
    assert staff_grid.is_user_change({"type": "columnMoved", "source": "gridInitializing"}) is False  # applying a saved order
    assert staff_grid.is_user_change({"type": "columnMoved", "source": "api"}) is False
    assert staff_grid.is_user_change({"type": "columnResized", "finished": False, "source": "uiColumnResized"}) is False  # mid-drag
    assert staff_grid.is_user_change({"type": "selectionChanged"}) is False
    assert staff_grid.is_user_change(None) is False


def test_a_saved_layout_becomes_column_definitions_in_its_order():
    defs = [{"field": "Key"}, {"field": "English"}, {"field": "By"}, {"field": "New"}]
    layout = [{"colId": "By", "width": 90, "sort": "desc", "sortIndex": 0}, {"colId": "Gone", "width": 5},
              {"colId": "Key", "width": 300}, {"colId": "English", "hide": True}]
    out = staff_grid.apply_layout(defs, layout)
    assert [d["field"] for d in out] == ["By", "Key", "English", "New"]  # saved order; a new column goes last; a gone one is dropped
    by, key, english, new = out
    assert (by["width"], by["sort"], by["sortIndex"], by["suppressSizeToFit"]) == (90, "desc", 0, True)
    assert (key["width"], key["suppressSizeToFit"]) == (300, True)
    assert english["hide"] is True and "width" not in english
    assert new == {"field": "New"}
    assert defs[0] == {"field": "Key"}  # the input is not changed


def test_no_saved_layout_leaves_the_definitions_alone():
    defs = [{"field": "Key"}, {"field": "By"}]
    assert staff_grid.apply_layout(defs, None) == defs


def test_a_saved_layout_turns_off_the_automatic_fit_to_width():
    options = {"columnDefs": [{"field": "Key"}], "autoSizeStrategy": {"type": "fitGridWidth"}}
    assert "autoSizeStrategy" not in staff_grid.with_layout(options, [{"colId": "Key", "width": 300}])
    assert "autoSizeStrategy" in staff_grid.with_layout(options, None)  # the default look keeps its fit
    assert options["autoSizeStrategy"] == {"type": "fitGridWidth"}  # the input is not changed


# --- a table as the picker (2026-12-25) ------------------------------------------------------------------------------

def _click(key, field="request", value="x"):
    return {"type": "cellClicked", "value": value, "data": {"_key": key}, "colDef": {"field": field}}


def test_a_cell_click_names_the_row_and_only_the_button_column_is_an_action():
    keys = [7, 9]
    assert staff_grid.read_click(_click("9"), [], keys, "action") == (9, False)
    assert staff_grid.read_click(_click("9", "action", "Pick up"), [], keys, "action") == (9, True)
    empty = _click("9", "action")
    del empty["value"]  # the component drops empty values: a held chat has no button, the click only opens it
    assert staff_grid.read_click(empty, [], keys, "action") == (9, False)
    assert staff_grid.read_click(_click("9", "action", "Pick up"), [], keys, None) == (9, False)


def test_a_click_on_a_row_that_is_not_shown_or_another_event_opens_nothing():
    assert staff_grid.read_click(_click("8"), [], [7, 9], "action") == (None, False)
    assert staff_grid.read_click({"type": "cellClicked"}, [], [7], None) == (None, False)
    assert staff_grid.read_click({"type": "sortChanged", "data": {"_key": "7"}}, [], [7], None) == (None, False)
    assert staff_grid.read_click(None, [], [7], None) == (None, False)


def test_space_on_a_focused_row_opens_it_but_the_grids_own_selection_events_do_not():
    assert staff_grid.read_click({"type": "selectionChanged", "source": "spaceKey"}, ["9"], [7, 9], None) == (9, False)
    assert staff_grid.read_click({"type": "selectionChanged", "source": "spaceKey"}, [], [7, 9], None) == (None, False)
    assert staff_grid.read_click({"type": "selectionChanged", "source": "rowDataChanged"}, ["9"], [7, 9], None) == (None, False)


def test_the_open_row_stays_while_it_is_listed_and_falls_back_when_it_is_gone():
    assert staff_grid.still_open(9, [7, 9], first=True) == 9
    assert staff_grid.still_open(9, [7, 8], first=True) == 7
    assert staff_grid.still_open(9, [7, 8], first=False) is None
    assert staff_grid.still_open(None, [], first=True) is None


def test_the_highlight_belongs_to_the_record_not_to_its_position():
    rows = [{"request": "A"}, {"request": "B"}]
    before = staff_grid.marked(rows, [7, 9], 9)
    after = staff_grid.marked([{"request": "New"}, *rows], [5, 7, 9], 9)
    assert list(before["_open"]) == [False, True] and list(after["_open"]) == [False, False, True]
    assert list(after["_key"]) == ["5", "7", "9"]


def test_the_grids_tick_column_is_not_part_of_a_saved_layout():
    state = [{"colId": "ag-Grid-SelectionColumn", "width": 50}, {"colId": "#", "width": 80}]
    assert staff_grid.normalise(state) == [{"colId": "#", "width": 80}]


def test_a_tick_table_starts_afresh_when_any_row_changes():
    rows = [{"#": 1, "Status": "open"}]
    same = staff_grid.signature(rows, [1])
    assert same == staff_grid.signature([dict(rows[0])], [1])
    assert same != staff_grid.signature([{"#": 1, "Status": "acknowledged"}], [1])
    assert same != staff_grid.signature(rows + [{"#": 2, "Status": "open"}], [1, 2])


def test_a_short_table_gets_a_real_height_and_a_long_one_the_maximum():
    # No height at all left the frame at 0 pixels: tables of 10 rows or fewer were invisible (seen in a browser, 2026-12-25)
    assert staff_grid.table_height(3, 420) >= 33 + 3 * 29  # header + rows, as AG Grid draws them
    assert staff_grid.table_height(0, 420) >= 33 + 29  # room for "No Rows To Show"
    assert staff_grid.table_height(10, 420) < 420
    assert staff_grid.table_height(200, 420) == 420
