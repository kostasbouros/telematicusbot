"""Characterisation of every public db.* function (PostgreSQL prompt 0): today's SQLite behaviour, frozen as golden
JSON in tests/golden/. Postgres must return the same normalised results.

Each case runs on a copy of one synthetic world (tests/support/synth.small_world) in an empty, migrated database:
no first-run knowledge, no default UI text, so editing knowledge/*.md or i18n never changes a golden file.

Normalisation, and nothing more: rows become dicts, tuples lists, sets sorted lists, floats are rounded to 6 places.
A timestamp within 400 days of the wall clock (created_at and friends) becomes a token that keeps its FORMAT, so
a backend that changes the format fails: <now:ts> 'YYYY-MM-DD HH:MM:SS', <now:ts.ms> with milliseconds,
<now:date> 'YYYY-MM-DD', <now:iso> anything else ISO-like. Fixed timestamps of the world (2001, 2090) stay as they
are. Results are compared as JSON text, so 1 and true differ. Ids are kept: they are deterministic in a fresh
database. An exception is recorded by class name; its message only when the message is ours (ValueError, or a
trigger's RAISE text), never an engine's wording.

Regenerate after a deliberate change: EVA_UPDATE_GOLDEN=1 pytest tests/test_baseline_contract.py, then review the
diff of tests/golden/. A normal run never writes, and a missing golden file fails.
"""
import re
import inspect
import itertools
import json
import os
import shutil
from pathlib import Path

import pytest

import config
import db
import dbcore
from tests.support import raw, synth
from tests.support.normalise import attempt, normalise

GOLDEN = Path(__file__).parent / "golden"
UPDATE = os.environ.get("EVA_UPDATE_GOLDEN") == "1"
START, END = "2000-01-01", "2100-01-01"
NOT_CHARACTERISED = {
    "connect": "the connection context manager every case goes through; tested by tests/test_db.py",
    "restore_check": "PostgreSQL only (pg_restore into a throw-away database); tests/test_ops_pg.py",
    "health_report": "PostgreSQL only (connections, replicas, log flags); tests/test_ops_pg.py",
    "resolve_access": "new in RBAC (ADR 0001), nothing legacy to freeze; tests/test_rbac_resolver.py",
    "export_datasets": "new in the admin data export (2026-12-19), nothing legacy to freeze; tests/test_export_db.py, tests/test_api_export.py",
    "list_export_events": "new in the admin data export (2026-12-19), nothing legacy to freeze; tests/test_export_db.py",
    "rbac_events": "new in RBAC (ADR 0001), nothing legacy to freeze; tests/test_rbac_crud.py",
    "rbac_users": "new in RBAC (ADR 0001), nothing legacy to freeze; tests/test_rbac_crud.py",
    "rbac_create_user": "new in RBAC (ADR 0001), nothing legacy to freeze; tests/test_rbac_crud.py",
    "rbac_update_user": "new in RBAC (ADR 0001), nothing legacy to freeze; tests/test_rbac_crud.py",
    "rbac_roles": "new in RBAC (ADR 0001), nothing legacy to freeze; tests/test_rbac_crud.py",
    "rbac_create_role": "new in RBAC (ADR 0001), nothing legacy to freeze; tests/test_rbac_crud.py",
    "rbac_update_role": "new in RBAC (ADR 0001), nothing legacy to freeze; tests/test_rbac_crud.py",
    "rbac_templates": "new in RBAC (ADR 0001), nothing legacy to freeze; tests/test_rbac_crud.py",
    "rbac_create_template": "new in RBAC (ADR 0001), nothing legacy to freeze; tests/test_rbac_crud.py",
    "rbac_set_template_permissions": "new in RBAC (ADR 0001), nothing legacy to freeze; tests/test_rbac_crud.py",
    "rbac_update_template": "new in RBAC (ADR 0001), nothing legacy to freeze; tests/test_rbac_crud.py",
    "rbac_groups": "new in RBAC (ADR 0001), nothing legacy to freeze; tests/test_rbac_crud.py",
    "rbac_create_group": "new in RBAC (ADR 0001), nothing legacy to freeze; tests/test_rbac_crud.py",
    "rbac_update_group": "new in RBAC (ADR 0001), nothing legacy to freeze; tests/test_rbac_crud.py",
    "rbac_set_user_roles": "new in RBAC (ADR 0001), nothing legacy to freeze; tests/test_rbac_crud.py",
    "rbac_set_group_members": "new in RBAC (ADR 0001), nothing legacy to freeze; tests/test_rbac_crud.py",
    "rbac_set_group_roles": "new in RBAC (ADR 0001), nothing legacy to freeze; tests/test_rbac_crud.py",
    "rbac_set_role_templates": "new in RBAC (ADR 0001), nothing legacy to freeze; tests/test_rbac_crud.py",
    "rbac_seed_from_env": "new in RBAC (ADR 0001), nothing legacy to freeze; tests/test_rbac_crud.py",
}

# --- the world: built once, copied per case -------------------------------------------------------------------

_TEMPLATE = {}


@pytest.fixture
def world(request, fresh_db, tmp_path, tmp_path_factory, monkeypatch):
    """The conftest pins stay (fresh_db); the database is swapped for a copy of the synthetic world."""
    if os.environ.get("EVA_TEST_BACKEND", "sqlite") == "postgres":
        return _pg_world(request, monkeypatch)
    if not _TEMPLATE:
        build = tmp_path_factory.mktemp("contract-build")
        monkeypatch.setattr(config, "DB_PATH", str(build / "build.db"))
        refs = itertools.count(1)
        monkeypatch.setattr(db, "_new_ref", lambda: f"W{next(refs)}")
        db.init_db()
        ids = synth.small_world()
        db.backup_to(str(build / "template.db"))
        _TEMPLATE.update(path=build / "template.db", ids=ids)
    target = tmp_path / "contract.db"
    shutil.copyfile(_TEMPLATE["path"], target)
    monkeypatch.setattr(config, "DB_PATH", str(target))
    refs = itertools.count(1)
    monkeypatch.setattr(db, "_new_ref", lambda: f"T{next(refs)}")
    return dict(_TEMPLATE["ids"])


def _pg_world(request, monkeypatch):
    """Postgres: the world is built once in its own database, from the migrated MatiX template, and each case gets a
    clone of it (CREATE DATABASE ... TEMPLATE), as the SQLite path copies a file."""
    server = request.getfixturevalue("pg_server")
    if not _TEMPLATE:
        name, url = server.clone(request.getfixturevalue("pg_template"))
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(config, "DATABASE_URL", url)
            mp.setattr(raw, "OWNER_URL", server.conninfo(name, "eva_migrator"))
            refs = itertools.count(1)
            mp.setattr(db, "_new_ref", lambda: f"W{next(refs)}")
            try:
                db.init_db()
                ids = synth.small_world()
            finally:
                dbcore.close_all()  # a template database must have no connections
        _TEMPLATE.update(pg=name, ids=ids)
    name, url = server.clone(_TEMPLATE["pg"])
    request.addfinalizer(lambda: (dbcore.close_all(), server.drop(name)))
    monkeypatch.setattr(config, "DATABASE_URL", url)
    monkeypatch.setattr(raw, "OWNER_URL", server.conninfo(name, "eva_migrator"))
    refs = itertools.count(1)
    monkeypatch.setattr(db, "_new_ref", lambda: f"T{next(refs)}")
    return dict(_TEMPLATE["ids"])


