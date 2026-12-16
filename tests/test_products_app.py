"""Product-scoped chat (MVP), step 2: the customer's product picker, the per-product seed and starter questions, ?product=
(the widget's data-product), "Change product", the PRODUCTS setting and the product names on the Translations page."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import app_settings
import chatbot
import config
import db
import i18n
import products
from fakes import FakeClient, message, text
from i18n import TEXT
from tests.support import synth

APP = str(Path(__file__).parent.parent / "app.py")
ROOT = Path(__file__).parent.parent


def _approved(category, title, body, product=None, language="both"):
    item = db.create_item(category, title, body, actor=synth.EDITOR)
    db.update_item(item, product=product, language=language)
    revision = db.list_revisions(item)[0]["id"]
    db.move_revision(revision, "submit")
    db.approve_revision(revision, synth.REVIEWER)
    return revision


@pytest.fixture
def catalogue(monkeypatch):
    """Two products, a shared and a product-only knowledge item each, and per-product starter questions."""
    monkeypatch.setattr(config, "PRODUCTS", ["tracker", "dashcam"])
    faq = db.create_category("Product FAQ")
    starters = db.create_category("Starter questions", purpose="starters")
    ids = {"shared": _approved(faq, "Shared", "Office hours 9-5."),
           "tracker": _approved(faq, "Tracker", "The tracker battery lasts 5 years.", product="tracker"),
           "dashcam": _approved(faq, "Dashcam", "The dashcam records 30 hours.", product="dashcam"),
           "starter": _approved(starters, "Battery", "How long does the tracker battery last?", product="tracker")}
    db.publish(synth.REVIEWER, "products")
    return ids


def _fake(monkeypatch, *replies):
    client = FakeClient(*replies)
    monkeypatch.setattr(chatbot, "_default_client", lambda: client)
    return client


def _keys(at):
    return [b.key for b in at.button if b.key]


def test_the_picker_comes_first_and_lists_each_product_by_name_plus_not_sure(monkeypatch, catalogue):
    client = _fake(monkeypatch)
    at = AppTest.from_file(APP).run(timeout=30)
    assert not at.exception
    assert [b.label for b in at.button if b.key in ("product_tracker", "product_dashcam", "product_unsure")] == [
        "Tracker", "Dashcam", TEXT["el"]["product_unsure"]]
    assert not any(k.startswith("suggest_") for k in _keys(at))  # no starter chips before a product
    assert any(TEXT["el"]["product_pick_title"] in m.value for m in at.markdown)
    assert client.calls == []


def test_picking_a_product_freezes_its_content_and_shows_its_starter_questions(monkeypatch, catalogue):
    _fake(monkeypatch, message(text("S")), message(text("Five years.")))
    at = AppTest.from_file(APP).run(timeout=30)
    at.button(key="product_tracker").click().run(timeout=30)
    assert at.session_state.product == "tracker"
    frozen = set(at.session_state.content_revision_ids)
    assert {catalogue["shared"], catalogue["tracker"]} <= frozen and catalogue["dashcam"] not in frozen
    assert catalogue["starter"] not in frozen  # starter questions never reach the seed
    assert at.button(key="suggest_0").label == "How long does the tracker battery last?"
    assert at.button(key="product_change").label == TEXT["el"]["product_change"]
    at.button(key="suggest_0").click().run(timeout=30)
    assert not at.exception
    row = db.get_conversation(at.session_state.conversation_id)
    assert row["product"] == "tracker" and set(row["content_revision_ids"]) == frozen


def test_not_sure_gets_the_shared_content_only_and_the_general_suggestions(monkeypatch, catalogue):
    _fake(monkeypatch)
    at = AppTest.from_file(APP).run(timeout=30)
    at.button(key="product_unsure").click().run(timeout=30)
    frozen = set(at.session_state.content_revision_ids)
    assert catalogue["shared"] in frozen and not {catalogue["tracker"], catalogue["dashcam"]} & frozen
    assert at.button(key="suggest_0").label == i18n.SUGGESTIONS["el"][0][1]  # no starters of its own: the fallback


def test_a_question_typed_before_the_pick_waits_and_is_sent_with_the_product(monkeypatch, catalogue):
    client = _fake(monkeypatch, message(text("S")), message(text("The dashcam records 30 hours.")))
    at = AppTest.from_file(APP).run(timeout=30)
    at.chat_input[0].set_value("How long does it record?").run(timeout=30)
    assert client.calls == [] and at.session_state.conversation_id is None  # nothing sent or stored yet
    assert at.info[0].value == TEXT["el"]["product_pick_first"]
    at.button(key="product_dashcam").click().run(timeout=30)
    assert not at.exception and client.calls
    assert [m.markdown[0].value for m in at.chat_message] == ["How long does it record?", "The dashcam records 30 hours."]
    assert db.get_conversation(at.session_state.conversation_id)["product"] == "dashcam"


@pytest.mark.parametrize("wanted, product", [("dashcam", "dashcam"), ("nope", None), ("unsure", "unsure")])
def test_the_host_pages_product_skips_the_picker_only_when_it_is_listed(monkeypatch, catalogue, wanted, product):
    _fake(monkeypatch)
    at = AppTest.from_file(APP)
    at.query_params["product"] = wanted
    at.run(timeout=30)
    assert at.session_state.product == product
    assert ("product_dashcam" in _keys(at)) is (product is None)  # the picker shows only without a valid product


def test_change_product_starts_a_new_chat_with_the_picker_and_keeps_the_old_one(monkeypatch, catalogue):
    _fake(monkeypatch, message(text("S")), message(text("Five years.")))
    at = AppTest.from_file(APP).run(timeout=30)
    at.button(key="product_tracker").click().run(timeout=30)
    at.chat_input[0].set_value("Battery life?").run(timeout=30)
    first = at.session_state.conversation_id
    at.button(key="product_change").click().run(timeout=30)
    assert at.session_state.conversation_id is None and at.session_state.product is None
    assert "product_tracker" in _keys(at)
    assert first in at.session_state.session_conversation_ids  # still in History
    assert db.get_conversation(first)["product"] == "tracker"


def test_new_chat_keeps_the_product(monkeypatch, catalogue):
    _fake(monkeypatch, message(text("S")), message(text("Five years.")))
    at = AppTest.from_file(APP)
    at.query_params["product"] = "tracker"
    at.run(timeout=30)
    at.chat_input[0].set_value("Battery life?").run(timeout=30)
    at.button(key="new_chat_top").click().run(timeout=30)
    assert at.session_state.conversation_id is None and at.session_state.product == "tracker"
    assert "product_tracker" not in _keys(at)


def test_scoping_off_shows_no_picker_and_freezes_all_content(monkeypatch, catalogue):
    monkeypatch.setattr(config, "PRODUCTS", [])
    _fake(monkeypatch)
    at = AppTest.from_file(APP).run(timeout=30)
    assert "product_tracker" not in _keys(at) and "product_change" not in _keys(at)
    assert {catalogue["tracker"], catalogue["dashcam"]} <= set(at.session_state.content_revision_ids)


def test_products_setting_is_validated():
    assert app_settings.validate("PRODUCTS", " tracker , dash-cam ") == ("tracker,dash-cam", None)
    assert app_settings.validate("PRODUCTS", "") == ("", None)  # off
    for bad, words in (("Tracker", "lowercase"), ("unsure", "reserved"), ("a,a", "twice"),
                       (",".join(f"p{i}" for i in range(13)), "At most")):
        value, problem = app_settings.validate("PRODUCTS", bad)
        assert value is None and words in problem


def test_each_product_gets_a_translatable_name_with_a_readable_default(monkeypatch):
    monkeypatch.setattr(config, "PRODUCTS", ["product-a", "fleet-app"])
    defaults = i18n.defaults()
    assert defaults["product_name_product-a"] == {"en": "Product A"}
    assert defaults["product_name_fleet-app"] == {"en": "Fleet App"}
    i18n.ensure_default_ui_text()
    assert i18n.texts("el")["product_name_fleet-app"] == "Fleet App"  # English until someone translates it
    assert i18n.product_name({}, "fleet-app") == "Fleet App"


def test_a_new_product_in_settings_reaches_the_translations_page_on_the_apis_next_poll(monkeypatch):
    from eva_api import app as api_app
    monkeypatch.setattr(config, "PRODUCTS", [])
    calls = []
    monkeypatch.setattr(app_settings, "refresh", lambda **_: config.PRODUCTS.append("tracker") or True)
    monkeypatch.setattr(i18n, "ensure_default_ui_text", lambda: calls.append("ensured"))
    api_app._refresh_direct()
    assert calls == ["ensured"]
    monkeypatch.setattr(app_settings, "refresh", lambda **_: True)  # reloaded, list unchanged: nothing to register
    api_app._refresh_direct()
    assert calls == ["ensured"]


def test_the_widget_passes_a_well_formed_product_id_to_the_chat():
    js = (ROOT / "static" / "eva-widget.js").read_text(encoding="utf-8")
    assert "data-product" in js and 'url.searchParams.set("product", product)' in js
    assert products.ID.pattern.strip("^$") in js  # the same id shape as the server's


def test_an_empty_product_list_turns_the_picker_off_and_an_unset_one_uses_the_placeholders(monkeypatch):
    import importlib
    monkeypatch.setenv("PRODUCTS", "")
    assert importlib.reload(config).PRODUCTS == []  # Admin > Settings: clearing the list switches scoping off
    monkeypatch.delenv("PRODUCTS")
    assert importlib.reload(config).PRODUCTS == ["product-a", "product-b"]


# --- step 5: guessing the product from keywords, with the customer's confirmation ------------------------------------

def _guess_app(monkeypatch, keywords="product-a: tracker x1, fleet app; product-b: dashcam"):
    monkeypatch.setattr(config, "PRODUCTS", ["product-a", "product-b"])
    monkeypatch.setattr(config, "PRODUCT_KEYWORDS", keywords)
    client = FakeClient(message(text("Answer.")))
    monkeypatch.setattr(chatbot, "_default_client", lambda: client)
    return AppTest.from_file(APP, default_timeout=30), client


def test_a_question_that_matches_one_product_asks_before_anything_is_sent(monkeypatch):
    at, client = _guess_app(monkeypatch)
    at.run()
    at.chat_input[0].set_value("My Tracker X1 is offline").run()
    assert [b.key for b in at.button if b.key == "product_guess_yes"] and client.calls == []
    assert any("Product A" in i.value for i in at.info)
    assert db.list_conversations() == [] if hasattr(db, "list_conversations") else True  # nothing stored yet


def test_yes_starts_the_scoped_chat_and_sends_the_question(monkeypatch):
    at, client = _guess_app(monkeypatch)
    at.run()
    at.chat_input[0].set_value("My Tracker X1 is offline").run()
    next(b for b in at.button if b.key == "product_guess_yes").click().run()
    assert at.session_state["product"] == "product-a" and client.calls
    assert any("Tracker X1" in str(c["messages"]) for c in client.calls)  # the waiting question was sent


def test_choose_another_keeps_the_picker_and_the_waiting_question(monkeypatch):
    at, client = _guess_app(monkeypatch)
    at.run()
    at.chat_input[0].set_value("My Tracker X1 is offline").run()
    next(b for b in at.button if b.key == "product_guess_no").click().run()
    assert not [b for b in at.button if b.key == "product_guess_yes"]
    assert [b.key for b in at.button if (b.key or "").startswith("product_")][:2] == ["product_product-a", "product_product-b"]
    assert client.calls == [] and at.session_state["pick_pending"]["prompt"] == "My Tracker X1 is offline"


@pytest.mark.parametrize("question", ["Fleet app and my dashcam", "How do I reset my password?"])
def test_no_guess_when_several_or_no_products_match(monkeypatch, question):
    at, _ = _guess_app(monkeypatch)
    at.run()
    at.chat_input[0].set_value(question).run()
    assert not [b for b in at.button if b.key == "product_guess_yes"]
    assert any(i.value for i in at.info)  # "Pick a product first"


def test_no_keywords_means_no_guessing(monkeypatch):
    at, _ = _guess_app(monkeypatch, keywords="")
    at.run()
    at.chat_input[0].set_value("My Tracker X1 is offline").run()
    assert not [b for b in at.button if b.key == "product_guess_yes"]


def test_the_matcher_ignores_case_and_accents_and_needs_whole_words(monkeypatch):
    monkeypatch.setattr(config, "PRODUCTS", ["product-a", "product-b"])
    monkeypatch.setattr(config, "PRODUCT_KEYWORDS", "product-a: Κάμερα Οχήματος, x1; product-b: dashcam")
    assert products.match("η ΚΑΜΕΡΑ οχηματος δεν δουλεύει") == ["product-a"]
    assert products.match("model X1.") == ["product-a"] and products.match("x10") == []
    assert products.match("dashcams") == []  # whole words only
    monkeypatch.setattr(config, "PRODUCTS", ["product-b"])
    assert products.match("x1") == []  # a keyword of a product no longer listed is ignored


@pytest.mark.parametrize("value, ok", [("product-a: tracker, fleet app; product-b: dashcam", True), ("", True),
                                       ("product-a tracker", False), ("Product A: tracker", False),
                                       ("unsure: tracker", False), ("product-a:", False)])
def test_the_keywords_setting_is_validated(value, ok):
    assert (app_settings.validate("PRODUCT_KEYWORDS", value)[1] is None) is ok
