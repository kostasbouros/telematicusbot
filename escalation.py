"""Support requests and human handoffs: a ticket in SQLite."""
import json

import handoff_mail
import handoff_mcp
import store as db  # the data API: the app has no other way to its data
from guardrails import known_tokens, redact_pii, unmask


def create_handoff(conversation_id, kind, fields, contact=None, idempotency_key=None, max_tickets=None, product=None,
                   transcript=None, pii=None):
    """kind is 'request' (create_support_request) or 'escalation' (escalate_to_human). Returns the ticket id.

    Fields are PII-redacted except 'payload', which is JSON pre-redacted at field level to prevent corruption.
    `contact` holds the customer's real phone, plate and name, resolved from their tokens by the caller, so staff
    can call back: those three columns are the only real PII stored.
    transcript: [(who, text)] of the chat so far, for the Zoho Desk ticket only (already redacted as stored).
    pii: the chat's token -> real value map. The stored ticket text stays redacted; the staff email and the Desk
    record get summary and reason with their tokens resolved (the same real details they already carry)."""
    clean = {key: redact_pii(value) if (isinstance(value, str) and key != "payload") else value for key, value in fields.items()}
    used = {t for key in ("summary", "reason", "payload") for t in known_tokens(clean.get(key) or "")}
    if token_map := {t: pii[t] for t in sorted(used) if (pii or {}).get(t)}:  # editors resolve the text with it
        clean["token_map"] = json.dumps(token_map, ensure_ascii=False)
    ticket = db.create_ticket(conversation_id, kind, clean | (contact or {}), idempotency_key, max_tickets)
    outgoing = {k: unmask(v, pii or {}) if k in ("summary", "reason") else v for k, v in clean.items() if k != "payload"}
    details = outgoing | (contact or {}) | {"kind": kind, "product": product}
    if handoff_mail.enabled(details):  # staff email (handoff_mail.py); never shown to the customer or sent to a model
        handoff_mail.notify(ticket, db.request_number(ticket), conversation_id, details)
    if handoff_mcp.enabled() and details.get("request_type") != "privacy_request":  # its own queue, not Desk's  # mirror to Zoho Desk (handoff_mcp.py); same details as the email, same once-per-ticket rule
        handoff_mcp.notify(ticket, db.request_number(ticket), conversation_id,
                           outgoing | (contact or {})
                           | {"kind": kind, "product": product, "transcript": transcript or []})
    return ticket


def update_handoff(conversation_id, ticket_id, note, plate=None, urgency=None, pii=None, product=None):
    """A follow-up on an open request: a dated note on the same ticket (redacted like the rest), the plate if the ticket
    had none, urgency only up, and one staff email. The Zoho Desk ticket is not changed (no comment call is known)."""
    note = redact_pii(note)
    used = {t: pii[t] for t in sorted(known_tokens(note)) if (pii or {}).get(t)}
    db.update_ticket(conversation_id, ticket_id, note, plate=plate, urgency=urgency,
                     token_map=json.dumps(used, ensure_ascii=False) if used else None)
    if handoff_mail.enabled():
        handoff_mail.notify((ticket_id, hash(note)), db.request_number(ticket_id), conversation_id,  # own key: one mail per note
                            {"kind": "update", "summary": unmask(note, pii or {}), "urgency": urgency, "product": product,
                             "update": True})
