"""The db calls the app makes per chat turn, per staff page and per cron job, with sample arguments drawn from the perf
database (prompt 9). Shared by capture.py (plans) and load.py (load test). Modelled from the call sites in chatbot.py,
app.py, limits.py, pages/*.py, analytics.py, kpi.py and ops.py. Never prints a value.

Sampling uses db.connect(), so the same code runs against SQLite (the "today" baseline) and Postgres.
"""
import itertools
import time
from datetime import datetime, timedelta, timezone

import db

DAY = "%Y-%m-%d 00:00:00"
UNCLASSIFIED = "not classified: add it to the catalog (TURN/STAFF/CRON) or SKIP with a reason"

# Public db functions that are not hot paths. One reason per group: a function must be classified, never silently missing.
SKIP = {
    **dict.fromkeys("""connect init_db checkpoint backup_to verify_backup restore_check""".split(),
                    "infrastructure: backup/restore are timed by ops.py drills (DRILLS.md), init_db runs once at start"),
    **dict.fromkeys("""create_category update_category create_item update_item add_revision move_revision approve_revision
                    publish publish_preview content_is_empty import_content ensure_default_items propose_lesson
                    link_lesson_case approve_lesson activate_lesson retire_lesson promote_lesson set_setting
                    settings_overrides settings_version settings_history record_eval_run list_eval_runs get_eval_result
                    put_eval_result add_ui_language set_ui_language_enabled ensure_ui_strings ui_text add_ui_translation
                    ui_translation set_ui_translation_status list_categories""".split(),
                    "staff content/settings editing: a handful of rows touched by a person, tables of hundreds of rows"),
    **dict.fromkeys("""create_ticket save_feedback get_feedback dismiss_feedback mark_grounding_reviewed list_tool_calls
                    list_erasures forget_device pickup staff_reply handback record_budget_alert reset_bucket add_review
                    unscored_closed_conversations add_score ui_languages""".split(),
                   "rare or single-row: covered by an equivalent captured statement or by a person-speed action"),
}


def _fmt(moment):
    return moment.strftime(DAY)


