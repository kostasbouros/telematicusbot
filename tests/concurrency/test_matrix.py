"""PostgreSQL prompt 6: the concurrency matrix (DESIGN 7) under real races, on both backends.

Each scenario_* is one round: it sets up its own rows, races threads released together, and asserts the row's
invariant. Each test runs its scenario ROUNDS times (EVA_RACE_ROUNDS, default 20; 200 is the definition-of-done run).
test_whole_matrix_no_deadlock runs every scenario at once: no deadlock (40P01) and no lock timeout (55P03)."""
import itertools
import threading
from datetime import datetime, timezone

import pytest

import config
import db
import dbcore
import kpi
from chatbot import ChatBot
from fakes import FakeClient, message, session, text
from tests.support import raw
from tests.support.race import ROUNDS, race, results

N = 6
_ids = itertools.count(1)


def _uid():
    return next(_ids)


@pytest.fixture(autouse=True)
def _two_person(monkeypatch):
    monkeypatch.setattr(config, "CONTENT_TWO_PERSON", True)


def _rounds(scenario):
    for _ in range(ROUNDS):
        scenario()


def _losers(out, match):
    """Every exception is the documented ValueError (any other error, a lock timeout included, fails the test)."""
    for _, exc in out:
        if exc is not None and not (isinstance(exc, ValueError) and match in str(exc)):
            raise exc
    return [r for r, exc in out if exc is None]


# --- rows 1-3: tickets ---------------------------------------------------------------------------------------------

def scenario_ticket_idempotency():
    c = db.create_conversation()
    ids = results(race([lambda: db.create_ticket(c, "request", {"summary": "s"}, idempotency_key="k")] * N))
    assert len(set(ids)) == 1
    assert [t["id"] for t in db.list_tickets(c)] == ids[:1]


def scenario_ticket_cap():
    c, cap = db.create_conversation(), config.MAX_TICKETS_PER_CONVERSATION
    out = race([lambda k=k: db.create_ticket(c, "request", {"summary": k}, idempotency_key=k, max_tickets=cap)
                for k in map(str, range(N))])
    assert len(_losers(out, "requests")) == cap
    assert len(db.list_tickets(c)) == cap


def test_ticket_idempotency_race():
    _rounds(scenario_ticket_idempotency)


def test_ticket_cap_race():
    _rounds(scenario_ticket_cap)


def test_ticket_ref_clash(monkeypatch):
    lock, pairs, fresh = threading.Lock(), itertools.count(), itertools.count()
    first_draw_done, retries = set(), []

    def paired_ref():
        """Each thread's first ref is drawn twice (it and one other thread get the same one), so half the inserts
        clash on idx_ticket_ref; a retry gets a fresh ref. Every forced clash then happens exactly once: the test
        proves a clash is retried and refs stay unique, without depending on thread timing (5 losses in a row)."""
        with lock:
            me = threading.get_ident()
            if me not in first_draw_done:
                first_draw_done.add(me)
                return f"R{next(pairs) // 2}"
            retries.append(me)
            return f"F{next(fresh)}"
    monkeypatch.setattr(db, "_new_ref", paired_ref)
    for _ in range(ROUNDS):
        first_draw_done.clear()
        retries.clear()
        convs = [db.create_conversation() for _ in range(N)]
        ids = results(race([lambda c=c: db.create_ticket(c, "request", {}) for c in convs]))
        refs = [db.request_number(i) for i in ids]
        assert len(set(refs)) == N
        assert len(retries) == N // 2  # each pair clashed once and its loser drew again


# --- rows 4, 6, 17, 27: content ------------------------------------------------------------------------------------

def _category():
    return db.create_category(f"race {_uid()}")


def _submitted(category_id, author="author@example.com"):
    item = db.create_item(category_id, f"item {_uid()}", "body", actor=author)
    rev = db.list_revisions(item)[0]["id"]
    db.move_revision(rev, "submit")
    return item, rev


def scenario_two_approvers():
    item, rev = _submitted(_category())
    out = race([lambda a=a: db.approve_revision(rev, a)
                for a in ("a@example.com", "b@example.com", "author@example.com")])
    assert isinstance(out[2][1], ValueError) and str(out[2][1]) == db.SELF_APPROVAL  # the author, every round
    _losers(out, "two-person")  # a and b both succeed: a second approval re-verifies (approve_revision's contract)
    row = db.list_revisions(item)[0]
    assert row["status"] == "approved" and row["verified_by"] in ("a@example.com", "b@example.com")


