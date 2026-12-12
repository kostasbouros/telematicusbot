"""Roles and grants (PostgreSQL prompt 4; docs/postgres/DESIGN.md section 4).

eva_app may read and insert, update only the columns db.py writes, and delete only where db.py deletes. It can never
change the schema or rewrite history. eva_ro reads, but not customer text, contact data, staff sessions or rate
buckets. These run as the real roles against a clone of the migrated template.
"""
import ast
import re
from pathlib import Path

import pytest

import db
from dbcore.errors import from_pg

APPEND_ONLY = ["content_publications", "content_publication_items", "settings_revisions", "takeover_events",
               "reviews", "conversation_scores", "usage_log", "tool_audit", "erasure_log", "eval_runs",
               "budget_alerts", "handoff_tickets", "ui_strings", "messages", "feedback", "ratings", "lessons",
               "content_categories", "content_items", "content_revisions", "ui_languages", "ui_translations"]


def _connect(pg_eva, role):
    import psycopg
    server, name = pg_eva
    return psycopg.connect(server.conninfo(name, role), autocommit=True, options="-c search_path=eva")


def _refused(conn, sql, params=()):
    """The db.* error eva_app's statement raises (it must raise)."""
    import psycopg
    with pytest.raises(psycopg.Error) as caught:
        conn.execute(sql, params)
    return caught.value.sqlstate, from_pg(caught.value)


@pytest.fixture
def app(pg_eva):
    with _connect(pg_eva, "eva_app") as conn:
        yield conn


@pytest.fixture
def ro(pg_eva):
    with _connect(pg_eva, "eva_ro") as conn:
        yield conn


@pytest.mark.no_eva_db
@pytest.mark.parametrize("statement", ["DROP TABLE conversations", "ALTER TABLE conversations ADD COLUMN x text",
                                       "CREATE TABLE eva.x (id int)", "CREATE TABLE public.x (id int)",
                                       "TRUNCATE usage_log", "DROP FUNCTION eva_refuse()"])
def test_app_cannot_change_the_schema(app, statement):
    code, error = _refused(app, statement)
    assert code == "42501"
    assert isinstance(error, db.DBError) and not isinstance(error, (db.IntegrityError, db.OperationalError))
    assert str(error).startswith("permission denied")


@pytest.mark.no_eva_db
@pytest.mark.parametrize("table", APPEND_ONLY)
def test_app_cannot_delete_history(app, table):
    code, error = _refused(app, f"DELETE FROM {table}")  # noqa: S608 (a fixed table name from the list above)
    assert code == "42501"
    assert str(error) == f"permission denied: table {table}"


@pytest.mark.no_eva_db
@pytest.mark.parametrize("statement", ["UPDATE usage_log SET cost_usd = 0", "UPDATE tool_audit SET status = 'x'",
                                       "UPDATE erasure_log SET actor = 'x'", "UPDATE conversations SET title = 'x'",
                                       "UPDATE conversations SET verified_customer_id = 'x'",
                                       "UPDATE messages SET content_json = '[]'",
                                       "UPDATE handoff_tickets SET contact_phone = 'x'",
                                       "UPDATE schema_migrations SET checksum = 'x'"])
def test_app_cannot_rewrite(app, statement):
    code, error = _refused(app, statement)
    assert code == "42501" and str(error).startswith("permission denied")


@pytest.mark.no_eva_db
def test_app_writes_what_db_py_writes(app):
    """A few real write shapes, and the row lock section 7 needs (FOR UPDATE needs UPDATE on some column)."""
    cid = app.execute("INSERT INTO conversations (title) VALUES ('synthetic') RETURNING id").fetchone()[0]
    app.execute("UPDATE conversations SET deleted_at = eva_now_s() WHERE id = %s", (cid,))
    app.execute("INSERT INTO usage_log (conversation_id, provider, model, purpose) VALUES (%s, 'a', 'm', 'reply')",
                (cid,))
    with app.transaction():
        app.execute("SELECT id FROM conversations WHERE id = %s FOR UPDATE", (cid,))
        app.execute("SELECT pg_advisory_xact_lock(%s, %s)", (0x45564100, 2))
    app.execute("DELETE FROM conversations WHERE id = %s", (cid,))  # erasure: cascades and SET NULL as the owner
    assert app.execute("SELECT conversation_id FROM usage_log").fetchone()[0] is None


