"""Every public db function is routed, INTERNAL (with a reason), or on KNOWN_DEBT (API prompt 2).

A new db function without an endpoint fails here. KNOWN_DEBT lists the functions docs/api/DESIGN.md routes but later prompts
still have to implement: it may only SHRINK (a function that gets its route must be removed from it, and nothing may be added).
"""
import inspect
import re
from pathlib import Path

import pytest

import db
from eva_api.app import create_app

DESIGN_YAML = Path(__file__).parent.parent / "docs" / "api" / "openapi.yaml"

# No route, on purpose. Reasons: docs/api/DESIGN.md section 1.
INTERNAL = {
    "connect": 'returns a live connection object; cannot cross a process boundary',
    "init_db": 'runs once at API start-up (lifespan); the portal stops calling it',
    "schema_version": 'used by /readyz; its value is not exposed',
    "checkpoint": 'called inside erase_conversations and by ops.py on the DB host',
    "backup_to": 'writes a file on the DB host: ops.py only (D9)',
    "verify_backup": 'file on the DB host: ops.py only (D9)',
    "restore_check": 'pg_restore drill: ops.py only (D9)',
    "health_write": 'ops.py write probe (D9)',
    "last_success_by_provider": 'ops.py status line (D9)',
    "purge_older_than": 'retention job run by the API itself (start-up and daily); no HTTP route, because a mass delete should not be one request away',
    "import_content": 'first-run defaults, run by the API at start-up',
    "ensure_default_items": 'start-up, same',
    "content_is_empty": 'start-up, same',
    "ensure_ui_strings": 'start-up default UI text',
    "record_eval_run": 'evals/ stays direct (D9)',
    "list_eval_runs": 'evals/ and ETL only; no portal page calls it',
    "get_eval_result": 'evals/ only',
    "put_eval_result": 'evals/ only',
    "add_score": 'evals/score_conversations.py only',
    "unscored_closed_conversations": 'evals/score_conversations.py only',
    "list_tool_calls": 'no runtime caller (tests and ETL only)',
    "idempotency_begin": 'the API\'s own Idempotency-Key bookkeeping (docs/api/DESIGN.md 5); no caller outside eva_api',
    "idempotency_finish": 'same: the API\'s own bookkeeping',
    "idempotency_release": 'same: the API\'s own bookkeeping',
    "idempotency_purge": 'run by the API\'s daily job; no HTTP route',
    "conversation_access": 'the API\'s own proof check for chat routes (DESIGN 3.3); the proofs travel in a header',
    "list_erasures": 'no runtime caller (ETL only); add a route when a page needs it',
}

# Routed in DESIGN.md, not built yet. Shrink only.
KNOWN_DEBT = {
    "accuracy_stats", "activate_lesson", "active_lessons", "add_review", "add_revision", "add_ui_language",
    "add_ui_translation", "admin_conversations", "append_messages", "approve_lesson", "approve_revision",
    "content_by_revision_ids", "conversation_facts", "conversation_spend", "count_feedback", "count_tickets",
    "create_category", "create_conversation", "create_item", "create_ticket", "current_content", "current_reviews",
    "delete_conversation", "device_conversations", "dismiss_feedback", "end_conversation", "erase_conversations",
    "expiry_queue", "export_conversations", "find_conversations", "forget_device", "get_conversation", "get_feedback",
    "handback", "health_report", "last_staff_message_id", "latest_scores", "lesson_usage", "lessons_by_ids",
    "link_lesson_case", "list_budget_alerts", "list_categories", "list_conversations", "list_feedback",
    "list_grounding_flags", "list_items", "list_lessons", "list_publications", "list_ratings", "list_revisions",
    "list_tickets", "load_messages", "mark_grounding_reviewed", "message_timeline", "move_revision", "never_verified",
    "open_handoffs", "outcome_stats", "pickup", "promote_lesson", "propose_lesson", "publish", "publish_preview",
    "published_snapshot", "record_budget_alert", "record_tool_call", "record_usage", "remember_device",
    "repeat_contacts", "repeat_contacts_by_device", "reply_sources", "request_number", "reset_bucket",
    "resumable_conversation", "retire_lesson", "review_history", "save_feedback", "save_rating", "score_spend_since",
    "set_conversation_language", "set_handoff_reason", "set_setting", "set_ui_language_enabled",
    "set_ui_translation_status", "settings_history", "settings_overrides", "spend_between", "staff_idle",
    "staff_reply", "staff_seen", "take_token", "takeover_events", "takeover_holder", "thinking_billing_stats",
    "ticket_by_key", "tool_counts", "ui_languages", "ui_text", "ui_translation", "ui_translation_rows",
    "unverified_items", "update_category", "update_item", "usage_breakdown", "usage_by_day", "usage_by_model",
    "usage_rows", "verified_customer_ids"
}
KNOWN_DEBT_AT_PROMPT_2 = 108  # the ceiling: the set may not grow beyond what it was when it was created


def _public_db_functions():
    return {name for name, fn in inspect.getmembers(db, inspect.isfunction)
            if not name.startswith("_") and fn.__module__ == "db"}


def _implemented():
    paths = create_app().openapi()["paths"]
    return {fn for ops in paths.values() for op in ops.values() for fn in op.get("x-db-functions", [])}


def _designed():
    text = DESIGN_YAML.read_text(encoding="utf-8")
    blocks = re.findall(r"x-db-functions:\n((?:\s+- \"\w+\"\n)+)", text)
    return {name for block in blocks for name in re.findall(r"\"(\w+)\"", block)}


def test_every_public_db_function_is_routed_internal_or_known_debt():
    unaccounted = _public_db_functions() - _implemented() - set(INTERNAL) - KNOWN_DEBT
    assert not unaccounted, f"db functions with no route, no INTERNAL reason and not on KNOWN_DEBT: {sorted(unaccounted)}"


def test_known_debt_only_shrinks():
    assert KNOWN_DEBT_AT_PROMPT_2 >= len(KNOWN_DEBT)
    assert not KNOWN_DEBT & _implemented(), "a function that now has a route must leave KNOWN_DEBT"
    assert not KNOWN_DEBT & set(INTERNAL)
    assert KNOWN_DEBT <= _public_db_functions(), "KNOWN_DEBT names a function that no longer exists"


def test_internal_entries_are_real_functions_with_a_reason():
    assert set(INTERNAL) <= _public_db_functions()
    assert all(len(reason) > 10 for reason in INTERNAL.values())
    assert not set(INTERNAL) & _implemented()


def test_every_implemented_function_is_in_the_design():
    assert _implemented() <= _designed(), "a route wraps a db function the design does not list"


def test_design_and_internal_cover_exactly_the_public_functions():
    """The design file itself: routed + INTERNAL = all public db functions (nothing silently dropped)."""
    assert _designed() | set(INTERNAL) == _public_db_functions()
