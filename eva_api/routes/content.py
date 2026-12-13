"""What a new chat freezes and a resumed chat re-reads: published content, active lessons, frozen revisions and lesson texts
(API prompt 4, slice 2; chat scope, reads only). The K1 rules stay in db. ETag/304 on these reads is prompt 5."""
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

import db
from eva_api import dbcall
from eva_api.auth import access
from eva_api.openapi import problems_for
from eva_api.problems import ProblemError
from eva_api.routes.chat_data import _csv_ids

router = APIRouter()
CHAT = access(("chat",))
ERRORS = problems_for(401, 403, 422, 429, 503, 500)
Now = Annotated[str | None, Query(max_length=40, description="db's own `now` argument ('YYYY-MM-DD HH:MM:SS'); for tests and replays")]


def _route(path, functions, name, summary):
    return router.get(path, operation_id=name, tags=["chat"], summary=summary, responses=ERRORS,
                      openapi_extra={"x-db-functions": functions, "x-min-role": "none", "security": [{"bearerAuth": ["chat"]}]})


@_route("/v1/content/current", ["current_content"], "get_content_current", "The published, approved, unexpired content")
def current_content(now: Now = None, _=Depends(CHAT)):
    return JSONResponse({"items": dbcall.call(db.current_content, now)})


@_route("/v1/content/snapshot", ["published_snapshot"], "get_content_snapshot", "(publication id, content) a new chat freezes")
def published_snapshot(now: Now = None, _=Depends(CHAT)):
    publication_id, items = dbcall.call(db.published_snapshot, now)
    return JSONResponse({"publication_id": publication_id, "items": items})


@_route("/v1/content/revisions", ["content_by_revision_ids"], "get_content_revisions", "The content frozen into a chat, in the given order")
def content_by_revisions(ids: str, _=Depends(CHAT)):
    return JSONResponse({"items": dbcall.call(db.content_by_revision_ids, _csv_ids(ids, 500))})


@_route("/v1/lessons", ["active_lessons"], "get_lessons", "Active lessons (status=active, the default); all lessons are a staff list")
def lessons(status: str = "active", now: Now = None, _=Depends(CHAT)):
    if status != "active":
        raise ProblemError("forbidden_scope")
    return JSONResponse({"items": dbcall.call(db.active_lessons, now)})


@_route("/v1/lesson-texts", ["lessons_by_ids"], "get_lesson_texts", "Lesson texts frozen into a chat, in the given order")
def lesson_texts(ids: str = "", _=Depends(CHAT)):
    return JSONResponse({"texts": dbcall.call(db.lessons_by_ids, _csv_ids(ids, 500))})
