"""Handoff email (handoff_mail.py, decided 2026-12-15): staff are emailed once per new ticket, with full details; the
address never reaches the customer screen or a model; failures log only a class name. Mail server always faked."""
import logging

import pytest

import app_settings
import config
import handoff_mail
from chatbot import ChatBot
from fakes import FakeClient, message, session, text, tool_use

STAFF = "callback-desk@example.com"  # synthetic: the real address lives only in Admin > Settings


@pytest.fixture
def mail_on(monkeypatch):
    monkeypatch.setattr(config, "HANDOFF_NOTIFY_EMAILS", [STAFF])
    monkeypatch.setattr(config, "SMTP_HOST", "smtp.example.com")
    monkeypatch.setattr(config, "SMTP_FROM", "eva-noreply@example.com")
    monkeypatch.setattr(config, "SMTP_TLS", "starttls")
    sent = []
    monkeypatch.setattr(handoff_mail, "_spawn", lambda target, *args: sent.append(args))
    monkeypatch.setattr(handoff_mail, "_SENT", set())
    return sent


class FakeSMTP:
    log = []

    def __init__(self, host, port, timeout=None, context=None):
        FakeSMTP.log.append(("connect", host, port, timeout))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self, context=None):
        FakeSMTP.log.append(("starttls",))

    def login(self, user, password):
        FakeSMTP.log.append(("login", user))

    def send_message(self, msg):
        FakeSMTP.log.append(("send", msg["To"]))


def _bot(*replies):
    ss = session()
    ss.lang = "en"
    ss.disclosure_shown_at = "2026-12-15T10:00:00+00:00"
    bot = ChatBot(ss, FakeClient(*replies))
    ss.pii.update({"[PHONE_1]": "6912345678", "[NAME_1]": "Maria Test"})
    return ss, bot


def test_off_by_default_sends_nothing(monkeypatch):
    assert not handoff_mail.enabled()
    sent = []
    monkeypatch.setattr(handoff_mail, "_spawn", lambda *a: sent.append(a))
    _, bot = _bot()
    bot.request_human("customer_button")
    assert sent == []


def test_button_ticket_emails_staff_once_with_full_details(mail_on):
    ss, bot = _bot()
    ss.pii.update({"[PLATE_1]": "ΙΚΧ-1234"})
    ticket = bot.request_human("customer_button")
    assert len(mail_on) == 1
    ticket_id, msg = mail_on[0]
    body = msg.get_content()
    assert ticket_id == ticket and msg["To"] == STAFF
    assert "REQ-" in msg["Subject"] and "6912345678" in body and "Maria Test" in body and "ΙΚΧ-1234" in body
    assert "payload" not in body.lower()
    bot.request_human("customer_button")  # the same ticket again: no second email
    assert len(mail_on) == 1


def test_email_summary_and_reason_hold_the_real_values_not_tokens(mail_on):
    """Evaluation 2026-12-18 #1: staff read the email, so [NAME_1] / [PLATE_1] in the text must be resolved there. The
    stored ticket text stays redacted."""
    ss, bot = _bot()
    ss.pii.update({"[PLATE_1]": "ΙΚΧ-1234"})
    bot.handle_tool_use("escalate_to_human", {
        "reason": "[NAME_1] is angry", "summary": "Customer [NAME_1] reports no GPS on [PLATE_1], call [PHONE_1]",
        "urgency": "high", "contact_phone": "[PHONE_1]"})
    body = mail_on[0][1].get_content()
    assert "Customer Maria Test reports no GPS on ΙΚΧ-1234, call 6912345678" in body
    assert "Maria Test is angry" in body and "_1]" not in body


def test_model_escalation_emails_with_product_and_urgency(mail_on):
    ss, bot = _bot()
    ss.product = "product-a"
    result = bot.handle_tool_use("escalate_to_human", {"reason": "theft", "summary": "Vehicle stolen",
                                                       "urgency": "high", "contact_phone": "[PHONE_1]"})
    assert result["request_number"].startswith("REQ-")
    msg = mail_on[0][1]
    assert "[URGENT]" in msg["Subject"] and "Product: product-a" in msg.get_content()
    assert STAFF not in str(result)  # the tool result goes back to the model


def test_address_never_reaches_the_model_or_the_customer(mail_on):
    ss, bot = _bot(message(tool_use("escalate_to_human", {"reason": "angry", "summary": "s", "urgency": "low",
                                                          "contact_phone": "[PHONE_1]"})),
                   message(text("A colleague will call you.")))
    bot.process_user_input("I want a person, call me on 6912345678", config.MODEL)
    assert mail_on
    calls = repr(bot.client.calls)
    assert STAFF not in calls and STAFF not in repr(ss.display)


