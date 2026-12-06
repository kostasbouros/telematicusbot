"""Support requests and human handoffs: a ticket in SQLite."""
import db
from guardrails import redact_pii


def create_handoff(conversation_id, kind, fields, contact=None, idempotency_key=None):
    """kind is 'request' (create_support_request) or 'escalation' (escalate_to_human). Returns the ticket id.

    Every field the model wrote is PII-redacted. `contact` holds the customer's real phone, plate and name, resolved
    from their tokens by the caller, so staff can call back: those three columns are the only real PII stored."""
    clean = {key: redact_pii(value) if isinstance(value, str) else value for key, value in fields.items()}
    return db.create_ticket(conversation_id, kind, clean | (contact or {}), idempotency_key)
