"""store/: the data facade the app will call instead of db (docs/api/DESIGN.md 9.1). `import store as db` keeps call sites unchanged.

- DATA_ACCESS=direct (default): every name is db's own: zero behaviour change.
- DATA_ACCESS=api: a function listed in ROUTED goes over HTTP to eva_api (same signature, same return, same exceptions).
  A function with no route yet still calls db in this process; it is on KNOWN_DEBT in tests/test_api_coverage.py, and that
  set and this one are tied by tests/test_store.py. Each domain prompt moves functions from one to the other.
- Exception classes and constants are db's own objects (`store.IntegrityError is db.IntegrityError`), so `except` clauses
  and message matches need no change.
"""
import contextlib
import contextvars
import functools

import config
import db
from db import DBError, IntegrityError, OperationalError  # noqa: F401  re-exported: the same classes
from store import chatdata, client, content, conversations, lessons, settings, staff_portal, translations, uidata  # noqa: F401

ROUTED = {name: getattr(settings, name) for name in ("settings_version", "settings_overrides", "settings_history",
                                                      "set_setting")} | {
    name: getattr(conversations, name) for name in (
        "create_conversation", "get_conversation", "set_conversation_language", "set_handoff_reason", "end_conversation",
        "delete_conversation", "load_messages", "append_messages", "create_ticket", "ticket_by_key",
        "request_number")} | {
    name: getattr(chatdata, name) for name in (
        "list_conversations", "resumable_conversation", "device_conversations", "remember_device", "forget_device",
        "conversation_spend", "last_staff_message_id", "takeover_holder", "record_tool_call", "save_rating", "save_feedback",
        "record_usage", "spend_between", "take_token", "record_budget_alert", "current_content", "published_snapshot",
        "content_by_revision_ids", "active_lessons", "lessons_by_ids")} | {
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
        "open_handoffs", "pickup", "staff_reply", "handback", "takeover_events", "count_tickets", "count_feedback",
        "list_feedback", "get_feedback", "dismiss_feedback", "list_grounding_flags", "mark_grounding_reviewed",
        "accuracy_stats", "outcome_stats", "list_ratings", "add_review", "current_reviews", "review_history",
        "latest_scores", "score_spend_since", "admin_conversations", "message_timeline", "usage_by_model", "usage_by_day",
        "usage_rows", "usage_breakdown", "thinking_billing_stats", "tool_counts", "reply_sources", "conversation_facts",
        "repeat_contacts", "repeat_contacts_by_device", "list_budget_alerts", "list_eval_runs", "get_eval_result",
        "find_conversations", "verified_customer_ids", "export_conversations", "erase_conversations", "list_erasures",
        "purge_older_than", "staff_seen", "staff_idle", "reset_bucket")} | {
    "list_tickets": staff_portal.list_tickets}


_forced_direct = contextvars.ContextVar("store_forced_direct", default=False)


@contextlib.contextmanager
def direct():
    """Calls made inside go to db whatever DATA_ACCESS says. The API process uses it for its own settings refresh, first-run
    defaults and purge: it IS the data layer, so they must never travel back over HTTP to itself."""
    token = _forced_direct.set(True)
    try:
        yield
    finally:
        _forced_direct.reset(token)


def backend_id():
    """Which database this process reads, for change detection (app_settings.refresh): the API's own id in api mode."""
    import dbcore
    return "api" if config.DATA_ACCESS == "api" and not _forced_direct.get() else dbcore.backend_id()


def _facade(name):
    over_http, direct = ROUTED[name], getattr(db, name)

    @functools.wraps(direct)
    def call(*args, **kwargs):  # decided per call, so a test or an admin restart-free switch takes effect at once
        return (over_http if config.DATA_ACCESS == "api" and not _forced_direct.get() else direct)(*args, **kwargs)
    return call


def __getattr__(name):
    if name.startswith("__"):
        raise AttributeError(name)
    return _facade(name) if name in ROUTED else getattr(db, name)
