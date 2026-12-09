"""Audit F6: when the customer writes in the other script than the chat's language, the sent user turn ends with a
short language note (recency beats the system prompt). It is stored as sent, but never shown to the customer."""
import json

import db
from chatbot import LANGUAGE_NOTE_TOGGLE, ChatBot
from fakes import FakeClient, message, session, text


def _chat(lang, *words):
    ss = session()
    ss.lang = lang
    client = FakeClient(*[message(text("ok")) for _ in words])
    bot = ChatBot(ss, client)
    for w in words:
        result = bot.process_user_input(w)
        if hasattr(result, "__next__"):
            list(result)
    return ss, client, bot


def _sent_user(client, call=-1):
    return client.calls[call]["messages"][-1]["content"]


def test_greek_message_in_an_english_chat_gets_the_note_with_the_toggle_offer_once():
    ss, client, _ = _chat("en", "Το όχημα δεν ενημερώνει θέση από χθες το βράδυ",
                          "Και τώρα δεν βλέπω καθόλου το όχημα στον χάρτη")
    first, second = _sent_user(client, 0), _sent_user(client, 1)
    assert first.startswith("Το όχημα") and "<language_note>" in first and "Reply in English only" in first
    assert LANGUAGE_NOTE_TOGGLE["en"] in first
    assert "<language_note>" in second and LANGUAGE_NOTE_TOGGLE["en"] not in second  # the offer is made once
    rows = [m for m in db.load_messages(ss.conversation_id) if m["role"] == "user"]
    assert rows[0]["content"] == first  # stored exactly as sent; what the customer sees: the resume test below


def test_english_message_in_a_greek_chat_gets_the_greek_note():
    _, client, _ = _chat("el", "What does the Main power disconnection alert mean?")
    sent = _sent_user(client)
    assert "<language_note>" in sent and "Reply in Greek only, in Greek letters" in sent
    assert LANGUAGE_NOTE_TOGGLE["el"] in sent


def test_matching_short_or_mixed_messages_get_no_note():
    for lang, words in [("en", "My tracker stopped reporting since yesterday"),
                        ("el", "Το όχημα δεν ενημερώνει θέση από χθες"),
                        ("el", "Μου ήρθε towing alert ενώ the car was parked στο γκαράζ"),
                        ("en", "ok thanks")]:
        _, client, _ = _chat(lang, words)
        assert "<language_note>" not in json.dumps(_sent_user(client), ensure_ascii=False)


def test_a_resumed_chat_never_shows_the_note():
    ss, _, _ = _chat("en", "Το όχημα δεν ενημερώνει θέση από χθες το βράδυ")
    again = session()
    again.lang = "en"
    ChatBot(again, FakeClient()).load_conversation(ss.conversation_id)
    shown = [e["content"] for e in again.display if e["role"] == "user"]
    assert shown == ["Το όχημα δεν ενημερώνει θέση από χθες το βράδυ"]
    assert db.get_conversation(ss.conversation_id)["title"] == "Το όχημα δεν ενημερώνει θέση από χθες το βράδυ"
