"""The 25 append-only triggers refuse the same statement with the same message on both backends (PostgreSQL prompt 4;
docs/postgres/DESIGN.md section 3).

Each case is one single-cause UPDATE or DELETE on a seeded row (DESIGN 3.4: Postgres fires several triggers in name
order, so no statement here can match two). The expected message is read from the SQLite schema itself, so the
SQLite triggers stay the reference. On Postgres the probes run as the owner (owner_conn): eva_app would be refused by
its grants before the trigger runs, which tests/test_pg_privileges.py covers.
"""
import sqlite3

import pytest

import db
from dbcore.errors import from_pg, from_sqlite
from dbcore.sql import to_pyformat
from tests.test_schema_parity import sqlite_model

SEED = [
    ("INSERT INTO content_categories (name) VALUES (?)", ("used",)),
    ("INSERT INTO content_categories (name) VALUES (?)", ("empty",)),
    ("INSERT INTO content_items (category_id, title) VALUES (1, ?)", ("used",)),
    ("INSERT INTO content_items (category_id, title) VALUES (1, ?)", ("empty",)),
    ("INSERT INTO content_revisions (item_id, body) VALUES (1, ?)", ("published",)),
    ("INSERT INTO content_revisions (item_id, body) VALUES (1, ?)", ("unpublished",)),
    ("INSERT INTO content_publications (actor, reason) VALUES (?, ?)", ("a@example.com", "used")),
    ("INSERT INTO content_publications (actor, reason) VALUES (?, ?)", ("a@example.com", "empty")),
    ("INSERT INTO content_publication_items (publication_id, revision_id) VALUES (1, 1)", ()),
    ("INSERT INTO conversations (title) VALUES (?)", ("synthetic",)),
    ("INSERT INTO conversation_scores (conversation_id, verdict, judge_model, rubric_hash, cost_usd) "
     "VALUES (1, ?, ?, ?, ?)", ("pass", "judge", "h", 0.5)),
    ("INSERT INTO lessons (text, status) VALUES (?, ?)", ("proposed lesson", "proposed")),
    ("INSERT INTO lessons (text, status) VALUES (?, ?)", ("approved lesson", "approved")),
    ("INSERT INTO lessons (text, status) VALUES (?, ?)", ("retired lesson", "retired")),
    ("INSERT INTO reviews (week, sample_reason, reviewer, tag) VALUES (?, ?, ?, ?)",
     ("2026-W50", "random", "r@example.com", "good")),
    ("INSERT INTO settings_revisions (name, actor, reason) VALUES (?, ?, ?)", ("X", "a@example.com", "test")),
    ("INSERT INTO takeover_events (conversation_id, actor, action) VALUES (1, ?, ?)", ("a@example.com", "pickup")),
    ("INSERT INTO ui_languages (code, label, name_en, created_by) VALUES (?, ?, ?, ?)",
     ("de", "Deutsch", "German", "a@example.com")),
    ("INSERT INTO ui_languages (code, label, name_en, created_by) VALUES (?, ?, ?, ?)",
     ("fr", "Français", "French", "a@example.com")),
    ("INSERT INTO error_events (severity, source, code) VALUES (?, ?, ?)", ("critical", "api", "probe")),
    ("INSERT INTO error_acks (error_id, actor) VALUES (1, ?)", ("a@example.com",)),
    ("INSERT INTO reply_templates (topic, language, title, body, created_by) VALUES (?, ?, ?, ?, ?)",
     ("general", "en", "probe", "probe text", "a@example.com")),
    ("INSERT INTO staff_users (email, created_by) VALUES (?, ?)", ("probe@example.com", "a@example.com")),
    ("INSERT INTO rbac_roles (name, tier, created_by) VALUES (?, ?, ?)", ("probe", "viewer", "a@example.com")),
    ("INSERT INTO rbac_templates (name, created_by) VALUES (?, ?)", ("probe", "a@example.com")),
    ("INSERT INTO rbac_groups (name, created_by) VALUES (?, ?)", ("probe", "a@example.com")),
    ("INSERT INTO rbac_events (actor, action, target_type, target_id) VALUES (?, ?, ?, ?)",
     ("a@example.com", "create", "role", "1")),
    ("INSERT INTO export_events (actor, datasets, format, window_start, window_end, row_counts) "
     "VALUES (?, ?, ?, ?, ?, ?)", ("a@example.com", "statistics", "csv", "2026-12-01 00:00:00", "2026-12-02 00:00:00", "{}")),
    ("INSERT INTO ui_strings (key) VALUES (?)", ("used",)),
    ("INSERT INTO ui_strings (key) VALUES (?)", ("unused",)),
    ("INSERT INTO ui_translations (key, lang, text, actor, status) VALUES (?, ?, ?, ?, ?)",
     ("used", "de", "Hallo", "a@example.com", "pending")),
    ("INSERT INTO ui_translations (key, lang, text, actor, status) VALUES (?, ?, ?, ?, ?)",
     ("used", "de", "Guten Tag", "a@example.com", "approved")),
]

