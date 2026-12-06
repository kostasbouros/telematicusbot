import pytest

import config
import db
from prompts import ensure_default_content


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    """Every test gets its own SQLite file; the real data/eva.db is never touched."""
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "eva.db"))
    # Known Claude models, Gemini and Ollama off: tests never depend on the developer's .env.
    monkeypatch.setattr(config, "FAST_MODEL", "claude-haiku-5-5")
    monkeypatch.setattr(config, "MODEL", "claude-sonnet-5-5")
    monkeypatch.setattr(config, "GEMINI_PAID_TIER_CONFIRMED", False)
    monkeypatch.setattr(config, "MODELS", config._with_lifecycle({
        "claude-haiku-5-5": config._model("anthropic", 1, (0.10, 0.50, 0.01), 1_000_000),
        "claude-sonnet-5-5": config._model("anthropic", 2, (2.0, 10.0, 0.10), 1_000_000),
        "gemini-test": config._model("gemini", 2, (0.30, 2.50, 0.075), 1_000_000, enabled=False),
        "ollama-test": config._model("ollama", 1, (0.0, 0.0, 0.0), 32768, enabled=False),
    }))
    db.init_db()
    ensure_default_content()