# --- the cases: one per public function ------------------------------------------------------------------------

CASES = {}


def case(fn):
    CASES[fn.__name__.removeprefix("c_")] = fn
    return fn


# conversations and messages
@case
def c_init_db(w, tmp):
    db.init_db()  # a second run on a migrated database is a no-op
    return {"categories": [c["name"] for c in db.list_categories()], "conversations": db.list_conversations(limit=3)}


@case
def c_schema_version(w, tmp):  # PostgreSQL prompt 4: the same logical version on both backends (DESIGN 5.4)
    return db.schema_version()


@case
def c_create_conversation(w, tmp):
    cid = db.create_conversation("Νέα", lesson_ids=[w["l_active"]], content_revision_ids=[5, 1], language="en",
                                 resume_hash="rh-new")
    moved = db.create_conversation("Moved", product="product-b", continued_from=cid)
    return {"id": cid, "row": db.get_conversation(cid), "default": db.get_conversation(db.create_conversation()),
            "moved": db.get_conversation(moved)}


@case
def c_resumable_conversation(w, tmp):
    return {"open": db.resumable_conversation("resume-hash-1", 60), "unknown": db.resumable_conversation("nope", 60),
            "zero_window": db.resumable_conversation("resume-hash-1", -5)}


@case
def c_get_conversation(w, tmp):
    return {"c1": db.get_conversation(w["c1"]), "missing": db.get_conversation(999)}


@case
def c_list_conversations(w, tmp):
    return {"all": db.list_conversations(), "limited": db.list_conversations(limit=2),
            "ids": db.list_conversations(ids=[w["c1"], w["c3"], w["c5"], 999]), "empty_ids": db.list_conversations(ids=[])}


@case
def c_remember_device(w, tmp):
    db.remember_device([w["c1"], w["c5"]], "device-hash-2")  # c5 already belongs to device-hash-1
    return {"d1": db.device_conversations("device-hash-1"), "d2": db.device_conversations("device-hash-2")}


@case
def c_device_conversations(w, tmp):
    return {"d1": db.device_conversations("device-hash-1"), "none": db.device_conversations("x"),
            "limit": db.device_conversations("device-hash-1", limit=0)}


@case
def c_forget_device(w, tmp):
    db.forget_device("device-hash-1")
    return db.device_conversations("device-hash-1")


@case
def c_set_conversation_language(w, tmp):
    db.set_conversation_language(w["c2"], "el")
    return db.get_conversation(w["c2"])["language"]


@case
def c_set_handoff_reason(w, tmp):
    db.set_handoff_reason(w["c2"], "first")
    db.set_handoff_reason(w["c2"], "second")
    return {"c2": db.get_conversation(w["c2"])["handoff_reason"], "c4": db.get_conversation(w["c4"])["handoff_reason"]}


@case
def c_delete_conversation(w, tmp):
    db.delete_conversation(w["c2"])
    db.delete_conversation(w["c2"])
    return {"row": db.get_conversation(w["c2"]), "listed": [c["id"] for c in db.list_conversations()]}


@case
def c_append_messages(w, tmp):
    last = db.append_messages(w["c2"], [synth._user("again"), synth._assistant("ok", thinking="t"),
                                        synth._user([{"type": "text", "text": "blocks"}]), synth._assistant("end")],
                              model="claude-haiku-5-5", safety_category="c1", grounding_flags=[],
                              output_flags=None, status="partial", fallback=True, source_ids=[1])
    return {"last": last, "messages": db.load_messages(w["c2"]), "timeline": db.message_timeline(w["c2"]),
            "empty": db.append_messages(w["c2"], [])}


@case
def c_list_grounding_flags(w, tmp):
    return {"all": db.list_grounding_flags(), "limit0": db.list_grounding_flags(limit=0)}


@case
def c_mark_grounding_reviewed(w, tmp):
    db.mark_grounding_reviewed(w["m1"])
    return db.list_grounding_flags()


@case
def c_load_messages(w, tmp):
    return {"c1": db.load_messages(w["c1"]), "c4": db.load_messages(w["c4"]), "c5": db.load_messages(w["c5"]),
            "missing": db.load_messages(999)}


@case
def c_end_conversation(w, tmp):
    db.end_conversation(w["c1"], "solved")
    return {k: db.get_conversation(w["c1"])[k] for k in ("outcome", "ended_at")} | {"stats": db.outcome_stats()}


@case
def c_outcome_stats(w, tmp):
    return db.outcome_stats()


@case
def c_purge_older_than(w, tmp):
    return {"purged": db.purge_older_than(90), "again": db.purge_older_than(90),
            "left": [c["id"] for c in db.admin_conversations(START, END)]}


@case
def c_checkpoint(w, tmp):
    return db.checkpoint()


@case
def c_backup_to(w, tmp):
    path = os.path.join(tmp, "backup.db")
    return {"returned": db.backup_to(path), "verified": db.verify_backup(path)}


@case
def c_verify_backup(w, tmp):
    path = os.path.join(tmp, "copy.db")
    db.backup_to(path)
    return db.verify_backup(path)


@case
def c_health_write(w, tmp):
    return [db.health_write(), db.health_write()]


@case
def c_last_success_by_provider(w, tmp):
    return db.last_success_by_provider()


# DSAR: find, export, erase
@case
def c_find_conversations(w, tmp):
    return {"by_id": db.find_conversations(conversation_id=w["c1"]),
            "by_missing_id": db.find_conversations(conversation_id=999),
            "phone": db.find_conversations(contact="+30 6900 000001"),
            "phone_short": db.find_conversations(contact="6900000001"),
            "plate_spaced": db.find_conversations(contact="tst-0001"),
            "name_accents": db.find_conversations(contact="ΔΟΚΙΜΗ πελατης"),
            "too_short": db.find_conversations(contact="0001"),
            "empty": db.find_conversations(contact="  "),
            "customer": db.find_conversations(contact="+30 6900 000001", customer_id="cust-1"),
            "other_customer": db.find_conversations(contact="+30 6900 000001", customer_id="cust-2")}


@case
def c_verified_customer_ids(w, tmp):
    return {"some": db.verified_customer_ids([w["c1"], w["c2"]]), "none": db.verified_customer_ids([]),
            "strings": db.verified_customer_ids([str(w["c1"])])}


@case
def c_export_conversations(w, tmp):
    return {"two": db.export_conversations([w["c4"], w["c1"]]), "missing": db.export_conversations([999])}


@case
def c_erase_conversations(w, tmp):
    counts = db.erase_conversations([w["c1"], str(w["c1"]), 999], actor="dpo@example.com")
    return {"counts": counts, "erasures": db.list_erasures(), "tickets": db.list_tickets(),
            "usage_conversation_ids": [u["conversation_id"] for u in db.usage_rows(START, END)],
            "tool_audit": db.list_tool_calls(), "lessons": db.list_lessons()}


@case
def c_list_erasures(w, tmp):
    return {"all": db.list_erasures(), "limit0": db.list_erasures(limit=0)}


