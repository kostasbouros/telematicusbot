"""The scripted scenarios the differential harness replays on each backend (PostgreSQL prompt 2).

Each one is a plain function of a harness.Recorder. Data are synthetic and seeded: phones +30 6900 00xxxx, plates
TST-nnnn, e-mails @example.com, picked by random.Random(SEED) so every run of a scenario makes the same calls.
Steps that must fail are part of the script: the refusal (class and our message) is compared too.
"""
import random

import db
from tests.support.synth import EDITOR, FUTURE, PAST, REVIEWER, STAFF, _assistant, _usage, _user

SEED = 20261211
OTHER_STAFF = "second.agent@example.com"


def _fake_contact(rng):
    return {"contact_phone": f"+30 6900 00{rng.randrange(10_000):04d}", "plate": f"TST-{rng.randrange(10_000):04d}",
            "contact_name": rng.choice(["Δοκιμή Πελάτης", "Test Customer", "Δοκιμαστικός Οδηγός"])}


def customer_chat(s):
    """A full customer chat: messages with thinking and a tool, usage (with a retry), a tool audit, a confirmed
    ticket (and its idempotent repeat), a rating, the end."""
    rng = random.Random(SEED)
    cid = s.call("create", db.create_conversation, "Μπαταρία", content_revision_ids=(), language="el",
                 client_ip="203.0.113.9", user_agent="Mozilla/5.0 (synthetic)", seed_renderer_version=4,
                 kind="conversation")
    m1 = s.call("first turn", db.append_messages, cid,
                [_user("Πόσο κρατάει η μπαταρία;"),
                 _assistant("Περίπου 6 χρόνια.", thinking="Battery item.", tool="lookup_device")],
                model="claude-haiku-5-5", grounding_flags=["6 χρόνια"], source_ids=[], kind="message")
    m2 = s.call("second turn", db.append_messages, cid, [_user("Θέλω ραντεβού"), _assistant("Θα σας καλέσουμε.")],
                model="claude-sonnet-5-5", status="partial", kind="message")
    s.call("usage", db.record_usage, [
        _usage(cid, m1, "anthropic", "claude-haiku-5-5", 0.0012345678, thinking_tokens=40),
        _usage(cid, m2, "anthropic", "claude-sonnet-5-5", 0.0211, status="error", error_class="overloaded",
               error_kind="retryable", http_status=529),
        _usage(cid, m2, "anthropic", "claude-sonnet-5-5", 0.0207, attempt_no=2)])
    s.call("tool audit", db.record_tool_call, cid, "create_support_request", "argshash-7", "ok", "claude-sonnet-5-5")
    fields = {"reason": "appointment", "summary": "Install", "urgency": "high", "language": "el",
              **_fake_contact(rng)}
    ticket = s.call("ticket", db.create_ticket, cid, "request", fields, idempotency_key="k-1", kind="ticket")
    s.call("ticket again (idempotent)", db.create_ticket, cid, "request", fields, idempotency_key="k-1",
           kind="ticket")
    s.call("ticket by key", db.ticket_by_key, cid, "k-1", kind="ticket")
    s.call("request number", db.request_number, ticket)
    s.call("rating", db.save_rating, cid, 1, "Καλό 👍")
    s.call("end", db.end_conversation, cid, "solved")
    s.call("messages", db.load_messages, cid, kind="message")
    s.call("conversation", db.get_conversation, cid, kind="conversation")
    s.call("spend", db.conversation_spend, cid)
    s.call("tickets", db.list_tickets, cid, kind="ticket")
    s.call("tool calls", db.list_tool_calls, cid, kind="tool_call")
    s.call("ratings", db.list_ratings, kind="rating", unordered=True)
    s.call("message to a missing chat", db.append_messages, 999_999, [_user("orphan")])


