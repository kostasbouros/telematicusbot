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


def test_forgetting_keeps_the_open_chat_even_when_it_came_from_the_device():
    # Value: protects=the chat on screen stays in History after "forget"; fails_when=forget_device drops every device
    # chat, the open one too; why_new=the forget test opens a new chat, not a device one; seam=none; no_claim=cookie
    ss = session()
    bot = _turn(ss)
    first = ss.conversation_id
    bot.new_conversation()
    _turn(ss, ChatBot(ss, FakeClient(message(text("ok")))), "second question")
    token = bot.remember_device()

    tab = session()
    tab_bot = ChatBot(tab, FakeClient())
    tab_bot.restore_device(token)
    tab_bot.load_conversation(first)  # opened from History
    tab_bot.forget_device()
    assert tab.session_conversation_ids == [first] and tab.conversation_id == first
    assert db.device_conversations(_resume_hash(token)) == []


def test_a_planted_cookie_with_markup_is_refused():
    """Review fix: app.py writes the token back into the page, so only the shape remember_device issues is accepted;
    a planted cookie carrying markup lists nothing and is never echoed."""
    ss = session()
    planted = "</script><script src=//x.yz/a.js></script>"
    assert ChatBot(ss, FakeClient()).restore_device(planted) is False
    assert ss.device_token is None and ss.session_conversation_ids == []
    assert ChatBot(session(), FakeClient()).restore_device("a" * 43) is True  # the token_urlsafe(32) shape


def test_over_https_only_the_host_prefixed_cookie_is_read():
    """A plain eva_device cookie on an HTTPS page may have been planted by a sibling subdomain or a plain-HTTP
    response; only the __Host- cookie, which the page alone can set, is adopted there."""
    from chatbot import device_cookie_name
    assert device_cookie_name("https://eva.example.com/") == "__Host-eva_device"
    assert device_cookie_name("HTTPS://eva.example.com/") == "__Host-eva_device"
    assert device_cookie_name("http://localhost:8501/") == "eva_device"
    assert device_cookie_name(None) == "eva_device"


def test_a_chat_reopened_by_a_resume_link_is_not_linked_to_the_device():
    """A ?chat= link lasts RESUME_MINUTES; ticking "remember" in a session that reopened it must not turn it into
    device access, and a chat already on its owner's device never moves to another one."""
    owner = session()
    owner_bot = _turn(owner)
    cid = owner.conversation_id
    owner_token = owner_bot.remember_device()
    holder = session()
    holder_bot = ChatBot(holder, FakeClient())
    assert holder_bot.restore(owner.resume_tokens[cid])
    holder_bot.remember_device()
    assert db.get_conversation(cid)["device_hash"] == _resume_hash(owner_token)
    other = session()
    _turn(other)
    unlinked = other.conversation_id
    reopened = session()
    reopened_bot = ChatBot(reopened, FakeClient())
    assert reopened_bot.restore(other.resume_tokens[unlinked])
    reopened_bot.remember_device()
    assert db.get_conversation(unlinked)["device_hash"] is None
