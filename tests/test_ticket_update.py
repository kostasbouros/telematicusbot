"""Evaluation 2026-12-18 #6 #12 #14: a follow-up on an open request is a note on that ticket, not a second ticket.
Data layer first: db.update_ticket (reached over the API like every chat call)."""
import json

import db
from chatbot import ChatBot
from fakes import FakeClient, session


def _ticket(**fields):
    cid = db.create_conversation("c")
    return cid, db.create_ticket(cid, "request", {"summary": "Battery drains", "urgency": "medium"} | fields)


def test_an_update_adds_a_dated_note_to_the_same_ticket():
    cid, tid = _ticket()
    db.update_ticket(cid, tid, "Customer asks if it is covered by the warranty")
    rows = db.list_tickets(cid)
    assert len(rows) == 1  # no second ticket
    assert rows[0]["summary"].startswith("Battery drains")
    assert "Customer asks if it is covered by the warranty" in rows[0]["summary"]
    assert "[Update " in rows[0]["summary"]  # when it was added


def test_a_plate_given_later_fills_an_empty_plate_but_never_replaces_one():
    cid, tid = _ticket()  # filed with no plate
    db.update_ticket(cid, tid, "plate given", plate="IKX-1234")
    assert db.list_tickets(cid)[0]["plate"] == "IKX-1234"
    db.update_ticket(cid, tid, "another plate", plate="ZZZ-9999")
    assert db.list_tickets(cid)[0]["plate"] == "IKX-1234"


def test_urgency_can_only_go_up():
    cid, tid = _ticket()
    db.update_ticket(cid, tid, "now urgent", urgency="high")
    assert db.list_tickets(cid)[0]["urgency"] == "high"
    db.update_ticket(cid, tid, "calmer", urgency="low")
    assert db.list_tickets(cid)[0]["urgency"] == "high"


def test_token_maps_merge_so_editors_can_read_the_note():
    cid, tid = _ticket(token_map=json.dumps({"[PHONE_1]": "6912345678"}))
    db.update_ticket(cid, tid, "call [PLATE_1]", token_map=json.dumps({"[PLATE_1]": "IKX-1234"}))
    assert json.loads(db.list_tickets(cid)[0]["token_map"]) == {"[PHONE_1]": "6912345678", "[PLATE_1]": "IKX-1234"}


def test_a_ticket_of_another_chat_cannot_be_updated():
    cid, _ = _ticket()
    _, other = _ticket()
    try:
        db.update_ticket(cid, other, "not mine")
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError")
    assert "not mine" not in db.list_tickets()[0]["summary"] + db.list_tickets()[1]["summary"]


# --- the chat: update_request, and one ticket per fault ----------------------------------------------------------

PHONE = {"[PHONE_1]": "6912345678"}


def _chat():
    ss = session()
    ss.lang = "en"
    ss.disclosure_shown_at = "2026-12-06T10:00:00+00:00"
    bot = ChatBot(ss, FakeClient())
    ss.pii = PHONE | {"[PLATE_1]": "IKX-1234", "[PLATE_2]": "ZZZ-9999"}  # after ChatBot(): it starts the chat's map empty
    bot._customer_text = lambda: "my phone [PHONE_1] plate [PLATE_1] plate [PLATE_2]"  # what the customer typed
    bot._yes_to_readback = lambda params: True  # the read-back has its own tests
    return ss, bot


def _file(bot, plate="", summary="Battery drains"):
    return bot.handle_tool_use("create_support_request", {
        "request_type": "battery" if plate else "how_to", "plate": plate, "summary": summary, "contact_name": "",
        "contact_phone": "[PHONE_1]", "preferred_contact_time": "", "language": "en", "urgency": "medium"})


def _update(bot, note, plate="", urgency="unchanged", **extra):
    return bot.handle_tool_use("update_request", {"note": note, "plate": plate, "urgency": urgency} | extra)


def test_update_request_adds_a_note_and_makes_no_second_ticket():
    ss, bot = _chat()
    first = _file(bot, "[PLATE_1]")
    out = _update(bot, "Asks about the warranty for [PLATE_1]")
    assert out["request_number"] == first["request_number"]
    tickets = db.list_tickets(ss.conversation_id)
    assert len(tickets) == 1 and "warranty" in tickets[0]["summary"]
    assert "IKX-1234" not in tickets[0]["summary"]  # stored redacted
    assert json.loads(tickets[0]["token_map"])["[PLATE_1]"] == "IKX-1234"  # editors read it with the map


def test_update_request_with_no_open_request_says_to_file_one_first():
    _, bot = _chat()
    out = _update(bot, "hello")
    assert "error" in out and "create_support_request" in out["error"]


def test_a_second_request_for_the_same_plate_is_refused_and_points_to_update_request():
    ss, bot = _chat()
    _file(bot, "[PLATE_1]")
    out = _file(bot, "[PLATE_1]", "Same fault again")
    assert "update_request" in out["error"]
    assert len(db.list_tickets(ss.conversation_id)) == 1


def test_a_plate_given_after_a_request_without_one_fills_it_and_is_not_a_new_ticket():
    ss, bot = _chat()  # REQ-A2SN7K in the evaluation: filed with no plate
    _file(bot, "")
    out = _update(bot, "plate given", plate="[PLATE_1]")
    assert "error" not in out
    tickets = db.list_tickets(ss.conversation_id)
    assert len(tickets) == 1 and tickets[0]["plate"] == "IKX-1234"
    again = _file(bot, "[PLATE_1]", "Same vehicle")
    assert "update_request" in again["error"]  # the plate now matches the open request


def test_a_different_plate_is_a_new_request():
    ss, bot = _chat()
    _file(bot, "[PLATE_1]")
    out = _file(bot, "[PLATE_2]", "Other vehicle")
    assert "error" not in out
    assert len(db.list_tickets(ss.conversation_id)) == 2


def test_the_model_cannot_name_a_ticket():
    _, bot = _chat()
    _file(bot, "[PLATE_1]")
    out = _update(bot, "x", ticket_id="1")
    assert "Unknown argument" in out["error"]  # the ticket comes from the session, never the model


def test_an_escalation_after_a_request_becomes_an_update_that_can_raise_urgency():
    ss, bot = _chat()
    _file(bot, "[PLATE_1]")
    out = bot.handle_tool_use("escalate_to_human", {"reason": "theft", "summary": "Car stolen", "urgency": "high",
                                                    "contact_phone": "[PHONE_1]"})
    assert "update_request" in out["error"]
    _update(bot, "Car stolen", urgency="high")
    assert [t["urgency"] for t in db.list_tickets(ss.conversation_id)] == ["high"]


def test_an_insult_alone_does_not_make_a_high_urgency_ticket():
    ss, bot = _chat()
    ss.abuse_turns = 1
    assert bot.safety_turn("fuck you, useless bot") is not None
    assert [t["urgency"] for t in db.list_tickets(ss.conversation_id)] == ["medium"]