def content_publish(s):
    """K1: draft -> review -> approve (two-person: the author is refused) -> publish, then an edit cycle."""
    s.setting("CONTENT_TWO_PERSON", True)
    cat = s.call("category", db.create_category, "Συχνές ερωτήσεις", kind="category")
    s.call("duplicate category", db.create_category, "συχνές ερωτήσεις")
    item = s.call("item", db.create_item, cat, "Battery", "Battery lasts 5 years.", actor=EDITOR, kind="item")
    rev1 = s.call("revisions", db.list_revisions, item, kind="revision")[0]["id"]
    s.call("approve a draft", db.approve_revision, rev1, REVIEWER)
    s.call("submit", db.move_revision, rev1, "submit")
    s.call("self-approval refused", db.approve_revision, rev1, EDITOR)
    s.call("approve", db.approve_revision, rev1, REVIEWER, review_due=PAST, expires_at=FUTURE, source_ref="manual")
    s.call("publish without reason", db.publish, REVIEWER, " ")
    s.call("publish", db.publish, REVIEWER, "first", kind="publication")
    rev2 = s.call("edit", db.add_revision, item, "Battery lasts 6 years.", actor=EDITOR, kind="revision")
    s.call("unchanged edit", db.add_revision, item, "Battery lasts 6 years.", actor=EDITOR)
    s.call("submit edit", db.move_revision, rev2, "submit")
    s.call("approve edit", db.approve_revision, rev2, REVIEWER, expires_at=FUTURE)
    s.call("current before publish", db.current_content, kind="revision")
    s.call("republish", db.publish, REVIEWER, "battery update", kind="publication")
    s.call("current", db.current_content, kind="revision")
    s.call("snapshot", db.published_snapshot, kind="publication")
    s.call("publications", db.list_publications, kind="publication")
    s.call("revisions after", db.list_revisions, item, kind="revision")
    s.call("by ids", db.content_by_revision_ids, [rev2, rev1], kind="revision")


def lesson_lifecycle(s):
    """V3: proposed -> case linked -> approved (not by its owner) -> active -> retired (final)."""
    cid = s.call("source chat", db.create_conversation, "lesson source", language="en", kind="conversation")
    lesson = s.call("propose", db.propose_lesson, "Give the warranty years first when asked about the battery.",
                    EDITOR, 14, source_conversation_id=cid, kind="lesson")
    s.call("approve without case", db.approve_lesson, lesson, REVIEWER)
    s.call("link case", db.link_lesson_case, lesson, "golden-17")
    s.call("owner approval refused", db.approve_lesson, lesson, EDITOR)
    s.call("activate before approval", db.activate_lesson, lesson, REVIEWER)
    s.call("approve", db.approve_lesson, lesson, REVIEWER)
    s.call("relink after approval", db.link_lesson_case, lesson, "golden-18")
    s.call("activate", db.activate_lesson, lesson, REVIEWER)
    s.call("usage", db.lesson_usage)
    s.call("active", db.active_lessons, kind="lesson")
    second = s.call("propose second", db.propose_lesson, "Ask for the plate before the phone number.", REVIEWER, 9,
                    kind="lesson")
    s.call("list", db.list_lessons, kind="lesson")
    s.call("retire", db.retire_lesson, lesson, REVIEWER)
    s.call("retire again", db.retire_lesson, lesson, REVIEWER)
    s.call("active after retire", db.active_lessons, kind="lesson")
    s.call("by ids (frozen)", db.lessons_by_ids, [second, lesson])
    s.call("missing lesson", db.approve_lesson, 999_999, REVIEWER)


def handoff_takeover(s):
    """A05/C02: a handed-off chat in the inbox, picked up, a refused second agent, a staff reply, handback."""
    rng = random.Random(SEED + 1)
    cid = s.call("create", db.create_conversation, "Θέλω άνθρωπο", language="el", kind="conversation")
    s.call("messages", db.append_messages, cid, [_user("Θέλω άνθρωπο"), _assistant("Σας συνδέω.")],
           model="claude-haiku-5-5", kind="message")
    s.call("reason", db.set_handoff_reason, cid, "customer asked")
    s.call("reason kept", db.set_handoff_reason, cid, "second trigger")
    s.call("ticket", db.create_ticket, cid, "escalation", {"summary": "Wants a person", "urgency": "urgent",
                                                           **_fake_contact(rng)}, kind="ticket")
    s.call("inbox", db.open_handoffs, kind="conversation")
    s.call("holder before", db.takeover_holder, cid)
    s.call("pickup", db.pickup, cid, STAFF.upper())
    s.call("second agent refused", db.pickup, cid, OTHER_STAFF)
    s.call("reply by non-holder", db.staff_reply, cid, OTHER_STAFF, "Hello")
    s.call("staff reply", db.staff_reply, cid, STAFF, "Καλημέρα, είμαι ο Γιώργος.", kind="message")
    s.call("holder", db.takeover_holder, cid)
    s.call("last staff message", db.last_staff_message_id, cid, kind="message")
    s.call("handback by non-holder", db.handback, cid, OTHER_STAFF)
    s.call("handback", db.handback, cid, STAFF)
    s.call("holder after", db.takeover_holder, cid)
    s.call("events", db.takeover_events, cid)
    s.call("messages after", db.load_messages, cid, kind="message")
    s.call("inbox after", db.open_handoffs, kind="conversation")
    s.call("pickup of a missing chat", db.pickup, 999_999, STAFF)


