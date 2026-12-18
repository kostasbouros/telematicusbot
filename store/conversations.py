"""Chat conversations, messages and tickets over HTTP (API prompt 4, slice 1). Same names, arguments and results as db.

A conversation the session's proofs do not open is a 404 from the API: reads answer what db answers for a missing row
(None, []), a field update does nothing (as an UPDATE of a missing id does), and a write that needs the row fails like a
foreign key (db.IntegrityError), so callers see nothing new."""
import uuid

import db
from store import client, codec

MISSING = object()


def _key():
    """A fresh Idempotency-Key per call: the client's one retry of this call reuses it, so a timeout never doubles a write."""
    return uuid.uuid4().hex


def _call(method, path, **kwargs):
    return client.get().request(method, path, proofs=True, **kwargs)


def _need_row(value):
    if value is MISSING:
        raise db.IntegrityError("conversation not found")
    return value


def create_conversation(title="", lesson_ids=(), content_revision_ids=(), language="el", client_ip=None,
                        user_agent=None, disclosure_shown_at=None, publication_id=None, seed_renderer_version=1,
                        knowledge_tokens=None, resume_hash=None, product=None, continued_from=None):
    body = {"title": title, "lesson_ids": list(lesson_ids), "content_revision_ids": list(content_revision_ids),
            "language": language, "client_ip": client_ip, "user_agent": user_agent,
            "disclosure_shown_at": disclosure_shown_at, "publication_id": publication_id,
            "seed_renderer_version": seed_renderer_version, "knowledge_tokens": knowledge_tokens,
            "resume_hash": resume_hash, "product": product, "continued_from": continued_from}
    return codec.field(_call("POST", "/v1/conversations", body=body, key=_key()), "id", int)


def get_conversation(conversation_id):
    admin = client.staff_identity() is not None
    return client.get().request("GET", f"/v1/conversations/{conversation_id}", proofs=not admin, admin=admin,
                                absent={"not_found": None})


def set_conversation_language(conversation_id, language):
    _call("PATCH", f"/v1/conversations/{conversation_id}", body={"language": language}, absent={"not_found": None})


def set_handoff_reason(conversation_id, reason):
    _call("PATCH", f"/v1/conversations/{conversation_id}", body={"handoff_reason": reason}, absent={"not_found": None})


def end_conversation(conversation_id, outcome):
    _call("PATCH", f"/v1/conversations/{conversation_id}", body={"outcome": outcome}, absent={"not_found": None})


def delete_conversation(conversation_id):
    _call("DELETE", f"/v1/conversations/{conversation_id}", absent={"not_found": None})


def load_messages(conversation_id):
    body = _call("GET", f"/v1/conversations/{conversation_id}/messages", absent={"not_found": {"items": []}})
    return codec.field(body, "items", list)


def append_messages(conversation_id, messages, hidden=False, model=None, safety_category=None, grounding_flags=None,
                    output_flags=None, status=None, fallback=None, source_ids=None):
    body = {"messages": messages, "hidden": hidden, "model": model, "safety_category": safety_category,
            "grounding_flags": grounding_flags, "output_flags": output_flags, "status": status, "fallback": fallback,
            "source_ids": source_ids}
    answer = _call("POST", f"/v1/conversations/{conversation_id}/messages", body=body, key=_key(),
                   absent={"not_found": MISSING})
    return _need_row(answer) if answer is MISSING else answer.get("id")


def create_ticket(conversation_id, kind, fields, idempotency_key=None, max_tickets=None):
    body = {"kind": kind, "fields": dict(fields), "idempotency_key": idempotency_key, "max_tickets": max_tickets}
    answer = _call("POST", f"/v1/conversations/{conversation_id}/tickets", body=body, key=_key(),
                   absent={"not_found": MISSING})
    return _need_row(answer) if answer is MISSING else codec.field(answer, "id", int)


def update_ticket(conversation_id, ticket_id, note, plate=None, urgency=None, token_map=None):
    body = {"note": note, "plate": plate, "urgency": urgency, "token_map": token_map}
    answer = _call("POST", f"/v1/conversations/{conversation_id}/tickets/{ticket_id}/updates", body=body, key=_key(),
                   absent={"not_found": MISSING})
    return _need_row(answer) if answer is MISSING else codec.field(answer, "id", int)


def ticket_by_key(conversation_id, idempotency_key):
    body = _call("GET", f"/v1/conversations/{conversation_id}/tickets", params={"idempotency_key": idempotency_key},
                 absent={"not_found": {"items": []}})
    items = codec.field(body, "items", list)
    return items[0]["id"] if items else None


def list_tickets(conversation_id=None, limit=-1):
    if conversation_id is None:  # every ticket is the staff list (GET /v1/tickets, admin scope)
        from store import staff_portal
        return staff_portal.list_tickets(None, limit)
    body = _call("GET", f"/v1/conversations/{conversation_id}/tickets", absent={"not_found": {"items": []}})
    return codec.field(body, "items", list)


def request_number(ticket_id):
    body = _call("GET", f"/v1/tickets/{ticket_id}/request-number", absent={"not_found": None})
    return None if body is None else body.get("request_number")
