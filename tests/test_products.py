"""Product-scoped chat (MVP), step 1: migration 31 and the db functions under it (product_snapshot, starter_questions,
product on items, category purpose, product and continued_from on conversations). Runs on both backends; the API
route behaviour is in tests/test_contract_via_api.py (the golden cases) and below."""
import pytest

import db
from tests.support import raw, synth


def _approved(category, title, body, product=None, language="both"):
    item = db.create_item(category, title, body, actor=synth.EDITOR)
    db.update_item(item, product=product, language=language)
    revision = db.list_revisions(item)[0]["id"]
    db.move_revision(revision, "submit")
    db.approve_revision(revision, synth.REVIEWER)
    return item, revision


def _titles(snapshot):
    return [row["title"] for row in snapshot[1]]


def test_each_product_gets_the_shared_items_plus_its_own_and_unsure_gets_the_shared_ones():
    faq = db.create_category("Products FAQ")
    _approved(faq, "Shared", "For everyone.")
    _approved(faq, "Tracker", "Tracker only.", product="tracker")
    _approved(faq, "Camera", "Camera only.", product="dashcam")
    db.publish(synth.REVIEWER, "products")
    mine = lambda snap: [t for t in _titles(snap) if t in ("Shared", "Tracker", "Camera")]
    assert mine(db.product_snapshot("tracker")) == ["Shared", "Tracker"]
    assert mine(db.product_snapshot("dashcam")) == ["Shared", "Camera"]
    assert mine(db.product_snapshot(db.PRODUCT_UNSURE)) == mine(db.product_snapshot(None)) == ["Shared"]
    assert mine(db.published_snapshot()) == ["Shared", "Tracker", "Camera"]  # scoping off: every product, as before
    assert db.product_snapshot("tracker")[0] == db.published_snapshot()[0]  # same publication pointer


def test_starter_questions_never_reach_a_seed_and_follow_product_language_and_limit():
    starters = db.create_category("Starters", purpose="starters")
    for n in range(3):
        _approved(starters, f"Shared {n}", f"Shared question {n}?")
    _approved(starters, "Greek", "Ερώτηση;", product="tracker", language="el")
    _approved(starters, "English", "Question?", product="tracker", language="en")
    _approved(starters, "Late", "Fifth question?", product="tracker")
    db.publish(synth.REVIEWER, "starters")
    assert not {"Shared 0", "Greek", "Late"} & set(_titles(db.published_snapshot()) + _titles(db.product_snapshot("tracker")))
    texts = lambda rows: [r["text"] for r in rows]
    assert texts(db.starter_questions("tracker", "el")) == [
        "Shared question 0?", "Shared question 1?", "Shared question 2?", "Ερώτηση;"]  # at most STARTER_LIMIT
    assert texts(db.starter_questions("tracker", "en"))[-1] == "Question?"
    assert texts(db.starter_questions(None, "en")) == texts(db.starter_questions(db.PRODUCT_UNSURE, "en")) == [
        "Shared question 0?", "Shared question 1?", "Shared question 2?"]
    assert all(set(r) == {"revision_id", "text"} for r in db.starter_questions("tracker", "el"))


def test_a_draft_or_unpublished_starter_question_is_not_shown():
    starters = db.create_category("Starters", purpose="starters")
    db.create_item(starters, "Draft", "Not approved?", actor=synth.EDITOR)
    _approved(starters, "Approved later", "Not published yet?")
    assert db.starter_questions(None, "el") == []


def test_item_product_is_set_cleared_and_validated_and_category_purpose_is_checked():
    category = db.create_category("Tagging")
    item = db.create_item(category, "Item", "Body.", actor=synth.EDITOR)
    db.update_item(item, product="tracker")
    assert db.list_items(category)[0]["product"] == "tracker"
    db.update_item(item, title="Renamed")  # product=None leaves it alone
    assert db.list_items(category)[0]["product"] == "tracker"
    db.update_item(item, product="")
    assert db.list_items(category)[0]["product"] is None
    for bad in ("Tracker", "-x", "x-", "a b", "x" * 41):
        with pytest.raises(ValueError, match="product id"):
            db.update_item(item, product=bad)
    with pytest.raises(ValueError, match="knowledge or starter questions"):
        db.create_category("Other", purpose="other")
    assert {c["name"]: c["purpose"] for c in db.list_categories()}["Tagging"] == "knowledge"


def test_a_conversation_keeps_its_product_and_a_moved_one_points_back():
    first = db.create_conversation("first", product="tracker")
    moved = db.create_conversation("moved", product="dashcam", continued_from=first)
    assert db.get_conversation(first)["product"] == "tracker"
    assert db.get_conversation(moved)["continued_from"] == first
    assert db.get_conversation(db.create_conversation("off"))["product"] is None


