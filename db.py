"""The only module that touches SQLite. Parameterized queries only."""
import json
import os
import sqlite3
from contextlib import contextmanager

import config

# Append new migrations; never edit an old one. Each ends by setting its own user_version.
MIGRATIONS = [
    """
    BEGIN;
    CREATE TABLE IF NOT EXISTS customers (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        email TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS orders (
        id TEXT PRIMARY KEY,
        customer_id TEXT NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
        kind TEXT NOT NULL,
        status TEXT NOT NULL,
        updated TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS conversations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL DEFAULT '',
        verified_customer_id TEXT,
        outcome TEXT,
        ended_at TEXT,
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE TABLE IF NOT EXISTS messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
        content_json TEXT NOT NULL,
        hidden INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id, id);
    CREATE TABLE IF NOT EXISTS handoff_tickets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        reason TEXT NOT NULL,
        summary TEXT NOT NULL,
        urgency TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE TABLE IF NOT EXISTS ratings (
        conversation_id INTEGER PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
        value INTEGER NOT NULL CHECK (value IN (-1, 1)),
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    PRAGMA user_version = 1;
    COMMIT;
    """,
    """
    BEGIN;
    ALTER TABLE messages ADD COLUMN model TEXT;
    ALTER TABLE conversations ADD COLUMN lesson_ids TEXT NOT NULL DEFAULT '[]';
    ALTER TABLE ratings ADD COLUMN comment TEXT NOT NULL DEFAULT '';
    CREATE TABLE IF NOT EXISTS feedback (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        message_id INTEGER NOT NULL UNIQUE REFERENCES messages(id) ON DELETE CASCADE,
        conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        question TEXT NOT NULL,
        reply TEXT NOT NULL,
        model TEXT,
        value INTEGER NOT NULL CHECK (value IN (-1, 1)),
        comment TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'approved', 'dismissed')),
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    -- Lessons outlive the conversations they came from (retention purge, deletes).
    CREATE TABLE IF NOT EXISTS lessons (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        text TEXT NOT NULL,
        active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    PRAGMA user_version = 2;
    COMMIT;
    """,
    """
    BEGIN;
    DROP TABLE IF EXISTS orders;
    DROP TABLE IF EXISTS customers;
    ALTER TABLE handoff_tickets ADD COLUMN kind TEXT NOT NULL DEFAULT 'escalation';
    ALTER TABLE handoff_tickets ADD COLUMN request_type TEXT;
    ALTER TABLE handoff_tickets ADD COLUMN plate TEXT;
    ALTER TABLE handoff_tickets ADD COLUMN contact_name TEXT;
    ALTER TABLE handoff_tickets ADD COLUMN contact_phone TEXT;
    ALTER TABLE handoff_tickets ADD COLUMN preferred_contact_time TEXT;
    ALTER TABLE handoff_tickets ADD COLUMN language TEXT;
    PRAGMA user_version = 3;
    COMMIT;
    """,
    """
    BEGIN;
    -- Staff-managed knowledge. Nothing is hard-deleted: conversations freeze revision ids and
    -- must be able to rebuild their exact seed.
    CREATE TABLE IF NOT EXISTS content_categories (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL UNIQUE COLLATE NOCASE,
        position INTEGER NOT NULL DEFAULT 0,
        active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE TABLE IF NOT EXISTS content_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        category_id INTEGER NOT NULL REFERENCES content_categories(id) ON DELETE RESTRICT,
        title TEXT NOT NULL,
        position INTEGER NOT NULL DEFAULT 0,
        active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE TABLE IF NOT EXISTS content_revisions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        item_id INTEGER NOT NULL REFERENCES content_items(id) ON DELETE RESTRICT,
        body TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE INDEX IF NOT EXISTS idx_revisions_item ON content_revisions(item_id, id);
    ALTER TABLE conversations ADD COLUMN content_revision_ids TEXT NOT NULL DEFAULT '[]';
    ALTER TABLE conversations ADD COLUMN language TEXT NOT NULL DEFAULT 'el';
    PRAGMA user_version = 4;
    COMMIT;
    """,
]
TICKET_FIELDS = ("reason", "summary", "urgency", "request_type", "plate", "contact_name", "contact_phone",
                 "preferred_contact_time", "language")


