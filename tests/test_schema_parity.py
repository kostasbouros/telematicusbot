"""Schema parity (PostgreSQL prompt 2): a fresh SQLite database and a fresh Postgres one must have the same tables,
columns, nullability, defaults, uniques, foreign keys, indexes and triggers, except for the differences listed in
ALLOWED_DIFFERENCES (docs/postgres/DESIGN.md appendix C), each with its reason.

Both databases are read into one model (sqlite_model / pg_model) and compared by diff(). Until prompt 4 builds the
Postgres schema, the Postgres comparisons skip with "postgres schema not built"; they are never xfail. The SQLite
side runs now and is checked against the counts in docs/postgres/INVENTORY.md, and the diff and rule machinery is
tested on small models, so prompt 4 starts from a working comparison.
"""
import re
import sqlite3

import pytest

import config
import db
from tests.support import pg

# --- the model ---------------------------------------------------------------------------------------------------
# {"tables": {table: {"columns": {col: {"type", "notnull", "default", "pk"}}, "uniques": {(cols)},
#                     "fks": {(cols, ref_table, ref_cols, on_delete)}, "indexes": {name: (cols, unique, partial)}}},
#  "triggers": {name: {"table", "timing", "event", "columns", "condition", "message"}}}

_TRIGGER = re.compile(
    r"CREATE\s+TRIGGER\s+(?:IF\s+NOT\s+EXISTS\s+)?(?P<name>[\w.]+)\s+(?P<timing>BEFORE|AFTER|INSTEAD\s+OF)\s+"
    r"(?P<event>INSERT|UPDATE|DELETE)(?:\s+OF\s+(?P<columns>.+?))?\s+ON\s+(?P<table>[\w.]+)"
    r"(?:\s+FOR\s+EACH\s+ROW)?(?:\s+WHEN\s+(?P<condition>.+?))?\s+"
    r"(?:BEGIN\s+SELECT\s+RAISE\s*\(\s*ABORT\s*,\s*|EXECUTE\s+(?:FUNCTION|PROCEDURE)\s+[\w.]+\s*\(\s*)"
    r"'(?P<message>(?:[^']|'')*)'", re.IGNORECASE | re.DOTALL)


def _condition(text):
    """Trigger WHEN conditions in one spelling: SQLite 'IS NOT' and Postgres 'IS DISTINCT FROM' mean the same here;
    so do '!=' and '<>'. pg_get_triggerdef adds '::text' to literals, which changes nothing on a text column."""
    if not text:
        return None
    text = re.sub(r"\s+", " ", text).strip().lower()
    while text.startswith("(") and text.endswith(")"):
        text = text[1:-1].strip()
    text = re.sub(r"\bis distinct from\b", "is not", text)
    text = re.sub(r"('(?:[^']|'')*')::text\b", r"\1", text).replace("!=", "<>")
    return re.sub(r"[()]", "", text)


def parse_trigger(sql):
    match = _TRIGGER.search(sql)
    assert match, f"unparsed trigger: {sql[:120]}"
    columns = match["columns"]
    return {"table": match["table"].split(".")[-1].lower(), "timing": match["timing"].upper(),
            "event": match["event"].upper(),
            "columns": tuple(sorted(c.strip().lower() for c in columns.split(","))) if columns else (),
            "condition": _condition(match["condition"]), "message": match["message"].replace("''", "'")}, \
        match["name"].split(".")[-1]


def _sqlite_default(value):
    if value is None:
        return None
    text = value.strip()
    if re.search(r"\b(?:datetime|strftime)\s*\(.*'now'", text, re.IGNORECASE | re.DOTALL):  # not 'knowledge'
        return "now:ms" if "%f" in text else "now:s"
    return text.strip("()")