def sample():
    """Argument values for the calls below, read from whatever database db.* points at."""
    now = datetime.now(timezone.utc)
    s = {"end": _fmt(now + timedelta(days=1)), "start30": _fmt(now - timedelta(days=29)),
         "start7": _fmt(now - timedelta(days=6)), "start1": _fmt(now)}
    with db.connect() as conn:
        one = lambda q, p=(): (conn.execute(q, p).fetchone() or [None])[0]  # noqa: E731
        top = one("SELECT max(id) FROM conversations")
        s["conv_ids"] = [r[0] for r in conn.execute(
            "SELECT id FROM conversations WHERE deleted_at IS NULL AND id > ? AND id < ? ORDER BY id LIMIT 400",
            (top // 2, top // 2 + 2000)).fetchall()]
        s["conv"] = s["conv_ids"][0]
        s["ticket_conv"], s["ticket"], s["ticket_key"] = conn.execute(
            "SELECT conversation_id, id, idempotency_key FROM handoff_tickets WHERE idempotency_key IS NOT NULL "
            "ORDER BY id LIMIT 1 OFFSET 500").fetchone()
        s["resume"] = one("SELECT resume_hash FROM conversations WHERE resume_hash IS NOT NULL AND id > ? ORDER BY id LIMIT 1", (top // 3,))
        s["device"] = one("SELECT device_hash FROM conversations WHERE device_hash IS NOT NULL ORDER BY id LIMIT 1 OFFSET 100")
        s["phone"] = one("SELECT contact_phone FROM handoff_tickets WHERE contact_phone IS NOT NULL ORDER BY id LIMIT 1 OFFSET 100")
        s["plate"] = one("SELECT plate FROM handoff_tickets WHERE plate IS NOT NULL ORDER BY id LIMIT 1 OFFSET 100")
        s["rev_ids"] = [r[0] for r in conn.execute("SELECT id FROM content_revisions ORDER BY id LIMIT 39").fetchall()]
        s["item"] = one("SELECT id FROM content_items ORDER BY id LIMIT 1")
        s["category"] = one("SELECT id FROM content_categories ORDER BY id LIMIT 1")
        s["lessons"] = [r[0] for r in conn.execute("SELECT id FROM lessons ORDER BY id LIMIT 5").fetchall()]
    s["max_conv"] = top
    return s


def _msgs(tag):
    return [{"role": "user", "content": "perf " + tag},
            {"role": "assistant", "content": [{"type": "text", "text": "perf reply " + tag}]}]


def _usage(cid, mid, turn):
    return [{"conversation_id": cid, "message_id": mid, "provider": "anthropic", "model": "claude-haiku-5-5",
             "purpose": p, "input_tokens": 1000, "output_tokens": 200, "cache_read_tokens": 500, "cache_write_tokens": 0,
             "cost_usd": 0.001, "estimated": 0, "reason": "perf", "turn_id": turn, "attempt_no": 1, "status": "ok",
             "price_version": "2026-12"} for p in ("screen", "reply")]


_ids = itertools.count(1)


def new_chat_calls(s):
    """What app.py/chatbot.py do for the first message of a chat. Returns [(name, callable)]."""
    box = {}

    def create():
        box["cid"] = db.create_conversation("perf chat", lesson_ids=s["lessons"], content_revision_ids=s["rev_ids"],
                                            language="el", seed_renderer_version=4, knowledge_tokens=9000,
                                            resume_hash=f"perf-{time.time_ns()}-{next(_ids)}")
        return box["cid"]
    return [("active_lessons", lambda: db.active_lessons()), ("published_snapshot", lambda: db.published_snapshot()),
            ("create_conversation", create)], box


def turn_calls(s, cid, session="perf"):
    """One customer turn on conversation `cid`: rate limit, budget, takeover check, reload, store, usage."""
    tag = f"{time.time_ns()}-{next(_ids)}"
    box = {}

    def store():
        box["mid"] = db.append_messages(cid, _msgs(tag), model="claude-haiku-5-5", source_ids=[1, 2])
        return box["mid"]
    now = datetime.now(timezone.utc)
    return [
        ("take_token", lambda: db.take_token(f"session:{session}", 5, 0.5)),
        ("take_token", lambda: db.take_token(f"ip:203.0.113.{hash(session) % 250}", 10, 0.5)),
        ("spend_between", lambda: db.spend_between(_fmt(now), _fmt(now + timedelta(days=1)))),
        ("conversation_spend", lambda: db.conversation_spend(cid)),
        ("takeover_holder", lambda: db.takeover_holder(cid)),
        ("load_messages", lambda: db.load_messages(cid)),  # sync_staff_replies polls this
        ("append_messages", store),
        ("record_usage", lambda: db.record_usage(_usage(cid, box["mid"], tag))),
        ("record_tool_call", lambda: db.record_tool_call(cid, "lookup_device", tag, "ok", "claude-haiku-5-5")),
    ]


def resume_calls(s, cid=None):
    """Reopening a chat: resume by hash, device list, frozen content and lessons."""
    cid = cid or s["conv"]
    return [("resumable_conversation", lambda: db.resumable_conversation(s["resume"], 60 * 24 * 365)),
            ("device_conversations", lambda: db.device_conversations(s["device"])),
            ("get_conversation", lambda: db.get_conversation(cid)),
            ("load_messages", lambda: db.load_messages(cid)),
            ("current_content", lambda: db.current_content()),
            ("content_by_revision_ids", lambda: db.content_by_revision_ids(s["rev_ids"])),
            ("lessons_by_ids", lambda: db.lessons_by_ids(s["lessons"])),
            ("list_tickets", lambda: db.list_tickets(conversation_id=s["ticket_conv"])),
            ("ticket_by_key", lambda: db.ticket_by_key(s["ticket_conv"], s["ticket_key"])),
            ("request_number", lambda: db.request_number(s["ticket"]))]


def extra_turn_calls(s):
    """Rarer per-customer calls (rating, language, handoff reason, device link, list of own chats)."""
    cid = s["conv"]
    return [("list_conversations", lambda: db.list_conversations(s["conv_ids"][:10])),
            ("set_conversation_language", lambda: db.set_conversation_language(cid, "el")),
            ("set_handoff_reason", lambda: db.set_handoff_reason(cid, "model_request")),
            ("save_rating", lambda: db.save_rating(cid, 1, "perf")),
            ("remember_device", lambda: db.remember_device([cid], "perf-device")),
            ("last_staff_message_id", lambda: db.last_staff_message_id(cid))]


def staff_pages(s):
    """{page: [(name, callable)]}: what a person triggers by opening each page (30-day window = the dashboard default)."""
    a, b = s["start30"], s["end"]
    cid = s["conv"]
    return {
        "analytics": [("conversation_facts", lambda: db.conversation_facts(a, b)),
                      ("usage_breakdown", lambda: db.usage_breakdown(a, b)),
                      ("reply_sources", lambda: db.reply_sources(a, b)),
                      ("tool_counts", lambda: db.tool_counts(a, b)),
                      ("repeat_contacts", lambda: db.repeat_contacts(a, b, 7)),
                      ("current_reviews", lambda: db.current_reviews())],
        "audit": [("admin_conversations", lambda: db.admin_conversations(a, b)),
                  ("usage_by_day", lambda: db.usage_by_day(a, b)), ("usage_by_model", lambda: db.usage_by_model(a, b)),
                  ("usage_rows", lambda: db.usage_rows(s["start1"], b)),
                  ("thinking_billing_stats", lambda: db.thinking_billing_stats(a, b)),
                  ("list_budget_alerts", lambda: db.list_budget_alerts()),
                  ("find_conversations", lambda: db.find_conversations(contact=s["phone"])),
                  ("find_conversations", lambda: db.find_conversations(conversation_id=cid)),
                  ("verified_customer_ids", lambda: db.verified_customer_ids(s["conv_ids"][:50])),
                  ("export_conversations", lambda: db.export_conversations(s["conv_ids"][:20])),
                  ("message_timeline", lambda: db.message_timeline(cid))],
        "feedback": [("list_feedback", lambda: db.list_feedback()), ("count_feedback", lambda: db.count_feedback()),
                     ("list_tickets", lambda: db.list_tickets()), ("count_tickets", lambda: db.count_tickets()),
                     ("list_ratings", lambda: db.list_ratings()), ("list_grounding_flags", lambda: db.list_grounding_flags()),
                     ("accuracy_stats", lambda: db.accuracy_stats()), ("outcome_stats", lambda: db.outcome_stats()),
                     ("lesson_usage", lambda: db.lesson_usage())],
        "inbox": [("open_handoffs", lambda: db.open_handoffs()), ("get_conversation", lambda: db.get_conversation(cid)),
                  ("takeover_events", lambda: db.takeover_events(cid)),
                  ("takeover_holder", lambda: db.takeover_holder(cid))],
        "review": [("current_reviews", lambda: db.current_reviews(s["conv_ids"][:50])),
                   ("latest_scores", lambda: db.latest_scores()), ("review_history", lambda: db.review_history(cid)),
                   ("score_spend_since", lambda: db.score_spend_since(a))],
        "lessons": [("list_lessons", lambda: db.list_lessons()), ("lesson_usage", lambda: db.lesson_usage())],
        "admin": [("list_items", lambda: db.list_items(s["category"])), ("list_revisions", lambda: db.list_revisions(s["item"])),
                  ("expiry_queue", lambda: db.expiry_queue()), ("never_verified", lambda: db.never_verified()),
                  ("unverified_items", lambda: db.unverified_items()), ("list_publications", lambda: db.list_publications()),
                  ("current_content", lambda: db.current_content())],
        "translations": [("ui_translation_rows", lambda: db.ui_translation_rows("el"))],
        "session": [("staff_seen", lambda: db.staff_seen("perf@example.com", 30)),
                    ("staff_idle", lambda: db.staff_idle("perf@example.com", 30))],
    }


def gated_calls(s):
    """Off by default (config.REPEAT_CONTACT_USE_IP, COUNSEL): measured by capture.py, not part of the standard load."""
    return [("repeat_contacts_by_device", lambda: db.repeat_contacts_by_device(s["start30"], s["end"], 7))]


def cron_calls(s):
    """Non-destructive cron/startup calls. purge_older_than and erase_conversations are run by capture.py --destructive."""
    return [("schema_version", lambda: db.schema_version()), ("health_report", lambda: db.health_report()),
            ("health_write", lambda: db.health_write()), ("last_success_by_provider", lambda: db.last_success_by_provider())]


def classified():
    """Every function name the catalog touches, so capture.py can fail on an unclassified public db function."""
    s = {k: None for k in ("conv", "ticket_conv", "ticket", "ticket_key", "resume", "device", "rev_ids", "lessons",
                           "item", "category", "phone", "plate", "start30", "start7", "start1", "end", "conv_ids")}
    s["conv_ids"] = [0]
    names = {n for n, _ in resume_calls(s)} | {n for n, _ in extra_turn_calls(s)} | {n for n, _ in cron_calls(s)} | {n for n, _ in gated_calls(s)}
    names |= {n for n, _ in turn_calls(s, 0)} | {n for n, _ in new_chat_calls(s)[0]}
    for calls in staff_pages(s).values():
        names |= {n for n, _ in calls}
    return names | {"purge_older_than", "erase_conversations", "end_conversation", "delete_conversation"}