def scenario_two_publishes():
    category = _category()
    items = [_submitted(category)[0] for _ in range(2)]

    def approve_new(item):
        rev = db.add_revision(item, f"new {_uid()}", actor="author@example.com")
        db.move_revision(rev, "submit")
        db.approve_revision(rev, "a@example.com")
    for item in items:
        db.approve_revision(db.list_revisions(item)[0]["id"], "a@example.com")
    results(race([lambda: db.publish("a@example.com", "one"), lambda: db.publish("b@example.com", "two")]
                 + [lambda i=i: approve_new(i) for i in items]))
    with raw.connect() as conn:  # pointer moves forward: per item, a later publication never holds an older revision
        rows = conn.execute("SELECT p.publication_id, p.revision_id, r.item_id FROM content_publication_items p "
                            "JOIN content_revisions r ON r.id = p.revision_id ORDER BY p.publication_id").fetchall()
    newest = {}
    for row in rows:
        assert row["revision_id"] >= newest.get(row["item_id"], 0)
        newest[row["item_id"]] = row["revision_id"]


def scenario_add_revision_same_text():
    item, _ = _submitted(_category())
    ids = results(race([lambda: db.add_revision(item, "same text", actor="author@example.com")] * N))
    assert sum(i is not None for i in ids) == 1


def test_two_approvers_one_revision():
    _rounds(scenario_two_approvers)


def test_two_publishes():
    _rounds(scenario_two_publishes)


def test_add_revision_same_text_race():
    _rounds(scenario_add_revision_same_text)


# --- rows 5, 7, 8: lessons -----------------------------------------------------------------------------------------

def _proposed(tokens=10, owner="owner@example.com"):
    lesson = db.propose_lesson(f"lesson {_uid()}", owner, tokens)
    db.link_lesson_case(lesson, "1")
    return lesson


def scenario_lesson_approve():
    lesson = _proposed()
    out = race([lambda a=a: db.approve_lesson(lesson, a)
                for a in ("a@example.com", "b@example.com", "owner@example.com")])
    assert isinstance(out[2][1], ValueError)  # the owner, every round
    assert len(_losers(out, "")) == 1  # exactly one of a and b; the other finds it no longer proposed


def scenario_lesson_caps(tokens=None):
    """Returns how many of the raced activations succeeded. The caps hold whatever else runs (the matrix test)."""
    for lesson in [r for r in db.list_lessons() if r["status"] == "active"]:
        db.retire_lesson(lesson["id"], "a@example.com")
    tokens = tokens or (60, 100)[_uid() % 2]  # 60: the count cap binds (5); 100: the token cap binds (4)
    lessons = [_proposed(tokens) for _ in range(8)]
    for lesson in lessons:
        db.approve_lesson(lesson, "a@example.com")
    out = race([lambda i=i: db.activate_lesson(i, "a@example.com") for i in lessons])
    won = _losers(out, "")
    count, used = db.lesson_usage()
    assert count <= config.LESSON_MAX_ACTIVE and used <= config.LESSON_MAX_TOKENS
    return len(won), tokens


def scenario_expiry_same_instant():
    lesson = _proposed()
    db.approve_lesson(lesson, "a@example.com")
    db.activate_lesson(lesson, "a@example.com", now="2001-01-01 00:00:00")
    expires = next(r for r in db.list_lessons() if r["id"] == lesson)["expires_at"]
    seen = results(race([lambda: db.active_lessons(now=expires), lambda: db.active_lessons(now="2001-01-02 00:00:00")]))
    assert lesson not in [r["id"] for r in seen[0]]  # expired at the instant itself
    assert lesson in [r["id"] for r in seen[1]]
    db.retire_lesson(lesson, "a@example.com")  # keeps the caps free for the next round


def test_lesson_approve_race():
    _rounds(scenario_lesson_approve)


