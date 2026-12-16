"""What a new chat freezes and a resumed chat re-reads: published content, active lessons, frozen revisions and lesson texts
(API prompt 4, slice 2; chat scope, reads only). The K1 rules stay in db. ETag/304 on these reads is prompt 5."""
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse

import db
from eva_api import dbcall, etag
from eva_api.auth import access
from eva_api.openapi import problems_for
from eva_api.problems import ProblemError
from eva_api.routes.chat_data import _csv_ids

router = APIRouter()
CHAT = access(("chat",))
ERRORS = problems_for(401, 403, 422, 429, 503, 500)
Now = Annotated[str | None, Query(max_length=40, description="db's own `now` argument ('YYYY-MM-DD HH:MM:SS'); for tests and replays")]
Product = Annotated[str | None, Query(pattern=r"^[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?$", description='A product id, or "unsure" (shared content only)')]


def _route(path, functions, name, summary, cached=True):
    return router.get(path, operation_id=name, tags=["chat"], summary=summary,
                      responses={**ERRORS, **({304: {"description": "Not modified (If-None-Match matched)."}} if cached else {})},
                      openapi_extra={"x-db-functions": functions, "x-min-role": "none", "security": [{"bearerAuth": ["chat"]}]})


@_route("/v1/content/current", ["current_content"], "get_content_current", "The published, approved, unexpired content")
def current_content(request: Request, now: Now = None, _=Depends(CHAT)):
    return etag.respond(request, {"items": dbcall.call(db.current_content, now)})


@_route("/v1/content/snapshot", ["published_snapshot", "product_snapshot"], "get_content_snapshot",
        "(publication id, content) a new chat freezes (never cached: no ETag); with `product`, that product's", cached=False)
def published_snapshot(now: Now = None, product: Product = None, _=Depends(CHAT)):
    if product is None:
        publication_id, items = dbcall.call(db.published_snapshot, now)
    else:
        publication_id, items = dbcall.call(db.product_snapshot, product, now)
    return JSONResponse({"publication_id": publication_id, "items": items})


@_route("/v1/starter-questions", ["starter_questions"], "get_starter_questions",
        "A product's starter questions in one language (without `product`: the shared ones)")
def starter_questions(request: Request, language: Annotated[str, Query(min_length=1, max_length=16)],
                      product: Product = None, now: Now = None, _=Depends(CHAT)):
    return etag.respond(request, {"items": dbcall.call(db.starter_questions, product, language, now)})


@_route("/v1/content/revisions", ["content_by_revision_ids"], "get_content_revisions", "The content frozen into a chat, in the given order")
def content_by_revisions(request: Request, ids: str, _=Depends(CHAT)):
    return etag.respond(request, {"items": dbcall.call(db.content_by_revision_ids, _csv_ids(ids, 500))})


@router.get("/v1/lessons", operation_id="get_lessons", tags=["lessons"],
            summary="Active lessons for chat; the complete list for staff",
            responses={**ERRORS, 304: {"description": "Not modified (If-None-Match matched)."}},
            openapi_extra={"x-db-functions": ["active_lessons", "list_lessons", "product_lessons"],
                           "x-min-role": "none (chat) / viewer (admin)",
                           "security": [{"bearerAuth": ["chat"]}, {"bearerAuth": ["admin:read"]}]})
def lessons(request: Request, status: str = "active", now: Now = None, product: str | None = None,
            principal=Depends(access(("chat", "admin:read")))):
    if product is not None and status != "active":
        raise ProblemError("validation_failed", errors=[{"field": "product", "message": "only with status=active"}])
    if principal.kind == "chat":
        if status != "active":
            raise ProblemError("forbidden_scope")
        rows = dbcall.call(db.product_lessons if product else db.active_lessons, *([product, now] if product else [now]))
    else:
        if not principal.actor or principal.role not in ("viewer", "editor", "admin"):
            raise ProblemError("forbidden_role")
        if status == "active":
            rows = dbcall.call(db.product_lessons if product else db.active_lessons,
                               *([product, now] if product else [now]))
        elif status == "all":
            rows = dbcall.call(db.list_lessons)
        else:
            raise ProblemError("validation_failed", errors=[{"field": "status", "message": "active or all"}])
    return etag.respond(request, {"items": rows})


@_route("/v1/lesson-texts", ["lessons_by_ids"], "get_lesson_texts", "Lesson texts frozen into a chat, in the given order")
def lesson_texts(request: Request, ids: str = "", _=Depends(CHAT)):
    return etag.respond(request, {"texts": dbcall.call(db.lessons_by_ids, _csv_ids(ids, 500))})