def retention_erasure(s):
    """S2/O3: purge by age, then a hard erasure found by contact; usage and tool audit rows survive unlinked."""
    rng = random.Random(SEED + 2)
    contact = _fake_contact(rng)
    old = s.call("old chat", db.create_conversation, "old", language="en", kind="conversation")
    s.call("old messages", db.append_messages, old, [_user("old question")], kind="message")
    kept = s.call("kept chat", db.create_conversation, "kept", language="en", kind="conversation")
    km = s.call("kept messages", db.append_messages, kept, [_user("my plate"), _assistant("noted")], kind="message")
    s.call("kept usage", db.record_usage, [_usage(kept, km, "anthropic", "claude-haiku-5-5", 0.0005)])
    s.call("kept tool audit", db.record_tool_call, kept, "create_support_request", "argshash-9", "ok", "m")
    s.call("kept ticket", db.create_ticket, kept, "request", {"summary": "Erase me", **contact}, kind="ticket")
    s.call("kept rating", db.save_rating, kept, -1)
    s.target.backdate("conversations", old, 400)
    s.target.backdate("messages", old, 400)
    s.call("purge", db.purge_older_than, 365)
    s.call("old gone", db.get_conversation, old, kind="conversation")
    s.call("find by phone", db.find_conversations, contact=contact["contact_phone"], kind="conversation")
    s.call("find by plate", db.find_conversations, contact=contact["plate"].lower(), kind="conversation")
    s.call("erase", db.erase_conversations, [kept], actor=EDITOR)
    s.call("kept gone", db.get_conversation, kept, kind="conversation")
    s.call("messages gone", db.load_messages, kept, kind="message")
    s.call("tickets gone", db.list_tickets, kept, kind="ticket")
    s.call("erasures", db.list_erasures, kind="erasure")
    s.call("spend unlinked", db.conversation_spend, kept)
    s.call("find after", db.find_conversations, contact=contact["contact_phone"], kind="conversation")
    s.call("message to the erased chat", db.append_messages, kept, [_user("still there?")])


def settings_polling(s):
    """Admin settings and the version every process polls (the one function routed over HTTP so far, API prompt 3):
    the version moves with each set and each removal, a refused write changes no row, history is newest first."""
    s.call("version at start", db.settings_version)
    s.call("overrides at start", db.settings_overrides)
    s.call("set one", db.set_setting, "MAX_TOKENS", "1500", "2048", "1500", EDITOR, "shorter replies")
    s.call("version after one", db.settings_version)
    s.call("set a second", db.set_setting, "RETENTION_DAYS", "60", "90", "60", REVIEWER, "policy")
    s.call("version after two", db.settings_version)
    s.call("set the first again", db.set_setting, "MAX_TOKENS", "1800", "1500", "1800", EDITOR, "a bit longer")
    s.call("version after three", db.settings_version)
    s.call("overrides", db.settings_overrides)
    s.call("remove the second", db.set_setting, "RETENTION_DAYS", None, "60", None, REVIEWER, "back to .env")
    s.call("version after removal", db.settings_version)
    s.call("remove one that is not set", db.set_setting, "EFFORT", None, None, None, EDITOR, "nothing there")
    s.call("version after a no-op removal", db.settings_version)
    s.call("overrides after removal", db.settings_overrides)
    s.call("history", db.settings_history, 10, kind="revision")
    s.call("history, one row", db.settings_history, 1, kind="revision")
    s.call("version at the end", db.settings_version)
    # Last on purpose: PostgreSQL burns a sequence value on a failed insert, so the raw version (the last history id) read
    # after a refused write differs between the backends. The rows themselves are untouched on both.
    s.call("write without an actor is refused", db.set_setting, "MAX_TOKENS", "9", "1800", "9", None, "no one")
    s.call("overrides unchanged by the refusal", db.settings_overrides)
    s.call("history unchanged by the refusal", db.settings_history, 10, kind="revision")


SCENARIOS = {f.__name__: f for f in (customer_chat, content_publish, lesson_lifecycle, handoff_takeover,
                                     retention_erasure, settings_polling)}