def test_send_uses_starttls_and_login(monkeypatch, mail_on):
    monkeypatch.setattr(config, "SMTP_USERNAME", "eva")
    monkeypatch.setattr(config, "SMTP_PASSWORD", "synthetic")
    monkeypatch.setattr(handoff_mail.smtplib, "SMTP", FakeSMTP)
    FakeSMTP.log = []
    handoff_mail._send(handoff_mail.compose("REQ-ABC123", 7, {"kind": "request"}))
    assert [entry[0] for entry in FakeSMTP.log] == ["connect", "starttls", "login", "send"]
    assert FakeSMTP.log[0][3] == handoff_mail.TIMEOUT_S


def test_no_tls_only_for_localhost(monkeypatch, mail_on):
    monkeypatch.setattr(config, "SMTP_TLS", "none")
    monkeypatch.setattr(handoff_mail.smtplib, "SMTP", FakeSMTP)
    with pytest.raises(ValueError):
        handoff_mail._send(handoff_mail.compose("REQ-1", 1, {}))
    monkeypatch.setattr(config, "SMTP_HOST", "localhost")
    FakeSMTP.log = []
    handoff_mail._send(handoff_mail.compose("REQ-1", 1, {}))
    assert [entry[0] for entry in FakeSMTP.log] == ["connect", "send"]


def test_failure_logs_only_the_class_and_allows_a_retry(monkeypatch, mail_on, caplog):
    class Refused(FakeSMTP):
        def send_message(self, msg):
            raise OSError(f"550 mailbox {STAFF} unavailable")
    monkeypatch.setattr(handoff_mail.smtplib, "SMTP", Refused)
    handoff_mail._SENT.add(41)
    with caplog.at_level(logging.WARNING, logger="eva.handoff_mail"):
        handoff_mail._deliver(41, handoff_mail.compose("REQ-1", 1, {"contact_phone": "6912345678"}))
    assert "OSError" in caplog.text
    assert STAFF not in caplog.text and "6912345678" not in caplog.text and "smtp.example.com" not in caplog.text
    assert 41 not in handoff_mail._SENT


@pytest.mark.parametrize("name, value, ok", [
    ("HANDOFF_NOTIFY_EMAILS", "a@example.com, b@example.org", True),
    ("HANDOFF_NOTIFY_EMAILS", "", True),
    ("HANDOFF_NOTIFY_EMAILS", "not-an-address", False),
    ("SMTP_FROM", "eva@example.com", True),
    ("SMTP_FROM", "a@example.com,b@example.com", False),
    ("SMTP_HOST", "", True),
    ("SMTP_HOST", "smtp example.com", False),
    ("SMTP_TLS", "none", True),
])
def test_settings_validation(name, value, ok):
    _, problem = app_settings.validate(name, value)
    assert (problem is None) is ok
    assert name in app_settings.EDITABLE


def test_no_real_address_is_committed():
    """The repository is public: the staff address is set in Admin > Settings, never in code or docs."""
    assert app_settings.SETTINGS["HANDOFF_NOTIFY_EMAILS"].default == ""


def test_an_update_to_an_open_request_emails_staff_each_time_with_real_values(mail_on):
    ss, bot = _bot()
    ss.pii["[PLATE_1]"] = "IKX-1234"
    bot._customer_text = lambda: "[PHONE_1] [PLATE_1]"
    bot._yes_to_readback = lambda params: True
    bot.handle_tool_use("create_support_request", {
        "request_type": "battery", "plate": "[PLATE_1]", "summary": "Battery drains", "contact_name": "",
        "contact_phone": "[PHONE_1]", "preferred_contact_time": "", "language": "en", "urgency": "medium"})
    mail_on.clear()
    bot.handle_tool_use("update_request", {"note": "Also asks about [PLATE_1] warranty", "plate": "", "urgency": "unchanged"})
    bot.handle_tool_use("update_request", {"note": "Now it will not start", "plate": "", "urgency": "high"})
    assert len(mail_on) == 2  # one ticket, but each follow-up reaches staff
    subject, body = mail_on[0][1]["Subject"], mail_on[0][1].get_content()
    assert "update" in subject.lower() and "IKX-1234" in body and "[PLATE_1]" not in body
    assert "[URGENT]" in mail_on[1][1]["Subject"]
