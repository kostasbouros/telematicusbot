"""The tables a staff page showed in its last run, as staff_grid.grid recorded them (AppTest cannot read the grid
component itself). Each item has `.value`, a DataFrame, like the st.dataframe elements these tests used to read."""
from types import SimpleNamespace


def grids(at):
    frames = at.session_state["staff_grid_frames"] if "staff_grid_frames" in at.session_state else {}
    return [SimpleNamespace(grid_id=grid_id, value=frame) for grid_id, frame in frames.items()]


def pick(at, grid_id, key):
    """Open the row of record `key`, as a click on it would (AppTest cannot click inside the grid component)."""
    at.session_state[f"gridpick:{grid_id}"] = key
    return at


def click_button(at, grid_id, key):
    """Click the row's button cell: opens the row and leaves the action for the page."""
    at.session_state[f"gridact:{grid_id}"] = key
    return pick(at, grid_id, key)


def tick(monkeypatch, *keys):
    """Every tick table reports these records as ticked."""
    import staff_grid
    monkeypatch.setattr(staff_grid, "ticked_keys", lambda result: [str(k) for k in keys])