# tickets, ratings, feedback
@case
def c_message_in_conversation(w, tmp):
    return {"own": db.message_in_conversation(w["m1"], w["c1"]), "other_chat": db.message_in_conversation(w["m1"], w["c2"]),
            "missing": db.message_in_conversation(999_999, w["c1"])}


@case
def c_ticket_conversation_id(w, tmp):
    return {"t1": db.ticket_conversation_id(w["t1"]), "missing": db.ticket_conversation_id(999_999)}


@case
def c_request_number(w, tmp):
    return {"t1": db.request_number(w["t1"]), "missing": db.request_number(999)}


@case
def c_update_ticket(w, tmp):
    tid = db.create_ticket(w["c2"], "request", {"summary": "Base", "urgency": "medium", "token_map": '{"[PHONE_1]": "6900"}'})
    done = db.update_ticket(w["c2"], tid, "more", plate="TST-0003", urgency="high", token_map='{"[PLATE_1]": "TST-0003"}')
    again = db.update_ticket(w["c2"], tid, "lower", plate="OTHER", urgency="low")
    mine = [t | {"summary": re.sub(r"\[Update [\d: -]+\]", "[Update <ts>]", t["summary"])}  # the note carries its time
            for t in db.list_tickets() if t["id"] == tid]  # all tickets: the chat view hides the summary
    return {"done": done == tid, "again": again == tid, "ticket": mine,
            "other_chat": attempt(db.update_ticket, w["c1"], tid, "no")}


@case
def c_create_ticket(w, tmp):
    new = db.create_ticket(w["c2"], "request", {"summary": "New", "plate": "TST-0002", "ignored": "x"},
                           idempotency_key="key-new")
    again = db.create_ticket(w["c2"], "request", {"summary": "Other text"}, idempotency_key="key-new")
    no_key = db.create_ticket(w["c2"], "escalation", {})
    return {"new": new, "again": again, "no_key": no_key, "tickets": db.list_tickets(w["c2"]),
            "bad_kind": attempt(db.create_ticket, w["c2"], "bogus", {})}


@case
def c_ticket_by_key(w, tmp):
    return {"hit": db.ticket_by_key(w["c1"], "key-1"), "other_chat": db.ticket_by_key(w["c2"], "key-1"),
            "miss": db.ticket_by_key(w["c1"], "nope")}


@case
def c_record_tool_call(w, tmp):
    db.record_tool_call(None, "lookup_device", "h", "error", None)
    return db.list_tool_calls()


@case
def c_list_tool_calls(w, tmp):
    return {"all": db.list_tool_calls(), "c1": db.list_tool_calls(w["c1"]), "c2": db.list_tool_calls(w["c2"])}


@case
def c_list_tickets(w, tmp):
    return {"all": db.list_tickets(), "limit1": db.list_tickets(limit=1), "c1": db.list_tickets(w["c1"]),
            "none": db.list_tickets(999)}


@case
def c_save_rating(w, tmp):
    db.save_rating(w["c1"], -1, "changed")
    db.save_rating(w["c2"], 1)
    return {"ratings": sorted(db.list_ratings(), key=lambda r: r["conversation_id"]),
            "bad": attempt(db.save_rating, w["c2"], 5)}


@case
def c_list_ratings(w, tmp):
    # ORDER BY created_at DESC ties within a second: the order is not part of the contract (INVENTORY section 3).
    return {"all": sorted(db.list_ratings(), key=lambda r: r["conversation_id"]), "limit0": db.list_ratings(limit=0)}


@case
def c_save_feedback(w, tmp):
    db.dismiss_feedback(w["fb1"])
    db.save_feedback(w["m1"], w["c1"], "q2", "r2", "claude-haiku-5-5", 1, "better")  # back to 'new'
    return {"row": db.get_feedback(w["fb1"]), "count": db.count_feedback(),
            "bad": attempt(db.save_feedback, w["m1b"], w["c1"], "q", "r", None, 0)}


@case
def c_list_feedback(w, tmp):
    return {"new": db.list_feedback(), "dismissed": db.list_feedback("dismissed"), "limit1": db.list_feedback(limit=1)}


@case
def c_count_tickets(w, tmp):
    return db.count_tickets()


@case
def c_count_feedback(w, tmp):
    return {"new": db.count_feedback(), "approved": db.count_feedback("approved")}


@case
def c_get_feedback(w, tmp):
    return {"fb1": db.get_feedback(w["fb1"]), "missing": db.get_feedback(999)}


@case
def c_dismiss_feedback(w, tmp):
    db.dismiss_feedback(w["fb1"])
    return {"row": db.get_feedback(w["fb1"]), "dismissed": db.count_feedback("dismissed")}


# lessons
@case
def c_propose_lesson(w, tmp):
    lid = db.propose_lesson("New one.", "Editor@Example.com", "7")
    return {"id": lid, "lesson": db.list_lessons()[0], "no_owner": attempt(db.propose_lesson, "x", "", 1)}


@case
def c_link_lesson_case(w, tmp):
    db.link_lesson_case(w["l_proposed"], 42)
    return {"lesson": [l for l in db.list_lessons() if l["id"] == w["l_proposed"]],
            "not_proposed": attempt(db.link_lesson_case, w["l_active"], "x"),
            "missing": attempt(db.link_lesson_case, 999, "x")}


@case
def c_approve_lesson(w, tmp):
    out = {"no_case": attempt(db.approve_lesson, w["l_proposed"], synth.REVIEWER),
           "no_actor": attempt(db.approve_lesson, w["l_proposed"], "")}
    db.link_lesson_case(w["l_proposed"], "case-9")
    out["self"] = attempt(db.approve_lesson, w["l_proposed"], synth.EDITOR.upper())
    out["ok"] = attempt(db.approve_lesson, w["l_proposed"], synth.REVIEWER)
    out["twice"] = attempt(db.approve_lesson, w["l_proposed"], synth.REVIEWER)
    out["lesson"] = [l for l in db.list_lessons() if l["id"] == w["l_proposed"]]
    return out


@case
def c_lesson_usage(w, tmp):
    return db.lesson_usage()


@case
def c_activate_lesson(w, tmp):
    out = {"ok": attempt(db.activate_lesson, w["l_approved"], synth.REVIEWER, now=synth.LESSON_NOW),
           "not_approved": attempt(db.activate_lesson, w["l_proposed"], synth.REVIEWER),
           "usage": db.lesson_usage()}
    config.LESSON_MAX_ACTIVE = 2  # restored by the conftest monkeypatch of the same attribute
    extra = db.propose_lesson("Extra.", synth.EDITOR, 1)
    db.link_lesson_case(extra, "c")
    db.approve_lesson(extra, synth.REVIEWER)
    out["count_cap"] = attempt(db.activate_lesson, extra, synth.REVIEWER)
    config.LESSON_MAX_ACTIVE, config.LESSON_MAX_TOKENS = 5, 50
    out["token_cap"] = attempt(db.activate_lesson, extra, synth.REVIEWER)
    out["lessons"] = db.list_lessons()
    return out


@case
def c_active_lessons(w, tmp):
    return {"fixed_now": db.active_lessons(now="2001-02-01 00:00:00"), "after_expiry": db.active_lessons(),
            "before": db.active_lessons(now="2000-01-01 00:00:00")}


