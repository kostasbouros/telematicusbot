"""Inbox reply suggestions (decided 2026-12-17): a library of reply templates per topic, plus how colleagues replied to
earlier chats on the same topic. Suggestions only fill the reply box; no model is involved."""
import pytest

import config
import db

ANA, BEN, CAT = "ana@example.com", "ben@example.com", "cat@example.com"


def _chat(request_type="no_communication", language="en", replies=(), actor=ANA, deleted=False):
    """A handed-off chat on a topic whose staff member `actor` sent each text in `replies`; returns its id."""
    cid = db.create_conversation("help")
    db.append_messages(cid, [{"role": "user", "content": "my tracker is offline"}])
    db.set_conversation_language(cid, language)
    db.create_ticket(cid, "escalation", {"reason": "button", "summary": "s", "urgency": "high",
                                         "request_type": request_type})
    db.set_handoff_reason(cid, "customer_button")
    if replies:
        assert db.pickup(cid, actor)
        for text in replies:
            assert db.staff_reply(cid, actor, text)
        assert db.handback(cid, actor)  # the colleague is done: the chat leaves the Inbox queue
    if deleted:
        db.delete_conversation(cid)
    return cid


# --- the library ------------------------------------------------------------------------------------------------------

def test_templates_are_filtered_by_topic_and_language_and_fall_back_to_general():
    db.add_reply_template(ANA, "no_communication", "en", "Offline", "We are checking your tracker.")
    db.add_reply_template(ANA, "billing", "en", "Invoice", "We will resend your invoice.")
    db.add_reply_template(ANA, "general", "both", "Thanks", "Thank you for your patience.")
    db.add_reply_template(ANA, "no_communication", "el", "Εκτός", "Ελέγχουμε τη συσκευή σας.")
    got = db.reply_templates("no_communication", "en")
    assert [t["title"] for t in got] == ["Offline", "Thanks"]  # the topic's own first, then the general ones
    assert [t["title"] for t in db.reply_templates("no_communication", "el")] == ["Εκτός", "Thanks"]
    assert [t["title"] for t in db.reply_templates("billing", "en")] == ["Invoice", "Thanks"]
    assert set(got[0]) >= {"id", "topic", "language", "title", "body"}


def test_a_template_is_archived_never_deleted_or_edited():
    keep = db.add_reply_template(ANA, "other", "en", "Keep", "Kept text.")
    gone = db.add_reply_template(ANA, "other", "en", "Gone", "Old text.")
    assert db.archive_reply_template(gone, BEN) is True
    assert db.archive_reply_template(gone, BEN) is False  # already archived
    assert db.archive_reply_template(99999, BEN) is False
    assert [t["id"] for t in db.reply_templates("other", "en")] == [keep]
    with db.connect(write=True) as conn:
        with pytest.raises(db.DBError):
            conn.execute("DELETE FROM reply_templates WHERE id = ?", (keep,))
    with db.connect(write=True) as conn:
        with pytest.raises(db.DBError):
            conn.execute("UPDATE reply_templates SET body = 'changed' WHERE id = ?", (keep,))


@pytest.mark.parametrize("args, message", [
    (("nonsense", "en", "T", "Body"), "topic"),
    (("other", "klingon-xx-yy-zz", "T", "Body"), "language"),
    (("other", "en", "", "Body"), "title"),
    (("other", "en", "x" * 81, "Body"), "title"),
    (("other", "en", "T", "   "), "text"),
    (("other", "en", "T", "x" * (config.MAX_INPUT_CHARS + 1)), "text"),
])
def test_a_bad_template_is_refused_with_a_clear_message(args, message):
    with pytest.raises(ValueError, match=message):
        db.add_reply_template(ANA, *args)


def test_personal_details_are_redacted_when_a_template_is_saved():
    tid = db.add_reply_template(ANA, "other", "en", "Call", "Call me on 6912345678 or write to ana@example.com")
    body = db.reply_templates("other", "en")[0]["body"]
    assert tid and "6912345678" not in body and "ana@example.com" not in body and "[PHONE]" in body


def test_default_templates_are_added_once_and_archived_ones_stay_gone():
    db.ensure_default_reply_templates()
    first = db.reply_templates("no_communication", "en")
    assert first and all(t["body"].strip() for t in first)
    assert db.reply_templates("no_communication", "el") and db.reply_templates("billing", "en")
    db.ensure_default_reply_templates()  # a second start-up adds nothing
    assert db.reply_templates("no_communication", "en") == first
    db.archive_reply_template(first[0]["id"], ANA)
    db.ensure_default_reply_templates()  # an editor's archive is respected
    assert first[0]["id"] not in [t["id"] for t in db.reply_templates("no_communication", "en")]


# --- collective experience --------------------------------------------------------------------------------------------

def test_past_replies_are_merged_counted_and_ranked():
    _chat(replies=["We are checking your tracker.", "Is it plugged in?"], actor=ANA)
    _chat(replies=["We are checking your tracker."], actor=BEN)
    _chat(replies=["We are checking your tracker.", "Please restart the car."], actor=CAT)
    current = _chat()
    got = db.past_staff_replies("no_communication", "en", exclude_conversation=current)
    assert [(r["text"], r["uses"]) for r in got][:1] == [("We are checking your tracker.", 3)]
    assert {r["text"] for r in got} == {"We are checking your tracker.", "Is it plugged in?", "Please restart the car."}
    assert [r["uses"] for r in got] == sorted((r["uses"] for r in got), reverse=True)


