"""C02/A05 live takeover: migration 25, holder rules, inbox order, AI pause, staff hours, both pages. Models faked."""
from datetime import datetime
from pathlib import Path

from tests.support.grids import click_button, grids, pick
import pytest
from streamlit.testing.v1 import AppTest

import app_settings
import chatbot
import config
import db
from chatbot import ChatBot
from fakes import FakeClient, message, session, text
from tests.support import raw
from i18n import TEXT

ROOT = Path(__file__).parent.parent
INBOX = str(ROOT / "pages" / "inbox.py")
APP = str(ROOT / "app.py")
ANA, BEN = "ana@example.com", "ben@example.com"


def _handed_off(lang="en", urgency="high", *replies):
    """A chat with one customer turn and a handoff ticket; returns (ss, bot, client)."""
    ss = session()
    ss.lang = lang
    ss.disclosure_shown_at = "2026-12-07T10:00:00+00:00"
    client = FakeClient(message(text("Let me check.")), *replies)
    bot = ChatBot(ss, client)
    bot.process_user_input("My tracker is offline", config.MODEL)
    bot.request_human("customer_button", urgency=urgency)
    return ss, bot, client


def _old_event(cid, actor, action, minutes_ago):
    with raw.connect() as conn:
        conn.execute("INSERT INTO takeover_events (conversation_id, actor, action, created_at) VALUES (?, ?, ?, ?)",
                     (cid, actor, action, raw.ago(minutes=minutes_ago)))


# --- migration 25 ---------------------------------------------------------------------------------------------

@pytest.mark.usefixtures("on_sqlite")  # SQLite's migration history: Postgres starts at baseline 28
def test_migration_25_keeps_old_messages_and_events_are_append_only(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "v24.db"))
    with db.connect() as conn:
        for migration in db.MIGRATIONS[:24]:
            conn.executescript(migration)
    cid = db.create_conversation()
    db.append_messages(cid, [{"role": "user", "content": "hi"}])
    for _ in range(2):  # idempotent
        db.init_db()
    with db.connect() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS) >= 25
    assert db.load_messages(cid)[0]["content"] == "hi" and db.load_messages(cid)[0]["staff"] is False
    assert db.pickup(cid, ANA)
    with db.connect(write=True) as conn, pytest.raises(db.IntegrityError):
        conn.execute("UPDATE takeover_events SET actor = 'x'")
    with db.connect(write=True) as conn, pytest.raises(db.IntegrityError):
        conn.execute("DELETE FROM takeover_events")
    with db.connect(write=True) as conn, pytest.raises(db.IntegrityError):
        conn.execute("INSERT INTO takeover_events (conversation_id, actor, action) VALUES (?, 'a', 'edit')", (cid,))
    with db.connect(write=True) as conn:  # a purge still works; the audit row stays without the chat
        conn.execute("UPDATE conversations SET created_at = datetime('now', '-200 days')")
    assert db.purge_older_than(90) == 1
    with db.connect() as conn:
        assert [tuple(r) for r in conn.execute("SELECT conversation_id, actor, action FROM takeover_events")] == [
            (None, ANA, "pickup")]


# --- holder rules -----------------------------------------------------------------------------------------------

def test_only_one_holder_and_only_the_holder_replies_or_hands_back():
    ss, _, _ = _handed_off()
    cid = ss.conversation_id
    assert db.takeover_holder(cid) is None
    assert db.pickup(cid, ANA) and not db.pickup(cid, BEN)
    assert db.staff_reply(cid, BEN, "hi") is None and not db.handback(cid, BEN)
    message_id = db.staff_reply(cid, ANA, "Hello, I am Ana.")
    assert db.load_messages(cid)[-1] == db.load_messages(cid)[-1] | {"id": message_id, "role": "assistant",
                                                                     "staff": True}
    assert db.handback(cid, ANA) and db.takeover_holder(cid) is None
    assert db.staff_reply(cid, ANA, "late") is None  # no reply after hand-back
    assert [e["action"] for e in db.takeover_events(cid)] == ["pickup", "reply", "handback"]


def test_an_idle_holder_releases_the_chat():
    ss, _, _ = _handed_off()
    cid = ss.conversation_id
    _old_event(cid, ANA, "pickup", 31)  # idle timeout is 30 minutes (conftest)
    assert db.takeover_holder(cid) is None and db.pickup(cid, BEN)
    _old_event(cid, BEN, "reply", 5)
    assert db.takeover_holder(cid) == BEN


