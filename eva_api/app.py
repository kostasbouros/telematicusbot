"""App factory. `uvicorn eva_api.app:create_app --factory`. Nothing touches the database until the lifespan starts."""
import asyncio
import logging
from contextlib import asynccontextmanager

import anyio
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

import app_settings
import config
import db
import dbcore
import errorlog
import store
from eva_api import openapi, problems, settings
from eva_api.auth import access
from eva_api.middleware import ApiMiddleware
from eva_api.problems import ProblemError
from eva_api.routes import chat_data, content, content_staff, conversations, health, lessons, staff_portal, translations, ui
from eva_api.routes import settings as settings_routes

log = logging.getLogger("eva_api")
JSON_PROBLEM = "application/problem+json"
_BACKGROUND = anyio.CapacityLimiter(1)  # the settings poll and the daily purge must not take a request's thread token


def _write_error(**fields):
    """errorlog's writer in this process: straight to the database, never HTTP back to this API."""
    with store.direct():
        store.record_error(**fields)


def _startup():
    """init_db once (migrations), then apply the admin settings overrides to this process (DESIGN 8)."""
    with store.direct():  # the API IS the data layer: its own settings, defaults and purge never go over HTTP
        db.init_db()
        app_settings.refresh(on_secrets_changed=lambda: None)  # the API holds no model clients
        _first_run_and_retention()


def _first_run_and_retention():
    """What only the API does, because it owns the data: the first-run defaults
    (knowledge/*.md and UI text; both only fill what is missing) and the scheduled retention purges.
    Manual purges require an audited, idempotent admin request. A startup failure is logged by class name and never stops the API."""
    import config
    import i18n
    import prompts
    for step in (prompts.ensure_default_content, i18n.ensure_default_ui_text, db.ensure_default_reply_templates,
                 lambda: db.purge_older_than(config.RETENTION_DAYS), db.idempotency_purge):
        try:
            step()
        except Exception as exc:  # noqa: BLE001
            log.error("start-up step failed: %s", type(exc).__name__, extra={"error_code": "startup_step_failed", "source": "api"})


async def _daily_retention():
    while True:
        await asyncio.sleep(24 * 3600)
        with store.direct():
            await anyio.to_thread.run_sync(_first_run_and_retention, limiter=_BACKGROUND)


def _refresh_direct():
    import config
    import i18n
    with store.direct():
        before = list(config.PRODUCTS)
        if app_settings.refresh(on_secrets_changed=lambda: None) and list(config.PRODUCTS) != before:
            i18n.ensure_default_ui_text()  # a new product's name key appears on the Translations page


async def _poll_settings():
    while True:
        await asyncio.sleep(settings.settings_poll_seconds())
        try:
            await anyio.to_thread.run_sync(_refresh_direct, limiter=_BACKGROUND)
        except Exception as exc:  # noqa: BLE001  keep polling; the class name is enough
            log.error("settings refresh failed: %s", type(exc).__name__, extra={"error_code": "settings_refresh_failed", "source": "api"})


@asynccontextmanager
async def _lifespan(app):
    await anyio.to_thread.run_sync(_startup)
    limiter = anyio.to_thread.current_default_thread_limiter()
    limiter.total_tokens = max(1, config.DB_POOL_MAX)
    poller, retention = asyncio.create_task(_poll_settings()), asyncio.create_task(_daily_retention())
    try:
        yield
    finally:
        poller.cancel()
        retention.cancel()
        await anyio.to_thread.run_sync(dbcore.close_all)


def _problem_response(request, problem):
    request_id = getattr(request.state, "request_id", "unknown")
    headers = dict(problem.headers)
    if problem.retry_after is not None:
        headers.setdefault("Retry-After", str(problem.retry_after))
    return JSONResponse(problems.body(problem, request_id), status_code=problem.status, media_type=JSON_PROBLEM,
                        headers=headers)


async def _on_problem(request, exc):
    return _problem_response(request, exc)


async def _on_validation(request, exc):
    """Field names and error types only: never the input value or pydantic's message (it can quote the input)."""
    kinds = {e.get("type") for e in exc.errors()}
    if kinds & {"json_invalid", "model_attributes_type"}:
        return _problem_response(request, ProblemError("malformed_request"))
    fields = [{"field": ".".join(str(p) for p in e.get("loc", ()) if p != "body"), "message": str(e.get("type", "invalid"))}
              for e in exc.errors()]
    return _problem_response(request, ProblemError("validation_failed", errors=fields))


async def _on_http(request, exc):
    if getattr(request.state, "body_too_large", False):
        return _problem_response(request, ProblemError("payload_too_large"))
    if exc.status_code == 404:
        return _problem_response(request, ProblemError("not_found"))
    if exc.status_code == 405:
        return _problem_response(request, ProblemError("method_not_allowed", headers=dict(exc.headers or {})))
    return _problem_response(request, ProblemError("malformed_request"))


def create_app():
    errorlog.install("api", _write_error)
    store.mark_data_process()  # this process is the data layer: store.direct() is allowed here, and nowhere else
    app = FastAPI(title="Eva data API", docs_url=None, redoc_url=None, openapi_url=None, lifespan=_lifespan)
    app.add_middleware(ApiMiddleware)
    app.add_exception_handler(ProblemError, _on_problem)
    app.add_exception_handler(RequestValidationError, _on_validation)
    app.add_exception_handler(StarletteHTTPException, _on_http)
    app.include_router(health.router)
    app.include_router(conversations.router)
    app.include_router(chat_data.router)
    app.include_router(content.router)
    app.include_router(content_staff.router)
    app.include_router(lessons.router)
    app.include_router(ui.router)
    app.include_router(translations.router)
    app.include_router(staff_portal.router)
    app.include_router(settings_routes.router)

    @app.get("/openapi.json", include_in_schema=False)
    def openapi_document(request: Request, _=Depends(access(("admin:read",)))):
        return JSONResponse(openapi.build(app))

    app.openapi = lambda: openapi.build(app)
    return app
