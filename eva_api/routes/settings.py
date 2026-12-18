"""Settings routes. Database history remains append-only; settings validation policy is shared with the portal."""
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

import app_settings
import db
from eva_api import dbcall, etag
from eva_api.auth import access
from eva_api.openapi import problems_for
from eva_api.problems import ProblemError

router = APIRouter()
VIEWER = access(("admin:read",), role="viewer", permission="settings:read")
ADMIN = access(("admin:write",), role="admin", permission="settings:write")


@router.get("/v1/settings/version", operation_id="get_settings_version", tags=["settings"],
            summary="settings_version",
            description="Changes whenever an override is set or removed (0 = never). The portal and chat poll it.",
            responses={304: {"description": "Not modified (If-None-Match matched)."}, **problems_for(401, 403, 429, 503, 500)},
            openapi_extra={"x-db-functions": ["settings_version"], "x-min-role": "none",
                           "security": [{"bearerAuth": ["chat"]}, {"bearerAuth": ["admin:read"]}]})
def settings_version(request: Request, _=Depends(access(("chat", "admin:read")))):
    version = dbcall.call(db.settings_version)
    etag = f'W/"{version}"'
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={"ETag": etag})
    return JSONResponse({"version": version}, headers={"ETag": etag})


@router.get("/v1/settings/overrides", operation_id="get_settings_overrides", tags=["settings"],
            summary="Current editable settings overrides",
            responses={304: {"description": "Not modified (If-None-Match matched)."},
                       **problems_for(401, 403, 422, 429, 503, 500)},
            openapi_extra={"x-db-functions": ["settings_overrides"], "x-min-role": "viewer (admin) or none (chat)",
                           "security": [{"bearerAuth": ["chat"]}, {"bearerAuth": ["admin:read"]}]})
def settings_overrides(request: Request, principal=Depends(access(("chat", "admin:read")))):
    values = dbcall.call(db.settings_overrides)
    if principal.kind == "chat":
        secret_set, raw_secrets = [], False
    else:
        if not principal.actor or principal.role not in ("viewer", "editor", "admin", "translator"):
            raise ProblemError("forbidden_role")
        secret_set = sorted(name for name in app_settings.SECRETS if values.get(name))
        raw_secrets = principal.role == "admin" and "admin:write" in principal.scopes
    # RUNTIME_SECRETS (provider keys, SMTP password) go to every caller: the Streamlit process calls the providers
    # with them, whichever token it uses (decided 2026-12-15). Staff pages show them masked (app_settings.display).
    shown = {name: value for name, value in values.items()
             if name in app_settings.EDITABLE
             and (raw_secrets or name not in app_settings.SECRETS or name in app_settings.RUNTIME_SECRETS)}
    return etag.respond(request, {"overrides": shown, "secret_set": secret_set})


@router.get("/v1/settings/history", operation_id="get_settings_history", tags=["settings"],
            summary="Append-only settings change history",
            responses={304: {"description": "Not modified (If-None-Match matched)."},
                       **problems_for(401, 403, 422, 429, 503, 500)},
            openapi_extra={"x-db-functions": ["settings_history"], "x-min-role": "viewer",
                           "security": [{"bearerAuth": ["admin:read"]}]})
def settings_history(request: Request, limit: Annotated[int, Query(ge=1, le=200)] = 200, _=Depends(VIEWER)):
    return etag.respond(request, {"items": dbcall.call(db.settings_history, limit)})


class SettingValue(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: str
    old_display: str
    new_display: str
    reason: str


class SettingRemoval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    old_display: str | None
    new_display: str | None
    reason: str


def _editable(name, allow_unknown=False):
    setting = app_settings.SETTINGS.get(name)
    if setting is None:
        if not allow_unknown:
            raise ProblemError("not_found")
        return None
    if setting.lock:
        raise ProblemError("setting_locked", setting.lock)
    return setting


def _check_secret_display(setting, value, old_display, new_display):
    if setting.kind == "secret" and value and (value in old_display or value in new_display):
        raise ProblemError("validation_failed",
                           errors=[{"field": "old_display/new_display", "message": "secret values must be masked"}])


@router.put("/v1/settings/{name}", operation_id="put_settings_name", tags=["settings"],
            summary="Set an editable setting", status_code=204,
            responses=problems_for(401, 403, 404, 409, 422, 429, 503, 500),
            openapi_extra={"x-db-functions": ["set_setting"], "x-min-role": "admin",
                           "security": [{"bearerAuth": ["admin:write"]}]})
def set_setting(name: Annotated[str, Path()], body: SettingValue, principal=Depends(ADMIN)):
    setting = _editable(name)
    if not body.reason.strip():
        raise ProblemError("validation_failed", errors=[{"field": "reason", "message": "required"}])
    value, error = app_settings.validate(name, body.value)
    if error or value != body.value:
        raise ProblemError("validation_failed", errors=[{"field": "value", "message": "invalid setting value"}])
    _check_secret_display(setting, value, body.old_display, body.new_display)
    dbcall.call(db.set_setting, name, value, body.old_display, body.new_display, principal.actor, body.reason)
    return Response(status_code=204)


@router.delete("/v1/settings/{name}", operation_id="delete_settings_name", tags=["settings"],
               summary="Remove an editable setting override", status_code=204,
               responses=problems_for(401, 403, 404, 409, 422, 429, 503, 500),
               openapi_extra={"x-db-functions": ["set_setting"], "x-min-role": "admin",
                              "security": [{"bearerAuth": ["admin:write"]}]})
def remove_setting(name: Annotated[str, Path()], body: SettingRemoval, principal=Depends(ADMIN)):
    _editable(name, allow_unknown=True)
    if not body.reason.strip():
        raise ProblemError("validation_failed", errors=[{"field": "reason", "message": "required"}])
    dbcall.call(db.set_setting, name, None, body.old_display, body.new_display, principal.actor, body.reason)
    return Response(status_code=204)
