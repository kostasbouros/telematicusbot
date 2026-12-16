"""The rest of the customer chat's data (API prompt 4, slice 2): resume and device lookups, spend, audit rows, ratings, usage,
rate limits, budget alerts and the takeover flag. Chat scope only. Every route wraps db unchanged; a chat is reachable
only with its proof (DESIGN 3.3) and the Idempotency-Key rules of DESIGN 5 apply to the creating POSTs."""
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

import db
from eva_api import chat, dbcall
from eva_api.auth import access
from eva_api.openapi import problems_for
from eva_api.problems import ProblemError

router = APIRouter()
CHAT = access(("chat",))
RATE_CHECK = access(("chat", "admin:read"))
ERRORS = problems_for(401, 403, 404, 422, 429, 503, 500)
STAFF_BUCKETS = ("login:",)  # rate-limit keys a chat token may not spend: it must not be able to lock a staff member out
MAX_LIST = 200
ChatId = Annotated[int, Path(alias="id")]


def _route(method, path, functions, name, summary, **extra):
    return getattr(router, method)(path, operation_id=name, tags=["chat"], summary=summary, responses=ERRORS,
                                   openapi_extra={"x-db-functions": functions, "x-min-role": "none",
                                                  "security": [{"bearerAuth": ["chat"]}]}, **extra)


def _csv_ids(text, limit):
    try:
        ids = [int(part) for part in text.split(",") if part.strip()]
    except ValueError:
        ids = None
    if ids is None or len(ids) > limit:
        raise ProblemError("validation_failed", errors=[{"field": "ids", "message": f"comma-separated integers, at most {limit}"}])
    return ids


class ErrorEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    severity: Literal["critical", "functional"]
    source: Literal["chat", "api", "model", "tool", "mail", "data"]
    code: str = Field(pattern=r"^[A-Za-z0-9_]{1,60}$")
    error_class: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.]{1,80}$")
    conversation_id: int | None = None
    request_id: str | None = Field(default=None, max_length=64)


class ResumeLookup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    resume_hash: str = Field(min_length=1, max_length=200)
    active_within_minutes: float