def sqlite_model(path):
    conn = sqlite3.connect(path)
    try:
        tables = {}
        names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
        for table in names:
            columns = {r[1]: {"type": (r[2] or "").lower(), "notnull": bool(r[3] or r[5]),
                              "default": _sqlite_default(r[4]), "pk": bool(r[5])}
                       for r in conn.execute("SELECT * FROM pragma_table_info(?)", (table,))}
            pk_cols = {c for c, info in columns.items() if info["pk"]}
            uniques, indexes = set(), {}
            for _, name, unique, origin, partial in conn.execute("SELECT * FROM pragma_index_list(?)", (table,)):
                cols = tuple(r[2] or "<expr>" for r in conn.execute("SELECT * FROM pragma_index_info(?)", (name,)))
                if origin == "pk" or set(cols) == pk_cols and unique and origin != "c":
                    continue
                if unique:
                    uniques.add(cols)
                if origin == "c":
                    indexes[name] = (cols, bool(unique), bool(partial))
            fks = {}
            for fk_id, _, ref, frm, to, _, on_delete, _ in conn.execute(
                    "SELECT * FROM pragma_foreign_key_list(?)", (table,)):
                fks.setdefault(fk_id, [ref, [], [], on_delete.upper()])
                fks[fk_id][1].append(frm)
                fks[fk_id][2].append(to or "id")
            tables[table] = {"columns": columns, "uniques": uniques, "indexes": indexes,
                             "fks": {(tuple(f), ref, tuple(t), od) for ref, f, t, od in fks.values()}}
        triggers = {}
        for (sql,) in conn.execute("SELECT sql FROM sqlite_master WHERE type = 'trigger'"):
            info, name = parse_trigger(sql)
            triggers[name] = info
        return {"tables": tables, "triggers": triggers}
    finally:
        conn.close()


_PG_DELETE_RULES = {"a": "NO ACTION", "r": "RESTRICT", "c": "CASCADE", "n": "SET NULL", "d": "SET DEFAULT"}


def _pg_default(value, identity):
    if identity:
        return "identity"
    if value is None:
        return None
    text = value.strip()
    if "eva_now_ms" in text:
        return "now:ms"
    if "eva_now_s" in text or "now()" in text.lower():
        return "now:s"
    return re.sub(r"::[\w ]+$", "", text)


def pg_model(conninfo, schema="eva"):
    """The same model from pg_catalog / information_schema, for the tables in `schema`."""
    import psycopg
    with psycopg.connect(conninfo, autocommit=True) as conn:
        q = lambda sql, *args: conn.execute(sql, args).fetchall()  # noqa: E731
        tables = {}
        for (table,) in q("SELECT table_name FROM information_schema.tables WHERE table_schema = %s "
                          "AND table_type = 'BASE TABLE' ORDER BY table_name", schema):
            pk_cols = {r[0] for r in q(
                "SELECT a.attname FROM pg_index i JOIN pg_attribute a ON a.attrelid = i.indrelid "
                "AND a.attnum = ANY(i.indkey) WHERE i.indrelid = (quote_ident(%s) || '.' || quote_ident(%s))::regclass "
                "AND i.indisprimary", schema, table)}
            columns = {name: {"type": data_type, "notnull": nullable == "NO", "pk": name in pk_cols,
                              "default": _pg_default(default, identity == "YES")}
                       for name, data_type, nullable, default, identity in q(
                           "SELECT column_name, data_type, is_nullable, column_default, is_identity "
                           "FROM information_schema.columns WHERE table_schema = %s AND table_name = %s",
                           schema, table)}
            uniques, indexes = set(), {}
            for name, unique, primary, partial, constraint, cols in q(
                    "SELECT c.relname, i.indisunique, i.indisprimary, i.indpred IS NOT NULL, "
                    "EXISTS (SELECT 1 FROM pg_constraint k WHERE k.conindid = i.indexrelid), "
                    "ARRAY(SELECT COALESCE(a.attname, '<expr>') FROM unnest(i.indkey) WITH ORDINALITY AS k(n, o) "
                    "      LEFT JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = k.n ORDER BY k.o) "
                    "FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
                    "WHERE i.indrelid = (quote_ident(%s) || '.' || quote_ident(%s))::regclass", schema, table):
                if primary:
                    continue
                if unique:
                    uniques.add(tuple(cols))
                if not constraint:
                    indexes[name] = (tuple(cols), unique, partial)
            fks = {(tuple(f), ref, tuple(t), _PG_DELETE_RULES[rule]) for f, ref, t, rule in q(
                "SELECT ARRAY(SELECT a.attname FROM unnest(k.conkey) WITH ORDINALITY AS u(n, o) JOIN pg_attribute a "
                "       ON a.attrelid = k.conrelid AND a.attnum = u.n ORDER BY u.o), "
                "       r.relname, "
                "       ARRAY(SELECT a.attname FROM unnest(k.confkey) WITH ORDINALITY AS u(n, o) JOIN pg_attribute a "
                "       ON a.attrelid = k.confrelid AND a.attnum = u.n ORDER BY u.o), k.confdeltype "
                "FROM pg_constraint k JOIN pg_class r ON r.oid = k.confrelid "
                "WHERE k.contype = 'f' AND k.conrelid = (quote_ident(%s) || '.' || quote_ident(%s))::regclass",
                schema, table)}
            tables[table] = {"columns": columns, "uniques": uniques, "indexes": indexes, "fks": fks}
        triggers = {}
        for (definition,) in q("SELECT pg_get_triggerdef(t.oid) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
                               "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = %s "
                               "AND NOT t.tgisinternal", schema):
            info, name = parse_trigger(definition)
            triggers[name] = info
        return {"tables": tables, "triggers": triggers}


