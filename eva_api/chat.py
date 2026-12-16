"""What the chat-scope routes share (docs/api/DESIGN.md 3.3, 3.4, 5): conversation proofs, chat projections, Idempotency-Key.

A proof is the resume hash or device hash a browser session holds (X-Eva-Proofs: h1,h2,...). A conversation the proofs do not
open is `404 not_found`, never 403: the API does not say whether it exists."""
import hashlib
import json
import re

from fastapi import Request
from fastapi.responses import JSONResponse

import db
from eva_api import dbcall
from eva_api.problems import ProblemError

MAX_PROOFS = 50
_PROOF = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_KEY = re.compile(r"^[A-Za-z0-9_-]{8,128}$")
# D12: withheld from the chat scope, present with null so store keeps db's key set.
HIDDEN_CONVERSATION = ("client_ip", "user_agent", "resume_hash", "device_hash", "verified_customer_id")
CHAT_TICKET = ("id", "ref", "kind", "created_at", "plate", "contact_phone", "contact_name", "contact_email",
               "preferred_contact_time")


def proofs(request: Request):
    values = [p.strip() for p in request.headers.get("x-eva-proofs", "").split(",") if p.strip()]
    if len(values) > MAX_PROOFS or not all(_PROOF.match(p) for p in values):
        raise ProblemError("malformed_request", "X-Eva-Proofs is not a list of up to 50 hashes")
    return values


def permitted(request, conversation_id):
    """True when the request's proofs open this conversation (the one place that decides; tests narrow it, see tests/conftest.py)."""
    held = proofs(request)
    return bool(held) and bool(dbcall.call(db.conversation_access, conversation_id, held))


def authorise(request, conversation_id):
    """Raises 404 unless the request's proofs open this conversation."""
    if not permitted(request, conversation_id):
        raise ProblemError("not_found")


def device_hash(request):
    """The X-Eva-Device-Hash header: a secret capability (never logged, never in a URL). 422 when missing or malformed."""
    value = request.headers.get("x-eva-device-hash", "").strip()
    if not _PROOF.match(value):
        raise ProblemError("validation_failed", errors=[{"field": "X-Eva-Device-Hash", "message": "required, a device hash"}])
    return value


def conversation(row):
    return None if row is None else {k: (None if k in HIDDEN_CONVERSATION else v) for k, v in row.items()}


def ticket(row):
    return {k: (v if k in CHAT_TICKET else None) for k, v in row.items()}


def keyed(request, principal, template, payload, run, status=201, headers=None):
    """Runs `run()` once per Idempotency-Key: a repeat of the same request returns the first answer (Idempotent-Replayed: true),
    the same key with another request is 422, the same key still running is 409. Only ids and counts are stored."""
    key = request.headers.get("idempotency-key", "")
    if not _KEY.match(key):
        raise ProblemError("validation_failed", errors=[{"field": "Idempotency-Key", "message": "required, 8-128 of A-Za-z0-9_-"}])
    scope = f"{principal.kind}:{request.method} {template}"
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
                            .encode("utf-8")).hexdigest()
    state, code, stored = dbcall.call(db.idempotency_begin, scope, key, digest)
    extra = headers or (lambda _body: {})  # response headers computed from the body (Location)
    if state == "replay":
        body = json.loads(stored)
        return JSONResponse(body, status_code=code, headers={**extra(body), "Idempotent-Replayed": "true"})
    if state == "mismatch":
        raise ProblemError("idempotency_key_mismatch")
    if state == "in_progress":
        raise ProblemError("idempotency_in_progress", retry_after=1)
    try:
        body = run()
    except BaseException:
        dbcall.call(db.idempotency_release, scope, key)  # nothing was stored: the client's retry runs it again
        raise
    dbcall.call(db.idempotency_finish, scope, key, status, json.dumps(body))
    return JSONResponse(body, status_code=status, headers=extra(body))