@case
def c_conversation_continuations(w, tmp):
    first = db.create_conversation("Tracker question", product="product-a")
    second = db.create_conversation("Camera question", product="product-b", continued_from=first)
    third = db.create_conversation("Another", product="product-b", continued_from=first)
    other = db.create_conversation("Unrelated")
    return {"of_first": [r | {"created_at": "T"} for r in db.conversation_continuations(first)],
            "ids": [second, third], "of_second": db.conversation_continuations(second),
            "of_other": db.conversation_continuations(other), "unknown": db.conversation_continuations(999999)}


@case
def c_product_lessons(w, tmp):
    def active(text, product, tokens=5):
        lid = db.propose_lesson(text, synth.EDITOR, tokens, product=product)
        db.link_lesson_case(lid, f"case-{lid}")
        db.approve_lesson(lid, synth.REVIEWER)
        db.activate_lesson(lid, synth.REVIEWER, now="2050-01-01 00:00:00")
        return lid
    active("Shared lesson.", None)
    active("Only for A.", "product-a")
    active("Only for B.", "product-b")
    now = "2050-02-01 00:00:00"
    return {"a": db.product_lessons("product-a", now=now), "b": db.product_lessons("product-b", now=now),
            "unsure": db.product_lessons(db.PRODUCT_UNSURE, now=now), "none": db.product_lessons(None, now=now),
            "bad": attempt(db.product_lessons, "Not A Product", now=now),
            "bad_propose": attempt(db.propose_lesson, "x", synth.EDITOR, 1, product="NO!"),
            "tagged": [x["product"] for x in db.list_lessons()[:3]]}


@case
def c_list_lessons(w, tmp):
    return db.list_lessons()


@case
def c_lessons_by_ids(w, tmp):
    return {"ordered": db.lessons_by_ids([w["l_retired"], 999, w["l_active"]]), "empty": db.lessons_by_ids([])}


@case
def c_retire_lesson(w, tmp):
    return {"ok": attempt(db.retire_lesson, w["l_active"], "Boss@Example.com"),
            "again": attempt(db.retire_lesson, w["l_active"], synth.REVIEWER),
            "no_actor": attempt(db.retire_lesson, w["l_approved"], None),
            "revive": attempt(db.activate_lesson, w["l_active"], synth.REVIEWER),
            "lesson": [l for l in db.list_lessons() if l["id"] == w["l_active"]]}


@case
def c_promote_lesson(w, tmp):
    rid = attempt(db.promote_lesson, w["l_active"], w["cat_faq"], "Editor@Example.com")
    return {"revision": rid, "twice": attempt(db.promote_lesson, w["l_active"], w["cat_faq"], synth.EDITOR),
            "retired": attempt(db.promote_lesson, w["l_retired"], w["cat_faq"], synth.EDITOR),
            "items": db.list_items(w["cat_faq"]),
            "lesson": [l for l in db.list_lessons() if l["id"] == w["l_active"]]}


@case
def c_accuracy_stats(w, tmp):
    return db.accuracy_stats()


# content
@case
def c_list_categories(w, tmp):
    return {"all": db.list_categories(), "active": db.list_categories(include_archived=False)}


@case
def c_create_category(w, tmp):
    return {"new": db.create_category("Νέα κατηγορία"), "positioned": db.create_category("At 0", position=0),
            "duplicate_case": attempt(db.create_category, "faq ✓"), "duplicate": attempt(db.create_category, "Prices"),
            "greek_case": attempt(db.create_category, "ΏΡΕΣ ΛΕΙΤΟΥΡΓΊΑΣ"),
            "starters": db.create_category("Starter questions", purpose="starters"),
            "bad_purpose": attempt(db.create_category, "Odd", purpose="other"), "list": db.list_categories()}


@case
def c_update_category(w, tmp):
    return {"rename": attempt(db.update_category, w["cat_faq"], name="FAQ 2", position=7),
            "duplicate": attempt(db.update_category, w["cat_faq"], name="prices"),
            "archive_with_items": attempt(db.update_category, w["cat_faq"], active=False),
            "restore": attempt(db.update_category, w["cat_empty"], active=True), "list": db.list_categories()}


@case
def c_list_items(w, tmp):
    return {"faq": db.list_items(w["cat_faq"]), "first": db.list_items(1), "active_only": db.list_items(
        w["cat_faq"], include_archived=False), "none": db.list_items(999)}


@case
def c_create_item(w, tmp):
    iid = db.create_item(w["cat_faq"], "New", "Body [CONFIRM: x]", actor=synth.EDITOR, flags=["f"])
    return {"id": iid, "items": db.list_items(w["cat_faq"]), "revisions": db.list_revisions(iid),
            "bad_category": attempt(db.create_item, 999, "x", "y")}


@case
def c_update_item(w, tmp):
    db.update_item(w["item_draft"], title="Renamed", position=0, active=False, language="en", tags=["α", "b"])
    db.update_item(w["item_battery"], category_id=1)
    return {"faq": db.list_items(w["cat_faq"]), "first": db.list_items(1),
            "bad_language": attempt(db.update_item, w["item_draft"], language="fr"),
            "product": (db.update_item(w["item_battery"], product="product-a"), db.list_items(1))[1],
            "shared_again": (db.update_item(w["item_battery"], product=""), db.list_items(1))[1],
            "bad_product": attempt(db.update_item, w["item_battery"], product="Product A")}


@case
def c_add_revision(w, tmp):
    return {"same": db.add_revision(w["item_battery"], "Battery lasts 6 years."),
            "new": db.add_revision(w["item_battery"], "Battery lasts 7 years [CONFIRM].", actor=synth.EDITOR),
            "revisions": db.list_revisions(w["item_battery"])}


@case
def c_move_revision(w, tmp):
    draft = db.list_revisions(w["item_draft"])[0]["id"]
    return {"submit": attempt(db.move_revision, draft, "submit"),
            "submit_again": attempt(db.move_revision, draft, "submit"),
            "send_back": attempt(db.move_revision, draft, "send_back"),
            "retire": attempt(db.move_revision, draft, "retire"),
            "retire_again": attempt(db.move_revision, draft, "retire"),
            "revisions": db.list_revisions(w["item_draft"])}


@case
def c_approve_revision(w, tmp):
    draft = db.list_revisions(w["item_draft"])[0]["id"]
    out = {"not_submitted": attempt(db.approve_revision, draft, synth.REVIEWER),
           "no_actor": attempt(db.approve_revision, draft, "")}
    db.move_revision(draft, "submit")
    config.CONTENT_TWO_PERSON = True
    out["self"] = attempt(db.approve_revision, draft, synth.EDITOR.upper())
    out["ok"] = attempt(db.approve_revision, draft, synth.REVIEWER, review_due="2090-06-01",
                        expires_at=synth.FUTURE, confidence="verified", source_ref="x")
    out["reverify"] = attempt(db.approve_revision, w["rev_battery_2"], "Other@Example.com")
    out["bad_confidence"] = attempt(db.approve_revision, draft, synth.REVIEWER, confidence="maybe")
    out["revisions"] = db.list_revisions(w["item_draft"]) + db.list_revisions(w["item_battery"])
    return out


@case
def c_publish(w, tmp):
    return {"no_reason": attempt(db.publish, synth.REVIEWER, "  "), "id": db.publish("Boss@Example.com", " again "),
            "publications": db.list_publications(), "snapshot": db.published_snapshot(now="2050-01-01 00:00:00")}