# --- the comparison ----------------------------------------------------------------------------------------------

def diff(sqlite, postgres):
    """Every difference as a dict: kind, table, name (column / index / trigger / constraint), sqlite, pg."""
    out = []

    def add(kind, table, name, a, b):
        out.append({"kind": kind, "table": table, "name": name, "sqlite": a, "pg": b})

    for table in sorted(set(sqlite["tables"]) | set(postgres["tables"])):
        a, b = sqlite["tables"].get(table), postgres["tables"].get(table)
        if a is None or b is None:
            add("table", table, None, a is not None, b is not None)
            continue
        for col in sorted(set(a["columns"]) | set(b["columns"])):
            ca, cb = a["columns"].get(col), b["columns"].get(col)
            if ca is None or cb is None:
                add("column", table, col, ca is not None, cb is not None)
                continue
            for field in ("type", "notnull", "default", "pk"):
                if ca[field] != cb[field]:
                    add("column." + field, table, col, ca[field], cb[field])
        for cols in sorted(a["uniques"] ^ b["uniques"]):
            add("unique", table, cols, cols in a["uniques"], cols in b["uniques"])
        for fk in sorted(a["fks"] ^ b["fks"]):
            add("fk", table, fk, fk in a["fks"], fk in b["fks"])
        for name in sorted(set(a["indexes"]) | set(b["indexes"])):
            if a["indexes"].get(name) != b["indexes"].get(name):
                add("index", table, name, a["indexes"].get(name), b["indexes"].get(name))
    for name in sorted(set(sqlite["triggers"]) | set(postgres["triggers"])):
        ta, tb = sqlite["triggers"].get(name), postgres["triggers"].get(name)
        if ta != tb:
            add("trigger", ta["table"] if ta else tb["table"], name, ta, tb)
    return out


def _rule(rule_id, reason, **match):
    """A difference the design accepts. Each match value is a literal or a predicate on the diff's field."""
    def matches(d):
        return all(v(d[k]) if callable(v) else d[k] == v for k, v in match.items())
    return {"id": rule_id, "reason": reason, "matches": matches}