@contextmanager
def connect(write=False):
    """A new short-lived connection per call (Streamlit runs scripts in threads)."""
    folder = os.path.dirname(config.DB_PATH)
    if folder:
        os.makedirs(folder, exist_ok=True)
    conn = sqlite3.connect(config.DB_PATH, timeout=5, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA journal_mode = WAL")
        if write:
            conn.execute("BEGIN IMMEDIATE")
        yield conn
        if write:
            conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def init_db():
    with connect() as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        for migration in MIGRATIONS[version:]:
            conn.executescript(migration)


# --- conversations -----------------------------------------------------------------------

def create_conversation(title="", lesson_ids=(), content_revision_ids=(), language="el"):
    with connect(write=True) as conn:
        return conn.execute(
            "INSERT INTO conversations (title, lesson_ids, content_revision_ids, language) VALUES (?, ?, ?, ?)",
            (title, json.dumps(list(lesson_ids)), json.dumps(list(content_revision_ids)), language),
        ).lastrowid


def get_conversation(conversation_id):
    with connect() as conn:
        row = conn.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
    if not row:
        return None
    return dict(row) | {"lesson_ids": json.loads(row["lesson_ids"]),
                        "content_revision_ids": json.loads(row["content_revision_ids"])}


def list_conversations(ids=None, limit=50):
    """Newest first. With `ids`, only those conversations (the customer's own, from this session)."""
    with connect() as conn:
        if ids is None:
            rows = conn.execute("SELECT * FROM conversations ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM conversations WHERE id IN (SELECT value FROM json_each(?)) ORDER BY id DESC LIMIT ?",
                (json.dumps(list(ids)), limit),
            ).fetchall()
    return [dict(r) for r in rows]


def set_conversation_language(conversation_id, language):
    with connect(write=True) as conn:
        conn.execute("UPDATE conversations SET language = ? WHERE id = ?", (language, conversation_id))


def delete_conversation(conversation_id):
    with connect(write=True) as conn:
        conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))


def append_messages(conversation_id, messages, hidden=False, model=None):
    """Store one turn atomically; returns the id of the last message. `messages` are API-shaped dicts.
    `model` is recorded on assistant rows."""
    last_id = None
    with connect(write=True) as conn:
        for m in messages:
            last_id = conn.execute(
                "INSERT INTO messages (conversation_id, role, content_json, hidden, model) VALUES (?, ?, ?, ?, ?)",
                (conversation_id, m["role"], json.dumps(m["content"]), int(hidden),
                 model if m["role"] == "assistant" else None),
            ).lastrowid
    return last_id


def load_messages(conversation_id):
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, role, content_json, hidden, model FROM messages WHERE conversation_id = ? ORDER BY id",
            (conversation_id,),
        ).fetchall()
    return [{"id": r["id"], "role": r["role"], "content": json.loads(r["content_json"]),
             "hidden": bool(r["hidden"]), "model": r["model"]} for r in rows]


def end_conversation(conversation_id, outcome):
    with connect(write=True) as conn:
        conn.execute(
            "UPDATE conversations SET outcome = ?, ended_at = datetime('now') WHERE id = ?",
            (outcome, conversation_id),
        )


def outcome_stats():
    with connect() as conn:
        rows = conn.execute(
            "SELECT COALESCE(outcome, 'open') AS outcome, COUNT(*) AS n FROM conversations GROUP BY 1"
        ).fetchall()
    return {r["outcome"]: r["n"] for r in rows}


def purge_older_than(days):
    with connect(write=True) as conn:
        return conn.execute(
            "DELETE FROM conversations WHERE created_at < datetime('now', ?)", (f"-{int(days)} days",)
        ).rowcount


# --- tickets and ratings -----------------------------------------------------------------

def create_ticket(conversation_id, kind, fields):
    """fields: any of TICKET_FIELDS (reason and summary default to ''). Returns the ticket id."""
    values = {k: None for k in TICKET_FIELDS} | {"reason": "", "summary": "", "urgency": "medium"}
    values |= {k: fields[k] for k in TICKET_FIELDS if k in fields}
    with connect(write=True) as conn:
        return conn.execute(
            "INSERT INTO handoff_tickets (conversation_id, kind, reason, summary, urgency, request_type, plate, "
            "contact_name, contact_phone, preferred_contact_time, language) VALUES (:conversation_id, :kind, "
            ":reason, :summary, :urgency, :request_type, :plate, :contact_name, :contact_phone, "
            ":preferred_contact_time, :language)",
            values | {"conversation_id": conversation_id, "kind": kind},
        ).lastrowid


