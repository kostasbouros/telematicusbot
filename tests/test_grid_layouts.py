"""Per-user saved grid layouts (column widths, order, sort) for the staff grids."""
import pytest

import db

LAYOUT = [{"colId": "key", "width": 220, "sort": "asc", "sortIndex": 0},
          {"colId": "english", "width": 480}, {"colId": "by", "hide": True}]


def test_a_saved_layout_comes_back():
    db.save_grid_layout("Ana@Example.com", "translations.lines", LAYOUT)
    assert db.grid_layout("ana@example.com", "translations.lines") == LAYOUT


def test_no_layout_saved_is_none():
    assert db.grid_layout("ana@example.com", "translations.lines") is None


def test_saving_again_replaces_the_layout():
    db.save_grid_layout("ana@example.com", "g", LAYOUT)
    db.save_grid_layout("ana@example.com", "g", [{"colId": "key", "width": 90}])
    assert db.grid_layout("ana@example.com", "g") == [{"colId": "key", "width": 90}]


def test_layouts_are_per_person_and_per_grid():
    db.save_grid_layout("ana@example.com", "g", LAYOUT)
    assert db.grid_layout("bob@example.com", "g") is None
    assert db.grid_layout("ana@example.com", "other") is None


def test_reset_removes_only_that_layout():
    db.save_grid_layout("ana@example.com", "g", LAYOUT)
    db.save_grid_layout("ana@example.com", "h", LAYOUT)
    db.reset_grid_layout("ana@example.com", "g")
    assert db.grid_layout("ana@example.com", "g") is None
    assert db.grid_layout("ana@example.com", "h") == LAYOUT
    db.reset_grid_layout("ana@example.com", "g")  # nothing left: not an error


@pytest.mark.parametrize("layout", [
    "not a list", [{"width": 10}], [{"colId": "a", "width": "wide"}], [{"colId": "a", "sort": "sideways"}],
    [{"colId": "a", "hide": "yes"}], [{"colId": "a", "evil": 1}], [{"colId": "a"}] * 201,
    [{"colId": "x" * 100000}],
])
def test_a_malformed_or_oversize_layout_is_refused(layout):
    with pytest.raises(ValueError):
        db.save_grid_layout("ana@example.com", "g", layout)
    assert db.grid_layout("ana@example.com", "g") is None


@pytest.mark.parametrize("grid_id", ["", " ", "a b", "x" * 81, "drop;table"])
def test_a_bad_grid_id_is_refused(grid_id):
    with pytest.raises(ValueError):
        db.save_grid_layout("ana@example.com", grid_id, LAYOUT)
