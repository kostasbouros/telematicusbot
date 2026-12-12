"""PostgreSQL prompt 5c: regression tests for the owner decisions taken while porting (2026-12-12). Each runs on both
backends (EVA_TEST_BACKEND) and must give the same answer on each."""
import prompts
from prompts import ensure_default_content

import db


def test_import_content_into_a_database_with_content_does_nothing():
    """DESIGN 7 row 25: a second first-start import (another process won the K_SEED lock) is a no-op, not an error."""
    before = db.list_categories()
    db.import_content([("Extra", [("One", "Body one.")])])
    assert db.list_categories() == before


def test_a_new_default_item_is_approved_but_live_only_after_a_publish(monkeypatch):
    """K1 on this backend: the backfill of a new default item does not reach customers until staff publish."""
    category, items = prompts.DEFAULT_CONTENT[0]
    monkeypatch.setattr(prompts, "DEFAULT_CONTENT",
                        [(category, items + [("Brand new default", items[0][1])])] + prompts.DEFAULT_CONTENT[1:])
    ensure_default_content()
    assert "Brand new default" not in {c["title"] for c in db.current_content()}
    db.publish("ops@example.com", "new default item")
    assert "Brand new default" in {c["title"] for c in db.current_content()}
