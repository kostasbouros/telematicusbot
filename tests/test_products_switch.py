"""Product-scoped chat (MVP), step 5: the model may suggest another product (tool suggest_product_switch), the customer
takes the offer with a button, and that starts a NEW linked chat with the last question ready. The model never moves
the chat itself and the old chat is never rewritten."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import chatbot
import config
import db
import products
import tools
from chatbot import ChatBot
from fakes import FakeClient, message, session, text, tool_use

APP = str(Path(__file__).parent.parent / "app.py")


@pytest.fixture
def scoped(monkeypatch):
    monkeypatch.setattr(config, "PRODUCTS", ["product-a", "product-b"])


def _bot(product="product-a", *replies):
    ss = session()
    bot = ChatBot(ss, FakeClient(*replies))
    bot.new_conversation(product)
    return ss, bot


KEYWORDS = "product-a: tracker, gps unit; product-b: dashcam, κάμερα, kamera"


@pytest.fixture
def keyworded(scoped, monkeypatch):
    monkeypatch.setattr(config, "PRODUCT_KEYWORDS", KEYWORDS)


def _ask(text_, product="product-a"):
    ss, bot = _bot(product, message(text("ok")))
    list(bot.stream_reply(text_, config.MODEL))
    return ss


@pytest.mark.parametrize("question", [
    "my dashcam does not record",
    "η κάμερα δεν καταγράφει",              # Greek, accents ignored by the matcher
    "i kamera den katagrafei",              # Greeklish keyword staff added
])
def test_a_question_naming_only_another_product_offers_the_switch_in_code(keyworded, question):
    """Evaluation 2026-12-18: after the pick nothing watched the customer's words; the keyword match (the same code
    that guesses before the pick) now offers the button, with no model call and without moving the chat."""
    ss = _ask(question)
    assert ss.switch_offer == "product-b" and ss.product == "product-a"


@pytest.mark.parametrize("question, product", [
    ("my tracker stopped", "product-a"),                                   # the chat's own product
    ("does the dashcam work with the tracker?", "product-a"),              # both named: the model decides
    ("tell me about the X9000 Pro", "product-a"),                          # a made-up product is no product
    ("my dashcam does not record", "unsure"),                              # no product picked: the pick comes first
])
def test_no_offer_when_it_is_not_clearly_another_product(keyworded, question, product):
    assert not _ask(question, product).switch_offer


def test_no_offer_while_products_are_off(monkeypatch):
    monkeypatch.setattr(config, "PRODUCT_KEYWORDS", KEYWORDS)
    ss, bot = _bot(None, message(text("ok")))
    list(bot.stream_reply("my dashcam does not record", config.MODEL))
    assert not ss.switch_offer


def test_the_model_is_told_which_product_this_chat_covers_and_which_exist(keyworded):
    from prompts import identity
    line = identity("en", "product-a")
    assert line.startswith(identity("en")) and "product-a" in line and "product-b" in line
    assert "suggest_product_switch" in line
    assert identity("en", "unsure") == identity("en", None) == identity("en")  # no product picked: nothing added
    ss, bot = _bot("product-a", message(text("ok")))
    list(bot.stream_reply("hello", config.MODEL))
    assert bot.client.calls[0]["system"] == identity(bot.lang, "product-a")


def test_identity_is_unchanged_while_products_are_off(monkeypatch):
    from prompts import identity
    monkeypatch.setattr(config, "PRODUCTS", [])
    assert identity("en", "product-a") == identity("en")


def test_the_switch_tool_lists_the_configured_products_to_the_model(scoped):
    schema = tools.active()[-1]["input_schema"]["properties"]["product"]
    assert tools.active()[-1]["name"] == "suggest_product_switch" and schema["enum"] == ["product-a", "product-b"]
    assert "enum" not in config.PRODUCT_SWITCH_TOOL["input_schema"]["properties"]["product"]  # config stays as shipped


def test_the_tool_is_offered_only_while_products_are_on(scoped, monkeypatch):
    assert [t["name"] for t in tools.active()] == ["create_support_request", "escalate_to_human", "update_request",
                                              "suggest_product_switch"]
    assert _bot()[1]._params([], 10, "m")["tools"] == tools.active()
    monkeypatch.setattr(config, "PRODUCTS", [])
    assert tools.active() == config.TOOLS  # off: the model's tools are exactly what they were
    assert [t["name"] for t in config.TOOLS] == ["create_support_request", "escalate_to_human", "update_request"]


def test_a_listed_other_product_is_remembered_and_audited(scoped):
    ss, bot = _bot()
    out = bot.handle_tool_use("suggest_product_switch", {"product": "product-b"})
    assert out["status"] == "ok" and ss.switch_offer == "product-b"
    assert ss.product == "product-a"  # the model did not move the chat
    audit = db.list_tool_calls(ss.conversation_id)
    assert [(a["tool"], a["status"]) for a in audit] == [("suggest_product_switch", "ok")]
    assert db.list_tickets(ss.conversation_id) == []  # no ticket, no request


@pytest.mark.parametrize("args, why", [({"product": "nope"}, "unknown"), ({"product": "product-a"}, "same"),
                                       ({"product": "unsure"}, "reserved"), ({}, "missing"),
                                       ({"product": "product-b", "x": "1"}, "extra key")])
def test_a_bad_suggestion_is_refused_and_still_audited(scoped, args, why):
    ss, bot = _bot()
    out = bot.handle_tool_use("suggest_product_switch", args)
    assert "error" in out and not ss.switch_offer
    assert db.list_tool_calls(ss.conversation_id)[-1]["status"] == "invalid"


def test_the_last_customer_text_is_what_was_stored(scoped):
    ss, bot = _bot("product-a", message(text("Answer.")))
    bot.process_user_input("My phone is 6912345678 and the tracker is offline", config.MODEL)
    assert "6912345678" not in bot.last_customer_text() and "tracker is offline" in bot.last_customer_text()


def test_a_new_chat_records_where_it_continued_from(scoped):
    ss, bot = _bot()
    old = bot._conversation_id("first")
    bot.new_conversation("product-b", continued_from=old)
    new = bot._conversation_id("second")
    row = db.get_conversation(new)
    assert (row["product"], row["continued_from"]) == ("product-b", old)
    assert [c["id"] for c in db.conversation_continuations(old)] == [new]


def test_a_chat_without_a_product_never_records_a_link(scoped):
    ss, bot = _bot(None)
    bot.new_conversation(None, continued_from=5)
    assert ss.continued_from is None


# --- the buttons ------------------------------------------------------------------------------------------------------

def _app(monkeypatch, *replies):
    """Each customer turn first makes the routing screen call (it answers S, C or B), then the reply call(s)."""
    monkeypatch.setattr(config, "PRODUCTS", ["product-a", "product-b"])
    client = FakeClient(*replies)
    monkeypatch.setattr(chatbot, "_default_client", lambda: client)
    return AppTest.from_file(APP, default_timeout=30), client


def _press(at, key):
    next(b for b in at.button if b.key == key).click().run()


def test_the_button_appears_from_the_keyword_match_even_when_the_model_calls_no_tool(monkeypatch):
    """Evaluation 2026-12-18: the model answered without calling suggest_product_switch; the code offered it anyway."""
    monkeypatch.setattr(config, "PRODUCT_KEYWORDS", KEYWORDS)
    at, client = _app(monkeypatch, message(text("S")), message(text("This chat is about Product A.")))
    at.query_params["product"], at.query_params["lang"] = "product-a", "en"
    at.run()
    at.chat_input[0].set_value("How do I mount the dashcam?").run()
    assert not at.exception
    assert at.session_state["switch_offer"] == "product-b"
    assert any(b.key == "product_switch" for b in at.button)


def test_the_offer_button_starts_a_linked_chat_with_the_question_ready(monkeypatch):
    at, client = _app(
        monkeypatch,
        message(text("C")),
        message(tool_use("suggest_product_switch", {"product": "product-b"})),
        message(text("This chat covers Product A. Use the button for Product B.")),
        message(text("C")), message(text("Product B answer.")))
    at.query_params["product"], at.query_params["lang"] = "product-a", "en"
    at.run()
    at.chat_input[0].set_value("How do I mount the dashcam?").run()
    old = at.session_state["conversation_id"]
    before = db.load_messages(old)
    assert [b.label for b in at.button if b.key == "product_switch"] == ["Continue with Product B"]
    _press(at, "product_switch")
    new = at.session_state["conversation_id"]
    assert new is None and at.session_state["product"] == "product-b"  # a fresh chat: the row is created on first send
    assert at.session_state["moved_question"] == "How do I mount the dashcam?"
    assert "product_switch" not in [b.key for b in at.button]
    _press(at, "moved_ask")
    new = at.session_state["conversation_id"]
    assert new != old and db.get_conversation(new)["continued_from"] == old
    assert db.get_conversation(new)["product"] == "product-b"
    assert db.load_messages(old) == before  # the old chat is untouched, byte for byte
    assert [c["id"] for c in db.conversation_continuations(old)] == [new]


def test_typing_something_else_drops_the_waiting_question(monkeypatch):
    at, _ = _app(monkeypatch, message(text("C")), message(tool_use("suggest_product_switch", {"product": "product-b"})),
                 message(text("Use the button.")), message(text("C")), message(text("Fine.")))
    at.query_params["product"], at.query_params["lang"] = "product-a", "en"
    at.run()
    at.chat_input[0].set_value("dashcam question").run()
    _press(at, "product_switch")
    assert at.session_state["moved_question"]
    at.chat_input[0].set_value("Something different").run()
    assert not at.session_state["moved_question"]


def test_no_offer_without_a_suggestion(monkeypatch):
    at, _ = _app(monkeypatch, message(text("Plain answer.")))
    at.query_params["product"], at.query_params["lang"] = "product-a", "en"
    at.run()
    at.chat_input[0].set_value("hello").run()
    assert "product_switch" not in [b.key for b in at.button]