def test_lesson_caps_race():
    for _ in range(ROUNDS):
        won, tokens = scenario_lesson_caps()
        assert won == min(config.LESSON_MAX_ACTIVE, config.LESSON_MAX_TOKENS // tokens)


def test_expiry_at_same_instant():
    _rounds(scenario_expiry_same_instant)


# --- rows 10-11: live takeover -------------------------------------------------------------------------------------

def scenario_two_staff_pickup():
    c = db.create_conversation()
    won = results(race([lambda: db.pickup(c, "a@example.com"), lambda: db.pickup(c, "b@example.com")]))
    assert won.count(True) == 1
    assert db.takeover_holder(c) == ("a@example.com" if won[0] else "b@example.com")


def scenario_reply_handback():
    c = db.create_conversation()
    db.pickup(c, "a@example.com")
    results(race([lambda: db.staff_reply(c, "a@example.com", "from a"), lambda: db.handback(c, "a@example.com"),
                  lambda: db.pickup(c, "b@example.com"), lambda: db.staff_reply(c, "b@example.com", "from b")]))
    holder = None  # replay the audit trail: every reply is by the holder, every pickup finds the chat free
    for event in db.takeover_events(c):
        actor, action = event["actor"], event["action"]
        if action == "pickup":
            assert holder in (None, actor)
            holder = actor
        elif action == "reply":
            assert holder == actor
        elif action == "handback":
            assert holder == actor
            holder = None


def test_two_staff_pickup():
    _rounds(scenario_two_staff_pickup)


def test_reply_handback_race():
    _rounds(scenario_reply_handback)


# --- rows 13-16: buckets, attempts, settings, staff sessions -------------------------------------------------------

def scenario_rate_bucket():
    key, capacity = f"bucket {_uid()}", 3
    taken = results(race([lambda: db.take_token(key, capacity, 0.0, now=1000.0)] * 8))
    assert taken.count(True) == capacity
    assert db.take_token(key, capacity, 0.0, now=1000.0) is False  # nothing left, never below zero


def scenario_attempt_no():
    bots = [ChatBot(session(), FakeClient(message(text("hi")))) for _ in range(3)]
    results(race([lambda b=b: b.process_user_input("hello", config.FAST_MODEL) for b in bots]))
    pairs = [(r["turn_id"], r["attempt_no"]) for r in db.usage_rows("2000-01-01", "2999-12-31") if r["turn_id"]]
    assert len(pairs) == len(set(pairs))


def scenario_settings_version():
    def observer():  # each history read is one snapshot: ids below the newest visible one are never missing
        for _ in range(10):
            ids = sorted(r["id"] for r in db.settings_history(limit=100000))
            assert ids == list(range(ids[0], ids[-1] + 1)) if ids else True
    name = f"RACE_{_uid()}"
    results(race([lambda v=v: db.set_setting(name, str(v), "old", str(v), "admin@example.com", "race")
                  for v in range(N)] + [observer]))


def scenario_staff_seen_two_tabs():
    email = f"staff{_uid()}@example.com"
    with raw.connect() as conn:
        conn.execute("INSERT INTO staff_activity (email, last_seen) VALUES (?, ?)", (email, raw.ago(hours=2)))
    seen = results(race([lambda: db.staff_seen(email, 30)] * 2))
    assert seen.count(False) == 1  # the expired session is reported once


def test_rate_bucket_contention():
    _rounds(scenario_rate_bucket)


def test_attempt_no_unique():
    _rounds(scenario_attempt_no)


def test_settings_version_sees_every_change():
    _rounds(scenario_settings_version)


def test_staff_seen_two_tabs():
    _rounds(scenario_staff_seen_two_tabs)


# --- rows 19, 21-23: reviews, ratings, alerts, erasure -------------------------------------------------------------

def scenario_double_correction():
    c = db.create_conversation()
    week = kpi.week_of(datetime.now(timezone.utc))
    row = {"conversation_id": c, "week": week, "sample_reason": "random", "reviewer": "ana@example.com", "tag": "good"}
    first = db.add_review(row)
    out = race([lambda: db.add_review(row | {"supersedes": first})] * 2)
    assert len(_losers(out, "already corrected")) == 1


def scenario_rerate():
    c = db.create_conversation()
    results(race([lambda v=v: db.save_rating(c, v) for v in (1, -1, 1, -1)]))
    assert [r["value"] for r in db.list_ratings(limit=100000) if r["conversation_id"] == c] in ([1], [-1])


def scenario_budget_alert_once():
    period = f"race-{_uid()}"
    assert results(race([lambda: db.record_budget_alert(period, "alert", 1.0, 2.0)] * N)).count(True) == 1


def scenario_erase_while_customer_writes():
    c = db.create_conversation()
    db.append_messages(c, [{"role": "user", "content": "before"}])
    msg = {"role": "user", "content": "during"}
    out = race([lambda: db.erase_conversations([c], actor="dpo@example.com")]
               + [lambda: db.append_messages(c, [msg])] * 3)
    counts = results(out[:1])[0]
    landed = sum(exc is None for _, exc in out[1:])  # a write after the erase fails on the missing conversation
    for _, exc in out[1:]:
        assert exc is None or isinstance(exc, db.IntegrityError)
    assert counts["messages"] == 1 + landed
    assert db.get_conversation(c) is None


def test_double_correction():
    _rounds(scenario_double_correction)


def test_rerate_race():
    _rounds(scenario_rerate)


def test_budget_alert_once():
    _rounds(scenario_budget_alert_once)


def test_erase_while_customer_writes():
    _rounds(scenario_erase_while_customer_writes)


# --- the deadlock check --------------------------------------------------------------------------------------------

# Row 8 (expiry) is read-only: no lock to deadlock on, and its activation would compete with the caps scenario.
SCENARIOS = [scenario_ticket_idempotency, scenario_ticket_cap, scenario_two_approvers, scenario_two_publishes,
             scenario_add_revision_same_text, scenario_lesson_approve, scenario_lesson_caps,
             scenario_two_staff_pickup, scenario_reply_handback, scenario_rate_bucket,
             scenario_attempt_no, scenario_settings_version, scenario_staff_seen_two_tabs, scenario_double_correction,
             scenario_rerate, scenario_budget_alert_once, scenario_erase_while_customer_writes]


def test_whole_matrix_no_deadlock(monkeypatch):
    monkeypatch.setattr(config, "DB_POOL_MAX", 80)  # every scenario's threads at once
    dbcore.close_all()
    for _ in range(max(3, ROUNDS // 20)):
        for _, exc in race(SCENARIOS):
            if exc is not None:  # 40P01 deadlock, 55P03 lock timeout, or a broken invariant
                raise exc
