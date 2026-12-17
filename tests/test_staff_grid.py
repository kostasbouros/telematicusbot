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
