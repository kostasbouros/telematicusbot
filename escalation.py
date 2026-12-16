"""Support requests and human handoffs: a ticket in SQLite."""
import handoff_mail
import handoff_mcp
import store as db  # the data API: the app has no other way to its data
from guardrails import redact_pii


def create_handoff(conversation_id, kind, fields, contact=None, idempotency_key=None, max_tickets=None, product=None,
                   transcript=None):
    """kind is 'request' (create_support_request) or 'escalation' (escalate_to_human). Returns the ticket id.

    Fields are PII-redacted except 'payload', which is JSON pre-redacted at field level to prevent corruption.
    `contact` holds the customer's real phone, plate and name, resolved from their tokens by the caller, so staff
    can call back: those three columns are the only real PII stored.
    transcript: [(who, text)] of the chat so far, for the Zoho Desk ticket only (already redacted as stored)."""
    clean = {key: redact_pii(value) if (isinstance(value, str) and key != "payload") else value for key, value in fields.items()}
    ticket = db.create_ticket(conversation_id, kind, clean | (contact or {}), idempotency_key, max_tickets)
    if handoff_mail.enabled():  # staff email (handoff_mail.py); never shown to the customer or sent to a model
        handoff_mail.notify(ticket, db.request_number(ticket), conversation_id,
                            {k: v for k, v in clean.items() if k != "payload"} | (contact or {})
                            | {"kind": kind, "product": product})
    if handoff_mcp.enabled():  # mirror to Zoho Desk (handoff_mcp.py); same details as the email, same once-per-ticket rule
        handoff_mcp.notify(ticket, db.request_number(ticket), conversation_id,
                           {k: v for k, v in clean.items() if k != "payload"} | (contact or {})
                           | {"kind": kind, "product": product, "transcript": transcript or []})
    return ticket