def list_tickets(conversation_id=None):
    with connect() as conn:
        if conversation_id is None:
            rows = conn.execute("SELECT * FROM handoff_tickets ORDER BY id DESC").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM handoff_tickets WHERE conversation_id = ? ORDER BY id DESC", (conversation_id,)
            ).fetchall()
    return [dict(r) for r in rows]


def save_rating(conversation_id, value, comment=""):
    with connect(write=True) as conn:
        conn.execute(
            "INSERT INTO ratings (conversation_id, value, comment) VALUES (?, ?, ?) "
            "ON CONFLICT(conversation_id) DO UPDATE SET value = excluded.value, comment = excluded.comment, "
            "created_at = datetime('now')",
            (conversation_id, value, comment),
        )


def list_ratings(limit=50):
    with connect() as conn:
        rows = conn.execute("SELECT * FROM ratings ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


# --- reply feedback and lessons ------------------------------------------------------------

def save_feedback(message_id, conversation_id, question, reply, model, value, comment=""):
    """One rating per reply; rating again updates it and puts it back in the review queue."""
    with connect(write=True) as conn:
        conn.execute(
            "INSERT INTO feedback (message_id, conversation_id, question, reply, model, value, comment) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(message_id) DO UPDATE SET value = excluded.value, "
            "comment = excluded.comment, status = 'new', created_at = datetime('now')",
            (message_id, conversation_id, question, reply, model, value, comment),
        )


def list_feedback(status="new", limit=100):
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM feedback WHERE status = ? ORDER BY id DESC LIMIT ?", (status, limit)
        ).fetchall()
    return [dict(r) for r in rows]


def approve_feedback(feedback_id, lesson_text):
    """Staff turn a feedback item into a lesson that new conversations receive."""
    with connect(write=True) as conn:
        conn.execute("UPDATE feedback SET status = 'approved' WHERE id = ?", (feedback_id,))
        return conn.execute("INSERT INTO lessons (text) VALUES (?)", (lesson_text,)).lastrowid


def dismiss_feedback(feedback_id):
    with connect(write=True) as conn:
        conn.execute("UPDATE feedback SET status = 'dismissed' WHERE id = ?", (feedback_id,))


def active_lessons():
    with connect() as conn:
        rows = conn.execute("SELECT id, text FROM lessons WHERE active = 1 ORDER BY id").fetchall()
    return [dict(r) for r in rows]


def lessons_by_ids(ids):
    """Lesson texts frozen into a conversation, in the given order, whether still active or not."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, text FROM lessons WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(list(ids)),)
        ).fetchall()
    texts = {r["id"]: r["text"] for r in rows}
    return [texts[i] for i in ids if i in texts]


def retire_lesson(lesson_id):
    with connect(write=True) as conn:
        conn.execute("UPDATE lessons SET active = 0 WHERE id = ?", (lesson_id,))


def accuracy_stats():
    """Thumbs-up rate per model, from reply feedback."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT COALESCE(model, 'unknown') AS model, COUNT(*) AS ratings, "
            "SUM(value = 1) AS up FROM feedback GROUP BY 1 ORDER BY 1"
        ).fetchall()
    return [dict(r) | {"accuracy": r["up"] / r["ratings"]} for r in rows]


# --- staff-managed content (knowledge) -----------------------------------------------------

def list_categories(include_archived=True):
    with connect() as conn:
        rows = conn.execute(
            "SELECT c.*, (SELECT COUNT(*) FROM content_items i WHERE i.category_id = c.id AND i.active = 1) "
            "AS active_items FROM content_categories c WHERE c.active = 1 OR ? ORDER BY c.position, c.id",
            (int(include_archived),),
        ).fetchall()
    return [dict(r) for r in rows]


DUPLICATE_CATEGORY = "A category with that name already exists."


def create_category(name, position=None):
    try:
        with connect(write=True) as conn:
            if position is None:
                position = conn.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM content_categories").fetchone()[0]
            return conn.execute(
                "INSERT INTO content_categories (name, position) VALUES (?, ?)", (name, position)
            ).lastrowid
    except sqlite3.IntegrityError as exc:
        raise ValueError(DUPLICATE_CATEGORY) from exc