@pytest.mark.no_eva_db
def test_reporting_role(ro, app):
    app.execute("INSERT INTO conversations (title, client_ip) VALUES ('synthetic', '192.0.2.1')")
    assert ro.execute("SELECT COUNT(id) FROM conversations").fetchone()[0] == 1
    for statement in ["SELECT title FROM conversations", "SELECT client_ip FROM conversations",
                      "SELECT content_json FROM messages", "SELECT contact_phone FROM handoff_tickets",
                      "SELECT comment FROM ratings", "SELECT * FROM staff_activity", "SELECT * FROM rate_buckets",
                      "INSERT INTO lessons (text) VALUES ('x')", "UPDATE settings_values SET value = 'x'",
                      "DELETE FROM usage_log", "CREATE TABLE eva.x (id int)"]:
        code, error = _refused(ro, statement)
        assert code == "42501", statement
    assert ro.execute("SELECT COUNT(*) FROM usage_log").fetchone()[0] == 0


# --- every write db.py makes is granted (DESIGN 4.2) --------------------------------------------------------------

def _cols(text):
    return [c.strip() for c in text.split(",") if c.strip()]


def _set_columns(clause):
    return re.findall(r"(?:^|,)\s*(\w+)\s*=", clause)


def db_writes():
    """{(table, column or None, privilege)} read from every SQL string in db.py except db.MIGRATIONS (DDL run by the
    owner, so its backfills are not app writes). INSERT OR REPLACE also needs UPDATE of its non-key columns
    (prompt 5 turns it into ON CONFLICT DO UPDATE): returned apart, as (table, columns)."""
    found, replaces = set(), []
    source = (Path(__file__).resolve().parent.parent / "db.py").read_text(encoding="utf-8")
    def is_migrations(n):
        return isinstance(n, ast.Assign) and any(getattr(t, "id", None) == "MIGRATIONS" for t in n.targets)
    code = [n for n in ast.parse(source).body if not is_migrations(n)]
    for node in (sub for top in code for sub in ast.walk(top)):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
            continue
        sql = " ".join(node.value.split())
        for m in re.finditer(r"\bINSERT\s+(?:OR\s+(\w+)\s+)?INTO\s+(\w+)\s*\(([^)]*)\)", sql):
            found |= {(m[2], c, "INSERT") for c in _cols(m[3])}
            if (m[1] or "").upper() == "REPLACE":
                replaces.append((m[2], _cols(m[3])))
            upsert = re.search(r"ON CONFLICT\s*\([^)]*\)\s*DO UPDATE SET\s+(.+?)(?=\bWHERE\b|$)", sql[m.end():])
            if upsert:
                found |= {(m[2], c, "UPDATE") for c in _set_columns(upsert[1])}
        for m in re.finditer(r"\bUPDATE\s+(\w+)\s+SET\s+(.+?)(?=\bWHERE\b|$)", sql):
            found |= {(m[1], c, "UPDATE") for c in _set_columns(m[2])}
        for m in re.finditer(r"\bDELETE\s+FROM\s+(\w+)", sql):
            found.add((m[1], None, "DELETE"))
    return found, replaces


@pytest.mark.no_eva_db
def test_db_write_parser_sees_the_known_shapes():
    found, replaces = db_writes()
    assert ("conversations", "deleted_at", "UPDATE") in found
    assert ("rate_buckets", "tokens", "UPDATE") in found  # from ON CONFLICT DO UPDATE SET
    assert ("conversations", None, "DELETE") in found
    assert ("usage_log", "cost_usd", "INSERT") in found
    assert ("eval_cache", "result", "UPDATE") in found  # 5b: put_eval_result is an ON CONFLICT upsert now
    assert replaces == []  # no INSERT OR REPLACE left in db.py


@pytest.mark.no_eva_db
def test_every_db_write_is_granted(app):
    found, replaces = db_writes()
    granted = {(t, c, p) for t, c, p in app.execute(
        "SELECT table_name, column_name, privilege_type FROM information_schema.column_privileges "
        "WHERE grantee = 'eva_app' AND table_schema = 'eva'")}
    granted |= {(t, None, p) for t, p in app.execute(
        "SELECT table_name, privilege_type FROM information_schema.table_privileges "
        "WHERE grantee = 'eva_app' AND table_schema = 'eva'")}
    for table, cols in replaces:
        keys = {r[0] for r in app.execute(
            "SELECT a.attname FROM pg_index i JOIN pg_attribute a ON a.attrelid = i.indrelid "
            "AND a.attnum = ANY(i.indkey) WHERE i.indrelid = ('eva.' || %s)::regclass AND i.indisprimary", (table,))}
        found |= {(table, c, "UPDATE") for c in cols if c not in keys}
    missing = sorted(found - granted, key=str)
    assert not missing, f"db.py writes these but eva_app has no grant (add it in a new migration): {missing}"