@case
def c_published_snapshot(w, tmp):
    return {"now_2050": db.published_snapshot(now="2050-01-01 00:00:00"),
            "after_expiry": db.published_snapshot(now="2095-01-01 00:00:00"), "default_now": db.published_snapshot()}


def _product_world(w):
    """Battery for product-a, a published product-b item, and starter questions for product-a, shared and product-b."""
    def approved(category, title, body, product, language="both"):  # the staff workflow: works over the API too
        item = db.create_item(category, title, body, actor=synth.EDITOR)
        db.update_item(item, product=product, language=language)
        revision = db.list_revisions(item)[0]["id"]
        db.move_revision(revision, "submit")
        db.approve_revision(revision, synth.REVIEWER)

    db.update_item(w["item_battery"], product="product-a")
    approved(w["cat_faq"], "B only", "Only product-b has this.", "product-b")
    starters = db.create_category("Starter questions", purpose="starters")
    for title, product, language in (("Shared", None, "both"), ("A in Greek", "product-a", "el"),
                                     ("A in English", "product-a", "en"), ("B", "product-b", "both")):
        approved(starters, title, f"{title}?", product, language)
    db.publish(synth.REVIEWER, "products")


@case
def c_product_snapshot(w, tmp):
    _product_world(w)
    now = "2050-01-01 00:00:00"
    return {"a": db.product_snapshot("product-a", now=now), "b": db.product_snapshot("product-b", now=now),
            "unsure": db.product_snapshot(db.PRODUCT_UNSURE, now=now), "none": db.product_snapshot(None, now=now),
            "unknown": db.product_snapshot("nope", now=now), "all": db.published_snapshot(now=now)}


@case
def c_starter_questions(w, tmp):
    _product_world(w)
    now = "2050-01-01 00:00:00"
    return {"a_el": db.starter_questions("product-a", "el", now=now),
            "a_en": db.starter_questions("product-a", "en", now=now),
            "a_de": db.starter_questions("product-a", "de", now=now),
            "b_el": db.starter_questions("product-b", "el", now=now),
            "unsure": db.starter_questions(db.PRODUCT_UNSURE, "en", now=now),
            "default_now": db.starter_questions("product-a", "el")}


@case
def c_publish_preview(w, tmp):
    before = db.publish_preview()
    draft = db.list_revisions(w["item_draft"])[0]["id"]
    db.move_revision(draft, "submit")
    db.approve_revision(draft, synth.REVIEWER)
    return {"before": before, "after_approval": db.publish_preview()}


@case
def c_list_publications(w, tmp):
    return {"all": db.list_publications(), "limit1": db.list_publications(limit=1)}


@case
def c_expiry_queue(w, tmp):
    return {"2050": db.expiry_queue(now="2050-01-01 00:00:00"), "2089_warn_400": db.expiry_queue(
        now="2089-01-01 00:00:00", warn_days=400), "2000": db.expiry_queue(now="2000-01-01 00:00:00")}


@case
def c_unverified_items(w, tmp):
    return db.unverified_items()


@case
def c_never_verified(w, tmp):
    return db.never_verified()


@case
def c_list_revisions(w, tmp):
    return {"battery": db.list_revisions(w["item_battery"]), "none": db.list_revisions(999)}


@case
def c_current_content(w, tmp):
    return {"2050": db.current_content(now="2050-01-01 00:00:00"), "default": db.current_content()}


@case
def c_content_by_revision_ids(w, tmp):
    return {"ordered": db.content_by_revision_ids([w["rev_battery_1"], 999, 1]), "empty": db.content_by_revision_ids([])}


@case
def c_content_is_empty(w, tmp):
    return db.content_is_empty()


@case
def c_import_content(w, tmp):
    db.import_content([("Extra", [("One", "Body one."), ("Two", "Body two [CONFIRM].")])])
    return {"categories": db.list_categories(), "publications": db.list_publications(limit=1),
            "duplicate": attempt(db.import_content, [("extra", [])])}


@case
def c_ensure_default_items(w, tmp):
    existing = db.list_items(w["cat_faq"])[0]["title"]
    added = db.ensure_default_items(w["cat_faq"], [(existing, "ignored"), ("Brand new", "Body [CONFIRM].")])
    return {"added": added, "items": db.list_items(w["cat_faq"]), "revisions": db.list_revisions(added[0]),
            "again": db.ensure_default_items(w["cat_faq"], [("Brand new", "other")])}


# usage, audit and analytics
@case
def c_record_usage(w, tmp):
    db.record_usage([{"provider": "ollama", "model": "ollama-test", "purpose": "reply", "estimated": True,
                      "input_tokens": 10, "output_tokens": 0, "cache_read_tokens": 0, "cache_write_tokens": 0,
                      "cost_usd": 0.0}, synth._usage(w["c2"], w["m2"], "gemini", "gemini-test", 0.25)])
    db.record_usage([])
    return {"rows": db.usage_rows(START, END)[-2:],
            "bad_status": attempt(db.record_usage, [synth._usage(None, None, "x", "y", 0.0, status="weird")]),
            "missing_tokens": attempt(db.record_usage, [{"provider": "x", "model": "y", "purpose": "reply"}])}


@case
def c_usage_by_model(w, tmp):
    return {"all": db.usage_by_model(START, END), "none": db.usage_by_model("2000-01-01", "2000-01-02")}


@case
def c_usage_by_day(w, tmp):
    return db.usage_by_day(START, END)


@case
def c_usage_rows(w, tmp):
    return db.usage_rows(START, END)


@case
def c_admin_conversations(w, tmp):
    rows = db.admin_conversations(START, END)
    # GROUP_CONCAT(DISTINCT model) has no defined order: compared as a set.
    return {"rows": [r | {"models": sorted((r["models"] or "").split(","))} for r in rows],
            "limit1": [r["id"] for r in db.admin_conversations(START, END, limit=1)]}


@case
def c_message_timeline(w, tmp):
    return {"c1": db.message_timeline(w["c1"]), "c4": db.message_timeline(w["c4"]), "none": db.message_timeline(999)}


@case
def c_spend_between(w, tmp):
    return {"all": db.spend_between(START, END), "none": db.spend_between("2000-01-01", "2000-01-02")}


@case
def c_conversation_spend(w, tmp):
    return {"c1": db.conversation_spend(w["c1"]), "c4": db.conversation_spend(w["c4"])}


@case
def c_thinking_billing_stats(w, tmp):
    return db.thinking_billing_stats(START, END)


@case
def c_usage_breakdown(w, tmp):
    return db.usage_breakdown(START, END)


@case
def c_reply_sources(w, tmp):
    return sorted(db.reply_sources(START, END), key=json.dumps)


@case
def c_tool_counts(w, tmp):
    db.record_tool_call(w["c2"], "lookup_device", "h2", "ok", "m")
    db.record_tool_call(w["c2"], "create_support_request", "h3", "denied", "m")
    return db.tool_counts(START, END)


# takeover and staff
@case
def c_last_staff_message_id(w, tmp):
    return {"c4": db.last_staff_message_id(w["c4"]), "c1": db.last_staff_message_id(w["c1"])}