def test_open_handoffs_sorts_by_urgency_then_age_and_drops_handed_back_ended_and_deleted():
    chats = {}
    for name, urgency in [("old_high", "high"), ("low", "low"), ("urgent", "urgent"), ("back", "high"),
                          ("ended", "urgent"), ("deleted", "urgent")]:
        chats[name] = _handed_off("en", urgency)[0].conversation_id
    db.pickup(chats["back"], ANA)
    db.handback(chats["back"], ANA)
    db.end_conversation(chats["ended"], "resolved")
    db.delete_conversation(chats["deleted"])
    db.pickup(chats["low"], BEN)
    inbox = db.open_handoffs()
    assert [h["conversation_id"] for h in inbox] == [chats["urgent"], chats["old_high"], chats["low"]]
    assert [h["holder"] for h in inbox] == [None, None, BEN]


# --- the AI pauses while a person holds the chat --------------------------------------------------------------

def test_held_chat_gets_no_model_call_and_resumes_with_the_staff_reply_in_history():
    ss, bot, client = _handed_off("en", "high", message(text("Back to MatiX.")))
    cid = ss.conversation_id
    db.pickup(cid, ANA)
    calls = len(client.calls)
    stored = bot.save_held_turn("Call me on 6912345678")
    assert stored == "Call me on [PHONE_1]" and len(client.calls) == calls  # redacted, no model call
    db.staff_reply(cid, ANA, "I will call you now.")
    assert bot.sync_staff_replies() and not bot.sync_staff_replies()  # shown once
    assert ss.display[-1] == {"role": "assistant", "content": "I will call you now.", "staff": True}
    db.handback(cid, ANA)
    assert bot.process_user_input("Thanks", config.MODEL) == "Back to MatiX."
    sent = client.calls[-1]["messages"]
    assert {"role": "assistant", "content": [{"type": "text", "text": "I will call you now."}]} in sent
    assert {"role": "user", "content": "Call me on [PHONE_1]"} in sent


# --- staff hours ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("hours, now, expected", [
    ("1-5 09:00-17:00", datetime(2026, 12, 7, 10, 0), True),  # Monday
    ("1-5 09:00-17:00", datetime(2026, 12, 7, 17, 0), False),  # end is exclusive
    ("1-5 09:00-17:00", datetime(2026, 12, 6, 10, 0), False),  # Sunday
    ("", datetime(2026, 12, 7, 10, 0), False),  # off
    ("weekdays 9-5", datetime(2026, 12, 7, 10, 0), False),  # malformed reads as closed
])
def test_live_hours_open(monkeypatch, hours, now, expected):
    monkeypatch.setattr(config, "LIVE_CHAT_HOURS", hours)
    assert app_settings.live_hours_open(now) is expected


def test_live_hours_setting_is_validated():
    assert app_settings.validate("LIVE_CHAT_HOURS", "1-5 09:00-17:00") == ("1-5 09:00-17:00", None)
    assert app_settings.validate("LIVE_CHAT_HOURS", "") == ("", None)
    assert app_settings.validate("LIVE_CHAT_HOURS", "5-1 09:00-17:00")[0] is None
    assert app_settings.validate("LIVE_CHAT_HOURS", "1-5 17:00-09:00")[0] is None


# --- the staff inbox page ---------------------------------------------------------------------------------------

def test_inbox_editor_picks_up_replies_and_hands_back(sign_in):
    ss, _, _ = _handed_off()
    cid = ss.conversation_id
    sign_in(ANA, "editor")
    at = AppTest.from_file(INBOX).run(timeout=30)
    assert not at.exception and at.session_state["gridpick:inbox.1"] == cid
    at.button(key="pickup").click().run(timeout=30)
    assert db.takeover_holder(cid) == ANA
    at.text_area(key=f"reply_text_{cid}").set_value("Hi, Ana here, call 6912345678")
    next(b for b in at.button if b.label == "Send").click().run(timeout=30)  # the form's Send button
    assert not at.exception
    staff_row = db.load_messages(cid)[-1]
    assert staff_row["staff"] and staff_row["content"][0]["text"] == "Hi, Ana here, call [PHONE]"  # redacted
    at.button(key="handback").click().run(timeout=30)
    assert db.takeover_holder(cid) is None
    assert [e["action"] for e in db.takeover_events(cid)] == ["pickup", "reply", "handback"]
    assert db.open_handoffs() == []


def test_a_draft_for_one_customer_never_shows_in_another_customers_reply_box(sign_in):
    tid = db.add_reply_template(ANA, "general", "both", "Hello", "Only for the first customer")
    first, second = _handed_off()[0].conversation_id, _handed_off()[0].conversation_id
    for cid in (first, second):
        assert db.pickup(cid, ANA)
    sign_in(ANA, "editor")
    at = AppTest.from_file(INBOX).run(timeout=30)
    pick(at, "inbox.1", first).run(timeout=30)
    at.button(key=f"use_tpl_{tid}").click().run(timeout=30)
    reply = lambda: next(t for t in at.text_area if t.label == "Reply to the customer")
    assert reply().value == "Only for the first customer"
    pick(at, "inbox.1", second).run(timeout=30)
    assert not at.exception and not reply().value