PROBES = {
    "content_categories_no_delete": "DELETE FROM content_categories WHERE name = 'empty'",
    "content_items_no_delete": "DELETE FROM content_items WHERE title = 'empty'",
    "content_publication_items_no_delete": "DELETE FROM content_publication_items",
    "content_publication_items_no_update": "UPDATE content_publication_items SET revision_id = revision_id",
    "content_publications_no_delete": "DELETE FROM content_publications WHERE reason = 'empty'",
    "content_publications_no_update": "UPDATE content_publications SET reason = 'changed'",
    "content_revisions_no_delete": "DELETE FROM content_revisions WHERE body = 'unpublished'",
    "content_revisions_no_edit": "UPDATE content_revisions SET body = 'changed' WHERE body = 'published'",
    "scores_no_delete": "DELETE FROM conversation_scores",
    "scores_no_update": "UPDATE conversation_scores SET verdict = 'fail'",
    "error_acks_no_update": "UPDATE error_acks SET note = 'changed'",
    "reply_templates_no_delete": "DELETE FROM reply_templates",
    "reply_templates_fixed": "UPDATE reply_templates SET body = 'changed'",  # migration 34
    "staff_users_no_delete": "DELETE FROM staff_users",  # migration 37 (RBAC)
    "rbac_roles_no_delete": "DELETE FROM rbac_roles",
    "rbac_templates_no_delete": "DELETE FROM rbac_templates",
    "rbac_groups_no_delete": "DELETE FROM rbac_groups",
    "rbac_events_no_update": "UPDATE rbac_events SET action = 'changed'",
    "rbac_events_no_delete": "DELETE FROM rbac_events",
    "export_events_no_update": "UPDATE export_events SET actor = 'changed'",  # migration 39
    "export_events_no_delete": "DELETE FROM export_events",
    "error_events_no_update": "UPDATE error_events SET code = 'changed'",
    "lessons_case_locked": "UPDATE lessons SET linked_case_id = 'case-1' WHERE text = 'approved lesson'",
    "lessons_no_delete": "DELETE FROM lessons WHERE text = 'proposed lesson'",
    "lessons_no_edit": "UPDATE lessons SET owner = 'someone' WHERE text = 'proposed lesson'",
    "lessons_product_locked": "UPDATE lessons SET product = 'tracker' WHERE text = 'approved lesson'",  # migration 31
    "lessons_retired_final": "UPDATE lessons SET status = 'active' WHERE text = 'retired lesson'",
    "reviews_no_delete": "DELETE FROM reviews",
    "reviews_no_update": "UPDATE reviews SET reviewer = 'other@example.com'",
    "settings_revisions_no_delete": "DELETE FROM settings_revisions",
    "settings_revisions_no_update": "UPDATE settings_revisions SET reason = 'changed'",
    "takeover_no_delete": "DELETE FROM takeover_events",
    "takeover_no_update": "UPDATE takeover_events SET actor = 'other@example.com'",
    "ui_languages_no_delete": "DELETE FROM ui_languages WHERE code = 'fr'",
    "ui_strings_no_delete": "DELETE FROM ui_strings WHERE key = 'unused'",
    "ui_translations_approved_final": "UPDATE ui_translations SET reviewed_by = 'x@example.com' "
                                      "WHERE status = 'approved'",
    "ui_translations_no_delete": "DELETE FROM ui_translations WHERE status = 'pending'",
    "ui_translations_no_edit": "UPDATE ui_translations SET text = 'changed' WHERE status = 'pending'",
}


@pytest.fixture
def expected(sqlite_ref):
    return {name: t["message"] for name, t in sqlite_model(sqlite_ref)["triggers"].items()}


@pytest.mark.no_eva_db
def test_every_trigger_has_a_probe(expected):
    assert len(expected) == 38  # 25 + lessons_product_locked (migration 31) + the two error-log triggers (migration 32)
    #                             + the two reply_templates triggers (migration 34) + the six RBAC triggers (migration 37)
    #                             + the two export_events triggers (migration 39)
    assert sorted(PROBES) == sorted(expected)


def _sqlite_refusal(path, probe):
    conn = sqlite3.connect(path, isolation_level=None)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("BEGIN")
        for sql, params in SEED:
            conn.execute(sql, params)
        with pytest.raises(sqlite3.IntegrityError) as caught:
            conn.execute(probe)
        conn.execute("ROLLBACK")
    finally:
        conn.close()
    return from_sqlite(caught.value)


def _pg_refusal(conn, probe):
    import psycopg
    for sql, params in SEED:
        conn.execute(to_pyformat(sql), params)
    with pytest.raises(psycopg.Error) as caught:
        conn.execute(probe)
    assert caught.value.sqlstate == "23E01"  # DESIGN 3.2: a trigger refusal, not RESTRICT (23001) or unique (23505)
    return from_pg(caught.value)


@pytest.mark.no_eva_db
@pytest.mark.parametrize("backend_name", ["sqlite", "postgres"])
@pytest.mark.parametrize("trigger", sorted(PROBES))
def test_trigger_refuses_with_the_same_message(trigger, backend_name, expected, sqlite_ref, request):
    if backend_name == "sqlite":
        error = _sqlite_refusal(sqlite_ref, PROBES[trigger])
    else:
        error = _pg_refusal(request.getfixturevalue("owner_conn"), PROBES[trigger])
    assert isinstance(error, db.IntegrityError)
    assert str(error) == expected[trigger]


@pytest.mark.no_eva_db
def test_allowed_changes_still_pass(owner_conn):
    """The triggers refuse only what they name: the status moves db.py makes are not blocked."""
    for sql, params in SEED:
        owner_conn.execute(to_pyformat(sql), params)
    owner_conn.execute("UPDATE lessons SET linked_case_id = 'case-1' WHERE text = 'proposed lesson'")
    owner_conn.execute("UPDATE lessons SET status = 'active' WHERE text = 'approved lesson'")
    owner_conn.execute("UPDATE content_revisions SET status = 'in_review' WHERE body = 'published'")
    owner_conn.execute("UPDATE ui_translations SET status = 'under_review' WHERE status = 'pending'")
    owner_conn.execute("UPDATE conversation_scores SET conversation_id = NULL")  # what erasure's SET NULL does