@case
def c_takeover_holder(w, tmp):
    out = {"c4": db.takeover_holder(w["c4"]), "c1": db.takeover_holder(w["c1"])}
    config.STAFF_IDLE_MINUTES = -1  # takeover_events are append-only: move the cutoff instead (restored by conftest)
    out["c4_idle"] = db.takeover_holder(w["c4"])
    return out


@case
def c_pickup(w, tmp):
    return {"other": db.pickup(w["c4"], "other@example.com"), "same": db.pickup(w["c4"], synth.STAFF),
            "free": db.pickup(w["c2"], "Other@Example.com"), "holder": db.takeover_holder(w["c2"]),
            "events": db.takeover_events(w["c2"])}


@case
def c_staff_reply(w, tmp):
    return {"not_holder": db.staff_reply(w["c4"], "other@example.com", "x"),
            "holder": db.staff_reply(w["c4"], synth.STAFF.upper(), "Δεύτερη απάντηση"),
            "messages": db.load_messages(w["c4"]), "events": db.takeover_events(w["c4"])}


@case
def c_handback(w, tmp):
    return {"not_holder": db.handback(w["c4"], "other@example.com"), "holder": db.handback(w["c4"], synth.STAFF),
            "again": db.handback(w["c4"], synth.STAFF), "holder_after": db.takeover_holder(w["c4"]),
            "inbox": db.open_handoffs()}


@case
def c_takeover_events(w, tmp):
    return {"c4": db.takeover_events(w["c4"]), "c1": db.takeover_events(w["c1"])}


@case
def c_add_reply_template(w, tmp):
    return {"id": db.add_reply_template("Ana@Example.com", "billing", "en", "Invoice", "We will resend it: 6912345678"),
            "stored": db.reply_templates("billing", "en"),
            "bad_topic": attempt(db.add_reply_template, "ana@example.com", "nonsense", "en", "T", "B"),
            "bad_language": attempt(db.add_reply_template, "ana@example.com", "other", "xx-yy-zz-ww", "T", "B"),
            "bad_title": attempt(db.add_reply_template, "ana@example.com", "other", "en", "", "B"),
            "bad_text": attempt(db.add_reply_template, "ana@example.com", "other", "en", "T", "  ")}


@case
def c_reply_templates(w, tmp):
    db.add_reply_template(synth.STAFF, "no_communication", "en", "Offline", "We are checking.")
    db.add_reply_template(synth.STAFF, "general", "both", "Thanks", "Thank you.")
    db.add_reply_template(synth.STAFF, "no_communication", "el", "Εκτός", "Ελέγχουμε.")
    return {"en": db.reply_templates("no_communication", "en"), "el": db.reply_templates("no_communication", "el"),
            "other_topic": db.reply_templates("billing", "en"), "empty": db.reply_templates("battery", "de")}


@case
def c_archive_reply_template(w, tmp):
    first = db.add_reply_template(synth.STAFF, "other", "en", "One", "First.")
    db.add_reply_template(synth.STAFF, "other", "en", "Two", "Second.")
    return {"archived": db.archive_reply_template(first, "Boss@Example.com"),
            "again": db.archive_reply_template(first, synth.STAFF), "missing": db.archive_reply_template(9999, synth.STAFF),
            "left": db.reply_templates("other", "en")}


@case
def c_grid_layout(w, tmp):
    layout = [{"colId": "key", "width": 200, "sort": "asc", "sortIndex": 0}, {"colId": "by", "hide": True}]
    before = db.grid_layout("Ana@Example.com", "translations.lines")
    db.save_grid_layout("Ana@Example.com", "translations.lines", layout)
    return {"before": before, "after": db.grid_layout("ana@example.com", "translations.lines"),
            "someone_else": db.grid_layout("bob@example.com", "translations.lines"),
            "other_grid": db.grid_layout("ana@example.com", "audit.1")}


@case
def c_save_grid_layout(w, tmp):
    db.save_grid_layout("ana@example.com", "g", [{"colId": "a", "width": 100}])
    db.save_grid_layout("ana@example.com", "g", [{"colId": "a", "width": 150.4}])
    return {"replaced": db.grid_layout("ana@example.com", "g"),
            "bad_id": attempt(db.save_grid_layout, "ana@example.com", "no spaces", []),
            "bad_sort": attempt(db.save_grid_layout, "ana@example.com", "g", [{"colId": "a", "sort": "up"}]),
            "unknown_key": attempt(db.save_grid_layout, "ana@example.com", "g", [{"colId": "a", "x": 1}]),
            "unchanged": db.grid_layout("ana@example.com", "g")}


@case
def c_create_staff_session(w, tmp):
    h = "a" * 64
    db.create_staff_session("Ana@Example.com", h)
    return {"resumed": db.resume_staff_session(h, 60), "short_hash": attempt(db.create_staff_session, "ana@example.com", "abc"),
            "unknown": db.resume_staff_session("b" * 64, 60)}


@case
def c_resume_staff_session(w, tmp):
    h = "c" * 64
    db.create_staff_session("ana@example.com", h)
    return {"first": db.resume_staff_session(h, 60), "malformed": db.resume_staff_session("not-a-hash", 60)}


@case
def c_end_staff_session(w, tmp):
    h = "d" * 64
    db.create_staff_session("ana@example.com", h)
    db.end_staff_session("bob@example.com", h)
    still = db.resume_staff_session(h, 60)
    db.end_staff_session("Ana@Example.com", h)
    return {"someone_elses_end_changes_nothing": still, "after_own_end": db.resume_staff_session(h, 60)}


@case
def c_reset_grid_layout(w, tmp):
    db.save_grid_layout("ana@example.com", "g", [{"colId": "a"}])
    db.save_grid_layout("ana@example.com", "h", [{"colId": "a"}])
    db.reset_grid_layout("Ana@Example.com", "g")
    db.reset_grid_layout("ana@example.com", "g")
    return {"g": db.grid_layout("ana@example.com", "g"), "h": db.grid_layout("ana@example.com", "h")}


@case
def c_ensure_default_reply_templates(w, tmp):
    db.ensure_default_reply_templates()
    first = len(db.reply_templates("general", "en"))
    db.ensure_default_reply_templates()
    return {"general_en": first, "again": len(db.reply_templates("general", "en")),
            "no_communication_el": len(db.reply_templates("no_communication", "el"))}


@case
def c_past_staff_replies(w, tmp):
    for who, text in ((synth.STAFF, "We are checking your tracker."), ("other@example.com", "We are checking your tracker."),
                      (synth.STAFF, "Is it plugged in?")):
        cid = db.create_conversation("help")
        db.append_messages(cid, [{"role": "user", "content": "offline"}])
        db.create_ticket(cid, "escalation", {"summary": "s", "urgency": "high", "request_type": "no_communication"})
        db.pickup(cid, who)
        db.staff_reply(cid, who, text)
    return {"el": db.past_staff_replies("no_communication", "el"), "en": db.past_staff_replies("no_communication", "en"),
            "other": db.past_staff_replies("billing", "el"), "limited": db.past_staff_replies("no_communication", "el", limit=1),
            "excluding": db.past_staff_replies("no_communication", "el", exclude_conversation=w["c4"])}


@case
def c_open_handoffs(w, tmp):
    out = {"now": db.open_handoffs()}
    db.set_handoff_reason(w["c1"], "keyword")
    db.create_ticket(w["c1"], "escalation", {"summary": "urgent one", "urgency": "urgent"})
    out["with_c1"] = db.open_handoffs()
    return out