def test_purging_the_older_chat_keeps_the_moved_one_and_clears_its_link():
    first = db.create_conversation("first", product="tracker")
    moved = db.create_conversation("moved", product="dashcam", continued_from=first)
    with raw.connect() as conn:
        conn.execute("UPDATE conversations SET created_at = ? WHERE id = ?", (raw.ago(days=400), first))
    assert db.purge_older_than(365) == 1
    assert db.get_conversation(first) is None
    assert db.get_conversation(moved)["continued_from"] is None


def test_a_lesson_product_is_fixed_once_approved():
    lesson = db.propose_lesson("Say hello.", synth.EDITOR, 3)
    with raw.connect() as conn:
        conn.execute("UPDATE lessons SET product = ? WHERE id = ?", ("tracker", lesson))  # proposed: may change
        conn.execute("UPDATE lessons SET status = 'approved' WHERE id = ?", (lesson,))
    with pytest.raises(db.DBError, match="the product is fixed once approved"):
        with raw.connect() as conn:
            conn.execute("UPDATE lessons SET product = ? WHERE id = ?", ("dashcam", lesson))


@pytest.mark.usefixtures("on_sqlite")  # SQLite's migration history: Postgres's upgrade is in tests/test_pg_migrations.py
def test_a_database_at_30_upgrades_with_its_data_shared_and_its_seed_unchanged(tmp_path, monkeypatch):
    import config
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "v30.db"))
    with db.connect() as conn:
        for migration in db.MIGRATIONS[:30]:
            conn.executescript(migration)
    with db.connect(write=True) as conn:
        conn.execute("INSERT INTO conversations (title) VALUES ('old')")
        conn.execute("INSERT INTO content_categories (name, position) VALUES ('Old', 1)")
        conn.execute("INSERT INTO content_items (category_id, title, position) VALUES (1, 'Old item', 1)")
        conn.execute("INSERT INTO lessons (text, status, owner, token_estimate) VALUES ('l', 'active', 'a@b.c', 1)")
    db.init_db()
    assert db.schema_version() == 33
    assert db.get_conversation(1)["product"] is None and db.get_conversation(1)["continued_from"] is None
    assert db.list_categories()[0]["purpose"] == "knowledge"
    with db.connect() as conn:
        assert conn.execute("SELECT product FROM content_items").fetchone()[0] is None
        assert conn.execute("SELECT product FROM lessons").fetchone()[0] is None


def test_an_item_can_belong_to_several_products_and_ids_never_match_by_prefix_or_wildcard():
    faq = db.create_category("Shared by two")
    _approved(faq, "Both", "Tracker and camera.", product=["dashcam", "tracker", "tracker"])  # sorted, de-duplicated
    _approved(faq, "Long", "Tracker pro only.", product="tracker-pro")
    _approved(faq, "Other", "Fleet only.", product="fleet")
    assert db.list_items(faq)[0]["product"] == "dashcam,tracker"
    db.publish(synth.REVIEWER, "multi")
    mine = lambda snap: [t for t in _titles(snap) if t in ("Both", "Long", "Other")]
    assert mine(db.product_snapshot("tracker")) == ["Both"]  # "tracker" must not match "tracker-pro"
    assert mine(db.product_snapshot("dashcam")) == ["Both"]
    assert mine(db.product_snapshot("tracker-pro")) == ["Long"]
    assert mine(db.product_snapshot("fleet")) == ["Other"]
    assert mine(db.product_snapshot(db.PRODUCT_UNSURE)) == []
    for wildcard in ("%", "_", "tr%", "a,b"):
        with pytest.raises(ValueError, match="product id"):
            db.product_snapshot(wildcard)
    item = db.list_items(faq)[0]["id"]
    for bad in (["tracker", "Bad"], "tracker,,x y", ["c", "%"]):
        with pytest.raises(ValueError, match="product id"):
            db.update_item(item, product=bad)
    db.update_item(item, product=[])  # an empty list = shared again
    assert db.list_items(faq)[0]["product"] is None


def test_a_starter_question_can_belong_to_several_products():
    starters = db.create_category("Starters for two", purpose="starters")
    _approved(starters, "Q", "How long does the battery last?", product="dashcam,tracker")
    db.publish(synth.REVIEWER, "starters")
    for product in ("tracker", "dashcam"):
        assert [q["text"] for q in db.starter_questions(product, "en")] == ["How long does the battery last?"]
    assert db.starter_questions("fleet", "en") == []
