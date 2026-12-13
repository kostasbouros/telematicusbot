"""store/: the data facade the app will call instead of db (docs/api/DESIGN.md 9.1). `import store as db` keeps call sites unchanged.

- DATA_ACCESS=direct (default): every name is db's own: zero behaviour change.
- DATA_ACCESS=api: a function listed in ROUTED goes over HTTP to eva_api (same signature, same return, same exceptions).
  A function with no route yet still calls db in this process; it is on KNOWN_DEBT in tests/test_api_coverage.py, and that
  set and this one are tied by tests/test_store.py. Each domain prompt moves functions from one to the other.
- Exception classes and constants are db's own objects (`store.IntegrityError is db.IntegrityError`), so `except` clauses
  and message matches need no change.
"""
import functools

import config
import db
from db import DBError, IntegrityError, OperationalError  # noqa: F401  re-exported: the same classes
from store import chatdata, client, conversations, settings  # noqa: F401

ROUTED = {"settings_version": settings.settings_version} | {
    name: getattr(conversations, name) for name in (
        "create_conversation", "get_conversation", "set_conversation_language", "set_handoff_reason", "end_conversation",
        "delete_conversation", "load_messages", "append_messages", "create_ticket", "ticket_by_key", "list_tickets",
        "request_number")} | {
    name: getattr(chatdata, name) for name in (
        "list_conversations", "resumable_conversation", "device_conversations", "remember_device", "forget_device",
        "conversation_spend", "last_staff_message_id", "takeover_holder", "record_tool_call", "save_rating", "save_feedback",
        "record_usage", "spend_between", "take_token", "record_budget_alert", "current_content", "published_snapshot",
        "content_by_revision_ids", "active_lessons", "lessons_by_ids")}


def _facade(name):
    over_http, direct = ROUTED[name], getattr(db, name)

    @functools.wraps(direct)
    def call(*args, **kwargs):  # decided per call, so a test or an admin restart-free switch takes effect at once
        return (over_http if config.DATA_ACCESS == "api" else direct)(*args, **kwargs)
    return call


def __getattr__(name):
    if name.startswith("__"):
        raise AttributeError(name)
    return _facade(name) if name in ROUTED else getattr(db, name)
