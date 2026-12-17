"""Product-scoped chat (MVP), step 3: the staff pages. Admin > Content tags items by product and makes starter-question
categories; the Overview shows each product's knowledge block; staff transcripts show a chat's product."""
from pathlib import Path

from tests.support.grids import grids
import pytest
from streamlit.testing.v1 import AppTest

import config
import db
from fakes import go_live

ADMIN = str(Path(__file__).parent.parent / "pages" / "admin.py")
AUDIT = str(Path(__file__).parent.parent / "pages" / "audit.py")


@pytest.fixture
def scoped(monkeypatch):
    monkeypatch.setattr(config, "PRODUCTS", ["tracker", "dashcam"])


def _admin(sign_in, role="editor"):
    sign_in("ana@example.com", role)
    at = AppTest.from_file(ADMIN).run(timeout=30)
    assert not at.exception
    return at


def _category_id(name):
    return next(c["id"] for c in db.list_categories() if c["name"] == name)


def test_an_editor_tags_an_item_with_a_product_and_back_to_shared(monkeypatch, sign_in, scoped):
    item = db.create_item(_category_id("Products"), "Tracker X1", "Battery backup: 8 hours.")
    go_live(item)
    at = _admin(sign_in)
    at.selectbox(key="admin_category").set_value(_category_id("Products")).run(timeout=30)
    product = next(s for s in at.multiselect if s.label == "Products")
    assert product.options == ["tracker", "dashcam"] and product.value == []  # none picked = shared
    product.set_value(["tracker"])
    next(b for b in at.button if b.label == "Save").click().run(timeout=30)
    assert not at.exception
    tagged = next(i for i in db.list_items(_category_id("Products")) if i["id"] == item)
    assert tagged["product"] == "tracker"
    assert item not in [c["item_id"] for c in db.product_snapshot("dashcam")[1]]  # at once, like archiving
    at.selectbox(key="admin_category").set_value(_category_id("Products")).run(timeout=30)
    next(s for s in at.multiselect if s.label == "Products").set_value([])
    next(b for b in at.button if b.label == "Save").click().run(timeout=30)
    assert next(i for i in db.list_items(_category_id("Products")) if i["id"] == item)["product"] is None


def test_an_editor_tags_an_item_with_several_products(monkeypatch, sign_in, scoped):
    item = db.create_item(_category_id("Products"), "Shared battery rules", "Both devices: 8 hours.")
    go_live(item)
    at = _admin(sign_in)
    at.selectbox(key="admin_category").set_value(_category_id("Products")).run(timeout=30)
    next(s for s in at.multiselect if s.label == "Products").set_value(["dashcam", "tracker"])
    next(b for b in at.button if b.label == "Save").click().run(timeout=30)
    assert not at.exception
    assert next(i for i in db.list_items(_category_id("Products")) if i["id"] == item)["product"] == "dashcam,tracker"
    for product in ("tracker", "dashcam"):
        assert item in [c["item_id"] for c in db.product_snapshot(product)[1]]


def test_an_item_tagged_with_a_removed_product_keeps_its_tag_visible(monkeypatch, sign_in, scoped):
    item = db.create_item(_category_id("Products"), "Old product", "Discontinued.")
    db.update_item(item, product="legacy")
    at = _admin(sign_in)
    at.selectbox(key="admin_category").set_value(_category_id("Products")).run(timeout=30)
    product = next(s for s in at.multiselect if s.label == "Products")
    assert product.value == ["legacy"] and "legacy (not in the product list)" in product.options


def test_a_starter_question_category_is_made_on_the_categories_tab(monkeypatch, sign_in):
    at = _admin(sign_in)
    next(t for t in at.text_input if t.label.startswith("New category")).set_value("Starter questions")
    next(r for r in at.radio if r.label == "Used for").set_value("starters")
    next(b for b in at.button if b.label == "Add category").click().run(timeout=30)
    assert not at.exception
    assert next(c for c in db.list_categories() if c["name"] == "Starter questions")["purpose"] == "starters"
    assert any("Used for: Starter questions" in c.value for c in at.caption)


def test_viewers_see_what_each_category_is_used_for(monkeypatch, sign_in):
    db.create_category("Starters", purpose="starters")
    at = _admin(sign_in, role="viewer")
    used_for = [df.value for df in grids(at) if "Used for" in df.value.columns]
    assert used_for and "Starter questions" in list(used_for[0]["Used for"])


def test_the_overview_shows_each_products_knowledge_block_and_warns_per_product(monkeypatch, sign_in, scoped):
    bulk = db.create_item(_category_id("FAQ"), "Dashcam manual", "lorem ipsum " * 40_000)
    db.update_item(bulk, product="dashcam")
    go_live(bulk)
    monkeypatch.setattr(config, "KNOWLEDGE_WARN_TOKENS", 100_000)  # the shared defaults alone are ~51k
    at = _admin(sign_in)
    sizes = next(df.value for df in grids(at) if "Knowledge block (tokens)" in df.value.columns)
    by_product = dict(zip(sizes["Product"], sizes["Knowledge block (tokens)"]))
    assert set(by_product) == {"tracker", "dashcam", "not sure (shared only)"}
    assert by_product["dashcam"] > by_product["tracker"] == by_product["not sure (shared only)"]
    assert any("Product “dashcam”" in w.value for w in at.warning)
    assert not any("Product “tracker”" in w.value for w in at.warning)


def test_scoping_off_shows_no_product_controls(monkeypatch, sign_in):
    at = _admin(sign_in)
    assert not any("Knowledge block (tokens)" in df.value.columns for df in grids(at))


def _render_transcript(conversation_id):
    import store
    import staff
    staff.transcript(store.get_conversation(conversation_id))


@pytest.mark.parametrize("product, shown", [("tracker", "Product: tracker"),
                                            ("unsure", "Product: not sure (shared content only)"), (None, None)])
def test_a_staff_transcript_names_the_chats_product(monkeypatch, sign_in, scoped, product, shown):
    sign_in("ana@example.com", "viewer")  # not personal data: every staff role sees it
    cid = db.create_conversation("t", product=product)
    db.append_messages(cid, [{"role": "user", "content": "hi"}])
    at = AppTest.from_function(_render_transcript, args=(cid,)).run(timeout=30)
    assert not at.exception
    captions = [c.value for c in at.caption if c.value.startswith("Product:")]
    assert captions == ([shown] if shown else [])


def test_a_staff_transcript_links_a_switched_chat_in_both_directions(monkeypatch, sign_in, scoped):
    sign_in("ana@example.com", "viewer")
    old = db.create_conversation("old", product="tracker")
    new = db.create_conversation("new", product="dashcam", continued_from=old)
    for cid in (old, new):
        db.append_messages(cid, [{"role": "user", "content": "hi"}])
    links = lambda cid: [c.value for c in AppTest.from_function(_render_transcript, args=(cid,)).run(timeout=30).caption
                         if "Continued" in c.value]
    assert links(old) == [f"Continued in chat #{new} (dashcam)"]
    assert links(new) == [f"Continued from chat #{old}"]
    assert links(db.create_conversation("plain")) == []
