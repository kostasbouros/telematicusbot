"""Bearer tokens (scopes), actor and role (docs/api/DESIGN.md section 3). `access(...)` is the one dependency every
/v1 route uses: authenticate -> API rate limit -> scope -> actor and role.

A role comes from the API's own allowlists (STAFF_*), never from a header: X-Eva-Role is only a claim that may not be
above the allowlist role. The chat token may not send an actor at all."""
import hashlib
import hmac
import re
from dataclasses import dataclass

import config
import db
from fastapi import Request
from eva_api import ratelimit, settings
from eva_api.problems import ProblemError

ADMIN_SCOPES = frozenset({"admin:read", "admin:write"})
_ACTOR = re.compile(r"^[^@\s]{1,100}@[^@\s]{1,150}$")
# route minimum -> roles that satisfy it. translator is its own lane; editor and admin include everything below them.
ACCEPTS = {"viewer": {"viewer", "editor", "admin"}, "editor": {"editor", "admin"}, "admin": {"admin"},
           "translator": {"translator", "editor", "admin"},
           # any signed-in staff member, for routes about their own session only (staff_seen / staff_idle): a translator
           # signs in too, and was refused here before API prompt 8 (found when the api-mode suite became the default)
           "staff": {"viewer", "editor", "admin", "translator"}}
CLAIMS = {"admin": {"admin", "editor", "viewer", "translator"}, "editor": {"editor", "viewer"},
          "viewer": {"viewer"}, "translator": {"translator"}}


@dataclass(frozen=True)
class Principal:
    kind: str          # "chat" | "admin"
    scopes: frozenset
    token_id: str      # first 12 hex of the token's SHA-256: safe to log, useless to an attacker
    actor: str = None
    role: str = None
    permissions: frozenset = frozenset()  # after any lower role claim; for routes that check inline


def derived_role(email):
    """The tier db.resolve_access gives this email (the allowlists, or the RBAC tables once staff users exist)."""
    return db.resolve_access(email)[0]


def _authenticate(request):
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip() or len(token) > 512:
        raise ProblemError("unauthorized", headers={"WWW-Authenticate": "Bearer"})
    digest = hashlib.sha256(token.strip().encode()).hexdigest()
    found = None
    for kind, scopes in (("chat", frozenset({"chat"})), ("admin", ADMIN_SCOPES)):
        for configured in settings.token_hashes(kind.upper()):
            if hmac.compare_digest(digest, configured):  # every candidate is compared: no early exit on the first hit
                found = found or (kind, scopes)
    if found is None:
        raise ProblemError("unauthorized", headers={"WWW-Authenticate": "Bearer"})
    return found[0], found[1], digest[:12]


def _rate_class(kind, method, destructive):
    if destructive:
        return "destructive"
    return f"{kind}-{'read' if method in ('GET', 'HEAD') else 'write'}"


def _staff(request, kind, role, permission=None):
    """(actor, role) for a request, enforcing the actor rules of DESIGN 3.2. With a `permission` the route is gated on it
    (db.resolve_access, capped by the claimed role) and `role` is only the legacy name kept for the docs."""
    actor_header, role_claim = request.headers.get("x-eva-actor"), request.headers.get("x-eva-role")
    if kind == "chat":
        if actor_header is not None or role_claim is not None:
            raise ProblemError("actor_not_allowed")
        return None, None, frozenset()
    actor = (actor_header or "").strip().lower() or None
    if actor is None:
        if role:
            raise ProblemError("actor_required")
        return None, None, frozenset()
    if not _ACTOR.match(actor):
        raise ProblemError("malformed_request", "X-Eva-Actor is not an email address")
    have, permissions = db.resolve_access(actor)
    if role_claim is not None and (have is None or role_claim.strip().lower() not in CLAIMS[have]):
        raise ProblemError("role_mismatch")
    effective = (role_claim or "").strip().lower() or have
    if effective is not None and effective != have:  # a claim below the person's own tier narrows them to that tier's defaults
        permissions = permissions & db.RBAC_TIER_PERMISSIONS[effective]
    if permission:
        if effective is None or permission not in permissions:
            raise ProblemError("forbidden_role")
    elif role and (effective is None or effective not in ACCEPTS[role]):
        raise ProblemError("forbidden_role")
    return actor, effective, permissions


def access(scopes, role=None, destructive=False, permission=None):
    """FastAPI dependency: the caller needs one of `scopes`; admin routes may need a minimum `role`, or (migrated routes)
    a `permission` such as "content:write", with `role` kept as the legacy name that tests/test_api_permissions.py
    checks the permission against."""
    wanted = frozenset(scopes)

    def dependency(request: Request) -> Principal:
        kind, have, token_id = _authenticate(request)
        wait = ratelimit.take(token_id, _rate_class(kind, request.method, destructive))
        if wait is not None:
            raise ProblemError("rate_limited", retry_after=wait, headers={"Retry-After": str(wait)})
        if not have & wanted:
            raise ProblemError("forbidden_scope")
        actor, effective, permissions = _staff(request, kind, role, permission)
        principal = Principal(kind, have, token_id, actor, effective, permissions)
        request.state.principal = principal
        return principal
    dependency.legacy_role, dependency.permission = role, permission
    return dependency
