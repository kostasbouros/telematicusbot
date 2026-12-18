"""Chat conversations, messages and tickets (API prompt 4, slice 1). Every route wraps db unchanged; the chat scope only,
with conversation proofs (DESIGN 3.3), chat projections (3.4) and Idempotency-Key on the creating POSTs (5)."""
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

import db
from eva_api import chat, dbcall
from eva_api.auth import access
from eva_api.openapi import problems_for
from eva_api.problems import ProblemError

router = APIRouter()
CHAT = access(("chat",))
ERRORS = problems_for(401, 403, 404, 422, 429, 503, 500)


def _route(method, path, functions, name, summary, **extra):
    return getattr(router, method)(path, operation_id=name, tags=["chat"], summary=summary, responses=ERRORS,
                                   openapi_extra={"x-db-functions": functions, "x-min-role": "none",
                                                  "security": [{"bearerAuth": ["chat"]}]}, **extra)


class NewConversation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = ""
    lesson_ids: list[int] = []
    content_revision_ids: list[int] = []
    language: str = "el"
    client_ip: str | None = None  # write-only: never returned to the chat scope
    user_agent: str | None = None
    disclosure_shown_at: str | None = None
    publication_id: int | None = None
    seed_renderer_version: int = 1
    knowledge_tokens: int | None = None
    resume_hash: str | None = None
    product: str | None = Field(None, pattern=r"^[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?$")  # a product id or db.PRODUCT_UNSURE; None = scoping off
    continued_from: int | None = None  # the chat this one was moved from (product switch)


class ConversationPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    language: str | None = None
    handoff_reason: str | None = None
    outcome: str | None = None

    @field_validator("language", "handoff_reason", "outcome")
    @classmethod
    def _text(cls, value):
        if value is None:
            raise ValueError("null")
        return value


class NewMessages(BaseModel):
    model_config = ConfigDict(extra="forbid")
    messages: list[dict[str, Any]]  # content blocks are opaque: stored verbatim (CLAUDE.md: history equals what was sent)
    hidden: bool = False
    model: str | None = None
    safety_category: str | None = None
    grounding_flags: list[Any] | None = None
    output_flags: list[Any] | None = None
    status: str | None = None
    fallback: bool | None = None
    source_ids: list[int] | None = None

    @field_validator("messages")
    @classmethod
    def _shape(cls, messages):
        if any(m.get("role") not in ("user", "assistant") or "content" not in m for m in messages):
            raise ValueError("each message needs a role (user or assistant) and content")
        return messages