@case
def c_staff_seen(w, tmp):
    out = {"known": db.staff_seen(synth.STAFF.upper(), 30), "new": db.staff_seen("new@example.com", 30)}
    synth.backdate("staff_activity", synth.STAFF, 1)
    out["expired"] = db.staff_seen(synth.STAFF, 30)
    out["after_expiry"] = db.staff_seen(synth.STAFF, 30)
    return out


@case
def c_staff_idle(w, tmp):
    out = {"active": db.staff_idle(synth.STAFF, 30), "unknown": db.staff_idle("nobody@example.com", 30),
           "none": db.staff_idle(None, 30)}
    synth.backdate("staff_activity", synth.STAFF, 1)
    out["idle"] = db.staff_idle(synth.STAFF.upper(), 30)
    return out


# evals, budgets, rate limits
@case
def c_record_eval_run(w, tmp):
    run = db.list_eval_runs()[0]
    fields = {k: run[k] for k in db.EVAL_RUN_FIELDS}
    rid = db.record_eval_run(fields)  # no lesson_ids: stored as NULL
    return {"id": rid, "runs": db.list_eval_runs()}


@case
def c_list_eval_runs(w, tmp):
    return db.list_eval_runs()


@case
def c_get_eval_result(w, tmp):
    return {"hit": db.get_eval_result("cache-1"), "miss": db.get_eval_result("nope")}


@case
def c_put_eval_result(w, tmp):
    db.put_eval_result("cache-1", [1, 2.5, None])
    db.put_eval_result("cache-2", "text")
    return {"1": db.get_eval_result("cache-1"), "2": db.get_eval_result("cache-2")}


@case
def c_record_budget_alert(w, tmp):
    return {"dup": db.record_budget_alert("2026-12", "alert", 9.0, 10.0),
            "new": db.record_budget_alert("2026-12", "degraded", 10.5, 10.0),
            "bad_level": attempt(db.record_budget_alert, "2026-12", "panic", 1.0, 1.0),
            "alerts": db.list_budget_alerts()}


def _error_window():
    """Yesterday to tomorrow (UTC): inside the API's 93-day window cap, and never in the goldens (created_at is tokenised)."""
    from datetime import datetime, timedelta, timezone
    today = datetime.now(timezone.utc).date()
    return (today - timedelta(days=1)).isoformat(), (today + timedelta(days=1)).isoformat()


@case
def c_record_error(w, tmp):
    return {"first": db.record_error("functional", "mail", "handoff_mail_failed", "SMTPException", 7, "req-1"),
            "second": db.record_error("critical", "api", "api_unhandled"),
            "listed": db.list_errors(*_error_window())}


@case
def c_list_errors(w, tmp):
    first = db.record_error("functional", "tool", "tool_failed", "KeyError")
    db.record_error("critical", "api", "api_unhandled")
    db.acknowledge_error(first, "ed@example.com", "checked")
    window = _error_window()
    return {"all": db.list_errors(*window), "open": db.list_errors(*window, status="open"),
            "acknowledged": db.list_errors(*window, status="acknowledged"),
            "critical": db.list_errors(*window, severity="critical"), "tool": db.list_errors(*window, source="tool"),
            "limit1": db.list_errors(*window, limit=1), "past": db.list_errors("2000-01-01", "2000-01-02")}


@case
def c_acknowledge_error(w, tmp):
    error_id = db.record_error("functional", "tool", "tool_failed")
    return {"first": db.acknowledge_error(error_id, "ed@example.com", "restarted"),
            "again": db.acknowledge_error(error_id, "other@example.com", "later"),
            "unknown": attempt(db.acknowledge_error, 999, "ed@example.com"),
            "listed": db.list_errors(*_error_window(), status="acknowledged")}


@case
def c_list_budget_alerts(w, tmp):
    return {"all": db.list_budget_alerts(), "limit0": db.list_budget_alerts(limit=0)}


@case
def c_take_token(w, tmp):
    key = "session:abc"  # capacity 3 at 0.5/s; one taken at t=1000
    seq = [db.take_token(key, 3, 0.5, now=t) for t in (1000.0, 1000.0, 1000.0, 1001.0, 1001.0, 1100.0)]
    return {"seq": seq, "ip": db.take_token("ip:203.0.113.7", 1, 0.1, now=1001.5),
            "new": db.take_token("new", 1, 1.0, now=5.0)}


@case
def c_reset_bucket(w, tmp):
    before = db.take_token("ip:203.0.113.7", 1, 0.1, now=1001.0)
    db.reset_bucket("ip:203.0.113.7")
    db.reset_bucket("missing")
    return {"before": before, "after": db.take_token("ip:203.0.113.7", 1, 0.1, now=1001.0)}


# reviews and scores
@case
def c_add_review(w, tmp):
    base = {"conversation_id": w["c2"], "week": "2026-W50", "sample_reason": "random", "reviewer": synth.REVIEWER}
    return {"ok": attempt(db.add_review, base | {"tag": "tone", "severity": "low", "disposition": "none"}),
            "no_disposition": attempt(db.add_review, base | {"tag": "tone"}),
            "bad_tag": attempt(db.add_review, base | {"tag": "nope"}),
            "no_reviewer": attempt(db.add_review, base | {"tag": "good", "reviewer": ""}),
            "bad_intent": attempt(db.add_review, base | {"tag": "good", "intent": "nope"}),
            "wrong_chat": attempt(db.add_review, base | {"tag": "good", "supersedes": w["rv_fail"]}),
            "already": attempt(db.add_review, base | {"tag": "good", "conversation_id": w["c1"],
                                                      "supersedes": w["rv_fail"]}),
            "history": db.review_history(w["c2"])}


@case
def c_current_reviews(w, tmp):
    return {"all": db.current_reviews(), "c1": db.current_reviews([w["c1"]]), "none": db.current_reviews([])}


@case
def c_review_history(w, tmp):
    return {"c1": db.review_history(w["c1"]), "none": db.review_history(999)}


@case
def c_unscored_closed_conversations(w, tmp):
    return {"r1": db.unscored_closed_conversations("rubric-1"), "r3": db.unscored_closed_conversations("rubric-3")}


@case
def c_add_score(w, tmp):
    return {"id": db.add_score(w["c6"], "pass", "m", "rubric-1", 0.5), "latest": db.latest_scores(),
            "bad": attempt(db.add_score, w["c6"], "maybe", "m", "r", 0.0)}


@case
def c_score_spend_since(w, tmp):
    return {"all": db.score_spend_since(START), "future": db.score_spend_since("2099-01-01")}


@case
def c_latest_scores(w, tmp):
    return db.latest_scores()


@case
def c_conversation_facts(w, tmp):
    return db.conversation_facts(START, END)


@case
def c_repeat_contacts(w, tmp):
    return {"30": db.repeat_contacts(START, END, 30), "0": db.repeat_contacts(START, END, 0)}


@case
def c_repeat_contacts_by_device(w, tmp):
    return {"30": db.repeat_contacts_by_device(START, END, 30), "0": db.repeat_contacts_by_device(START, END, 0)}


# settings
@case
def c_settings_overrides(w, tmp):
    return db.settings_overrides()


