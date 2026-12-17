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
