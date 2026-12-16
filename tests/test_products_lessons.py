"""Product-scoped chat (MVP), step 4: lessons per product. A product chat freezes the shared lessons plus its own
product's; "I'm not sure" gets the shared ones; the caps are checked on what one chat would receive; the product is
chosen at proposal time and fixed after approval."""
import pytest

import config
import db
import lesson_policy
import products
from chatbot import ChatBot
from fakes import FakeClient, session
from tests.support import synth

NOW = "2050-01-01 00:00:00"


def _active(text, product=None, tokens=5):
    lid = db.propose_lesson(text, synth.EDITOR, tokens, product=product)
    db.link_lesson_case(lid, f"case-{lid}")
    db.approve_lesson(lid, synth.REVIEWER)
    db.activate_lesson(lid, synth.REVIEWER, now=NOW)
    return lid


def _texts(rows):
    return [r["text"] for r in rows]


def test_a_product_chat_gets_the_shared_lessons_plus_its_own():
    _active("Shared.")
    _active("For A.", "product-a")
    _active("For B.", "product-b")
    assert _texts(db.product_lessons("product-a", now="2050-02-01 00:00:00")) == ["Shared.", "For A."]
    assert _texts(db.product_lessons("product-b", now="2050-02-01 00:00:00")) == ["Shared.", "For B."]
    for shared_only in (db.PRODUCT_UNSURE, None):
        assert _texts(db.product_lessons(shared_only, now="2050-02-01 00:00:00")) == ["Shared."]
    assert len(db.active_lessons(now="2050-02-01 00:00:00")) == 3  # scoping off: every lesson, as before
    assert db.product_lessons("product-a", now="2051-01-01 00:00:00") == []  # expired


def test_a_bad_product_id_is_refused_by_propose_and_by_the_query():
    with pytest.raises(ValueError, match="lowercase"):
        db.propose_lesson("x", synth.EDITOR, 1, product="Not A Product")
    with pytest.raises(ValueError, match="lowercase"):
        db.product_lessons("DROP TABLE")


def test_the_cap_is_per_product_view_not_the_grand_total(monkeypatch):
    monkeypatch.setattr(config, "LESSON_MAX_ACTIVE", 2)
    _active("A one.", "product-a")
    _active("A two.", "product-a")
    _active("B one.", "product-b")  # 3 active in all, but no chat receives more than 2
    with pytest.raises(ValueError, match="At most 2 active lessons"):
        _active("A three.", "product-a")
    with pytest.raises(ValueError, match="At most 2 active lessons"):
        _active("Shared would push A over.", None)  # a shared lesson reaches every product's chats


def test_the_token_cap_is_per_product_view_too(monkeypatch):
    monkeypatch.setattr(config, "LESSON_MAX_TOKENS", 10)
    _active("A.", "product-a", tokens=6)
    _active("B.", "product-b", tokens=6)  # fine: the A and B chats never see each other's
    with pytest.raises(ValueError, match="exceed 10 tokens"):
        _active("A more.", "product-a", tokens=6)


def test_without_product_tags_the_caps_are_the_old_plain_totals(monkeypatch):
    monkeypatch.setattr(config, "LESSON_MAX_ACTIVE", 2)
    _active("One.")
    _active("Two.")
    with pytest.raises(ValueError, match="At most 2 active lessons: retire one to add one."):
        _active("Three.")


def test_the_chat_freezes_the_lessons_of_its_product(monkeypatch):
    monkeypatch.setattr(config, "PRODUCTS", ["product-a", "product-b"])
    first, second = _active("Shared."), _active("For A.", "product-a")
    _active("For B.", "product-b")
    ss = session()
    bot = ChatBot(ss, FakeClient())
    bot.new_conversation("product-a")
    assert ss.lesson_ids == [first, second]
    bot.new_conversation(products.UNSURE)
    assert ss.lesson_ids == [first]
    bot.new_conversation(None)  # not picked yet: all lessons, like scoping off
    assert len(ss.lesson_ids) == 3


def test_lesson_policy_passes_the_product_through_and_the_lessons_list_shows_it():
    lid = lesson_policy.propose("Say the product name first.", synth.EDITOR, product="product-a")
    assert [x["product"] for x in db.list_lessons() if x["id"] == lid] == ["product-a"]
    other = lesson_policy.propose("Greet the customer warmly.", synth.EDITOR)
    assert [x["product"] for x in db.list_lessons() if x["id"] == other] == [None]


# --- the Feedback page: "Lesson applies to" ---------------------------------------------------------------------------

from pathlib import Path  # noqa: E402

from streamlit.testing.v1 import AppTest  # noqa: E402

from fakes import message, text  # noqa: E402

FEEDBACK = str(Path(__file__).parent.parent / "pages" / "feedback.py")


def _feedback_for(product):
    ss = session()
    bot = ChatBot(ss, FakeClient(message(text("a"))))
    bot.new_conversation(product)
    bot.process_user_input("q")
    db.save_feedback(bot.last_message_id, ss.conversation_id, "My alerts stopped showing", "a",
                     config.FAST_MODEL, -1, "")
    return db.list_feedback("new")[0]["id"]


def _page(sign_in, item):
    sign_in("ana@example.com", "editor")
    at = AppTest.from_file(FEEDBACK).run(timeout=30)
    assert not at.exception
    return at, [s for s in at.selectbox if s.key == f"lesson_product_{item}"]


def test_the_feedback_page_offers_the_chats_product_by_default_and_all_products(monkeypatch, sign_in):
    monkeypatch.setattr(config, "PRODUCTS", ["product-a", "product-b"])
    item = _feedback_for("product-b")
    at, boxes = _page(sign_in, item)
    assert len(boxes) == 1 and boxes[0].value == "product-b" and boxes[0].options == ["All products", "product-a", "product-b"]
    at.text_area(key=f"lesson_{item}").set_value("Say which product this chat covers.").run()
    next(b for b in at.button if b.key == f"approve_{item}").click().run(timeout=30)
    assert not at.exception
    assert [x["product"] for x in db.list_lessons()] == ["product-b"]


def test_the_feedback_page_can_make_the_lesson_apply_to_all_products(monkeypatch, sign_in):
    monkeypatch.setattr(config, "PRODUCTS", ["product-a", "product-b"])
    item = _feedback_for("product-a")
    at, boxes = _page(sign_in, item)
    boxes[0].select("All products").run()
    at.text_area(key=f"lesson_{item}").set_value("Always greet the customer first.").run()
    next(b for b in at.button if b.key == f"approve_{item}").click().run(timeout=30)
    assert [x["product"] for x in db.list_lessons()] == [None]


def test_without_products_the_feedback_page_has_no_product_choice(sign_in):
    item = _feedback_for(None)
    _, boxes = _page(sign_in, item)
    assert boxes == []
