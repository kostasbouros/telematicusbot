"""The tables a staff page showed in its last run, as staff_grid.grid recorded them (AppTest cannot read the grid
component itself). Each item has `.value`, a DataFrame, like the st.dataframe elements these tests used to read."""
from types import SimpleNamespace


def grids(at):
    frames = at.session_state["staff_grid_frames"] if "staff_grid_frames" in at.session_state else {}
    return [SimpleNamespace(grid_id=grid_id, value=frame) for grid_id, frame in frames.items()]
