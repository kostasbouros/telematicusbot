"""Reverse error mapping (docs/api/DESIGN.md 4.2 and 4.3): a problem+json body becomes the db.* exception a caller already
catches. The exception text is the `detail` verbatim, so `str(exc) == db.TICKETS_FULL`, "append-only" in text, "locked" in
text and "may not have been saved" in text keep working. Nothing here ever echoes a URL, a header or a response body."""
import db

LOST = db.dbcore.errors.CONNECTION_LOST  # the text the portal already shows for a lost connection (staff.friendly_error)
BUSY = "database is locked: the data API is busy, try again"  # "locked" so the existing 'busy, try again' path applies

_PERMISSION = {"unauthorized", "forbidden_scope", "forbidden_role", "role_mismatch", "actor_not_allowed", "actor_required"}
_VALUE = {"malformed_request", "setting_locked", "tickets_full", "duplicate_category", "self_approval", "lesson_no_case",
          "lesson_self_approval", "business_rule_refused", "payload_too_large", "validation_failed",
          "idempotency_key_mismatch"}


def lost(retryable):
    """The connection to the API (or the API's own gateway) failed before a usable answer."""
    return db.OperationalError(LOST, retryable=retryable)


def from_problem(code, detail=None, retryable=None, retry_ok=False):
    """The exception for a problem code. `retry_ok`: the call was retried under the retry rules (reads, keyed writes)."""
    text = detail if isinstance(detail, str) and detail else code
    if code in _VALUE:
        return ValueError(text)
    if code in _PERMISSION:
        return PermissionError(code)
    if code in ("append_only_violation", "integrity_refused"):
        return db.IntegrityError(text)
    if code in ("db_busy", "write_outcome_unknown"):
        return db.OperationalError(text, retryable=bool(retryable))
    if code == "db_unavailable":
        if text == "DBError":  # the API sends only the class name for a plain DBError
            return db.DBError(text)
        return db.OperationalError(text, retryable=bool(retryable))
    if code in ("rate_limited", "idempotency_in_progress"):
        return db.OperationalError(BUSY, retryable=True)
    if code == "internal_error":
        return db.DBError("internal error")
    return db.DBError("unexpected API response")  # includes not_found / takeover_* the wrapper did not claim
