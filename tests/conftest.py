import pytest

import config
import db
from prompts import ensure_default_content


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    """Every test gets its own SQLite file; the real data/eva.db is never touched."""
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "eva.db"))
    db.init_db()
    ensure_default_content()
