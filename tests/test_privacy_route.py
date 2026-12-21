"""Evaluation 2026-12-18 #11: a request to see or delete personal data has its own request type, queue and mailbox, and
MatiX never says whether data exists or promises deletion. The received time starts the one-month clock."""
import pytest
from streamlit.testing.v1 import AppTest

import config
import db
import handoff_mail
import handoff_mcp
import staff
import tools
from chatbot import ChatBot
from fakes import FakeClient, session
from tests.test_staff_rules import PAGES, _open, _shown

DPO = "privacy-desk@example.com"  # synthetic: the real address lives only in Admin > Settings
STAFF = "callback-desk@example.com"
PRIVACY = {"request_type": "privacy_request", "plate": "", "summary": "Customer asks to delete all their data",
           "contact_name": "[NAME_1]", "contact_phone": "[PHONE_1]", "preferred_contact_time": "", "language": "en",
           "urgency": "medium"}


@pytest.fixture
def mail_on(monkeypatch):
    for name, value in (("HANDOFF_NOTIFY_EMAILS", [STAFF]), ("SMTP_HOST", "smtp.example.com"),
                        ("SMTP_FROM", "eva-noreply@example.com"), ("SMTP_TLS", "starttls")):
        monkeypatch.setattr(config, name, value)
    sent = []
    monkeypatch.setattr(handoff_mail, "_spawn", lambda target, *args: sent.append(args))
    monkeypatch.setattr(handoff_mail, "_SENT", set())
    return sent


def _chat():
    ss = session()
    ss.lang = "en"
    bot = ChatBot(ss, FakeClient())
    ss.pii = {"[PHONE_1]": "6912345678", "[NAME_1]": "Maria Test"}
    bot._customer_text = lambda: "[PHONE_1] [NAME_1]"
    bot._confirmed = lambda: True  # the read-back has its own tests
    return ss, bot


def test_privacy_request_is_a_request_type_that_needs_no_plate():
    assert "privacy_request" in config.REQUEST_TYPES
    assert tools.validate_request(PRIVACY | {"contact_phone": "[PHONE_1]"}) is None


def test_the_reply_rules_come_with_the_request_number():
    ss, bot = _chat()
    out = bot.handle_tool_use("create_support_request", PRIVACY)
    message = out["message"].lower()
    assert out["request_number"].startswith("REQ-")
    assert "verif" in message and "one month" in message
    assert "do not" in message and "whether" in message and "delet" in message  # no confirming data, no promises


def test_privacy_mail_goes_only_to_the_privacy_address(mail_on, monkeypatch):
    monkeypatch.setattr(config, "PRIVACY_NOTIFY_EMAILS", [DPO])
    _, bot = _chat()
    bot.handle_tool_use("create_support_request", PRIVACY)
    assert len(mail_on) == 1 and mail_on[0][1]["To"] == DPO
    assert "privacy" in mail_on[0][1]["Subject"].lower() and "6912345678" in mail_on[0][1].get_content()


def test_privacy_mail_falls_back_to_the_staff_address_so_it_is_not_lost(mail_on):
    _, bot = _chat()
    bot.handle_tool_use("create_support_request", PRIVACY)
    assert mail_on[0][1]["To"] == STAFF


def test_a_normal_request_never_goes_to_the_privacy_address(mail_on, monkeypatch):
    monkeypatch.setattr(config, "PRIVACY_NOTIFY_EMAILS", [DPO])
    _, bot = _chat()
    bot.handle_tool_use("create_support_request", PRIVACY | {"request_type": "how_to", "summary": "How do I log in"})
    assert mail_on[0][1]["To"] == STAFF


def test_a_privacy_request_is_not_mirrored_to_zoho_desk(mail_on, monkeypatch):
    mirrored = []
    monkeypatch.setattr(handoff_mcp, "enabled", lambda: True)
    monkeypatch.setattr(handoff_mcp, "notify", lambda *a, **k: mirrored.append(a))
    _, bot = _chat()
    bot.handle_tool_use("create_support_request", PRIVACY)
    assert mirrored == []  # its own queue: support agents in Desk do not see it


@pytest.mark.parametrize("received, due", [
    ("2026-12-18 10:00:00", "2027-01-18"), ("2026-01-31 08:00:00", "2026-02-28"), ("2024-01-31 08:00:00", "2024-02-29"),
])
def test_one_month_deadline_from_the_received_time(received, due):
    assert staff.privacy_due(received) == due


def test_privacy_requests_have_their_own_table_with_a_due_date(sign_in):
    cid = db.create_conversation("c")
    db.create_ticket(cid, "request", {"request_type": "privacy_request", "summary": "delete my data",
                                      "contact_phone": "6912345678"})
    db.create_ticket(cid, "request", {"request_type": "how_to", "summary": "how to log in"})
    editor = _shown(_open("feedback", sign_in, role="editor"))
    assert "privacy_request" in editor and "due" in editor.lower() and "6912345678" in editor
    viewer = _shown(_open("feedback", sign_in, role="viewer", email="vera@example.com"))
    assert "6912345678" not in viewer and "hidden (editors only)" in viewer