_TIMESTAMPTZ = "timestamp with time zone"
# Reviewed and approved by the owner on 2026-12-11 (PostgreSQL prompt 4): every rule is used by the real diff.
ALLOWED_DIFFERENCES = [
    _rule("version-tracking", "DESIGN 5.4: Postgres records versions in schema_migrations, SQLite in user_version",
          kind="table", table="schema_migrations", sqlite=False, pg=True),
    _rule("sqlite-internal", "AUTOINCREMENT bookkeeping table, SQLite only",
          kind="table", table="sqlite_sequence", sqlite=True, pg=False),
    _rule("identity-ids", "DESIGN 2.2: INTEGER PRIMARY KEY AUTOINCREMENT becomes bigint GENERATED ALWAYS AS IDENTITY",
          kind="column.default", sqlite=None, pg="identity"),
    _rule("bigint", "DESIGN 2.4: id-like and FK integer columns are bigint",
          kind="column.type", sqlite="integer", pg="bigint"),
    _rule("timestamptz", "DESIGN 2.3 (D2): TEXT timestamps become timestamptz(0)/(3); defaults compare by precision",
          kind="column.type", sqlite="text", pg=_TIMESTAMPTZ),
    _rule("boolean-flags", "DESIGN 2.4: the 0/1 flag columns are boolean",
          kind="column.type", sqlite="integer", pg="boolean"),
    _rule("boolean-defaults", "DESIGN 2.4: a flag's default 0/1 is false/true",
          kind="column.default", sqlite=lambda v: v in ("0", "1"), pg=lambda v: v in ("false", "true")),
    _rule("double-precision", "DESIGN 2.4: REAL is double precision",
          kind="column.type", sqlite="real", pg="double precision"),
    _rule("category-name-unique", "DESIGN 2.7 (C1): COLLATE NOCASE uniqueness becomes a unique expression index",
          table="content_categories", kind=lambda k: k in ("unique", "index"),
          name=lambda n: n in (("name",), ("<expr>",), "content_categories_name_key")),
    _rule("ui-languages-seq", "DESIGN 2.6: ui_languages.seq replaces SQLite's rowid order",
          table="ui_languages", kind=lambda k: k in ("column", "unique", "index"),
          name=lambda n: n == "seq" or n == ("seq",) or (isinstance(n, str) and "seq" in n)),
    _rule("reviews-supersedes-unique", "DESIGN 7.1 row 19: one superseding review per review",
          kind=lambda k: k in ("index", "unique"), table="reviews",
          name=lambda n: n in ("idx_reviews_supersedes", ("supersedes",))),
    _rule("new-fk-indexes", "DESIGN 2.6: indexes Postgres needs for the FK lookups SQLite scanned",
          kind="index", name=lambda n: n in ("idx_tickets_conversation", "idx_feedback_conversation"), sqlite=None),
    _rule("perf-indexes", "prompt 9 (docs/postgres/PERF.md): Postgres-only indexes justified by EXPLAIN plans, migration 29",
          kind="index", sqlite=None,
          name=lambda n: n in ("idx_usage_message", "idx_messages_created", "idx_messages_unreviewed_flags",
                               "idx_conversations_open_handoff", "idx_conversations_created")),
]
# Appendix C rows that need no rule, because the model does not compare them.
NOT_COMPARED = {
    "trigger bodies": "triggers compare by name, timing, event, columns, condition and message (parse_trigger)",
    "health_check CHECK text": "CHECK constraints are not in the model; the behaviour is in the golden contract",
    "storage parameters": "autovacuum settings are not schema shape",
    "privileges": "tested by the privilege tests of prompt 4, not by parity",
}


def unexplained(differences):
    return [d for d in differences if not any(rule["matches"](d) for rule in ALLOWED_DIFFERENCES)]


def unused_rules(differences):
    return [rule["id"] for rule in ALLOWED_DIFFERENCES if not any(rule["matches"](d) for d in differences)]


# --- tests: SQLite side and machinery (run now) -------------------------------------------------------------------