@case
def c_idempotency_begin(w, tmp):
    first = db.idempotency_begin("chat:POST /v1/x", "key-0001", "hash-a")
    in_progress = db.idempotency_begin("chat:POST /v1/x", "key-0001", "hash-a")
    mismatch = db.idempotency_begin("chat:POST /v1/x", "key-0001", "hash-b")
    other_scope = db.idempotency_begin("chat:POST /v1/y", "key-0001", "hash-a")
    db.idempotency_finish("chat:POST /v1/x", "key-0001", 201, '{"id": 7}')
    return {"first": first, "in_progress": in_progress, "mismatch": mismatch, "other_scope": other_scope,
            "replay": db.idempotency_begin("chat:POST /v1/x", "key-0001", "hash-a")}


@case
def c_idempotency_finish(w, tmp):
    db.idempotency_begin("admin:POST /v1/z", "key-0002", "h")
    db.idempotency_finish("admin:POST /v1/z", "key-0002", 200, '{"counts": [1, 2]}')
    db.idempotency_finish("admin:POST /v1/z", "never-claimed", 200, "{}")  # nothing to update: no error, no row
    return {"replay": db.idempotency_begin("admin:POST /v1/z", "key-0002", "h"),
            "unclaimed": db.idempotency_begin("admin:POST /v1/z", "never-claimed", "h")}


@case
def c_idempotency_release(w, tmp):
    db.idempotency_begin("chat:POST /v1/x", "key-0003", "h")
    db.idempotency_release("chat:POST /v1/x", "key-0003")
    db.idempotency_begin("chat:POST /v1/x", "key-0004", "h")
    db.idempotency_finish("chat:POST /v1/x", "key-0004", 201, "{}")
    db.idempotency_release("chat:POST /v1/x", "key-0004")  # a finished record is never released
    return {"released": db.idempotency_begin("chat:POST /v1/x", "key-0003", "h"),
            "finished": db.idempotency_begin("chat:POST /v1/x", "key-0004", "h")}


@case
def c_idempotency_purge(w, tmp):
    db.idempotency_begin("chat:POST /v1/x", "fresh", "h")
    db.idempotency_begin("chat:POST /v1/x", "old", "h")
    synth.backdate("api_idempotency", "old", 2)
    return {"purged": db.idempotency_purge(), "again": db.idempotency_purge(),
            "fresh": db.idempotency_begin("chat:POST /v1/x", "fresh", "h")[0],
            "old": db.idempotency_begin("chat:POST /v1/x", "old", "h")[0]}


@case
def c_conversation_access(w, tmp):
    a = db.create_conversation("with a resume hash", resume_hash="proof-resume-1")
    b = db.create_conversation("on a device")
    db.remember_device([b], "proof-device-1")
    c = db.create_conversation("nobody's proof")
    return {"resume": db.conversation_access(a, ["x", "proof-resume-1"]), "device": db.conversation_access(b, ["proof-device-1"]),
            "wrong": db.conversation_access(a, ["proof-device-1"]), "none": db.conversation_access(c, ["proof-resume-1"]),
            "empty": db.conversation_access(a, []), "missing": db.conversation_access(9999, ["proof-resume-1"])}


@case
def c_settings_version(w, tmp):
    return db.settings_version()


@case
def c_set_setting(w, tmp):
    db.set_setting("DAILY_BUDGET_USD", "30", "25", "30", "admin@example.com", "raise")
    db.set_setting("NEVER_SET", None, "(default)", "(default)", "admin@example.com", "noop delete")
    return {"overrides": db.settings_overrides(), "version": db.settings_version(),
            "history": db.settings_history(limit=2)}


@case
def c_settings_history(w, tmp):
    return {"all": db.settings_history(), "limit1": db.settings_history(limit=1)}


# UI translations
@case
def c_ui_languages(w, tmp):
    return {"all": db.ui_languages(), "enabled": db.ui_languages(enabled_only=True)}


@case
def c_add_ui_language(w, tmp):
    db.add_ui_language("fr", "Français", "French", "admin@example.com")
    return {"languages": db.ui_languages(), "duplicate": attempt(db.add_ui_language, "de", "x", "y", "z")}


@case
def c_set_ui_language_enabled(w, tmp):
    db.set_ui_language_enabled("de", True)
    db.set_ui_language_enabled("missing", True)
    return db.ui_languages(enabled_only=True)


@case
def c_ensure_ui_strings(w, tmp):
    db.ensure_ui_strings({"greeting": {"en": "CHANGED"}, "new_key": {"en": "New", "de": "Neu", "xx": "skip"}}, "seed2")
    return {"en": db.ui_text("en"), "de": db.ui_text("de"), "rows": db.ui_translation_rows("de")}


@case
def c_ui_text(w, tmp):
    return {"en": db.ui_text("en"), "el": db.ui_text("el"), "de": db.ui_text("de"), "zz": db.ui_text("zz")}


@case
def c_ui_translation_rows(w, tmp):
    return {"de": db.ui_translation_rows("de"), "el": db.ui_translation_rows("el"), "en": db.ui_translation_rows("en")}


@case
def c_add_ui_translation(w, tmp):
    rid = db.add_ui_translation("greeting", "el", "Χαίρετε", "translator@example.com")
    return {"id": rid, "row": db.ui_translation(rid), "no_key": attempt(db.add_ui_translation, "nokey", "el", "x", "t"),
            "bad_status": attempt(db.add_ui_translation, "greeting", "el", "x", "t", status="weird")}


@case
def c_ui_translation(w, tmp):
    return {"pending": db.ui_translation(w["tr_pending"]), "missing": db.ui_translation(999)}


@case
def c_set_ui_translation_status(w, tmp):
    db.set_ui_translation_status(w["tr_pending"], "approved", "admin@example.com")
    return {"row": db.ui_translation(w["tr_pending"]), "de": db.ui_text("de"),
            "approved_is_final": attempt(db.set_ui_translation_status, w["tr_pending"], "pending", "x")}


# --- the tests ------------------------------------------------------------------------------------------------

def public_functions():
    return sorted(name for name, obj in vars(db).items()
                  if inspect.isfunction(obj) and obj.__module__ == "db" and not name.startswith("_"))


def test_every_public_db_function_is_characterised():
    missing = [n for n in public_functions() if n not in CASES and n not in NOT_CHARACTERISED]
    stale = [n for n in list(CASES) + list(NOT_CHARACTERISED) if n not in public_functions()]
    assert not missing, f"add a contract case for: {missing}"
    assert not stale, f"cases for functions db no longer has: {stale}"


@pytest.mark.parametrize("name", sorted(CASES))
def test_contract(name, world, tmp_path):
    if name in ("backup_to", "verify_backup") and os.environ.get("EVA_TEST_BACKEND", "sqlite") == "postgres":
        pytest.skip("the golden file is the SQLite backup; PostgreSQL dumps are in tests/test_ops_pg.py")
    result = normalise(CASES[name](world, str(tmp_path)), tmp=str(tmp_path))
    text = json.dumps({"function": name, "result": result}, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    path = GOLDEN / f"{name}.json"
    if UPDATE:
        GOLDEN.mkdir(exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return
    assert path.exists(), f"no golden file {path.name}: run with EVA_UPDATE_GOLDEN=1 and review it"
    assert text == path.read_text(encoding="utf-8")
