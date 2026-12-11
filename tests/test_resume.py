"""C06: a page refresh reopens the visitor's chat from the random ?chat= token; nothing else can."""
import pytest

import config
import db
from chatbot import ChatBot, _resume_hash
from fakes import FakeClient, message, session, text


def _chat(words="my tracker is offline"):
    """One customer turn in a fresh browser session; returns that session."""
    ss = session()
    result = ChatBot(ss, FakeClient(message(text("ok")))).process_user_input(words)
    if hasattr(result, "__next__"):
        list(result)
    return ss


def _refresh(token):
    """A refresh is a new session that presents the token from the address bar."""
    ss = session()
    return ss, ChatBot(ss, FakeClient()).restore(token)


def test_refresh_within_the_window_reopens_the_same_chat():
    old = _chat()
    token = old.resume_tokens[old.conversation_id]
    ss, restored = _refresh(token)
    assert restored and ss.conversation_id == old.conversation_id
    assert [e["content"] for e in ss.display] == ["my tracker is offline", "ok"]
    assert ss.session_conversation_ids == [old.conversation_id] and ss.resume_tokens == {old.conversation_id: token}


def test_only_the_hash_is_stored():
    old = _chat()
    token = old.resume_tokens[old.conversation_id]
    row = db.get_conversation(old.conversation_id)
    assert row["resume_hash"] == _resume_hash(token) and token not in str(row)


def test_expired_chat_starts_a_new_one():
    old = _chat()
    with db.connect(write=True) as conn:  # backdate, as tests/test_db.py does
        conn.execute("UPDATE conversations SET created_at = datetime('now', '-3 hours') WHERE id = ?",
                     (old.conversation_id,))
        conn.execute("UPDATE messages SET created_at = datetime('now', '-3 hours') WHERE conversation_id = ?",
                     (old.conversation_id,))
    ss, restored = _refresh(old.resume_tokens[old.conversation_id])
    assert not restored and ss.conversation_id is None and ss.display == [] and ss.session_conversation_ids == []


def test_setting_zero_turns_it_off(monkeypatch):
    old = _chat()
    monkeypatch.setattr(config, "RESUME_MINUTES", 0)
    assert _refresh(old.resume_tokens[old.conversation_id])[1] is False


@pytest.mark.parametrize("close", [db.delete_conversation, lambda cid: db.end_conversation(cid, "confirmed_resolved")])
def test_deleted_or_ended_chat_is_never_restored(close):
    old = _chat()
    close(old.conversation_id)
    ss, restored = _refresh(old.resume_tokens[old.conversation_id])
    assert not restored and ss.conversation_id is None


def test_forged_tokens_get_nothing():
    victim = _chat("call me on 6912345678")
    for forged in (str(victim.conversation_id), "1", "x" * 22, "x" * 500, "", None, ["a"],
                   _resume_hash(victim.resume_tokens[victim.conversation_id])):  # the stored hash is not the token
        ss, restored = _refresh(forged)
        assert not restored and ss.conversation_id is None and ss.session_conversation_ids == []


def test_each_chat_has_its_own_token():
    a, b = _chat("a"), _chat("b")
    assert a.resume_tokens[a.conversation_id] != b.resume_tokens[b.conversation_id]
    assert _refresh(b.resume_tokens[b.conversation_id])[0].conversation_id == b.conversation_id


def test_refresh_keeps_the_chats_language():
    """A refresh starts a session in the default language; the reopened chat keeps the one it was in (F7 applies
    only to opening a chat from History)."""
    old = session()
    old.lang = "en"
    result = ChatBot(old, FakeClient(message(text("ok")))).process_user_input("my tracker is offline")
    if hasattr(result, "__next__"):
        list(result)
    ss, restored = _refresh(old.resume_tokens[old.conversation_id])
    assert restored and ss.lang == "en" and db.get_conversation(old.conversation_id)["language"] == "en"


def test_refresh_with_a_disabled_language_keeps_the_default(monkeypatch):
    """A chat in a language staff have since turned off still reopens; the session keeps the default language."""
    import i18n
    old = session()
    old.lang = "en"
    result = ChatBot(old, FakeClient(message(text("ok")))).process_user_input("my tracker is offline")
    if hasattr(result, "__next__"):
        list(result)
    monkeypatch.setattr(i18n, "languages", lambda: ["el"])
    ss, restored = _refresh(old.resume_tokens[old.conversation_id])
    assert restored and ss.conversation_id == old.conversation_id and ss.lang == "el"
