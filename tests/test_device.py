"""Audit F12: opt-in "Remember my chats on this device". Off by default; a random token in a browser cookie, only its
SHA-256 on the conversations; a new tab lists that device's chats; forgetting unlinks them."""
import db
from chatbot import ChatBot, _resume_hash
from fakes import FakeClient, message, session, text


def _turn(ss, bot=None, words="my tracker is offline"):
    bot = bot or ChatBot(ss, FakeClient(message(text("ok"))))
    result = bot.process_user_input(words)
    if hasattr(result, "__next__"):
        list(result)
    return bot


def _new_tab(token):
    """A new tab or browser restart: a new session that presents the device cookie."""
    ss = session()
    ChatBot(ss, FakeClient()).restore_device(token)
    return ss


def test_off_by_default_a_new_tab_lists_nothing():
    ss = session()
    _turn(ss)
    assert getattr(ss, "device_token", None) is None
    assert db.get_conversation(ss.conversation_id)["device_hash"] is None
    assert _new_tab(None).session_conversation_ids == []


def test_remembering_links_this_sessions_chats_and_later_ones():
    ss = session()
    bot = _turn(ss)
    first = ss.conversation_id
    token = bot.remember_device()
    assert token and ss.device_token == token
    bot.new_conversation()
    _turn(ss, ChatBot(ss, FakeClient(message(text("ok")))), "second question")
    second = ss.conversation_id
    row = db.get_conversation(second)
    assert row["device_hash"] == _resume_hash(token) and token not in str(row)  # only the hash is stored

    tab = _new_tab(token)
    assert tab.session_conversation_ids == [second, first] and tab.device_token == token
    assert tab.conversation_id is None  # History lists them; nothing is opened by itself


def test_deleted_chats_and_unknown_tokens_list_nothing():
    ss = session()
    bot = _turn(ss)
    token = bot.remember_device()
    db.delete_conversation(ss.conversation_id)
    assert _new_tab(token).session_conversation_ids == []
    for bad in ["", "x" * 65, 123, "unknown-token"]:
        assert _new_tab(bad).session_conversation_ids == []


def test_forgetting_unlinks_the_device_and_hides_its_older_chats():
    ss = session()
    bot = _turn(ss)
    old = ss.conversation_id
    token = bot.remember_device()

    tab = session()
    tab_bot = ChatBot(tab, FakeClient(message(text("ok"))))
    tab_bot.restore_device(token)
    _turn(tab, tab_bot, "new question in the new tab")
    current = tab.conversation_id
    tab_bot.forget_device()
    assert tab.device_token is None and tab.session_conversation_ids == [current]  # this tab's own chat stays
    assert db.get_conversation(old)["device_hash"] is None and db.get_conversation(current)["device_hash"] is None
    assert _new_tab(token).session_conversation_ids == []