def test_past_replies_stay_on_topic_and_language_and_skip_this_and_deleted_chats():
    this = _chat(replies=["From the chat I am answering now."])
    _chat(request_type="billing", replies=["A billing answer."])
    _chat(language="el", replies=["Μια απάντηση."])
    _chat(replies=["A deleted chat's answer."], deleted=True)
    _chat(replies=["The one that counts."])
    got = db.past_staff_replies("no_communication", "en", exclude_conversation=this)
    assert [r["text"] for r in got] == ["The one that counts."]
    assert [r["text"] for r in db.past_staff_replies("no_communication", "el", exclude_conversation=this)] == ["Μια απάντηση."]


def test_past_replies_never_say_who_wrote_them_and_are_limited():
    for n in range(12):
        _chat(replies=[f"Reply number {n}."])
    got = db.past_staff_replies("no_communication", "en", limit=8)
    assert len(got) == 8
    for row in got:
        assert set(row) == {"text", "uses"} and "@" not in repr(row)  # no author, so it reads as shared experience


# --- the Inbox page ---------------------------------------------------------------------------------------------------

from streamlit.testing.v1 import AppTest  # noqa: E402

from tests.test_takeover import INBOX, _handed_off  # noqa: E402


def _inbox(sign_in, who=ANA, pick_up=True):
    """A handed-off chat (topic "other", language en) opened in the Inbox by `who`, who has picked it up."""
    ss, _, _ = _handed_off()
    sign_in(who, "editor")
    at = AppTest.from_file(INBOX).run(timeout=30)
    if pick_up:
        at.button(key="pickup").click().run(timeout=30)
    assert not at.exception
    return ss.conversation_id, at


def _button(at, key):
    return next((b for b in at.button if b.key == key), None)


def test_suggestions_appear_only_to_the_person_holding_the_chat(sign_in):
    tid = db.add_reply_template(ANA, "other", "en", "Hello", "Hello, I am looking into it.")
    _, at = _inbox(sign_in, pick_up=False)
    assert _button(at, f"use_tpl_{tid}") is None  # nobody holds the chat yet
    at.button(key="pickup").click().run(timeout=30)
    assert _button(at, f"use_tpl_{tid}") is not None


def test_use_fills_the_reply_box_and_sends_nothing(sign_in):
    tid = db.add_reply_template(ANA, "other", "en", "Hello", "Hello, I am looking into it.")
    db.add_reply_template(ANA, "billing", "en", "Invoice", "Billing only.")  # another topic: not offered
    cid, at = _inbox(sign_in)
    assert _button(at, "use_tpl_" + str(tid + 1)) is None
    _button(at, f"use_tpl_{tid}").click().run(timeout=30)
    assert at.text_area(key=f"reply_text_{cid}").value == "Hello, I am looking into it."
    assert not any(m.get("staff") for m in db.load_messages(cid))  # filled, not sent
    next(b for b in at.button if b.label == "Send").click().run(timeout=30)  # the form's own Send button
    assert db.load_messages(cid)[-1]["content"][0]["text"] == "Hello, I am looking into it."


def test_past_replies_are_offered_with_their_use_count(sign_in):
    for _ in range(2):
        _chat(request_type="other", replies=["We are checking your tracker."], actor=BEN)
    cid, at = _inbox(sign_in)
    assert any("used 2 times" in c.value for c in at.caption)
    _button(at, "use_past_0").click().run(timeout=30)
    assert at.text_area(key=f"reply_text_{cid}").value == "We are checking your tracker."
    assert not any(m.get("staff") for m in db.load_messages(cid))


def test_a_good_past_reply_can_be_saved_as_a_template(sign_in):
    _chat(request_type="other", replies=["We are checking your tracker."], actor=BEN)
    _, at = _inbox(sign_in)
    _button(at, "save_past_0").click().run(timeout=30)
    assert not at.exception
    saved = db.reply_templates("other", "en")
    assert [t["body"] for t in saved] == ["We are checking your tracker."] and saved[0]["title"].startswith("We are checking")


def test_an_editor_can_add_and_archive_a_template_on_the_page(sign_in):
    _, at = _inbox(sign_in)
    at.selectbox(key="tpl_topic").set_value("other")
    at.selectbox(key="tpl_language").set_value("en")
    at.text_input(key="tpl_title").set_value("Thanks")
    at.text_area(key="tpl_text").set_value("Thank you for waiting.")
    _button(at, "tpl_add").click().run(timeout=30)
    assert not at.exception
    (template,) = db.reply_templates("other", "en")
    assert template["title"] == "Thanks" and template["body"] == "Thank you for waiting."
    _button(at, f"archive_tpl_{template['id']}").click().run(timeout=30)
    assert db.reply_templates("other", "en") == []


def test_a_bad_template_shows_the_reason_and_saves_nothing(sign_in):
    _, at = _inbox(sign_in)
    at.text_area(key="tpl_text").set_value("Some text")  # no title
    _button(at, "tpl_add").click().run(timeout=30)
    assert any("title" in e.value for e in at.error) and db.reply_templates("other", "en") == []