class NewTicket(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str
    fields: dict[str, Any]
    idempotency_key: str | None = None  # db's own per-conversation key, unrelated to the Idempotency-Key header
    max_tickets: int | None = None


class TicketUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str
    plate: str | None = None
    urgency: str | None = None
    token_map: str | None = None


@_route("post", "/v1/conversations", ["create_conversation"], "post_conversations", "Start a conversation", status_code=201)
def create_conversation(body: NewConversation, request: Request, principal=Depends(CHAT)):
    payload = body.model_dump()
    return chat.keyed(request, principal, "/v1/conversations", payload,
                      lambda: {"id": dbcall.call(db.create_conversation, **payload)},
                      headers=lambda body: {"Location": f"/v1/conversations/{body['id']}"})


@router.get("/v1/conversations/{id}", operation_id="get_conversations_id", tags=["chat", "staff-portal"],
            summary="One conversation (chat or staff projection)", responses=ERRORS,
            openapi_extra={"x-db-functions": ["get_conversation"], "x-min-role": "viewer (admin) or none (chat)",
                           "security": [{"bearerAuth": ["chat"]}, {"bearerAuth": ["admin:read"]}]})
def get_conversation(conversation_id: Annotated[int, Path(alias="id")], request: Request,
                     principal=Depends(access(("chat", "admin:read")))):
    if principal.kind == "chat":
        chat.authorise(request, conversation_id)
    elif not principal.actor or principal.role not in ("viewer", "editor", "admin", "translator"):
        raise ProblemError("actor_required")
    row = dbcall.call(db.get_conversation, conversation_id)
    if row is None:
        raise ProblemError("not_found")
    if principal.kind == "chat":
        return JSONResponse(chat.conversation(row))
    result = {key: (None if key in ("resume_hash", "device_hash") else value) for key, value in row.items()}
    if principal.role in ("viewer", "translator"):
        for key in ("client_ip", "user_agent"):
            result[key] = None
    return JSONResponse(result)


@_route("patch", "/v1/conversations/{id}",
        ["set_conversation_language", "set_handoff_reason", "end_conversation"], "patch_conversations_id",
        "Set the language, the handoff reason or the outcome (exactly one)")
def patch_conversation(conversation_id: Annotated[int, Path(alias="id")], body: ConversationPatch, request: Request, _=Depends(CHAT)):
    given = {k: getattr(body, k) for k in body.model_fields_set}
    if len(given) != 1:
        raise ProblemError("validation_failed", errors=[{"field": "body", "message": "exactly one field"}])
    chat.authorise(request, conversation_id)
    (name, value), = given.items()
    function = {"language": db.set_conversation_language, "handoff_reason": db.set_handoff_reason,
                "outcome": db.end_conversation}[name]
    dbcall.call(function, conversation_id, value)
    return {"id": conversation_id}


@_route("delete", "/v1/conversations/{id}", ["delete_conversation"], "delete_conversations_id",
        "Soft delete (hidden from the customer, kept for the audit until the retention purge)", status_code=204)
def delete_conversation(conversation_id: Annotated[int, Path(alias="id")], request: Request, _=Depends(CHAT)):
    chat.authorise(request, conversation_id)
    dbcall.call(db.delete_conversation, conversation_id)
    return Response(status_code=204)


@_route("get", "/v1/conversations/{id}/messages", ["load_messages"], "get_conversations_id_messages",
        "The whole history, oldest first (no staff_actor, only the boolean staff)")
def list_messages(conversation_id: Annotated[int, Path(alias="id")], request: Request, _=Depends(CHAT)):
    chat.authorise(request, conversation_id)
    return JSONResponse({"items": dbcall.call(db.load_messages, conversation_id)})


@_route("post", "/v1/conversations/{id}/messages", ["append_messages"], "post_conversations_id_messages",
        "Append messages (append-only: no PUT, PATCH or DELETE exists)", status_code=201)
def append_messages(conversation_id: Annotated[int, Path(alias="id")], body: NewMessages, request: Request, principal=Depends(CHAT)):
    chat.authorise(request, conversation_id)
    payload = body.model_dump(exclude_unset=True)
    return chat.keyed(request, principal, "/v1/conversations/{id}/messages", {"c": conversation_id, **payload},
                      lambda: {"id": dbcall.call(db.append_messages, conversation_id, **payload)})


@_route("get", "/v1/conversations/{id}/tickets", ["list_tickets", "ticket_by_key"], "get_conversations_id_tickets",
        "This chat's tickets, newest first; with idempotency_key: that key's ticket (0 or 1 item, id only)")
def list_conversation_tickets(conversation_id: Annotated[int, Path(alias="id")], request: Request, idempotency_key: str | None = None, _=Depends(CHAT)):
    chat.authorise(request, conversation_id)
    if idempotency_key is not None:
        found = dbcall.call(db.ticket_by_key, conversation_id, idempotency_key)
        return JSONResponse({"items": [] if found is None else [{"id": found}]})
    return JSONResponse({"items": [chat.ticket(t) for t in dbcall.call(db.list_tickets, conversation_id)]})


@_route("post", "/v1/conversations/{id}/tickets", ["create_ticket"], "post_conversations_id_tickets",
        "Create a ticket (409 tickets_full at the cap; a repeat with db's idempotency_key returns the same id)", status_code=201)
def create_ticket(conversation_id: Annotated[int, Path(alias="id")], body: NewTicket, request: Request, principal=Depends(CHAT)):
    chat.authorise(request, conversation_id)
    payload = body.model_dump()
    return chat.keyed(request, principal, "/v1/conversations/{id}/tickets", {"c": conversation_id, **payload},
                      lambda: {"id": dbcall.call(db.create_ticket, conversation_id, payload["kind"], payload["fields"],
                                                 idempotency_key=payload["idempotency_key"],
                                                 max_tickets=payload["max_tickets"])})


@_route("post", "/v1/conversations/{id}/tickets/{ticket_id}/updates", ["update_ticket"],
        "post_conversations_id_tickets_ticket_id_updates",
        "Add a dated note to one of this chat's tickets (a plate fills an empty one, urgency only goes up)")
def update_ticket(conversation_id: Annotated[int, Path(alias="id")], ticket_id: int, body: TicketUpdate, request: Request,
                  principal=Depends(CHAT)):
    chat.authorise(request, conversation_id)
    payload = body.model_dump()
    return chat.keyed(request, principal, "/v1/conversations/{id}/tickets/{ticket_id}/updates",
                      {"c": conversation_id, "t": ticket_id, **payload},
                      lambda: {"id": dbcall.call(db.update_ticket, conversation_id, ticket_id, **payload)})


@_route("get", "/v1/tickets/{id}/request-number", ["request_number"], "get_tickets_id_request_number",
        "REQ-<ref> of a ticket on a chat this session holds")
def get_request_number(ticket_id: Annotated[int, Path(alias="id")], request: Request, _=Depends(CHAT)):
    conversation_id = dbcall.call(db.ticket_conversation_id, ticket_id)
    if conversation_id is None:
        raise ProblemError("not_found")
    chat.authorise(request, conversation_id)
    return JSONResponse({"request_number": dbcall.call(db.request_number, ticket_id)})
