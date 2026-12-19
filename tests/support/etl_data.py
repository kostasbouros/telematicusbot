"""Synthetic SQLite databases for the ETL tests (PostgreSQL prompt 8). Nothing here reads data/eva.db.

build_edge_db(path) writes a SQLite file with every one of the 28 tables filled and the awkward values the ETL must
carry over unchanged: NULLs, Greek, emoji, right-to-left and combining text, a 5 MB message, ids near 2**62 and 2**63-1,
soft-deleted conversations that still exist, expired lessons, date-only review dates, millisecond timestamps, and an
AUTOINCREMENT counter that is ahead of the highest id because the last conversation was erased.

Raw SQL: INSERT_* below are the only statements. The public db.* API cannot choose an id, so the extreme ids go in
directly (the owner of the test database, as tests/support/raw.py does). All people and numbers are fake."""
import importlib.util
import os
import sys
from pathlib import Path

import config
import db
from tests.support import raw, synth

BIG_ID = 2 ** 62
MAX_ID = 2 ** 63 - 1
LARGE_BYTES = 5_000_000
GREEK = "Καλημέρα κόσμε! Ώρες λειτουργίας: ΩΡΕΣ ςΣσ 🔋 🚗"
MIXED = "RTL مرحبا بالعالم ‮ flipped ‬, combining é, CJK 日本語, emoji 👩‍👩‍👧‍👦, tab\tquote\"back\\slash 'single'"

INSERT_CONVERSATION = "INSERT INTO conversations (id, created_at) VALUES (?, ?)"
INSERT_MESSAGE = "INSERT INTO messages (id, conversation_id, role, content_json, created_at) VALUES (?, ?, ?, ?, ?)"
INSERT_USAGE = ("INSERT INTO usage_log (id, created_at, conversation_id, message_id, provider, model, purpose) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)")


def load_etl():
    """tools/sqlite_to_pg.py as a module. `import tools` finds the app's tools.py first, so load it by path."""
    if "sqlite_to_pg" not in sys.modules:
        path = Path(__file__).resolve().parents[2] / "tools" / "sqlite_to_pg.py"
        spec = importlib.util.spec_from_file_location("sqlite_to_pg", path)
        module = importlib.util.module_from_spec(spec)
        sys.modules["sqlite_to_pg"] = module
        spec.loader.exec_module(module)
    return sys.modules["sqlite_to_pg"]


def build_edge_db(path):
    """Builds the database at `path` (a new file) and returns the ids worth asserting on."""
    saved = (config.DATABASE_URL, config.DB_PATH, raw.OWNER_URL)
    config.DATABASE_URL, config.DB_PATH, raw.OWNER_URL = "", str(path), None
    try:
        db.init_db()
        ids = synth.small_world()
        ids.update(add_edge_cases())
        db.checkpoint()
    finally:
        config.DATABASE_URL, config.DB_PATH, raw.OWNER_URL = saved
    return ids


def user(text):
    return {"role": "user", "content": text}


def assistant(text):
    return {"role": "assistant", "content": [{"type": "text", "text": text}]}