def update_category(category_id, name=None, position=None, active=None):
    """Archiving (active=False) is refused while the category still has active items."""
    with connect(write=True) as conn:
        if active is False and conn.execute(
                "SELECT 1 FROM content_items WHERE category_id = ? AND active = 1", (category_id,)).fetchone():
            raise ValueError("Archive or move the category's items first.")
        try:
            conn.execute(
                "UPDATE content_categories SET name = COALESCE(?, name), position = COALESCE(?, position), "
                "active = COALESCE(?, active) WHERE id = ?",
                (name, position, None if active is None else int(active), category_id),
            )
        except sqlite3.IntegrityError as exc:
            raise ValueError(DUPLICATE_CATEGORY) from exc


def list_items(category_id, include_archived=True):
    with connect() as conn:
        rows = conn.execute(
            "SELECT i.*, r.id AS revision_id, r.body, r.created_at AS updated_at FROM content_items i "
            "JOIN content_revisions r ON r.id = (SELECT MAX(id) FROM content_revisions WHERE item_id = i.id) "
            "WHERE i.category_id = ? AND (i.active = 1 OR ?) ORDER BY i.position, i.id",
            (category_id, int(include_archived)),
        ).fetchall()
    return [dict(r) for r in rows]


def create_item(category_id, title, body, position=None):
    """A new item and its first revision, in one transaction. Returns the item id."""
    with connect(write=True) as conn:
        return _insert_item(conn, category_id, title, body, position)


def _insert_item(conn, category_id, title, body, position=None):
    if position is None:
        position = conn.execute(
            "SELECT COALESCE(MAX(position), 0) + 1 FROM content_items WHERE category_id = ?", (category_id,)
        ).fetchone()[0]
    item_id = conn.execute(
        "INSERT INTO content_items (category_id, title, position) VALUES (?, ?, ?)", (category_id, title, position)
    ).lastrowid
    conn.execute("INSERT INTO content_revisions (item_id, body) VALUES (?, ?)", (item_id, body))
    return item_id


def update_item(item_id, title=None, position=None, active=None, category_id=None):
    with connect(write=True) as conn:
        conn.execute(
            "UPDATE content_items SET title = COALESCE(?, title), position = COALESCE(?, position), "
            "active = COALESCE(?, active), category_id = COALESCE(?, category_id) WHERE id = ?",
            (title, position, None if active is None else int(active), category_id, item_id),
        )


def add_revision(item_id, body):
    """Append a revision; returns its id, or None when the body is unchanged."""
    with connect(write=True) as conn:
        latest = conn.execute(
            "SELECT body FROM content_revisions WHERE item_id = ? ORDER BY id DESC LIMIT 1", (item_id,)
        ).fetchone()
        if latest and latest["body"] == body:
            return None
        return conn.execute(
            "INSERT INTO content_revisions (item_id, body) VALUES (?, ?)", (item_id, body)
        ).lastrowid


def list_revisions(item_id):
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM content_revisions WHERE item_id = ? ORDER BY id DESC", (item_id,)
        ).fetchall()
    return [dict(r) for r in rows]


def current_content():
    """The latest revision of every active item in an active category, in display order."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT r.id AS revision_id, c.name AS category, i.title, r.body FROM content_revisions r "
            "JOIN content_items i ON i.id = r.item_id JOIN content_categories c ON c.id = i.category_id "
            "WHERE r.id = (SELECT MAX(id) FROM content_revisions WHERE item_id = i.id) "
            "AND i.active = 1 AND c.active = 1 ORDER BY c.position, c.id, i.position, i.id"
        ).fetchall()
    return [dict(r) for r in rows]


def content_by_revision_ids(ids):
    """The content frozen into a conversation, in the given order, whether still current or not."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT r.id AS revision_id, c.name AS category, i.title, r.body FROM content_revisions r "
            "JOIN content_items i ON i.id = r.item_id JOIN content_categories c ON c.id = i.category_id "
            "WHERE r.id IN (SELECT value FROM json_each(?))", (json.dumps(list(ids)),)
        ).fetchall()
    by_id = {r["revision_id"]: dict(r) for r in rows}
    return [by_id[i] for i in ids if i in by_id]


def content_is_empty():
    with connect() as conn:
        return conn.execute("SELECT 1 FROM content_categories LIMIT 1").fetchone() is None


def import_content(categories):
    """categories: [(name, [(title, body), ...]), ...]. One transaction; used for the first-run defaults."""
    with connect(write=True) as conn:
        for position, (name, items) in enumerate(categories, start=1):
            category_id = conn.execute(
                "INSERT INTO content_categories (name, position) VALUES (?, ?)", (name, position)
            ).lastrowid
            for item_position, (title, body) in enumerate(items, start=1):
                _insert_item(conn, category_id, title, body, item_position)
