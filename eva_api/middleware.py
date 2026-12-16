"""One pure-ASGI middleware, outermost: request id, body-size guard, security headers, the access log line, and a
catch-all so an unexpected exception becomes a generic 500 (class name logged, never the message or a traceback).

Log rule (docs/api/DESIGN.md 7): one JSON line per request with the route TEMPLATE, status, duration, scope, role, a hash of the
actor, and counts. Never the URL, query, headers, bodies, tokens, proofs, emails or keys."""
import hashlib
import json
import logging
import re
import time
import uuid
from datetime import datetime, timezone

from eva_api import dbcall, problems, settings

access_log = logging.getLogger("eva_api.access")
error_log = logging.getLogger("eva_api")
_REQUEST_ID = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
SECURITY_HEADERS = [(b"cache-control", b"no-store"), (b"x-content-type-options", b"nosniff")]


class BodyTooLarge(Exception):
    pass


def _cap(path):
    for pattern, cap in settings.BODY_CAPS:
        if re.match(pattern, path):
            return cap
    return settings.BODY_CAP_DEFAULT


async def _send_problem(send, request_id, code, extra_headers=()):
    problem = problems.ProblemError(code)
    payload = json.dumps(problems.body(problem, request_id)).encode()
    headers = [(b"content-type", b"application/problem+json"), (b"content-length", str(len(payload)).encode()),
               (b"x-request-id", request_id.encode())] + SECURITY_HEADERS + list(extra_headers)
    await send({"type": "http.response.start", "status": problem.status, "headers": headers})
    await send({"type": "http.response.body", "body": payload})


class ApiMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()
        incoming = dict(scope["headers"]).get(b"x-request-id", b"").decode("latin-1")
        request_id = incoming if _REQUEST_ID.match(incoming) else uuid.uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        stats = dbcall.start_request()
        status = {"code": 0, "sent": False}

        async def wrapped_send(message):
            if message["type"] == "http.response.start":
                status["code"], status["sent"] = message["status"], True
                keep = [(k, v) for k, v in message["headers"] if k.lower() not in (b"x-request-id", b"cache-control")]
                message = {**message, "headers": keep + [(b"x-request-id", request_id.encode())] + SECURITY_HEADERS}
            await send(message)

        try:
            await self._guarded(scope, receive, wrapped_send, request_id)
        except BodyTooLarge:
            if not status["sent"]:
                await _send_problem(send, request_id, "payload_too_large")
                status["code"] = 413
        except Exception as exc:  # noqa: BLE001  the catch-all: class name only, no message, no traceback
            error_log.critical("unhandled %s", type(exc).__name__, extra={"error_code": "api_unhandled", "source": "api"})
            if not status["sent"]:
                await _send_problem(send, request_id, "internal_error")
                status["code"] = 500
        finally:
            self._log(scope, request_id, status["code"], started, stats)

    async def _guarded(self, scope, receive, send, request_id):
        cap = _cap(scope["path"])
        headers = dict(scope["headers"])
        length = headers.get(b"content-length", b"")
        if length.isdigit() and int(length) > cap:
            raise BodyTooLarge
        if sum(len(k) + len(v) for k, v in scope["headers"]) > settings.MAX_HEADER_BYTES:
            await _send_problem(send, request_id, "malformed_request")
            return
        seen = 0

        async def counted_receive():
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > cap:
                    scope["state"]["body_too_large"] = True  # FastAPI turns a read error into a 400: the handler checks this
                    raise BodyTooLarge
            return message

        await self.app(scope, counted_receive, send)

    @staticmethod
    def _log(scope, request_id, code, started, stats):
        route = scope.get("route")
        principal = scope.get("state", {}).get("principal")
        actor = getattr(principal, "actor", None)
        event = {
            "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
            "request_id": request_id, "method": scope["method"],
            "route": getattr(route, "path", "unmatched"), "status": code,
            "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            "scope": getattr(principal, "kind", "-"), "role": getattr(principal, "role", None) or "-",
            "actor_hash": hashlib.sha256(actor.encode()).hexdigest()[:12] if actor else "-",
            "db_calls": stats["calls"], "db_ms": round(stats["seconds"] * 1000, 2)}
        state = scope.get("state", {})
        if state.get("audit_action"):
            event["audit_action"] = state["audit_action"]
            if isinstance(state.get("audit_count"), int):
                event["audit_count"] = state["audit_count"]
        access_log.info(json.dumps(event))
