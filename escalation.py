"""Support requests and human handoffs: a ticket in SQLite."""
import store as db  # the data API: the app has no other way to its data
from guardrails import redact_pii


def create_handoff(conversation_id, kind, fields, contact=None, idempotency_key=None, max_tickets=None):
    """kind is 'request' (create_support_request) or 'escalation' (escalate_to_human). Returns the ticket id.

    Fields are PII-redacted except 'payload', which is JSON pre-redacted at field level to prevent corruption.
    `contact` holds the customer's real phone, plate and name, resolved from their tokens by the caller, so staff
    can call back: those three columns are the only real PII stored."""
    clean = {key: redact_pii(value) if (isinstance(value, str) and key != "payload") else value for key, value in fields.items()}
    return db.create_ticket(conversation_id, kind, clean | (contact or {}), idempotency_key, max_tickets)