class DeviceLink(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conversation_ids: list[int] = Field(max_length=MAX_LIST)


class ToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tool: str
    args_hash: str
    status: str
    model: str | None = None


class Rating(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: int
    comment: str = ""


class MessageFeedback(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conversation_id: int
    question: str
    reply: str
    model: str | None = None
    value: int
    comment: str = ""


class UsageRows(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rows: list[dict[str, Any]] = Field(min_length=1, max_length=50)


class RateCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=200)
    capacity: float
    per_second: float
    now: float | None = None


class BudgetAlert(BaseModel):
    model_config = ConfigDict(extra="forbid")
    period: str
    level: str
    spend_usd: float
    cap_usd: float


@_route("get", "/v1/conversations", ["list_conversations"], "get_conversations", "The sidebar: these chats, newest first, only those this session holds")
def list_conversations(request: Request, ids: str, limit: Annotated[int, Query(ge=1, le=MAX_LIST)] = 50, _=Depends(CHAT)):
    wanted = _csv_ids(ids, MAX_LIST)
    rows = dbcall.call(db.list_conversations, wanted, limit) if wanted else []
    return JSONResponse({"items": [chat.conversation(r) for r in rows if chat.permitted(request, r["id"])]})


@_route("post", "/v1/resume-lookups", ["resumable_conversation"], "post_resume_lookups",
        "The open chat of this resume token (a POST so the hash is never in a URL)")
def resume_lookup(body: ResumeLookup, _=Depends(CHAT)):
    return JSONResponse({"conversation_id": dbcall.call(db.resumable_conversation, body.resume_hash, body.active_within_minutes)})


@_route("get", "/v1/device-conversations", ["device_conversations"], "get_device_conversations", "Chats linked to this device (header X-Eva-Device-Hash)")
def device_conversations(request: Request, limit: Annotated[int, Query(ge=0, le=MAX_LIST)] = 50, _=Depends(CHAT)):
    return JSONResponse({"conversation_ids": dbcall.call(db.device_conversations, chat.device_hash(request), limit)})


@_route("put", "/v1/device-conversations", ["remember_device"], "put_device_conversations",
        "Link these chats to this device; every id must be one this session holds", status_code=204)
def remember_device(body: DeviceLink, request: Request, _=Depends(CHAT)):
    device = chat.device_hash(request)
    for conversation_id in body.conversation_ids:
        chat.authorise(request, conversation_id)
    dbcall.call(db.remember_device, body.conversation_ids, device)
    return Response(status_code=204)


@_route("delete", "/v1/device-conversations", ["forget_device"], "delete_device_conversations", "Unlink every chat of this device", status_code=204)
def forget_device(request: Request, _=Depends(CHAT)):
    dbcall.call(db.forget_device, chat.device_hash(request))
    return Response(status_code=204)


@_route("get", "/v1/conversations/{id}/spend", ["conversation_spend"], "get_conversations_id_spend", "USD logged against this chat")
def conversation_spend(conversation_id: ChatId, request: Request, _=Depends(CHAT)):
    chat.authorise(request, conversation_id)
    return JSONResponse({"usd": dbcall.call(db.conversation_spend, conversation_id)})


@_route("get", "/v1/conversations/{id}/latest-staff-message", ["last_staff_message_id"], "get_conversations_id_latest_staff_message",
        "The id of the last staff reply (0 = none)")
def latest_staff_message(conversation_id: ChatId, request: Request, _=Depends(CHAT)):
    chat.authorise(request, conversation_id)
    return JSONResponse({"message_id": dbcall.call(db.last_staff_message_id, conversation_id)})


@router.get("/v1/conversations/{id}/takeover", operation_id="get_conversations_id_takeover", tags=["chat", "staff-portal"],
            summary="Whether staff holds this chat; the staff scope sees the holder",
            responses=ERRORS,
            openapi_extra={"x-db-functions": ["takeover_holder"], "x-min-role": "viewer (admin) or none (chat)",
                           "security": [{"bearerAuth": ["chat"]}, {"bearerAuth": ["admin:read"]}]})
def takeover(conversation_id: ChatId, request: Request, principal=Depends(access(("chat", "admin:read")))):
    if principal.kind == "chat":
        chat.authorise(request, conversation_id)
    elif not principal.actor or principal.role not in ("viewer", "editor", "admin", "translator"):
        raise ProblemError("actor_required")
    holder = dbcall.call(db.takeover_holder, conversation_id)
    return JSONResponse({"holder": ("staff" if holder else None) if principal.kind == "chat" else holder})


@_route("post", "/v1/conversations/{id}/tool-calls", ["record_tool_call"], "post_conversations_id_tool_calls",
        "One audit row per tool call (append-only)", status_code=201)
def record_tool_call(conversation_id: ChatId, body: ToolCall, request: Request, principal=Depends(CHAT)):
    chat.authorise(request, conversation_id)
    payload = body.model_dump()
    return chat.keyed(request, principal, "/v1/conversations/{id}/tool-calls", {"c": conversation_id, **payload},
                      lambda: dbcall.call(db.record_tool_call, conversation_id, **payload) or {})


@_route("put", "/v1/conversations/{id}/rating", ["save_rating"], "put_conversations_id_rating", "The chat's one rating (upsert)", status_code=204)
def save_rating(conversation_id: ChatId, body: Rating, request: Request, _=Depends(CHAT)):
    chat.authorise(request, conversation_id)
    dbcall.call(db.save_rating, conversation_id, body.value, body.comment)
    return Response(status_code=204)


@_route("put", "/v1/messages/{id}/feedback", ["save_feedback"], "put_messages_id_feedback",
        "One rating per reply (upsert; back to the review queue)", status_code=204)
def save_feedback(message_id: ChatId, body: MessageFeedback, request: Request, _=Depends(CHAT)):
    chat.authorise(request, body.conversation_id)
    if not dbcall.call(db.message_in_conversation, message_id, body.conversation_id):
        raise ProblemError("not_found")  # a reply of another chat: the same answer as a chat that is not there
    dbcall.call(db.save_feedback, message_id, body.conversation_id, body.question, body.reply, body.model, body.value, body.comment)
    return Response(status_code=204)


@_route("post", "/v1/usage-records", ["record_usage"], "post_usage_records", "One row per model API attempt (append-only, at most 50)", status_code=201)
def record_usage(body: UsageRows, request: Request, principal=Depends(CHAT)):
    for row in body.rows:
        if set(row) - set(db.USAGE_FIELDS):
            raise ProblemError("validation_failed", errors=[{"field": "rows", "message": "unknown usage field"}])
    for conversation_id in {r.get("conversation_id") for r in body.rows} - {None}:
        if not isinstance(conversation_id, int) or isinstance(conversation_id, bool):
            raise ProblemError("validation_failed", errors=[{"field": "rows", "message": "conversation_id must be an integer"}])
        chat.authorise(request, conversation_id)
    return chat.keyed(request, principal, "/v1/usage-records", {"rows": body.rows},
                      lambda: dbcall.call(db.record_usage, body.rows) or {"count": len(body.rows)})


@_route("get", "/v1/spend", ["spend_between"], "get_spend", "USD logged with start <= created_at < end")
def spend(start: str, end: str, _=Depends(CHAT)):
    return JSONResponse({"usd": dbcall.call(db.spend_between, start, end)})


@router.post("/v1/rate-limit-checks", operation_id="post_rate_limit_checks", tags=["chat", "staff-portal"],
             summary="Take one token from an abuse or staff sign-in bucket", responses=ERRORS,
             openapi_extra={"x-db-functions": ["take_token"], "x-min-role": "none",
                            "security": [{"bearerAuth": ["chat"]}, {"bearerAuth": ["admin:read"]}]})
def rate_limit_check(body: RateCheck, principal=Depends(RATE_CHECK)):
    if principal.kind == "chat" and body.key.startswith(STAFF_BUCKETS):
        raise ProblemError("forbidden_scope")
    if principal.kind == "admin" and not body.key.startswith(STAFF_BUCKETS):
        raise ProblemError("forbidden_scope")
    return JSONResponse({"allowed": dbcall.call(db.take_token, body.key, body.capacity, body.per_second, body.now)})


@_route("post", "/v1/error-events", ["record_error"], "post_error_events",
        "Record a critical or functional failure (class names and fixed codes only, never text)", status_code=201)
def error_event(body: ErrorEvent, _=Depends(CHAT)):
    return JSONResponse({"id": dbcall.call(db.record_error, body.severity, body.source, body.code, body.error_class,
                                           body.conversation_id, body.request_id)}, status_code=201)


@_route("post", "/v1/budget-alerts", ["record_budget_alert"], "post_budget_alerts", "Record a crossed budget level (created only the first time)")
def budget_alert(body: BudgetAlert, _=Depends(CHAT)):
    return JSONResponse({"created": dbcall.call(db.record_budget_alert, body.period, body.level, body.spend_usd, body.cap_usd)})