def add_edge_cases():
    ids = {}
    ids["text_chat"] = db.create_conversation(GREEK + " " + MIXED, language="el", client_ip="203.0.113.99",
                                              user_agent=MIXED)
    ids["large_message"] = db.append_messages(ids["text_chat"], [user(MIXED), assistant("é" * (LARGE_BYTES // 2)),
                                                                  user(GREEK), assistant(GREEK)], model="m")
    ids["soft_deleted"] = db.create_conversation("kept after soft delete", language="en")
    db.append_messages(ids["soft_deleted"], [user("bye")])
    db.delete_conversation(ids["soft_deleted"])
    category = db.create_category("Edge ✓ " + GREEK)
    item = db.create_item(category, "Date only", "Body " + GREEK, actor=synth.EDITOR)
    revision = db.list_revisions(item)[0]["id"]
    db.move_revision(revision, "submit")
    db.approve_revision(revision, synth.REVIEWER, review_due="2090-06-01", expires_at="2091-01-01")
    ids["date_only_revision"] = revision
    ids["error_event"] = db.record_error("functional", "mail", "handoff_mail_failed", "SMTPException", conversation_id=BIG_ID)
    db.acknowledge_error(ids["error_event"], synth.EDITOR, "checked " + GREEK)  # error_events, then error_acks
    db.add_reply_template(synth.EDITOR, "general", "both", "Ευχαριστώ " + GREEK, "Reply text " + GREEK)  # reply_templates
    db.save_grid_layout(synth.EDITOR, "translations.lines", [{"colId": "key", "width": 180, "sort": "asc", "sortIndex": 0}])  # grid_layouts
    db.create_staff_session(synth.EDITOR, "e" * 64)  # staff_sessions
    add_rbac_rows()
    db.health_write()
    ids.update(add_extreme_ids())
    return ids


def add_rbac_rows():
    """One row in each RBAC table (migration 37): users, roles, ACL templates, groups, their links and the audit trail."""
    with raw.connect() as conn:
        conn.execute("INSERT INTO staff_users (email, display_name, created_by) VALUES (?, ?, ?)",
                     ("agent@example.com", "Πράκτορας " + GREEK, synth.EDITOR))
        conn.execute("INSERT INTO rbac_roles (name, tier, created_by) VALUES (?, ?, ?)", ("Support " + GREEK, "viewer", synth.EDITOR))
        conn.execute("INSERT INTO rbac_templates (name, created_by) VALUES (?, ?)", ("Read tickets", synth.EDITOR))
        conn.execute("INSERT INTO rbac_groups (name, created_by) VALUES (?, ?)", ("Night shift", synth.EDITOR))
        conn.execute("INSERT INTO rbac_template_perms (template_id, permission) VALUES (1, ?)", ("tickets:read",))
        conn.execute("INSERT INTO rbac_role_templates (role_id, template_id) VALUES (1, 1)")
        conn.execute("INSERT INTO rbac_user_roles (email, role_id) VALUES (?, 1)", ("agent@example.com",))
        conn.execute("INSERT INTO rbac_group_roles (group_id, role_id) VALUES (1, 1)")
        conn.execute("INSERT INTO rbac_group_members (group_id, email) VALUES (1, ?)", ("agent@example.com",))
        conn.execute("INSERT INTO rbac_events (actor, action, target_type, target_id) VALUES (?, ?, ?, ?)",
                     (synth.EDITOR, "create", "role", "1"))
        conn.execute("INSERT INTO export_events (actor, datasets, format, window_start, window_end, row_counts) "
                     "VALUES (?, ?, ?, ?, ?, ?)",
                     (synth.EDITOR, "statistics,feedback", "xlsx", "2026-12-01 00:00:00", "2026-12-02 00:00:00",
                      '{"Usage": 3}'))


def add_extreme_ids():
    """Explicit ids near the limits, then an erased conversation after them (counter ahead of the highest id)."""
    with raw.connect() as conn:
        conn.execute(INSERT_CONVERSATION, (BIG_ID, "2026-12-12 00:00:00"))
        conn.execute(INSERT_MESSAGE, (BIG_ID + 7, BIG_ID, "user", '"max id message"', "2026-12-12 00:00:01"))
    tail = db.create_conversation("erased tail")
    db.append_messages(tail, [user("gone")])
    db.erase_conversations([tail], actor="dpo@example.com")
    with raw.connect() as conn:  # last: nothing can be inserted after the highest possible id
        conn.execute(INSERT_USAGE, (MAX_ID, "2026-12-12 00:00:02.123", BIG_ID, BIG_ID + 7, "anthropic",
                                    "claude-haiku-5-5", "reply"))
    return {"big_conversation": BIG_ID, "big_message": BIG_ID + 7, "max_usage": MAX_ID, "erased_tail": tail}


def kill_worker(source, url, table, at_batch, batch):
    """A child process that runs the ETL and dies hard (no cleanup, no rollback call) inside `table` at batch `at_batch`.
    Module level, because Windows starts processes by importing the target."""
    sqlite_to_pg = load_etl()

    def hook(name, number, rows):
        if name == table and number == at_batch:
            os._exit(137)
    sqlite_to_pg.run(source, url, batch=batch, after_batch=hook, golden=False, log=lambda line: None)
