"""Staff lesson lifecycle routes. Approval rules, activation caps and expiry remain in db.py."""
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

import db
from eva_api import chat, dbcall, etag
from eva_api.auth import access
from eva_api.openapi import problems_for
from eva_api.problems import ProblemError

router = APIRouter()
VIEWER = access(("admin:read",), role="viewer", permission="lessons:read")
EDITOR = access(("admin:write",), role="editor", permission="lessons:write")
ERRORS = problems_for(401, 403, 404, 409, 422, 429, 503, 500)


def _route(method, path, functions, operation_id, summary, role, cached=False, status_code=None):
    responses = dict(ERRORS)
    if cached:
        responses[304] = {"description": "Not modified (If-None-Match matched)."}
    scope = "admin:read" if role == "viewer" else "admin:write"
    return getattr(router, method)(path, operation_id=operation_id, tags=["lessons"], summary=summary,
                                   responses=responses, status_code=status_code,
                                   openapi_extra={"x-db-functions": functions, "x-min-role": role,
                                                  "security": [{"bearerAuth": [scope]}]})


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str
    token_estimate: int
    source_conversation_id: int | None = None
    feedback_id: int | None = None
    product: str | None = None  # db validates the id and words the error (the same text the direct call gives)


class CaseLink(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: str


class Activation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    now: str | None = None


class Promotion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category_id: int


@_route("get", "/v1/lesson-usage", ["lesson_usage"], "get_lesson_usage",
        "Active lesson count and estimated token total", "viewer")
def lesson_usage(_=Depends(VIEWER)):
    active, tokens = dbcall.call(db.lesson_usage)
    return JSONResponse({"usage": [active, tokens]})


@_route("post", "/v1/lessons", ["propose_lesson"], "post_lessons", "Propose a lesson owned by the authenticated editor",
        "editor", status_code=201)
def propose_lesson(body: Proposal, request: Request,
                   idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=128,
                                                          pattern=r"^[A-Za-z0-9_-]{8,128}$")],
                   principal=Depends(EDITOR)):
    payload = {**body.model_dump(), "actor": principal.actor}
    return chat.keyed(
        request, principal, "/v1/lessons", payload,
        lambda: {"lesson_id": dbcall.call(db.propose_lesson, body.text, principal.actor, body.token_estimate,
                                          body.source_conversation_id, body.feedback_id, body.product)})


@_route("put", "/v1/lessons/{id}/case", ["link_lesson_case"], "put_lessons_id_case",
        "Link a golden-set regression case", "editor", status_code=204)
def link_lesson_case(lesson_id: Annotated[int, Path(alias="id")], body: CaseLink, _=Depends(EDITOR)):
    dbcall.call(db.link_lesson_case, lesson_id, body.case_id)
    return Response(status_code=204)


@_route("post", "/v1/lessons/{id}/approval", ["approve_lesson"], "post_lessons_id_approval",
        "Approve a proposed lesson (not its author)", "editor", status_code=204)
def approve_lesson(lesson_id: Annotated[int, Path(alias="id")], principal=Depends(EDITOR)):
    dbcall.call(db.approve_lesson, lesson_id, principal.actor)
    return Response(status_code=204)


@_route("post", "/v1/lessons/{id}/activation", ["activate_lesson"], "post_lessons_id_activation",
        "Activate an approved lesson under the configured caps", "editor", status_code=204)
def activate_lesson(lesson_id: Annotated[int, Path(alias="id")], body: Activation, principal=Depends(EDITOR)):
    dbcall.call(db.activate_lesson, lesson_id, principal.actor, body.now)
    return Response(status_code=204)


@_route("post", "/v1/lessons/{id}/retirement", ["retire_lesson"], "post_lessons_id_retirement",
        "Retire a lesson", "editor", status_code=204)
def retire_lesson(lesson_id: Annotated[int, Path(alias="id")], principal=Depends(EDITOR)):
    dbcall.call(db.retire_lesson, lesson_id, principal.actor)
    return Response(status_code=204)


@_route("post", "/v1/lessons/{id}/promotion", ["promote_lesson"], "post_lessons_id_promotion",
        "Promote a lesson to a draft knowledge item", "editor", status_code=201)
def promote_lesson(lesson_id: Annotated[int, Path(alias="id")], body: Promotion, request: Request,
                   idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=128,
                                                          pattern=r"^[A-Za-z0-9_-]{8,128}$")],
                   principal=Depends(EDITOR)):
    payload = {"lesson_id": lesson_id, "category_id": body.category_id, "actor": principal.actor}
    return chat.keyed(
        request, principal, "/v1/lessons/{id}/promotion", payload,
        lambda: {"revision_id": dbcall.call(db.promote_lesson, lesson_id, body.category_id, principal.actor)})