def test_pick_up_in_the_row_opens_that_chat_and_takes_it(sign_in):
    first, second = _handed_off()[0].conversation_id, _handed_off()[0].conversation_id
    sign_in(ANA, "editor")
    at = AppTest.from_file(INBOX).run(timeout=30)
    click_button(at, "inbox.1", second).run(timeout=30)
    assert not at.exception and at.session_state["gridpick:inbox.1"] == second
    assert db.takeover_holder(second) == ANA and db.takeover_holder(first) is None
    at.run(timeout=30)  # the click is used once
    assert [e["action"] for e in db.takeover_events(second)] == ["pickup"]
    assert list(grids(at)[0].value["action"]) == ["Pick up", ""]  # a held chat has no button


def test_pick_up_in_the_row_loses_to_a_colleague_who_was_first(sign_in):
    cid = _handed_off()[0].conversation_id
    sign_in(ANA, "editor")
    at = AppTest.from_file(INBOX).run(timeout=30)
    assert db.pickup(cid, BEN)
    click_button(at, "inbox.1", cid).run(timeout=30)
    assert not at.exception and db.takeover_holder(cid) == BEN
    assert any("Someone else picked this chat up first." in e.value for e in at.error)


def test_inbox_shows_who_holds_a_chat_and_blocks_viewers(sign_in):
    ss, _, _ = _handed_off()
    db.pickup(ss.conversation_id, BEN)
    sign_in(ANA, "editor")
    at = AppTest.from_file(INBOX).run(timeout=30)
    assert at.button(key="pickup").disabled and at.button(key="pickup").label == f"Held by {BEN}"
    sign_in("vic@example.com", "viewer")
    at = AppTest.from_file(INBOX).run(timeout=30)
    assert not at.exception and "Editors only" in at.info[0].value
    assert not [b for b in at.button if b.key == "pickup"]


# --- the customer's chat ----------------------------------------------------------------------------------------

def test_customer_sees_the_labelled_staff_reply_and_eva_stays_quiet_while_held(monkeypatch):
    client = FakeClient()  # any model call would fail: there are no replies
    monkeypatch.setattr(chatbot, "_default_client", lambda: client)
    at = AppTest.from_file(APP).run(timeout=30)
    at.session_state.pii["[PHONE_1]"] = "6912345678"
    at.button(key="talk_to_person").click().run(timeout=30)
    cid = at.session_state.conversation_id
    db.pickup(cid, ANA)
    db.staff_reply(cid, ANA, "Hello, this is Ana.")
    at.run(timeout=30)
    assert not at.exception
    assert at.chat_message[-1].markdown[0].value == "Hello, this is Ana."
    assert TEXT["el"]["staff_label"] in [c.value for c in at.chat_message[-1].caption]  # the default language
    assert TEXT["el"]["live_held"] in at.info[0].value
    at.chat_input[0].set_value("Thank you").run(timeout=30)
    assert not at.exception and client.calls == []
    assert db.load_messages(cid)[-1]["content"] == "Thank you"


def test_inbox_lists_the_first_requests_reference_not_its_row_id(sign_in, monkeypatch):
    # Value: protects=staff read the REQ ref the customer was given (F13); fails_when=open_handoffs or inbox.py goes
    # back to the row id; why_new=conftest makes ref == id, so REQ-1 passed either way; seam=none; no_claim=feedback page
    refs = iter(["K7M2QX", "W9P4RT"])
    monkeypatch.setattr(db, "_new_ref", lambda: next(refs))
    ss, bot, _ = _handed_off("en", "low")
    db.create_ticket(ss.conversation_id, "escalation", {"summary": "later", "urgency": "urgent"})
    [handoff] = db.open_handoffs()
    assert (handoff["ticket"], handoff["ref"], handoff["urgency"]) == (1, "K7M2QX", "urgent")
    sign_in(ANA, "editor")
    at = AppTest.from_file(INBOX).run(timeout=30)
    assert not at.exception
    (row,) = grids(at)[0].value.to_dict("records")
    assert (row["request"], row["urgency"], row["held by"], row["action"]) == ("REQ-K7M2QX", "🔴 urgent", "nobody", "Pick up")
    assert "REQ-K7M2QX" in grids(at)[0].value.to_csv() and "REQ-1," not in grids(at)[0].value.to_csv()