@pytest.mark.no_eva_db
def test_sqlite_model_matches_inventory(sqlite_ref):
    """docs/postgres/INVENTORY.md section 2: 28 tables, 25 triggers, 17 named indexes and 10 automatic ones, plus migration 30's api_idempotency (API prompt 4): 29, 18, 11; plus migration 31 (product MVP): trigger
    lessons_product_locked and index idx_conversations_continued_from: 29 tables, 26 triggers, 19 named indexes; plus
    migration 32 (error log): error_events, error_acks, two triggers, idx_error_events_created and one automatic
    index (error_acks.error_id UNIQUE): 31 tables, 28 triggers, 20 named indexes, 12 automatic; plus migration 34
    (reply_templates, two triggers, idx_reply_templates_topic): 32 tables, 30 triggers, 21 named indexes, 12 automatic; plus migration 35
    (grid_layouts, no trigger, one automatic index for its primary key): 33 tables, 30 triggers, 21 named indexes, 13 automatic; plus migration 36
    (staff_sessions, no trigger, one automatic index for its primary key): 34 tables, 30 triggers, 21 named indexes, 14 automatic; plus migration 37
    (RBAC: 10 tables, 6 triggers, no named index, 9 automatic: the staff_users key, three unique names and five composite keys): 44 tables, 36 triggers, 21 named indexes, 23 automatic; plus migration 39
    (export_events, two append-only triggers, no index): 45 tables, 38 triggers, 21 named indexes, 23 automatic."""
    model = sqlite_model(sqlite_ref)
    tables = {t for t in model["tables"] if not t.startswith("sqlite_")}
    assert len(tables) == 45
    assert len(model["triggers"]) == 38
    assert sum(len(t["indexes"]) for t in model["tables"].values()) == 21
    conn = sqlite3.connect(sqlite_ref)
    try:
        auto = conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type = 'index' AND sql IS NULL").fetchone()[0]
    finally:
        conn.close()
    assert auto == 23
    assert all(t["message"] for t in model["triggers"].values())


@pytest.mark.no_eva_db
def test_sqlite_model_has_no_difference_with_itself(sqlite_ref):
    model = sqlite_model(sqlite_ref)
    assert diff(model, model) == []


@pytest.mark.no_eva_db
def test_trigger_parser_reads_both_dialects():
    sqlite_sql = ("CREATE TRIGGER IF NOT EXISTS reviews_no_update BEFORE UPDATE OF tag, id ON reviews "
                  "WHEN OLD.tag IS NOT NEW.tag BEGIN SELECT RAISE(ABORT, 'reviews are append-only'); END")
    pg_sql = ("CREATE TRIGGER reviews_no_update BEFORE UPDATE OF id, tag ON eva.reviews FOR EACH ROW "
              "WHEN ((old.tag IS DISTINCT FROM new.tag)) EXECUTE FUNCTION eva.eva_refuse('reviews are append-only')")
    assert parse_trigger(sqlite_sql) == parse_trigger(pg_sql)
    sqlite_sql = ("CREATE TRIGGER lessons_case_locked BEFORE UPDATE OF linked_case_id ON lessons "
                  "WHEN OLD.status != 'proposed' BEGIN SELECT RAISE(ABORT, 'fixed'); END")
    pg_sql = ("CREATE TRIGGER lessons_case_locked BEFORE UPDATE OF linked_case_id ON eva.lessons FOR EACH ROW "
              "WHEN ((old.status <> 'proposed'::text)) EXECUTE FUNCTION eva.eva_refuse('fixed')")
    assert parse_trigger(sqlite_sql) == parse_trigger(pg_sql)
    assert _condition("old.status = 'approved'::text") != _condition("old.status = 'retired'")


def _toy(**overrides):
    columns = {"id": {"type": "integer", "notnull": True, "default": None, "pk": True},
               "created_at": {"type": "text", "notnull": True, "default": "now:s", "pk": False},
               "active": {"type": "integer", "notnull": True, "default": "1", "pk": False}}
    table = {"columns": columns, "uniques": set(), "fks": set(), "indexes": {}}
    model = {"tables": {"lessons": table}, "triggers": {}}
    for key, value in overrides.items():
        model["tables"]["lessons"]["columns"][key] = value
    return model


