"""Staff UI translation and language routes."""
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict

import config
import db
from eva_api import chat, dbcall, etag
from eva_api.auth import access
from eva_api.openapi import problems_for
from eva_api.problems import ProblemError

router = APIRouter()
TRANSLATOR_READ = access(("admin:read",), role="translator", permission="translations:read")
TRANSLATOR_WRITE = access(("admin:write",), role="translator", permission="translations:write")
ERRORS = problems_for(401, 403, 404, 409, 422, 429, 503, 500)
_FIXED_LANGUAGES = {"el", "en"}


def _route(method, path, functions, operation_id, summary, *, write=False, cached=False, status_code=None):
    responses = dict(ERRORS)
    if cached:
        responses[304] = {"description": "Not modified (If-None-Match matched)."}
    scope = "admin:write" if write else "admin:read"
    options = {"operation_id": operation_id, "tags": ["ui-translations"], "summary": summary,
               "responses": responses, "openapi_extra": {
                   "x-db-functions": functions, "x-min-role": "translator",
                   "security": [{"bearerAuth": [scope]}]}}
    if status_code is not None:
        options["status_code"] = status_code
    return getattr(router, method)(path, **options)


def _translation_admin(actor):
    return actor in config.STAFF_TRANSLATION_ADMINS | config.STAFF_ADMINS


class LanguageCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str
    label: str
    name_en: str


class LanguageEnabled(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


class TranslationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lang: str
    text: str
    status: Literal["pending", "under_review"] = "pending"


class TranslationStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["pending", "under_review", "approved"]


@_route("get", "/v1/ui-translations", ["ui_translation_rows"], "get_ui_translations",
        "Translation rows for one language", cached=True)
def ui_translation_rows(request: Request, lang: Annotated[str, Query(min_length=2, max_length=8)],
                        _=Depends(TRANSLATOR_READ)):
    return etag.respond(request, {"items": dbcall.call(db.ui_translation_rows, lang)})


@_route("get", "/v1/ui-translations/{id}", ["ui_translation"], "get_ui_translations_id",
        "One immutable translation revision", cached=True)
def ui_translation(revision_id: Annotated[int, Path(alias="id")], request: Request,
                   _=Depends(TRANSLATOR_READ)):
    return etag.respond(request, {"translation": dbcall.call(db.ui_translation, revision_id)})


@_route("post", "/v1/ui-strings/{key}/translations", ["add_ui_translation"],
        "post_ui_strings_key_translations", "Append a translation revision", write=True, status_code=201)
def add_ui_translation(key: str, body: TranslationCreate, request: Request,
                       idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=128,
                                                              pattern=r"^[A-Za-z0-9_-]{8,128}$")],
                       principal=Depends(TRANSLATOR_WRITE)):
    if body.status == "under_review" and not _translation_admin(principal.actor):
        raise ProblemError("forbidden_role")
    actor = f"mt:google for {principal.actor}" if body.status == "under_review" else principal.actor

    def run():
        return {"translation_id": dbcall.call(db.add_ui_translation, key, body.lang, body.text, actor, body.status)}

    payload = {"key": key, **body.model_dump(), "actor": principal.actor}
    return chat.keyed(request, principal, "/v1/ui-strings/{key}/translations", payload, run)


@_route("patch", "/v1/ui-translations/{id}", ["ui_translation", "set_ui_translation_status"],
        "patch_ui_translations_id", "Change a translation revision's status", write=True, status_code=204)
def set_ui_translation_status(revision_id: Annotated[int, Path(alias="id")], body: TranslationStatus,
                              principal=Depends(TRANSLATOR_WRITE)):
    revision = dbcall.call(db.ui_translation, revision_id)
    if revision is None:
        raise ProblemError("not_found")
    move = revision["status"], body.status
    admin = _translation_admin(principal.actor)
    if move == ("pending", "under_review"):
        if not admin and revision["actor"] != principal.actor:
            raise ProblemError("forbidden_role")
    elif move in (("pending", "approved"), ("under_review", "approved"), ("under_review", "pending")):
        if not admin:
            raise ProblemError("forbidden_role")
    else:
        raise ProblemError("business_rule_refused", "This translation status change is not allowed.")
    dbcall.call(db.set_ui_translation_status, revision_id, body.status, principal.actor)
    return Response(status_code=204)


@_route("post", "/v1/ui-languages", ["add_ui_language"], "post_ui_languages",
        "Add a disabled language", write=True, status_code=201)
def add_ui_language(body: LanguageCreate, request: Request,
                    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=128,
                                                           pattern=r"^[A-Za-z0-9_-]{8,128}$")],
                    principal=Depends(TRANSLATOR_WRITE)):
    if not _translation_admin(principal.actor):
        raise ProblemError("forbidden_role")

    def run():
        dbcall.call(db.add_ui_language, body.code, body.label, body.name_en, principal.actor)
        return {"code": body.code}

    return chat.keyed(request, principal, "/v1/ui-languages", {**body.model_dump(), "actor": principal.actor}, run)


@_route("patch", "/v1/ui-languages/{code}", ["set_ui_language_enabled"], "patch_ui_languages_code",
        "Enable or disable a customer language", write=True, status_code=204)
def set_ui_language_enabled(code: str, body: LanguageEnabled, principal=Depends(TRANSLATOR_WRITE)):
    if not _translation_admin(principal.actor):
        raise ProblemError("forbidden_role")
    if code in _FIXED_LANGUAGES and not body.enabled:
        raise ProblemError("business_rule_refused", "Greek and English cannot be switched off.")
    dbcall.call(db.set_ui_language_enabled, code, body.enabled)
    return Response(status_code=204)
