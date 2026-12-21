"""Staff-portal routes for review, takeover, audit, analytics and data protection."""
from datetime import date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

import config
import db
from eva_api import chat, dbcall
from eva_api.auth import Principal, access
from eva_api.openapi import problems_for
from eva_api.problems import ProblemError

router = APIRouter()
STAFF_SELF = access(("admin:read",), role="staff")  # any staff role; the route acts on the caller's own row only
STAFF_SELF_WRITE = access(("admin:write",), role="staff")  # same, for a write about the caller themselves
# One gate per (resource, action): the permission is the rule, `role` is the legacy name tests/test_api_permissions.py checks it against.
AUDIT_READ = access(("admin:read",), role="viewer", permission="audit:read")
AUDIT_WRITE = access(("admin:write",), role="editor", permission="audit:write")
AUDIT_WRITE_D = access(("admin:write",), role="editor", destructive=True, permission="audit:write")
ERRORS_READ = access(("admin:read",), role="viewer", permission="errors:read")
ERRORS_WRITE = access(("admin:write",), role="editor", permission="errors:write")
FEEDBACK_READ = access(("admin:read",), role="viewer", permission="feedback:read")
FEEDBACK_WRITE = access(("admin:write",), role="editor", permission="feedback:write")
INBOX_READ = access(("admin:read",), role="viewer", permission="inbox:read")
INBOX_WRITE = access(("admin:write",), role="editor", permission="inbox:write")
RBAC_READ = access(("admin:read",), role="admin", permission="rbac:read")
RBAC_WRITE = access(("admin:write",), role="admin", permission="rbac:write")
REVIEW_READ = access(("admin:read",), role="viewer", permission="review:read")
REVIEW_WRITE = access(("admin:write",), role="editor", permission="review:write")
MAX_PAGE = 200
MAX_CURSOR_ROWS = 1000
MAX_WINDOW_DAYS = 93
REDACTED_FIELDS = frozenset({
    "client_ip", "user_agent", "contact_phone", "plate", "contact_name", "contact_email", "preferred_contact_time", "payload",
    "token_map",
})
ERRORS = problems_for(401, 403, 404, 409, 422, 429, 503, 500)


def _route(method, path, functions, operation_id, summary, role="viewer", *, destructive=False, status_code=None,
           scope=None):
    scope = scope or ("admin:read" if role == "viewer" else "admin:write")
    responses = dict(ERRORS)
    options = {
        "operation_id": operation_id,
        "tags": ["staff-portal"],
        "summary": summary,
        "responses": responses,
        "openapi_extra": {"x-db-functions": functions, "x-min-role": role,
                          "security": [{"bearerAuth": [scope]}]},
    }
    if status_code is not None:
        options["status_code"] = status_code
    return getattr(router, method)(path, **options)


def _problem(field, message):
    raise ProblemError("validation_failed", errors=[{"field": field, "message": message}])


def _parse_time(value, field):
    if not isinstance(value, str) or not value:
        _problem(field, "required ISO date or UTC timestamp")
    try:
        parsed = date.fromisoformat(value) if len(value) == 10 else datetime.fromisoformat(value)
    except ValueError:
        _problem(field, "invalid ISO date or UTC timestamp")
    if isinstance(parsed, datetime) and parsed.utcoffset() is not None:
        _problem(field, "timestamps must be UTC without a timezone suffix")
    return datetime.combine(parsed, datetime.min.time()) if isinstance(parsed, date) and not isinstance(parsed, datetime) else parsed


def _window(start, end):
    first, last = _parse_time(start, "start"), _parse_time(end, "end")
    if first > last:
        _problem("start", "must not be after end")
    first_day = first.date() if isinstance(first, datetime) else first
    last_day = last.date() if isinstance(last, datetime) else last
    if (last_day - first_day).days + 1 > MAX_WINDOW_DAYS:
        _problem("window", "window_too_large: at most 93 days")


def _page(rows, limit, cursor=None, key="id"):
    cursor_value = lambda row: key(row) if callable(key) else row.get(key)
    capped = len(rows) > MAX_CURSOR_ROWS
    rows = rows[:MAX_CURSOR_ROWS]
    if cursor is not None:
        position = next((i for i, row in enumerate(rows) if str(cursor_value(row)) == cursor), None)
        if position is None:
            _problem("cursor", "cursor_too_deep")
        if capped and position == len(rows) - 1:
            _problem("cursor", "cursor_too_deep")
        rows = rows[position + 1:]
    items = rows[:limit]
    more = len(rows) > limit or (capped and len(rows) > 0 and len(items) == len(rows))
    next_cursor = str(cursor_value(items[-1])) if items and more else None
    return {"items": items, "next_cursor": next_cursor}


def _redact(value, principal):
    if principal.role not in ("viewer", "translator"):
        return value
    if isinstance(value, list):
        return [_redact(row, principal) for row in value]
    if isinstance(value, dict):
        return {key: None if key in REDACTED_FIELDS else _redact(item, principal) for key, item in value.items()}
    return value


def _ids(text, field="ids", maximum=200):
    if text is None:
        return None
    try:
        values = [int(item) for item in text.split(",") if item.strip()]
    except ValueError:
        _problem(field, "comma-separated integers required")
    if len(values) > maximum:
        _problem(field, f"at most {maximum} ids")
    return values


