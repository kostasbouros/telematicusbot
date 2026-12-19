"""store/: the app's only way to its data (docs/api/DESIGN.md 9.1). `import store as db` keeps call sites unchanged.

- Every function listed in ROUTED goes over HTTP to eva_api (same signature, same return, same exceptions). There is no
  direct mode (API prompt 8): a db function with no route raises NotADataProcess when the app calls it.
- Exception classes and constants are db's own objects (`store.IntegrityError is db.IntegrityError`), so `except` clauses
  and message matches need no change. Importing them opens no connection.
- A data process owns its database: the API (the same app modules, app_settings, prompts, i18n, run there for its
  settings refresh, first-run defaults and purge) and the operator tools on the API host that D9 keeps direct (ops.py,
  evals/, tools/). Inside `direct()` those modules reach db in-process; `direct()` refuses unless the process called
  `mark_data_process()`, and tests/test_no_db_outside_api.py allows that call only in eva_api/, ops.py, evals/ and tools/.
"""
import contextlib
import contextvars
import functools
import inspect

import db
from db import DBError, IntegrityError, OperationalError  # noqa: F401  re-exported: the same classes
from store import chatdata, client, content, conversations, lessons, settings, staff_portal, translations, uidata  # noqa: F401

ROUTED = {name: getattr(settings, name) for name in ("settings_version", "settings_overrides", "settings_history",
                                                      "set_setting")} | {
    name: getattr(conversations, name) for name in (
        "create_conversation", "get_conversation", "set_conversation_language", "set_handoff_reason", "end_conversation",
        "delete_conversation", "load_messages", "append_messages", "create_ticket", "update_ticket", "ticket_by_key",
        "request_number")} | {
    name: getattr(chatdata, name) for name in (
        "list_conversations", "resumable_conversation", "device_conversations", "remember_device", "forget_device",
        "conversation_spend", "last_staff_message_id", "takeover_holder", "record_tool_call", "save_rating", "save_feedback",
        "record_usage", "spend_between", "take_token", "record_budget_alert", "record_error", "current_content", "published_snapshot",
        "product_snapshot", "starter_questions",
        "content_by_revision_ids", "active_lessons", "lessons_by_ids", "product_lessons")} | {
    name: getattr(uidata, name) for name in ("ui_languages", "ui_text")} | {
    name: getattr(content, name) for name in (
        "list_categories", "create_category", "update_category", "list_items", "create_item", "update_item",
        "add_revision", "move_revision", "approve_revision", "publish", "list_publications", "publish_preview",
        "expiry_queue", "unverified_items", "never_verified", "list_revisions")} | {
    name: getattr(lessons, name) for name in (
        "lesson_usage", "list_lessons", "propose_lesson", "link_lesson_case", "approve_lesson",
        "activate_lesson", "retire_lesson", "promote_lesson")} | {
    name: getattr(translations, name) for name in (
        "ui_translation_rows", "ui_translation", "add_ui_translation", "set_ui_translation_status",
        "add_ui_language", "set_ui_language_enabled")} | {
    name: getattr(staff_portal, name) for name in (
        "open_handoffs", "pickup", "staff_reply", "rbac_events", "rbac_users", "rbac_create_user", "rbac_update_user", "rbac_roles", "rbac_create_role", "rbac_update_role", "rbac_templates", "rbac_create_template", "rbac_set_template_permissions", "rbac_update_template", "rbac_groups", "rbac_create_group", "rbac_update_group", "rbac_set_user_roles", "rbac_set_group_members", "rbac_set_group_roles", "rbac_set_role_templates", "rbac_seed_from_env", "resolve_access", "reply_templates", "add_reply_template", "archive_reply_template", "grid_layout", "save_grid_layout", "reset_grid_layout", "create_staff_session", "resume_staff_session", "end_staff_session", "past_staff_replies", "handback", "takeover_events", "conversation_continuations", "count_tickets", "count_feedback",
        "list_feedback", "get_feedback", "dismiss_feedback", "list_grounding_flags", "mark_grounding_reviewed",
        "accuracy_stats", "outcome_stats", "list_ratings", "add_review", "current_reviews", "review_history",
        "latest_scores", "score_spend_since", "admin_conversations", "message_timeline", "usage_by_model", "usage_by_day",
        "usage_rows", "usage_breakdown", "thinking_billing_stats", "tool_counts", "reply_sources", "conversation_facts",
        "repeat_contacts", "repeat_contacts_by_device", "list_budget_alerts", "list_errors", "acknowledge_error", "list_eval_runs", "get_eval_result",
        "find_conversations", "verified_customer_ids", "export_conversations", "export_datasets", "erase_conversations", "list_erasures",
        "purge_older_than", "staff_seen", "staff_idle", "reset_bucket")} | {
    "list_tickets": staff_portal.list_tickets}


SHARED = ("DBError", "IntegrityError", "OperationalError", "TICKETS_FULL")  # what the app reads today (any db constant may be)
_forced_direct = contextvars.ContextVar("store_forced_direct", default=False)
_DATA_PROCESS = {"marked": False}


class NotADataProcess(RuntimeError):
    """store.direct() (or an unrouted db function) was used outside a data process: the app never reaches the database."""


def mark_data_process():
    """The API (create_app) and the D9 operator tools call this once: this process owns a database and may use direct()."""
    _DATA_PROCESS["marked"] = True


@contextlib.contextmanager
def local_process():
    """For an operator tool's main(): mark this process as a data process and run the block against its own database."""
    mark_data_process()
    with direct():
        yield


@contextlib.contextmanager
def direct():
    """Calls made inside go to db in this process. Only in a data process (the API IS the data layer: its own settings,
    defaults and purge must never travel back over HTTP to itself). Anywhere else it raises before anything runs."""
    if not _DATA_PROCESS["marked"]:
        raise NotADataProcess("store.direct() is for a data process only (the API, ops.py, evals/, tools/)")
    token = _forced_direct.set(True)
    try:
        yield
    finally:
        _forced_direct.reset(token)


def backend_id():
    """Which database this process reads, for change detection (app_settings.refresh): "api" in the app."""
    if _forced_direct.get():
        import dbcore
        return dbcore.backend_id()
    return "api"


def _facade(name):
    over_http, local = ROUTED[name], getattr(db, name)

    @functools.wraps(local)
    def call(*args, **kwargs):
        return (local if _forced_direct.get() else over_http)(*args, **kwargs)
    return call


def _server_only(name):
    local = getattr(db, name)

    @functools.wraps(local)
    def call(*args, **kwargs):
        if not _DATA_PROCESS["marked"]:  # the app never is; the API, ops.py, evals/, tools/ (and the test process) are
            raise NotADataProcess(f"store.{name} has no route: only a data process (the API) runs it")
        return local(*args, **kwargs)
    return call


def __getattr__(name):
    if name.startswith("__"):
        raise AttributeError(name)
    if name in ROUTED:
        return _facade(name)
    if name in SHARED:
        return getattr(db, name)
    value = getattr(db, name, None)
    if value is None or inspect.ismodule(value):  # db's own modules (dbcore, sqlite3, ...) are not part of the facade
        raise AttributeError(f"store has no {name}")
    if inspect.isclass(value) or not callable(value):
        return value  # constants and classes (TICKETS_FULL, MIGRATIONS, the exception classes): data, not a connection
    return _server_only(name)  # e.g. init_db, ensure_ui_strings: start-up work that only a data process does