@pytest.mark.no_eva_db
def test_allowed_rules_explain_the_planned_type_changes_and_nothing_else():
    sqlite = _toy()
    postgres = _toy(id={"type": "bigint", "notnull": True, "default": "identity", "pk": True},
                    created_at={"type": _TIMESTAMPTZ, "notnull": True, "default": "now:s", "pk": False},
                    active={"type": "boolean", "notnull": True, "default": "true", "pk": False})
    assert len(diff(sqlite, postgres)) == 5  # id type and default, created_at type, active type and default
    assert unexplained(diff(sqlite, postgres)) == []
    wrong_precision = _toy(created_at={"type": _TIMESTAMPTZ, "notnull": True, "default": "now:ms", "pk": False})
    assert [d["kind"] for d in unexplained(diff(sqlite, wrong_precision))] == ["column.default"]
    nullable = _toy(active={"type": "integer", "notnull": False, "default": "1", "pk": False})
    assert [d["kind"] for d in unexplained(diff(sqlite, nullable))] == ["column.notnull"]


# --- tests: Postgres side (postgres runs) ------------------------------------------------------------------------

@pytest.fixture
def pg_eva_model(pg_eva):
    server, name = pg_eva
    return pg_model(server.conninfo(name, "eva_migrator"))


@pytest.mark.no_eva_db
def test_parity(pg_eva_model, sqlite_ref):
    differences = diff(sqlite_model(sqlite_ref), pg_eva_model)
    assert unexplained(differences) == []


@pytest.mark.no_eva_db
def test_no_stale_allowed_differences(pg_eva_model, sqlite_ref):
    assert unused_rules(diff(sqlite_model(sqlite_ref), pg_eva_model)) == []


# --- the Postgres introspection itself, on a probe database (postgres runs, from prompt 2) -------------------------

_PROBE_PG = """
CREATE FUNCTION probe_refuse() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION '%', TG_ARGV[0] USING ERRCODE = '23E01'; END $$;
CREATE TABLE parent (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, name text NOT NULL UNIQUE,
    created_at timestamptz(0) NOT NULL DEFAULT now());
CREATE TABLE child (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    parent_id bigint NOT NULL REFERENCES parent (id) ON DELETE CASCADE, flag boolean NOT NULL DEFAULT false,
    note text);
CREATE INDEX idx_child_parent ON child (parent_id) WHERE note IS NOT NULL;
CREATE TRIGGER child_no_edit BEFORE UPDATE OF note ON child FOR EACH ROW
    WHEN (old.note IS DISTINCT FROM new.note) EXECUTE FUNCTION probe_refuse('children are append-only');
"""
_PROBE_SQLITE = """
CREATE TABLE parent (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL DEFAULT (datetime('now')));
CREATE TABLE child (id INTEGER PRIMARY KEY AUTOINCREMENT,
    parent_id INTEGER NOT NULL REFERENCES parent (id) ON DELETE CASCADE, flag INTEGER NOT NULL DEFAULT 0, note TEXT);
CREATE INDEX idx_child_parent ON child (parent_id) WHERE note IS NOT NULL;
CREATE TRIGGER child_no_edit BEFORE UPDATE OF note ON child WHEN OLD.note IS NOT NEW.note
    BEGIN SELECT RAISE(ABORT, 'children are append-only'); END;
"""


