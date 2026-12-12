"""GET /v1/settings/version: the first real slice. Wraps db.settings_version unchanged."""
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse

import db
from eva_api import dbcall
from eva_api.auth import access
from eva_api.openapi import problems_for

router = APIRouter()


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
