"""Customer-facing UI text and languages, and the chat's view of the admin settings (API prompt 5, slice A; chat scope, reads only).
ETag/304 on every route: the app asks again after its cache TTL and an unchanged answer costs no body."""
import re

from fastapi import APIRouter, Depends, Request

import db
from eva_api import dbcall, etag
from eva_api.auth import access
from eva_api.openapi import problems_for
from eva_api.problems import ProblemError

router = APIRouter()
CHAT = access(("chat",))
LANG = re.compile(r"^[A-Za-z]{2,8}(-[A-Za-z0-9]{1,8})?$")


def _route(path, functions, name, summary, *errors):
    return router.get(path, operation_id=name, tags=["chat"], summary=summary,
                      responses={304: {"description": "Not modified (If-None-Match matched)."}, **problems_for(401, 403, 429, 503, 500, *errors)},
                      openapi_extra={"x-db-functions": functions, "x-min-role": "none", "security": [{"bearerAuth": ["chat"]}]})


@_route("/v1/ui-languages", ["ui_languages"], "get_ui_languages", "The languages a customer may pick (enabled_only) or all", 422)
def ui_languages(request: Request, enabled_only: bool = False, _=Depends(CHAT)):
    return etag.respond(request, {"items": dbcall.call(db.ui_languages, enabled_only)})


@_route("/v1/ui-text/{lang}", ["ui_text"], "get_ui_text_lang", "{key: live text}: the newest approved revision of each key", 404, 422)
def ui_text(lang: str, request: Request, _=Depends(CHAT)):
    if not LANG.match(lang):
        raise ProblemError("validation_failed", errors=[{"field": "lang", "message": "a language code"}])
    return etag.respond(request, {"texts": dbcall.call(db.ui_text, lang)})