@pytest.mark.no_eva_db
def test_pg_introspection_on_a_probe(pg_server, tmp_path):
    """Builds the same small schema in both dialects: the only differences are ones the rules explain."""
    import psycopg
    name = pg_server.prefix + "probe_schema"
    pg_server.create_database(name)
    try:
        with psycopg.connect(pg_server.conninfo(name, "eva_migrator"), autocommit=True) as conn:
            conn.execute("CREATE SCHEMA probe")
            conn.execute("SET search_path TO probe")
            conn.execute(_PROBE_PG)
        postgres = pg_model(pg_server.conninfo(name, "eva_migrator"), schema="probe")
    finally:
        pg_server.drop(name)
    path = tmp_path / "probe.db"
    conn = sqlite3.connect(path)
    conn.executescript(_PROBE_SQLITE)
    conn.close()
    sqlite = sqlite_model(str(path))
    assert postgres["tables"]["child"]["fks"] == {(("parent_id",), "parent", ("id",), "CASCADE")}
    assert postgres["tables"]["child"]["indexes"] == {"idx_child_parent": (("parent_id",), False, True)}
    assert postgres["tables"]["parent"]["uniques"] == {("name",)}
    assert postgres["triggers"] == sqlite["triggers"]
    kinds = sorted((d["kind"], d["table"], d["name"]) for d in unexplained(diff(sqlite, postgres)))
    assert kinds == []


# --- text order and the category name key (DESIGN 2.7, 2.8) ------------------------------------------------------

_WORDS = ["Ώρες", "ώρες", "Ωρες", "apple", "Apple", "_x", "Zeta", "ζήτα", "Ζήτα", "a_b", "aB", "ά", "α"]


@pytest.mark.no_eva_db
def test_text_order_sqlite_is_byte_order():
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("CREATE TABLE t (x TEXT)")
        conn.executemany("INSERT INTO t VALUES (?)", [(w,) for w in _WORDS])
        got = [r[0] for r in conn.execute("SELECT x FROM t ORDER BY x")]
    finally:
        conn.close()
    assert got == sorted(_WORDS, key=str.encode)


@pytest.mark.no_eva_db
def test_text_order(owner_conn):
    """The MatiX database's C collation sorts text like SQLite BINARY and Python byte order, Greek included."""
    owner_conn.execute("CREATE TEMP TABLE t (x text)")
    with owner_conn.cursor() as cur:
        cur.executemany("INSERT INTO t VALUES (%s)", [(w,) for w in _WORDS])
    got = [r[0] for r in owner_conn.execute("SELECT x FROM t ORDER BY x")]
    assert got == sorted(_WORDS, key=str.encode)
    assert "|".join(got) == "Apple|Zeta|_x|aB|a_b|apple|Ώρες|Ζήτα|Ωρες|ά|α|ζήτα|ώρες"  # measured 2026-12-11


category_key = db._category_key  # C1's Python side (prompt 5b): must fold as content_categories_name_key does


@pytest.mark.no_eva_db
def test_category_key_matches_sql(owner_conn):
    words = ["Ώρες λειτουργίας", "ΏΡΕΣ ΛΕΙΤΟΥΡΓΊΑΣ", "ΣΟΦΟΣ", "σοφός", "Σίσυφος", "HOURS", "hours", "Straße",
             "STRASSE", "Ärger", "ÄRGER", "Ωρες", "Ώρες", "ΆΆ", "Ǆemal", "ß"]
    sql = "SELECT replace(lower(%s COLLATE \"und-x-icu\"), 'ς', 'σ')"
    for word in words:
        assert owner_conn.execute(sql, (word,)).fetchone()[0] == category_key(word), word
    assert category_key("Ώρες λειτουργίας") == category_key("ΏΡΕΣ ΛΕΙΤΟΥΡΓΊΑΣ")
    assert category_key("ΩΡΕΣ") != category_key("Ώρες")  # accents are not folded (O2: later)
    assert category_key("Straße") != category_key("STRASSE")  # lower(), not casefold()


@pytest.mark.no_eva_db
def test_category_name_index_refuses_a_case_variant(owner_conn):
    import psycopg
    owner_conn.execute("INSERT INTO content_categories (name) VALUES (%s)", ("Ώρες λειτουργίας",))
    with pytest.raises(psycopg.errors.UniqueViolation):
        owner_conn.execute("INSERT INTO content_categories (name) VALUES (%s)", ("ΏΡΕΣ ΛΕΙΤΟΥΡΓΊΑΣ",))
