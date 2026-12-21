"""Handoff email (decided 2026-12-15): when a customer's request for a person becomes a ticket, email the staff
addresses in HANDOFF_NOTIFY_EMAILS with the full details, so someone can call back at once.

- Only escalation.create_handoff calls notify(); a repeated request that returns an existing ticket is mailed once.
- Sending runs in a background thread with a short timeout: a slow or broken mail server never delays or breaks the
  chat. Nothing here reaches the customer screen or a model.
- The body carries personal data (name, phone, plate), so the connection is encrypted unless the server is this
  machine. A failure is logged as its exception class only: never the address, server, body or server reply.
"""
import logging
import smtplib
import ssl
import threading
from email.message import EmailMessage

import config

log = logging.getLogger("eva.handoff_mail")
TIMEOUT_S = 10
_LOOPBACK = {"localhost", "127.0.0.1", "::1"}
_SENT = set()  # ticket ids mailed by this process
_SENT_LOCK = threading.Lock()

_LABELS = (("kind", "Kind"), ("urgency", "Urgency"), ("request_type", "Request type"), ("reason", "Reason"),
           ("summary", "Summary"), ("preferred_contact_time", "Preferred time"), ("language", "Language"),
           ("product", "Product"), ("contact_name", "Customer name"), ("contact_phone", "Phone"), ("contact_email", "Email"),
           ("plate", "Plate"))


def recipients(details=None):
    """A privacy request goes to the privacy contact when one is set, else to the staff addresses (never lost)."""
    if (details or {}).get("request_type") == "privacy_request" and config.PRIVACY_NOTIFY_EMAILS:
        return config.PRIVACY_NOTIFY_EMAILS
    return config.HANDOFF_NOTIFY_EMAILS


def enabled(details=None):
    return bool(recipients(details) and config.SMTP_HOST and config.SMTP_FROM)


def compose(request_number, conversation_id, details):
    """The email for one ticket. details: kind, urgency, reason, summary, contact fields, product, ..."""
    msg = EmailMessage()
    urgent = " [URGENT]" if details.get("urgency") in ("high", "urgent") else ""
    what = ("privacy request" if details.get("request_type") == "privacy_request"
            else "update to a request" if details.get("update") else "customer asks for a person")
    msg["Subject"] = f"MatiX: {what}{urgent} ({request_number or 'new request'})"
    msg["From"] = config.SMTP_FROM
    msg["To"] = ", ".join(recipients(details))
    lines = [f"Request: {request_number or '-'}", f"Conversation: #{conversation_id}"]
    lines += [f"{label}: {details[key]}" for key, label in _LABELS if details.get(key)]
    lines += ["", "Open the staff Inbox to see the conversation. This email holds personal data: do not forward it."]
    msg.set_content("\n".join(lines))
    return msg


def _send(msg):
    host, port, mode = config.SMTP_HOST, config.SMTP_PORT, config.SMTP_TLS
    if mode == "none" and host not in _LOOPBACK:
        raise ValueError("SMTP_TLS 'none' is allowed only for localhost")
    context = ssl.create_default_context()
    smtp = (smtplib.SMTP_SSL(host, port, timeout=TIMEOUT_S, context=context) if mode == "ssl"
            else smtplib.SMTP(host, port, timeout=TIMEOUT_S))
    with smtp:
        if mode == "starttls":
            smtp.starttls(context=context)
        if config.SMTP_USERNAME:
            smtp.login(config.SMTP_USERNAME, config.SMTP_PASSWORD)
        smtp.send_message(msg)


def _deliver(ticket_id, msg):
    try:
        _send(msg)
    except Exception as exc:  # never raise into the chat; log the class name only
        with _SENT_LOCK:
            _SENT.discard(ticket_id)
        log.error("handoff email failed: %s", type(exc).__name__, extra={"error_code": "handoff_mail_failed", "source": "mail"})


def _spawn(target, *args):
    threading.Thread(target=target, args=args, daemon=True, name="handoff-mail").start()


def notify(ticket_id, request_number, conversation_id, details):
    """Email staff about a new ticket, once per ticket. Returns True when a send was started."""
    if not ticket_id or not enabled(details):
        return False
    with _SENT_LOCK:
        if ticket_id in _SENT:
            return False
        _SENT.add(ticket_id)
    try:
        msg = compose(request_number, conversation_id, details)
    except Exception as exc:
        log.error("handoff email not composed: %s", type(exc).__name__, extra={"error_code": "handoff_mail_not_composed", "source": "mail"})
        return False
    _spawn(_deliver, ticket_id, msg)
    return True