class ReviewRow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conversation_id: int | None = None
    week: str | None = None
    sample_reason: str | None = None
    reviewer: str | None = None
    tag: str | None = None
    severity: str | None = None
    disposition: str | None = None
    intent: str | None = None
    linked_case_id: str | None = None
    linked_lesson_id: int | None = None
    linked_revision_id: int | None = None
    supersedes: int | None = None


class ReviewCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    row: ReviewRow


class StaffReply(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=config.MAX_INPUT_CHARS)


class AckBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field(default="", max_length=500)


class ExportBody(BaseModel):
    """Admin > Export. The window is UTC, 'YYYY-MM-DD HH:MM:SS' (the page converts from Athens time). The actor is
    never a body field: it is the signed-in caller."""
    model_config = ConfigDict(extra="forbid")
    datasets: list[str] = Field(min_length=1, max_length=len(db.EXPORT_DATASETS))
    start: str = Field(pattern=r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
    end: str = Field(pattern=r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
    format: Literal["csv", "xlsx"]


class IdsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[int] = Field(min_length=1, max_length=50)


class ConversationSearch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conversation_id: int | None = None
    contact: str | None = Field(default=None, max_length=200)
    customer_id: str | None = Field(default=None, max_length=200)


class CustomerLookup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conversation_ids: list[int] = Field(max_length=50)


class RateBucketReset(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(max_length=200, pattern=r"^login:.+$")


class RetentionPurge(BaseModel):
    model_config = ConfigDict(extra="forbid")
    days: int = Field(ge=1, le=3650)


@_route("get", "/v1/handoffs", ["open_handoffs"], "get_handoffs", "Open customer handoffs")
def handoffs(limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 100, cursor: str | None = None,
             principal: Principal = Depends(INBOX_READ)):
    rows = dbcall.call(db.open_handoffs)
    return JSONResponse(_redact(_page(rows, limit, cursor, "conversation_id"), principal))


@_route("post", "/v1/conversations/{id}/takeover-claims", ["pickup"], "post_conversations_id_takeover_claims",
        "Claim a conversation for live staff handling", role="editor")
def pickup(conversation_id: Annotated[int, Path(alias="id")], principal: Principal = Depends(INBOX_WRITE)):
    if not dbcall.call(db.pickup, conversation_id, principal.actor):
        raise ProblemError("takeover_held")
    return JSONResponse({"held": True})


@_route("post", "/v1/conversations/{id}/staff-replies", ["staff_reply"], "post_conversations_id_staff_replies",
        "Append a reply as the current takeover holder", role="editor", status_code=201)
def staff_reply(conversation_id: Annotated[int, Path(alias="id")], body: StaffReply, request: Request,
                principal: Principal = Depends(INBOX_WRITE)):
    payload = {"conversation_id": conversation_id, "actor": principal.actor, "text": body.text}

    def run():
        message_id = dbcall.call(db.staff_reply, conversation_id, principal.actor, body.text)
        if message_id is None:
            raise ProblemError("not_holder")
        return {"message_id": message_id}

    return chat.keyed(request, principal, "/v1/conversations/{id}/staff-replies", payload,
                      run,
                      status=201)


class NewReplyTemplate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    topic: str = Field(min_length=1, max_length=40)
    language: str = Field(min_length=1, max_length=16)
    title: str = Field(max_length=200)
    text: str = Field(max_length=config.MAX_INPUT_CHARS * 2)


@_route("get", "/v1/reply-templates", ["reply_templates"], "get_reply_templates",
        "Active reply templates for a topic and language (the topic's own first, then the general ones)", role="editor")
def reply_templates(topic: Annotated[str, Query(min_length=1, max_length=40)],
                    language: Annotated[str, Query(min_length=1, max_length=16)], _=Depends(INBOX_WRITE)):
    return JSONResponse({"items": dbcall.call(db.reply_templates, topic, language)})


@_route("post", "/v1/reply-templates", ["add_reply_template"], "post_reply_templates",
        "Add a reply template (never an edit; the text is redacted)", role="editor", status_code=201)
def add_reply_template(body: NewReplyTemplate, request: Request, principal: Principal = Depends(INBOX_WRITE)):
    payload = {"actor": principal.actor, **body.model_dump()}
    return chat.keyed(request, principal, "/v1/reply-templates", payload,
                      lambda: {"id": dbcall.call(db.add_reply_template, principal.actor, body.topic, body.language,
                                                 body.title, body.text)}, status=201)


@_route("post", "/v1/reply-templates/{id}/archive", ["archive_reply_template"], "post_reply_templates_id_archive",
        "Archive a reply template (templates are never deleted)", role="editor", status_code=204)
def archive_reply_template(template_id: Annotated[int, Path(alias="id")], principal: Principal = Depends(INBOX_WRITE)):
    if not dbcall.call(db.archive_reply_template, template_id, principal.actor):
        raise ProblemError("not_found")
    return Response(status_code=204)


class GridLayout(BaseModel):
    model_config = ConfigDict(extra="forbid")
    layout: list[dict[str, Any]] = Field(max_length=db.GRID_MAX_COLUMNS)


GridId = Annotated[str, Path(alias="grid_id", min_length=1, max_length=80)]


@_route("get", "/v1/grid-layouts/{grid_id}", ["grid_layout"], "get_grid_layouts_id",
        "The caller's saved column layout for one staff grid (null when none)", role="staff", scope="admin:read")
def grid_layout(grid_id: GridId, principal: Principal = Depends(STAFF_SELF)):
    return JSONResponse({"layout": dbcall.call(db.grid_layout, principal.actor, grid_id)})


@_route("put", "/v1/grid-layouts/{grid_id}", ["save_grid_layout"], "put_grid_layouts_id",
        "Save the caller's column widths, order and sort for one staff grid", role="staff", status_code=204)
def save_grid_layout(grid_id: GridId, body: GridLayout, principal: Principal = Depends(STAFF_SELF_WRITE)):
    dbcall.call(db.save_grid_layout, principal.actor, grid_id, body.layout)
    return Response(status_code=204)


@_route("delete", "/v1/grid-layouts/{grid_id}", ["reset_grid_layout"], "delete_grid_layouts_id",
        "Reset the caller's layout of one staff grid to the default", role="staff", status_code=204)
def reset_grid_layout(grid_id: GridId, principal: Principal = Depends(STAFF_SELF_WRITE)):
    dbcall.call(db.reset_grid_layout, principal.actor, grid_id)
    return Response(status_code=204)


class StaffLoginToken(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token_hash: str = Field(max_length=200)  # the db judges the shape: malformed resumes to nobody, create raises


class StaffLoginResume(StaffLoginToken):
    idle_minutes: float = Field(ge=1, le=1440)


# Resuming happens before anyone is known (a browser refresh): the admin token alone, no actor, like the login rate limit.
UNATTRIBUTED_WRITE = access(("admin:write",), role=None)


@_route("post", "/v1/staff-login-sessions", ["create_staff_session"], "post_staff_login_sessions",
        "Remember the signed-in caller under the SHA-256 of their browser's session token", role="staff", status_code=204)
def create_staff_session(body: StaffLoginToken, principal: Principal = Depends(STAFF_SELF_WRITE)):
    dbcall.call(db.create_staff_session, principal.actor, body.token_hash)
    return Response(status_code=204)


@_route("post", "/v1/staff-login-sessions/resume", ["resume_staff_session"], "post_staff_login_sessions_resume",
        "Who a browser's session token belongs to (null when unknown, idle or too old); counts as activity", role="staff",
        scope="admin:write")
def resume_staff_session(body: StaffLoginResume, _: Principal = Depends(UNATTRIBUTED_WRITE)):
    return JSONResponse({"email": dbcall.call(db.resume_staff_session, body.token_hash, body.idle_minutes)})


@_route("post", "/v1/staff-login-sessions/end", ["end_staff_session"], "post_staff_login_sessions_end",
        "Sign out: delete the caller's own session token", role="staff", status_code=204)
def end_staff_session(body: StaffLoginToken, principal: Principal = Depends(STAFF_SELF_WRITE)):
    dbcall.call(db.end_staff_session, principal.actor, body.token_hash)
    return Response(status_code=204)


@_route("get", "/v1/reply-suggestions", ["past_staff_replies"], "get_reply_suggestions",
        "How colleagues replied to earlier chats on this topic and language (no author)", role="editor")
def reply_suggestions(topic: Annotated[str, Query(min_length=1, max_length=40)],
                      language: Annotated[str, Query(min_length=1, max_length=16)],
                      exclude_conversation: Annotated[int | None, Query(ge=1)] = None,
                      limit: Annotated[int, Query(ge=1, le=20)] = 8, _=Depends(INBOX_WRITE)):
    return JSONResponse({"items": dbcall.call(db.past_staff_replies, topic, language, exclude_conversation, limit)})


@_route("post", "/v1/conversations/{id}/handbacks", ["handback"], "post_conversations_id_handbacks",
        "Return a conversation to MatiX", role="editor", status_code=204)
def handback(conversation_id: Annotated[int, Path(alias="id")], principal: Principal = Depends(INBOX_WRITE)):
    if not dbcall.call(db.handback, conversation_id, principal.actor):
        raise ProblemError("not_holder")
    return Response(status_code=204)


@_route("get", "/v1/conversations/{id}/takeover-events", ["takeover_events"],
        "get_conversations_id_takeover_events", "Append-only takeover history")
def takeover_events(conversation_id: Annotated[int, Path(alias="id")], _=Depends(INBOX_READ)):
    return JSONResponse({"items": dbcall.call(db.takeover_events, conversation_id)})


@_route("get", "/v1/conversations/{id}/continuations", ["conversation_continuations"],
        "get_conversations_id_continuations", "Chats started from this one by a product switch")
def conversation_continuations(conversation_id: Annotated[int, Path(alias="id")], _=Depends(INBOX_READ)):
    return JSONResponse({"items": dbcall.call(db.conversation_continuations, conversation_id)})


@_route("get", "/v1/tickets", ["list_tickets"], "get_tickets", "Staff ticket queue")
def tickets(limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 100, cursor: str | None = None,
            principal: Principal = Depends(INBOX_READ)):
    rows = dbcall.call(db.list_tickets, None, MAX_CURSOR_ROWS + 1)
    return JSONResponse(_redact(_page(rows, limit, cursor), principal))


@_route("get", "/v1/counts/tickets", ["count_tickets"], "get_counts_tickets", "Total support-ticket count")
def count_tickets(_=Depends(INBOX_READ)):
    return JSONResponse({"count": dbcall.call(db.count_tickets)})


@_route("get", "/v1/counts/feedback", ["count_feedback"], "get_counts_feedback", "Feedback count by queue status")
def count_feedback(status: str = "new", _=Depends(FEEDBACK_READ)):
    return JSONResponse({"count": dbcall.call(db.count_feedback, status)})


@_route("get", "/v1/feedback", ["list_feedback"], "get_feedback_queue", "Reply feedback queue")
def feedback(status: str = "new", limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 100, cursor: str | None = None,
             principal: Principal = Depends(FEEDBACK_READ)):
    rows = dbcall.call(db.list_feedback, status, MAX_CURSOR_ROWS + 1)
    return JSONResponse(_redact(_page(rows, limit, cursor), principal))


@_route("get", "/v1/feedback/{id}", ["get_feedback"], "get_feedback_id", "One feedback item")
def get_feedback(feedback_id: Annotated[int, Path(alias="id")], principal: Principal = Depends(FEEDBACK_READ)):
    row = dbcall.call(db.get_feedback, feedback_id)
    return JSONResponse(_redact(row, principal))


@_route("post", "/v1/feedback/{id}/dismissal", ["dismiss_feedback"], "post_feedback_id_dismissal",
        "Dismiss a feedback item", role="editor", status_code=204)
def dismiss_feedback(feedback_id: Annotated[int, Path(alias="id")], _=Depends(FEEDBACK_WRITE)):
    dbcall.call(db.dismiss_feedback, feedback_id)
    return Response(status_code=204)


@_route("get", "/v1/grounding-flags", ["list_grounding_flags"], "get_grounding_flags", "Replies with grounding flags")
def grounding_flags(limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 100, cursor: str | None = None,
                    _=Depends(REVIEW_READ)):
    rows = dbcall.call(db.list_grounding_flags, MAX_CURSOR_ROWS + 1)
    return JSONResponse(_page(rows, limit, cursor))


@_route("post", "/v1/messages/{id}/grounding-review", ["mark_grounding_reviewed"],
        "post_messages_id_grounding_review", "Mark grounding flags as reviewed", role="editor", status_code=204)
def mark_grounding_reviewed(message_id: Annotated[int, Path(alias="id")], _=Depends(REVIEW_WRITE)):
    dbcall.call(db.mark_grounding_reviewed, message_id)
    return Response(status_code=204)


@_route("get", "/v1/accuracy", ["accuracy_stats"], "get_accuracy", "Reply accuracy by model")
def accuracy(_=Depends(REVIEW_READ)):
    return JSONResponse({"items": dbcall.call(db.accuracy_stats)})


@_route("get", "/v1/conversation-outcomes", ["outcome_stats"], "get_conversation_outcomes",
        "Conversation counts by outcome")
def conversation_outcomes(_=Depends(REVIEW_READ)):
    return JSONResponse({"outcomes": dbcall.call(db.outcome_stats)})


@_route("get", "/v1/ratings", ["list_ratings"], "get_ratings", "Conversation ratings")
def ratings(limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 50, cursor: str | None = None,
            _=Depends(FEEDBACK_READ)):
    rows = dbcall.call(db.list_ratings, MAX_CURSOR_ROWS + 1)
    return JSONResponse(_page(rows, limit, cursor,
                              lambda row: f"{row['created_at']}|{row['conversation_id']}"))


@_route("post", "/v1/reviews", ["add_review"], "post_reviews", "Append a review finding",
        role="editor", status_code=201)
def add_review(body: ReviewCreate, request: Request, idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
               principal: Principal = Depends(REVIEW_WRITE)):
    row = body.row.model_dump()
    row["reviewer"] = principal.actor
    payload = {"row": row}
    run = lambda: {"review_id": dbcall.call(db.add_review, row)}
    if idempotency_key:
        return chat.keyed(request, principal, "/v1/reviews", payload, run, status=201)
    return JSONResponse(run(), status_code=201)


@_route("get", "/v1/reviews", ["current_reviews"], "get_reviews", "Current review findings")
def reviews(conversation_ids: str | None = None, limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 100,
            cursor: str | None = None, _=Depends(REVIEW_READ)):
    ids = _ids(conversation_ids, "conversation_ids")
    rows = dbcall.call(db.current_reviews, ids)
    return JSONResponse(_page(rows, limit, cursor))


@_route("get", "/v1/conversations/{id}/reviews", ["review_history"],
        "get_conversations_id_reviews", "Review history for one conversation")
def review_history(conversation_id: Annotated[int, Path(alias="id")], limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 100,
                   cursor: str | None = None, _=Depends(REVIEW_READ)):
    rows = dbcall.call(db.review_history, conversation_id)
    return JSONResponse(_page(rows, limit, cursor))


@_route("get", "/v1/scores", ["latest_scores"], "get_scores", "Latest judge score for each conversation")
def scores(limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 100, cursor: str | None = None, _=Depends(REVIEW_READ)):
    rows = dbcall.call(db.latest_scores)
    return JSONResponse(_page(rows, limit, cursor, "conversation_id"))


@_route("get", "/v1/score-spend", ["score_spend_since"], "get_score_spend", "Judge spend since a UTC date")
def score_spend(start: str, _=Depends(REVIEW_READ)):
    _parse_time(start, "start")
    return JSONResponse({"usd": dbcall.call(db.score_spend_since, start)})


@_route("get", "/v1/audit/conversations", ["admin_conversations"], "get_audit_conversations",
        "Conversations and usage summary in a bounded window")
def audit_conversations(start: str, end: str, limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = MAX_PAGE,
                        cursor: str | None = None, principal: Principal = Depends(AUDIT_READ)):
    _window(start, end)
    rows = dbcall.call(db.admin_conversations, start, end, MAX_CURSOR_ROWS + 1)
    return JSONResponse(_redact(_page(rows, limit, cursor), principal))


@_route("get", "/v1/conversations/{id}/timeline", ["message_timeline"],
        "get_conversations_id_timeline", "Conversation transcript with staff and usage details")
def timeline(conversation_id: Annotated[int, Path(alias="id")], _=Depends(AUDIT_READ)):
    return JSONResponse({"items": dbcall.call(db.message_timeline, conversation_id)})


def _windowed(function, start, end):
    _window(start, end)
    return dbcall.call(function, start, end)


@_route("get", "/v1/analytics/usage-by-model", ["usage_by_model"], "get_analytics_usage_by_model",
        "Usage totals per provider and model")
def usage_by_model(start: str, end: str, _=Depends(AUDIT_READ)):
    return JSONResponse({"items": _windowed(db.usage_by_model, start, end)})


@_route("get", "/v1/analytics/usage-by-day", ["usage_by_day"], "get_analytics_usage_by_day",
        "Usage totals per day and model")
def usage_by_day(start: str, end: str, _=Depends(AUDIT_READ)):
    return JSONResponse({"items": _windowed(db.usage_by_day, start, end)})


@_route("get", "/v1/analytics/usage-rows", ["usage_rows"], "get_analytics_usage_rows",
        "Usage ledger rows in a bounded window")
def usage_rows(start: str, end: str, limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 200,
               cursor: str | None = None, _=Depends(AUDIT_READ)):
    return JSONResponse(_page(_windowed(db.usage_rows, start, end), limit, cursor))


@_route("get", "/v1/analytics/usage-breakdown", ["usage_breakdown"], "get_analytics_usage_breakdown",
        "Usage breakdown in a bounded window")
def usage_breakdown(start: str, end: str, _=Depends(AUDIT_READ)):
    return JSONResponse({"items": _windowed(db.usage_breakdown, start, end)})


@_route("get", "/v1/analytics/thinking-billing", ["thinking_billing_stats"],
        "get_analytics_thinking_billing", "Thinking-token billing statistics")
def thinking_billing(start: str, end: str, _=Depends(AUDIT_READ)):
    return JSONResponse({"items": _windowed(db.thinking_billing_stats, start, end)})


@_route("get", "/v1/analytics/tool-counts", ["tool_counts"], "get_analytics_tool_counts",
        "Tool outcomes in a bounded window")
def tool_counts(start: str, end: str, _=Depends(AUDIT_READ)):
    return JSONResponse({"items": _windowed(db.tool_counts, start, end)})


@_route("get", "/v1/analytics/reply-sources", ["reply_sources"], "get_analytics_reply_sources",
        "Reply source ids in a bounded window")
def reply_sources(start: str, end: str, _=Depends(AUDIT_READ)):
    return JSONResponse({"items": _windowed(db.reply_sources, start, end)})


@_route("get", "/v1/analytics/conversation-facts", ["conversation_facts"],
        "get_analytics_conversation_facts", "Counts-only conversation facts in a bounded window")
def conversation_facts(start: str, end: str, limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 200,
                       cursor: str | None = None, _=Depends(AUDIT_READ)):
    return JSONResponse(_page(_windowed(db.conversation_facts, start, end), limit, cursor))


@_route("get", "/v1/analytics/repeat-contacts", ["repeat_contacts", "repeat_contacts_by_device"],
        "get_analytics_repeat_contacts", "Repeat contacts in a bounded window")
def repeat_contacts(start: str, end: str, days: Annotated[int, Query(ge=0, le=365)] = 30,
                    by: str = "contact", _=Depends(AUDIT_READ)):
    _window(start, end)
    if by not in ("contact", "device"):
        _problem("by", "must be contact or device")
    function = db.repeat_contacts_by_device if by == "device" else db.repeat_contacts
    repeats, base = dbcall.call(function, start, end, days)
    return JSONResponse({"repeats": repeats, "base": base})


@_route("get", "/v1/budget-alerts", ["list_budget_alerts"], "get_budget_alerts", "Recorded budget crossings")
def budget_alerts(limit: Annotated[int, Query(ge=0, le=200)] = 20, _=Depends(AUDIT_READ)):
    return JSONResponse({"items": dbcall.call(db.list_budget_alerts, limit)})


@_route("get", "/v1/error-events", ["list_errors"], "get_error_events", "Critical and functional errors in a window")
def error_events(start: str, end: str, severity: Literal["critical", "functional"] | None = None,
                 source: Literal["chat", "api", "model", "tool", "mail", "data"] | None = None,
                 status: Literal["open", "acknowledged"] | None = None,
                 limit: Annotated[int, Query(ge=1, le=1000)] = 500, _=Depends(ERRORS_READ)):
    _window(start, end)
    return JSONResponse({"items": dbcall.call(db.list_errors, start, end, severity, source, status, limit)})


@_route("post", "/v1/error-events/{id}/acknowledgement", ["acknowledge_error"], "post_error_events_id_acknowledgement",
        "Acknowledge an error (final; false if it already was)", role="editor")
def acknowledge_error(error_id: Annotated[int, Path(alias="id")], body: AckBody, principal: Principal = Depends(ERRORS_WRITE)):
    return JSONResponse({"acknowledged": dbcall.call(db.acknowledge_error, error_id, principal.actor, body.note)})


@_route("get", "/v1/eval-runs", ["list_eval_runs"], "get_eval_runs", "Stored evaluation runs")
def eval_runs(limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 100, cursor: str | None = None,
              _=Depends(AUDIT_READ)):
    return JSONResponse(_page(dbcall.call(db.list_eval_runs), limit, cursor))


@_route("get", "/v1/eval-results/{key}", ["get_eval_result"], "get_eval_results_key",
        "Cached evaluation result")
def eval_result(key: Annotated[str, Path(min_length=1, max_length=200)], _=Depends(AUDIT_READ)):
    return JSONResponse({"result": dbcall.call(db.get_eval_result, key)})


@_route("post", "/v1/conversation-searches", ["find_conversations"], "post_conversation_searches",
        "Find conversations by id or customer contact", role="editor")
def find_conversations(body: ConversationSearch, _=Depends(INBOX_WRITE)):
    if body.conversation_id is None and not body.contact:
        _problem("conversation_id/contact", "provide a conversation id or a contact")
    if body.conversation_id is not None and (body.contact is not None or body.customer_id is not None):
        _problem("body", "conversation_id cannot be combined with contact fields")
    if body.customer_id is not None and not body.contact:
        _problem("customer_id", "requires contact")
    return JSONResponse({"conversation_ids": dbcall.call(db.find_conversations, body.conversation_id,
                                                          body.contact, body.customer_id)})


@_route("post", "/v1/verified-customer-lookups", ["verified_customer_ids"],
        "post_verified_customer_lookups", "Find distinct verified customer ids", role="editor")
def verified_customer_ids(body: CustomerLookup, _=Depends(INBOX_WRITE)):
    return JSONResponse({"customer_ids": sorted(dbcall.call(db.verified_customer_ids, body.conversation_ids))})


@_route("post", "/v1/exports", ["export_conversations"], "post_exports",
        "Export up to 50 conversations for a data request", role="editor", destructive=True, status_code=200)
def export_conversations(body: IdsBody, request: Request, _=Depends(AUDIT_WRITE_D)):
    request.state.audit_action = "conversation_export"
    data = dbcall.call(db.export_conversations, body.ids)
    request.state.audit_count = len(data)
    return JSONResponse({"items": data})


@_route("post", "/v1/export-datasets", ["export_datasets"], "post_export_datasets",
        "Export whole datasets for a UTC window (editors only; real contact data; audited)", role="editor",
        destructive=True, status_code=200)
def export_datasets(body: ExportBody, request: Request, principal: Principal = Depends(AUDIT_WRITE_D)):
    if any(name not in db.EXPORT_DATASETS for name in body.datasets):
        _problem("datasets", "unknown dataset")
    if not body.start < body.end:
        _problem("start", "must be before end")
    request.state.audit_action = "data_export"
    tables = dbcall.call(db.export_datasets, body.datasets, body.start, body.end, principal.actor, body.format)
    request.state.audit_count = sum(len(rows) for rows in tables.values())
    return JSONResponse({"tables": tables})


@_route("post", "/v1/erasures", ["erase_conversations"], "post_erasures",
        "Erase conversations and record the erasure", role="editor", destructive=True, status_code=201)
def erase_conversations(body: IdsBody, request: Request, principal: Principal = Depends(AUDIT_WRITE_D)):
    request.state.audit_action = "conversation_erasure"
    payload = {"ids": sorted(set(body.ids)), "actor": principal.actor}

    def run():
        counts = dbcall.call(db.erase_conversations, payload["ids"], principal.actor)
        request.state.audit_count = counts.get("conversations", 0)
        return {"counts": counts}

    return chat.keyed(request, principal, "/v1/erasures", payload, run, status=201)


@_route("get", "/v1/erasures", ["list_erasures"], "get_erasures", "Erasure audit history", role="editor")
def list_erasures(limit: Annotated[int, Query(ge=0, le=200)] = 50, _=Depends(AUDIT_WRITE)):
    return JSONResponse({"items": dbcall.call(db.list_erasures, limit)})


@_route("post", "/v1/retention/purges", ["purge_older_than"], "post_retention_purges",
        "Run the configured retention purge", role="editor", destructive=True, status_code=200)
def retention_purge(request: Request, body: RetentionPurge, principal: Principal = Depends(AUDIT_WRITE_D)):
    if body.days < config.RETENTION_DAYS:
        _problem("days", "must be at least the configured retention period")
    request.state.audit_action = "retention_purge"
    payload = {"days": body.days, "actor": principal.actor}

    def run():
        count = dbcall.call(db.purge_older_than, body.days)
        request.state.audit_count = count
        return {"purged": count}

    return chat.keyed(request, principal, "/v1/retention/purges", payload, run, status=200)


@_route("get", "/v1/staff-sessions/current", ["staff_idle"], "get_staff_sessions_current",
        "Whether the signed-in staff member is idle", role="staff", scope="admin:read")
def staff_idle(principal: Principal = Depends(STAFF_SELF), email: str | None = None,
               idle_minutes: Annotated[float, Query(alias="idle-minutes", ge=1, le=1440)] = 30.0):
    target = email or ""
    if target and target.lower() != principal.actor:
        raise ProblemError("forbidden_role")
    idle = dbcall.call(db.staff_idle, target, idle_minutes)
    return JSONResponse({"idle": idle})


@_route("put", "/v1/staff-sessions/current", ["staff_seen"], "put_staff_sessions_current",
        "Record activity and enforce the idle timeout", status_code=200, role="staff", scope="admin:read")
def staff_seen(principal: Principal = Depends(STAFF_SELF),
               idle_minutes: Annotated[float, Query(alias="idle-minutes", ge=1, le=1440)] = 30.0):
    active = dbcall.call(db.staff_seen, principal.actor, idle_minutes)
    return JSONResponse({"active": active})


@_route("post", "/v1/rate-limit-resets", ["reset_bucket"], "post_rate_limit_resets",
        "Reset a rate-limit bucket", role="staff", status_code=204)
def reset_bucket(body: RateBucketReset, request: Request, principal: Principal = Depends(STAFF_SELF_WRITE)):
    # The portal clears the signed-in person's own failed-login counter after a successful password sign-in, whatever their
    # role (a viewer or translator was refused here before API prompt 8). Any other login: bucket needs an editor.
    if body.key.lower() != f"login:{principal.actor}" and principal.role not in ("editor", "admin"):
        raise ProblemError("forbidden_role")
    dbcall.call(db.reset_bucket, body.key)
    request.state.audit_action = "rate_bucket_reset"
    request.state.audit_count = 1
    return Response(status_code=204)


# --- RBAC (docs/decisions/0001-db-driven-rbac.md): administrators only; thin wrappers over db.rbac_* ---------------------

UNATTRIBUTED_READ = access(("admin:read",), role=None)  # sign-in asks who a person is before they have a role
Name = Annotated[str, Field(max_length=db.RBAC_NAME_MAX)]  # the db judges the rest, with a message the page shows
Email = Annotated[str, Path(max_length=250)]


class NewUser(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(max_length=250)
    display_name: Name = ""


class UserPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: Name | None = None
    status: str | None = Field(default=None, max_length=20)


class NewRole(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    tier: str = Field(max_length=20)


class RolePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name | None = None
    tier: str | None = Field(default=None, max_length=20)
    archived: bool | None = None


class NewTemplate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    permissions: list[str] = Field(max_length=200)


class NamePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name | None = None
    archived: bool | None = None


class Permissions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    permissions: list[str] = Field(max_length=200)


class Ids(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[int] = Field(max_length=200)


class Emails(BaseModel):
    model_config = ConfigDict(extra="forbid")
    emails: list[str] = Field(max_length=1000)


class NewGroup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name


def _rbac(method, path, function, operation_id, summary, **options):
    return _route(method, path, [function], operation_id, summary, role="admin",
                  scope="admin:read" if method == "get" else "admin:write", **options)


def _items(function, *args):
    return JSONResponse({"items": dbcall.call(function, *args)})


def _done(function, *args):
    dbcall.call(function, *args)
    return Response(status_code=204)


def _created(request, principal, path, payload, function, *args, field):
    return chat.keyed(request, principal, path, {"actor": principal.actor, **payload},
                      lambda: {field: dbcall.call(function, principal.actor, *args)}, status=201)


@_rbac("get", "/v1/rbac/users", "rbac_users", "get_rbac_users", "Staff users with their role ids")
def rbac_users(_=Depends(RBAC_READ)):
    return _items(db.rbac_users)


@_rbac("post", "/v1/rbac/users", "rbac_create_user", "post_rbac_users", "Add a staff user", status_code=201)
def rbac_create_user(body: NewUser, request: Request, principal: Principal = Depends(RBAC_WRITE)):
    return _created(request, principal, "/v1/rbac/users", body.model_dump(), db.rbac_create_user, body.email,
                    body.display_name, field="email")


@_rbac("patch", "/v1/rbac/users/{email}", "rbac_update_user", "patch_rbac_users_email",
       "Rename, disable or re-enable a user (users are never deleted)", status_code=204)
def rbac_update_user(email: Email, body: UserPatch, principal: Principal = Depends(RBAC_WRITE)):
    return _done(db.rbac_update_user, principal.actor, email, body.display_name, body.status)


@_rbac("put", "/v1/rbac/users/{email}/roles", "rbac_set_user_roles", "put_rbac_users_email_roles",
       "Replace a user's roles", status_code=204)
def rbac_set_user_roles(email: Email, body: Ids, principal: Principal = Depends(RBAC_WRITE)):
    return _done(db.rbac_set_user_roles, principal.actor, email, body.ids)


@_rbac("get", "/v1/rbac/roles", "rbac_roles", "get_rbac_roles", "Roles with their template ids")
def rbac_roles(include_archived: bool = True, _=Depends(RBAC_READ)):
    return _items(db.rbac_roles, include_archived)


@_rbac("post", "/v1/rbac/roles", "rbac_create_role", "post_rbac_roles", "Add a role", status_code=201)
def rbac_create_role(body: NewRole, request: Request, principal: Principal = Depends(RBAC_WRITE)):
    return _created(request, principal, "/v1/rbac/roles", body.model_dump(), db.rbac_create_role, body.name, body.tier,
                    field="id")


@_rbac("patch", "/v1/rbac/roles/{id}", "rbac_update_role", "patch_rbac_roles_id",
       "Rename, change the tier of, archive or restore a role", status_code=204)
def rbac_update_role(role_id: Annotated[int, Path(alias="id")], body: RolePatch,
                     principal: Principal = Depends(RBAC_WRITE)):
    return _done(db.rbac_update_role, principal.actor, role_id, body.name, body.tier, body.archived)


@_rbac("put", "/v1/rbac/roles/{id}/templates", "rbac_set_role_templates", "put_rbac_roles_id_templates",
       "Replace the ACL templates a role grants", status_code=204)
def rbac_set_role_templates(role_id: Annotated[int, Path(alias="id")], body: Ids,
                            principal: Principal = Depends(RBAC_WRITE)):
    return _done(db.rbac_set_role_templates, principal.actor, role_id, body.ids)


@_rbac("get", "/v1/rbac/templates", "rbac_templates", "get_rbac_templates", "ACL templates with their permissions")
def rbac_templates(include_archived: bool = True, _=Depends(RBAC_READ)):
    return _items(db.rbac_templates, include_archived)


@_rbac("post", "/v1/rbac/templates", "rbac_create_template", "post_rbac_templates", "Add an ACL template",
       status_code=201)
def rbac_create_template(body: NewTemplate, request: Request, principal: Principal = Depends(RBAC_WRITE)):
    return _created(request, principal, "/v1/rbac/templates", body.model_dump(), db.rbac_create_template, body.name,
                    body.permissions, field="id")


@_rbac("patch", "/v1/rbac/templates/{id}", "rbac_update_template", "patch_rbac_templates_id",
       "Rename, archive or restore a template", status_code=204)
def rbac_update_template(template_id: Annotated[int, Path(alias="id")], body: NamePatch,
                         principal: Principal = Depends(RBAC_WRITE)):
    return _done(db.rbac_update_template, principal.actor, template_id, body.name, body.archived)


@_rbac("put", "/v1/rbac/templates/{id}/permissions", "rbac_set_template_permissions",
       "put_rbac_templates_id_permissions", "Replace a template's permissions", status_code=204)
def rbac_set_template_permissions(template_id: Annotated[int, Path(alias="id")], body: Permissions,
                                  principal: Principal = Depends(RBAC_WRITE)):
    return _done(db.rbac_set_template_permissions, principal.actor, template_id, body.permissions)


@_rbac("get", "/v1/rbac/groups", "rbac_groups", "get_rbac_groups", "Groups with their members and role ids")
def rbac_groups(include_archived: bool = True, _=Depends(RBAC_READ)):
    return _items(db.rbac_groups, include_archived)


@_rbac("post", "/v1/rbac/groups", "rbac_create_group", "post_rbac_groups", "Add a group", status_code=201)
def rbac_create_group(body: NewGroup, request: Request, principal: Principal = Depends(RBAC_WRITE)):
    return _created(request, principal, "/v1/rbac/groups", body.model_dump(), db.rbac_create_group, body.name, field="id")


@_rbac("patch", "/v1/rbac/groups/{id}", "rbac_update_group", "patch_rbac_groups_id",
       "Rename, archive or restore a group", status_code=204)
def rbac_update_group(group_id: Annotated[int, Path(alias="id")], body: NamePatch,
                      principal: Principal = Depends(RBAC_WRITE)):
    return _done(db.rbac_update_group, principal.actor, group_id, body.name, body.archived)


@_rbac("put", "/v1/rbac/groups/{id}/members", "rbac_set_group_members", "put_rbac_groups_id_members",
       "Replace a group's members", status_code=204)
def rbac_set_group_members(group_id: Annotated[int, Path(alias="id")], body: Emails,
                           principal: Principal = Depends(RBAC_WRITE)):
    return _done(db.rbac_set_group_members, principal.actor, group_id, body.emails)


@_rbac("put", "/v1/rbac/groups/{id}/roles", "rbac_set_group_roles", "put_rbac_groups_id_roles",
       "Replace the roles a group grants its members", status_code=204)
def rbac_set_group_roles(group_id: Annotated[int, Path(alias="id")], body: Ids,
                         principal: Principal = Depends(RBAC_WRITE)):
    return _done(db.rbac_set_group_roles, principal.actor, group_id, body.ids)


@_rbac("get", "/v1/rbac/events", "rbac_events", "get_rbac_events", "The RBAC audit trail, newest first")
def rbac_events(limit: Annotated[int, Query(ge=1, le=1000)] = 200, _=Depends(RBAC_READ)):
    return _items(db.rbac_events, limit)


@_rbac("post", "/v1/rbac/seed", "rbac_seed_from_env", "post_rbac_seed",
       "One-time import of the STAFF_* allowlists into staff users and built-in roles")
def rbac_seed_from_env(principal: Principal = Depends(RBAC_WRITE)):
    return JSONResponse(dbcall.call(db.rbac_seed_from_env, principal.actor))


@_route("get", "/v1/rbac/access", ["resolve_access"], "get_rbac_access",
        "The tier and permissions of one staff email (sign-in asks this before the person has a role)", role="staff",
        scope="admin:read")
def rbac_access(email: Annotated[str, Query(max_length=250)], _=Depends(UNATTRIBUTED_READ)):
    tier, permissions = dbcall.call(db.resolve_access, email)
    return JSONResponse({"tier": tier, "permissions": sorted(permissions)})
