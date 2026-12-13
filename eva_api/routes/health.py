"""Liveness and readiness: unauthenticated and minimal. Neither prints a version, host, path or error text."""
from fastapi import APIRouter
from fastapi.responses import JSONResponse

import db
from eva_api import dbcall

router = APIRouter()


@router.get("/healthz", operation_id="get_healthz", include_in_schema=True, tags=["health"],
            summary="Liveness: the process answers")
def healthz():
    return {"status": "ok"}


@router.get("/readyz", operation_id="get_readyz", tags=["health"],
            summary="Readiness: the database answers and the schema is not older than the code")
def readyz():
    try:
        ready = dbcall.call(db.schema_version) >= len(db.MIGRATIONS)
    except Exception:  # noqa: BLE001  any failure is "not ready"; the reason is never shown
        ready = False
    return JSONResponse({"status": "ready" if ready else "not_ready"}, status_code=200 if ready else 503)
