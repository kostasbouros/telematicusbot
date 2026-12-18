"""Evaluation 2026-12-18 #8 #10: contact details are asked once per chat, and every ticket the model files is read back
and confirmed first, in code (not in the prompt)."""
import db
from chatbot import ChatBot
from fakes import FakeClient, session

ESCALATION = {"reason": "false alerts", "summary": "Three night alarms", "urgency": "high", "contact_phone": "[PHONE_1]"}
REQUEST = {"request_type": "battery", "plate": "[PLATE_1]", "summary": "Battery drains", "contact_name": "[NAME_1]",
           "contact_phone": "[PHONE_1]", "preferred_contact_time": "", "language": "en", "urgency": "medium"}


def _chat():
    ss = session()
    ss.lang = "en"
    bot = ChatBot(ss, FakeClient())
    ss.pii = {"[PHONE_1]": "6912345678", "[PLATE_1]": "IKX-1234", "[PLATE_2]": "ZZZ-9999", "[NAME_1]": "Maria"}
    bot._customer_text = lambda: "[PHONE_1] [PLATE_1] [PLATE_2] [NAME_1]"
    bot._yes_to_readback = lambda params: False
    return ss, bot


def test_a_second_request_reuses_the_phone_and_name_already_given():
    ss, bot = _chat()
    bot._confirmed = lambda: True
    bot.handle_tool_use("create_support_request", REQUEST)
    second = bot.handle_tool_use("create_support_request", REQUEST | {
        "plate": "[PLATE_2]", "summary": "Other vehicle: no signal", "request_type": "no_communication",
        "contact_phone": "", "contact_name": ""})
    assert "request_number" in second  # no "phone is required": the chat already has it
    newest = db.list_tickets(ss.conversation_id)[0]
    assert newest["contact_phone"] == "6912345678" and newest["contact_name"] == "Maria" and newest["plate"] == "ZZZ-9999"


def test_nothing_known_still_asks_for_the_phone():
    ss, bot = _chat()
    bot._confirmed = lambda: True
    out = bot.handle_tool_use("create_support_request", REQUEST | {"contact_phone": ""})
    assert "error" in out and db.list_tickets(ss.conversation_id) == []
