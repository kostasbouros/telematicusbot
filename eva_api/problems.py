"""problem+json errors (RFC 9457) and the mapping from db exceptions (docs/api/DESIGN.md section 4).

`detail` carries a db message only for ValueError (business text staff read today), IntegrityError (trigger text; dbcore
already strips values) and OperationalError (already sanitised). Any other exception is the class name only, never str(exc)."""
import db

TITLES = {
    "malformed_request": "Malformed request", "unauthorized": "Authentication required",
    "forbidden_scope": "Token scope does not allow this", "forbidden_role": "Role does not allow this",
    "role_mismatch": "Claimed role is above the allowlist", "actor_not_allowed": "Actor header not allowed here",
    "actor_required": "Actor header required", "setting_locked": "Setting is locked", "not_found": "Not found",
    "method_not_allowed": "Method not allowed", "tickets_full": "Ticket limit reached",
    "duplicate_category": "Duplicate category", "self_approval": "Approval by the author is refused",
    "lesson_no_case": "Lesson has no regression case", "lesson_self_approval": "Approval by the author is refused",
    "business_rule_refused": "Refused by a business rule", "append_only_violation": "History cannot be changed",
    "integrity_refused": "Refused by the database", "takeover_held": "Chat is held by someone else",
    "not_holder": "Not the holder of this chat", "idempotency_in_progress": "Request still in progress",
    "payload_too_large": "Body too large", "validation_failed": "Validation failed",
    "idempotency_key_mismatch": "Idempotency key reused with a different body", "rate_limited": "Too many requests",
    "db_busy": "Database busy", "write_outcome_unknown": "Write outcome unknown", "db_unavailable": "Database unavailable",
    "internal_error": "Internal error",
}
STATUS = {
    "malformed_request": 400, "unauthorized": 401, "forbidden_scope": 403, "forbidden_role": 403, "role_mismatch": 403,
    "actor_not_allowed": 403, "actor_required": 403, "setting_locked": 403, "not_found": 404, "method_not_allowed": 405,
    "tickets_full": 409, "duplicate_category": 409, "self_approval": 409, "lesson_no_case": 409,
    "lesson_self_approval": 409, "business_rule_refused": 409, "append_only_violation": 409, "integrity_refused": 409,
    "takeover_held": 409, "not_holder": 409, "idempotency_in_progress": 409, "payload_too_large": 413,
    "validation_failed": 422, "idempotency_key_mismatch": 422, "rate_limited": 429, "db_busy": 503,
    "write_outcome_unknown": 503, "db_unavailable": 503, "internal_error": 500,
}
# ValueError texts that get their own code (exact match): the client re-raises ValueError(detail) for all of them.
_TEXT_CODES = {"TICKETS_FULL": "tickets_full", "DUPLICATE_CATEGORY": "duplicate_category",
               "SELF_APPROVAL": "self_approval", "LESSON_NO_CASE": "lesson_no_case",
               "LESSON_SELF_APPROVAL": "lesson_self_approval"}


class ProblemError(Exception):
    def __init__(self, code, detail=None, errors=None, retry_after=None, retryable=None, headers=None):
        super().__init__(code)  # the code only: str(exc) is never a db message
        self.code, self.detail, self.errors = code, detail, errors
        self.retry_after, self.retryable, self.headers = retry_after, retryable, headers or {}

    @property
    def status(self):
        return STATUS[self.code]


def body(problem, request_id):
    out = {"type": f"urn:eva:problem:{problem.code}", "title": TITLES[problem.code], "status": problem.status,
           "code": problem.code, "request_id": request_id}
    if problem.detail is not None:
        out["detail"] = problem.detail
    if problem.retryable is not None:
        out["retryable"] = problem.retryable
    if problem.errors:
        out["errors"] = problem.errors
    return out


def _value_error(exc):
    text = str(exc)
    for constant, code in _TEXT_CODES.items():
        if text == getattr(db, constant, None):
            return ProblemError(code, text)
    return ProblemError("business_rule_refused", text)


def from_db(exc):
    """The ProblemError for an exception raised by a db function, or None when it is not one of ours."""
    if isinstance(exc, db.IntegrityError):
        text = str(exc)
        code = "append_only_violation" if ("append-only" in text or "never deleted" in text) else "integrity_refused"
        return ProblemError(code, text)
    if isinstance(exc, db.OperationalError):
        text = str(exc)
        if "may not have been saved" in text:
            return ProblemError("write_outcome_unknown", text, retryable=False, retry_after=None)
        retryable = bool(getattr(exc, "retryable", False))
        busy = retryable or "locked" in text
        return ProblemError("db_busy" if busy else "db_unavailable", text, retryable=retryable,
                            retry_after=1 if busy else None)
    if isinstance(exc, db.DBError):
        return ProblemError("db_unavailable", type(exc).__name__, retryable=False)
    if isinstance(exc, ValueError):
        return _value_error(exc)
    return None
