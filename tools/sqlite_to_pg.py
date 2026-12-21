"""One-off ETL: move a MatiX SQLite database into a migrated, empty PostgreSQL database (PostgreSQL prompt 8).

    DATABASE_MIGRATOR_URL=postgresql://eva_migrator@host/eva  python tools/sqlite_to_pg.py data/eva.db [options]

    --dry-run      source counts, target checks and a time estimate; nothing is written
    --resume       continue a load that stopped part way (finished tables are kept, the rest are loaded)
    --verify-only  re-run the verification on a loaded target (counts, hashes, FKs, triggers, sequences, golden queries)
    --batch N      rows per batch (default 10000)

The target URL comes from the environment only (a command line ends up in shell history). Run it with the app stopped
and the SQLite file checkpointed (python ops.py backup does both).

Safety rules (docs/postgres/DESIGN.md, D7: this file and tests/support/etl_*.py may use sqlite3 and psycopg directly):
- the source is opened read-only; the golden queries run on a snapshot copy, never on the source;
- one transaction per table: user triggers are disabled, the table is loaded with COPY, triggers are enabled again and
  the table is marked done, all or nothing, so a crash can never leave a trigger off or half a table;
- values are converted strictly (never coerced); a bad value stops the load;
- it never prints a row, a value, a connection string or a driver message: only table and column names, row ids, counts,
  timings and hashes.
"""
import argparse
import hashlib
import os
import re
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:  # run as a script: the repository root is not on sys.path yet
    sys.path.insert(0, str(ROOT))

import psycopg  # noqa: E402
from psycopg import sql  # noqa: E402

import config  # noqa: E402
from dbcore import pg_backend, pg_migrations  # noqa: E402
from dbcore.errors import DBError  # noqa: E402
from dbcore.keys import EVA_CLASSID, K_ETL  # noqa: E402

# Parents before children (checked against the FK catalog by tests/test_etl.py). schema_migrations is not copied.
TABLES = (
    "content_categories", "content_items", "content_revisions", "content_publications", "content_publication_items",
    "conversations", "messages", "feedback", "handoff_tickets", "ratings", "usage_log", "tool_audit",
    "takeover_events", "lessons", "reviews", "conversation_scores", "erasure_log", "eval_cache", "eval_runs",
    "budget_alerts", "rate_buckets", "health_check", "settings_values", "settings_revisions", "staff_activity",
    "ui_languages", "ui_strings", "ui_translations", "api_idempotency", "error_events", "error_acks",
    "reply_templates", "grid_layouts", "staff_sessions",
    "staff_users", "rbac_roles", "rbac_templates", "rbac_template_perms", "rbac_groups", "rbac_role_templates",
    "rbac_user_roles", "rbac_group_roles", "rbac_group_members", "rbac_events", "export_events",
)
# Columns that may hold a date-only value ('2090-06-01'); it becomes midnight UTC (contract change C2).
DATE_ONLY_OK = {("content_revisions", "review_due"), ("content_revisions", "expires_at"), ("lessons", "expires_at")}
# What the baseline migration seeds in ui_languages (SQLite migration 25 does the same).
SEEDED_LANGUAGES = {"el": ("Ελληνικά", "Greek", True, "migration"), "en": ("English", "English", True, "migration")}
HASH_BLOCK = 10_000          # rows per block digest: a mismatch is reported down to one block
EST_MB_PER_SECOND = 40.0     # load throughput used by --dry-run; measured in docs/postgres/DRILLS.md (drill 2: ~3.4 GB in ~85 s)
INT_RANGE = {"int2": (-2 ** 15, 2 ** 15 - 1), "int4": (-2 ** 31, 2 ** 31 - 1), "int8": (-2 ** 63, 2 ** 63 - 1)}
TYPE_KINDS = {21: "int2", 23: "int4", 20: "int8", 25: "text", 16: "bool", 701: "float", 1184: "ts"}
GOLDEN_RANGE = ("2000-01-01", "2100-01-01")
GOLDEN_NOWS = ("2000-06-01 00:00:00", "2100-06-01 00:00:00")


class EtlError(Exception):
    """A refusal or a failure. The text is built from names, counts and rule names only, so it is safe to print."""


class BadValue(Exception):
    """A value the converter refuses; the message is a rule name, never the value."""


def safe(exc):
    """A driver error as text without its message (it can carry DETAIL with values, or a host and user name)."""
    if isinstance(exc, psycopg.Error):
        diag = exc.diag
        names = {"sqlstate": exc.sqlstate, "table": diag.table_name, "column": diag.column_name,
                 "constraint": diag.constraint_name}
        return type(exc).__name__ + "".join(f" {k}={v}" for k, v in names.items() if v)
    return type(exc).__name__


def quoted(name):
    """A SQLite identifier. Names come from the PostgreSQL catalog; anything unusual is refused."""
    if not re.fullmatch(r"[a-z_][a-z0-9_]*", name):
        raise EtlError("unexpected identifier in the schema")
    return '"' + name + '"'


# --- column conversion -------------------------------------------------------------------------------------------

class Col:
    def __init__(self, name, type_oid, typmod, notnull, identity):
        self.name, self.notnull, self.identity = name, notnull, identity
        self.kind = TYPE_KINDS.get(type_oid)
        self.digits = 3 if typmod == 3 else 0
        if self.kind is None or (self.kind == "ts" and typmod not in (0, 3)):
            raise EtlError(f"unsupported column type: {name}")


_TS = r"\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01]) ([01]\d|2[0-3]):[0-5]\d:[0-5]\d"
TS0, TS3, DATE = re.compile(_TS), re.compile(_TS + r"\.\d{3}"), re.compile(r"\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])")


def int_converter(kind):
    low, high = INT_RANGE[kind]

    def convert(value):
        if type(value) is not int or not low <= value <= high:
            raise BadValue(f"not a {kind}")
        return value
    return convert


def text_converter(value):
    if type(value) is not str or "\x00" in value:
        raise BadValue("not text, or text with a NUL byte")
    return value


def bool_converter(value):
    if type(value) is not int or value not in (0, 1):
        raise BadValue("not 0 or 1")
    return value == 1


def float_converter(value):
    if type(value) not in (int, float) or value != value or value in (float("inf"), float("-inf")):
        raise BadValue("not a finite number")
    return float(value)


def ts_converter(digits, date_ok):
    pattern = TS3 if digits else TS0

    def convert(value):
        if type(value) is not str:
            raise BadValue("timestamp is not text")
        if date_ok and DATE.fullmatch(value):
            return value + " 00:00:00"
        if not pattern.fullmatch(value):
            raise BadValue("timestamp format")
        return value
    return convert


def converter(table, col):
    """The function that turns one SQLite value of this column into its PostgreSQL value (never None in)."""
    if col.kind in INT_RANGE:
        return int_converter(col.kind)
    if col.kind == "ts":
        return ts_converter(col.digits, (table, col.name) in DATE_ONLY_OK and col.digits == 0)
    return {"text": text_converter, "bool": bool_converter, "float": float_converter}[col.kind]


def to_copy(col, value):
    """Converted value -> what COPY gets: timestamps carry an explicit UTC offset."""
    return value if value is None or col.kind != "ts" else value + "+00"


# --- reading the source ------------------------------------------------------------------------------------------

def open_source(path):
    if not os.path.isfile(path):
        raise EtlError("source file not found")
    conn = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    conn.execute("PRAGMA query_only = ON")
    return conn


def source_tables(src):
    rows = src.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'").fetchall()
    return {r[0] for r in rows}


def source_columns(src, table):
    return [r[1] for r in src.execute("SELECT * FROM pragma_table_info(?)", (table,))]


def check_source(src, source_path, log):
    version = src.execute("PRAGMA user_version").fetchone()[0]
    if version != pg_migrations.code_version():
        raise EtlError(f"source schema version {version} is not the current {pg_migrations.code_version()}")
    if src.execute("PRAGMA quick_check").fetchone()[0] != "ok":
        raise EtlError("source failed PRAGMA quick_check")
    if src.execute("PRAGMA foreign_key_check").fetchall():
        raise EtlError("source has rows that break a foreign key (PRAGMA foreign_key_check)")
    wal = source_path + "-wal"
    if os.path.exists(wal) and os.path.getsize(wal) > 0:
        log("warning: the source has an unflushed WAL file; stop the app and run ops.py backup first")
    return version


def source_counts(src):
    return {t: src.execute("SELECT COUNT(*) FROM " + quoted(t)).fetchone()[0] for t in TABLES}


def fingerprint(version, counts):
    return hashlib.sha256(repr((version, sorted(counts.items()))).encode()).hexdigest()


def sequence_history(src, table):
    """The highest id SQLite AUTOINCREMENT ever handed out for the table (it survives deletes), or None."""
    try:
        row = src.execute("SELECT seq FROM sqlite_sequence WHERE name = ?", (table,)).fetchone()
    except sqlite3.OperationalError:  # no AUTOINCREMENT table was ever created
        return None
    return row[0] if row else None


# --- the target catalog ------------------------------------------------------------------------------------------

def connect_target(url):
    pg_backend.check_tls(url)
    options = "-c TimeZone=UTC -c search_path=eva -c statement_timeout=0 -c lock_timeout=10000"
    kwargs = {"options": options, "application_name": "eva-etl", "client_encoding": "UTF8", "autocommit": True,
              "connect_timeout": 10}
    if config.DB_SSLMODE:
        kwargs["sslmode"] = config.DB_SSLMODE
    if config.DB_SSLROOTCERT:
        kwargs["sslrootcert"] = config.DB_SSLROOTCERT
    try:
        return psycopg.connect(url, **kwargs)
    except psycopg.Error as exc:
        raise EtlError("cannot connect to the target: " + safe(exc)) from None


COLUMNS_SQL = ("SELECT c.relname, a.attname, a.atttypid, a.atttypmod, a.attnotnull, a.attidentity <> '' "
               "FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace "
               "WHERE n.nspname = 'eva' AND c.relkind = 'r' AND a.attnum > 0 AND NOT a.attisdropped "
               "ORDER BY c.relname, a.attnum")
PK_SQL = ("SELECT a.attname FROM pg_index i JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY (i.indkey) "
          "WHERE i.indrelid = %s::regclass AND i.indisprimary ORDER BY array_position(i.indkey::int2[], a.attnum)")


def target_catalog(pg):
    """{table: [Col]} for the MatiX tables, and {table: [primary key columns]}."""
    tables = {}
    for table, name, oid, typmod, notnull, identity in pg.execute(COLUMNS_SQL).fetchall():
        tables.setdefault(table, []).append(Col(name, oid, typmod, notnull, identity))
    tables.pop("schema_migrations", None)
    keys = {t: [r[0] for r in pg.execute(PK_SQL, (f"eva.{t}",)).fetchall()] for t in tables}
    return tables, keys


def check_shapes(src, catalog):
    """Same tables and same columns on both sides, or refuse: a column on one side only would be lost silently."""
    if set(catalog) != set(TABLES) or source_tables(src) != set(TABLES):
        raise EtlError("table lists differ between source, target and the tool")
    for table, cols in catalog.items():
        wanted = {c.name for c in cols} - ({"seq"} if table == "ui_languages" else set())
        have = set(source_columns(src, table))
        if wanted != have:
            diff = sorted(wanted ^ have)
            raise EtlError(f"{table}: columns differ between source and target: {', '.join(diff)}")


def trigger_state(pg):
    rows = pg.execute("SELECT t.tgname, t.tgenabled FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
                      "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'eva' AND NOT t.tgisinternal "
                      "ORDER BY t.tgname").fetchall()
    return len(rows), [name for name, state in rows if state != "O"]


def check_target_version(pg):
    done = pg_migrations.applied(pg)
    pg_migrations.check(done)
    if max(done, default=0) != pg_migrations.code_version():
        raise EtlError("target is not migrated to the current schema (run: python ops.py migrate)")


def check_triggers(pg, src, problems=None):
    expected = src.execute("SELECT COUNT(*) FROM sqlite_master WHERE type = 'trigger'").fetchone()[0]
    count, off = trigger_state(pg)
    found = []
    if count != expected:
        found.append(f"triggers: {count} on the target, {expected} on the source")
    if off:
        found.append("triggers not enabled: " + ", ".join(off))
    if problems is None and found:
        raise EtlError("; ".join(found))
    if problems is not None:
        problems.extend(found)


def target_counts(pg, tables):
    return {t: pg.execute(sql.SQL("SELECT COUNT(*) FROM eva.{}").format(sql.Identifier(t))).fetchone()[0]
            for t in tables}


def languages_are_seed(pg):
    rows = pg.execute("SELECT code, label, name_en, enabled, created_by FROM eva.ui_languages").fetchall()
    return {r[0]: tuple(r[1:]) for r in rows} == SEEDED_LANGUAGES and len(rows) == len(SEEDED_LANGUAGES)


# --- progress marker (schema eva_etl; not part of the MatiX schema) ---------------------------------------------------

def progress_schema_exists(pg):
    return pg.execute("SELECT to_regclass('eva_etl.progress') IS NOT NULL").fetchone()[0]


def create_progress(pg, fp):
    with pg.transaction():
        pg.execute("CREATE SCHEMA eva_etl")
        pg.execute("CREATE TABLE eva_etl.progress (table_name text PRIMARY KEY, rows bigint NOT NULL, "
                   "sha256 text NOT NULL, finished_at timestamptz NOT NULL DEFAULT now())")
        pg.execute("CREATE TABLE eva_etl.run (key text PRIMARY KEY, value text NOT NULL)")
        pg.execute("INSERT INTO eva_etl.run VALUES ('fingerprint', %s)", (fp,))


def progress_rows(pg):
    return {r[0]: (r[1], r[2]) for r in pg.execute("SELECT table_name, rows, sha256 FROM eva_etl.progress")}


def run_value(pg, key):
    row = pg.execute("SELECT value FROM eva_etl.run WHERE key = %s", (key,)).fetchone()
    return row[0] if row else None


# --- digests: one canonical form on both sides ---------------------------------------------------------------------

class Digest:
    """Row count, table sha256 and one sha256 per HASH_BLOCK rows, over repr() of each row tuple (rows in primary key
    order; timestamps as 'YYYY-MM-DD HH:MM:SS[.fff]' UTC, booleans as bool, REAL as float, the rest as stored)."""

    def __init__(self, key_index=None):
        self.rows, self.blocks, self.first_keys = 0, [], []
        self._table, self._block, self._key = hashlib.sha256(), hashlib.sha256(), key_index

    def add(self, row):
        data = (repr(row) + "\n").encode()
        if self.rows % HASH_BLOCK == 0:
            self.first_keys.append(row[self._key] if self._key is not None else None)
        self._table.update(data)
        self._block.update(data)
        self.rows += 1
        if self.rows % HASH_BLOCK == 0:
            self._seal()

    def _seal(self):
        self.blocks.append(self._block.hexdigest())
        self._block = hashlib.sha256()

    def finish(self):
        if self.rows % HASH_BLOCK:
            self._seal()
        self.sha256 = self._table.hexdigest()
        return self


def key_position(cols, keys):
    """Index of the integer id column in the row, or None (then errors name a row number instead)."""
    names = [c.name for c in cols]
    return names.index("id") if keys == ["id"] and "id" in names else None


def batches_from(cursor, size):
    while True:
        rows = cursor.fetchmany(size)
        if not rows:
            return
        yield rows


def convert_batch(table, cols, convs, rows, first_row, key_index):
    """SQLite rows -> converted rows. Raises EtlError that names table, column, row id (or number) and rule."""
    out = []
    for offset, row in enumerate(rows):
        new = []
        for col, conv, value in zip(cols, convs, row):
            if value is None:
                if col.notnull and not col.identity:
                    raise bad_row(table, col, "NULL in a NOT NULL column", row, first_row + offset, key_index)
                new.append(None)
                continue
            try:
                new.append(conv(value))
            except BadValue as exc:
                raise bad_row(table, col, str(exc), row, first_row + offset, key_index) from None
        out.append(new)
    return out


def bad_row(table, col, rule, row, number, key_index):
    where = f"id {row[key_index]}" if key_index is not None else f"row {number + 1}"
    return EtlError(f"{table}.{col.name}: {rule} ({where})")


def source_batches(src, table, cols, keys, size, for_hash=False):
    """Converted source rows in batches, in primary key order (ui_languages: rowid order, with seq = ordinal)."""
    names = [c for c in cols if not (table == "ui_languages" and c.name == "seq")]
    convs = [converter(table, c) for c in names]
    key_index = key_position(names, keys)
    order = "rowid" if table == "ui_languages" and not for_hash else ", ".join(quoted(k) for k in keys)
    query = f"SELECT {', '.join(quoted(c.name) for c in names)} FROM {quoted(table)} ORDER BY {order}"
    done = 0
    for rows in batches_from(src.execute(query), size):
        yield convert_batch(table, names, convs, rows, done, key_index)
        done += len(rows)


def source_rows(src, table, cols, keys, size, for_hash=False):
    """Converted rows of one table as the target stores them (ui_languages gets seq by rowid order)."""
    rows = (row for batch in source_batches(src, table, cols, keys, size, for_hash) for row in batch)
    if table != "ui_languages":
        return rows
    ordered = [row + [n] for n, row in enumerate((r for b in source_batches(src, table, cols, keys, size)
                                                  for r in b), 1)]
    return iter(sorted(ordered) if for_hash else ordered)


def source_digest(src, table, cols, keys, size):
    digest = Digest(key_position(cols, keys))
    for row in source_rows(src, table, cols, keys, size, for_hash=True):
        digest.add(tuple(row))
    return digest.finish()


def target_select(table, cols, keys):
    parts = []
    for c in cols:
        ident = sql.Identifier(c.name)
        if c.kind == "ts":
            fmt = "YYYY-MM-DD HH24:MI:SS" + (".MS" if c.digits else "")
            parts.append(sql.SQL("to_char({} AT TIME ZONE 'UTC', {})").format(ident, sql.Literal(fmt)))
        else:
            parts.append(ident)
    return sql.SQL("SELECT {} FROM eva.{} ORDER BY {}").format(
        sql.SQL(", ").join(parts), sql.Identifier(table), sql.SQL(", ").join(sql.Identifier(k) for k in keys))


def target_digest(pg, table, cols, keys, size):
    digest = Digest(key_position(cols, keys))
    with pg.transaction(), pg.cursor(name="etl_hash") as cur:
        cur.itersize = size
        cur.execute(target_select(table, cols, keys))
        for row in cur:
            digest.add(tuple(row))
    return digest.finish()


def compare_digests(table, source, target):
    if source.rows != target.rows:
        return f"{table}: {source.rows} rows in the source, {target.rows} in the target"
    if source.sha256 == target.sha256:
        return None
    for index, (a, b) in enumerate(zip(source.blocks, target.blocks)):
        if a != b:
            first = source.first_keys[index]
            span = f"rows {index * HASH_BLOCK + 1} to {min((index + 1) * HASH_BLOCK, source.rows)}"
            return f"{table}: content differs in block {index} ({span}" + (f", first id {first})" if first else ")")
    return f"{table}: content hash differs"


# --- loading -----------------------------------------------------------------------------------------------------

def set_triggers(pg, table, on):
    word = "ENABLE" if on else "DISABLE"
    pg.execute(sql.SQL("ALTER TABLE eva.{} {} TRIGGER USER").format(sql.Identifier(table), sql.SQL(word)))


def copy_table(pg, src, table, cols, keys, size, hook, digest):
    """COPY every source row into the target table, adding each to `digest` (ui_languages: replaced afterwards)."""
    columns = sql.SQL(", ").join(sql.Identifier(c.name) for c in cols)
    statement = sql.SQL("COPY eva.{} ({}) FROM STDIN").format(sql.Identifier(table), columns)
    batch_no = 0
    with pg.cursor().copy(statement) as copy:
        rows = source_rows(src, table, cols, keys, size)
        while True:
            chunk = [r for _, r in zip(range(size), rows)]
            if not chunk:
                break
            for row in chunk:
                copy.write_row([to_copy(c, v) for c, v in zip(cols, row)])
                digest.add(tuple(row))
            batch_no += 1
            if hook:
                hook(table, batch_no, digest.rows)


def load_table(pg, src, table, cols, keys, size, hook):
    """One table in one transaction. Returns its source Digest (not for ui_languages, which is hashed in verify)."""
    digest = Digest(key_position(cols, keys))
    try:
        with pg.transaction():
            set_triggers(pg, table, False)
            if table == "ui_languages":
                pg.execute("DELETE FROM eva.ui_languages")  # the two seeded rows; the source has them too
            copy_table(pg, src, table, cols, keys, size, hook, digest)
            set_triggers(pg, table, True)
            if table == "ui_languages":
                digest = source_digest(src, table, cols, keys, size)
            else:
                digest.finish()
            pg.execute("INSERT INTO eva_etl.progress (table_name, rows, sha256) VALUES (%s, %s, %s)",
                       (table, digest.rows, digest.sha256))
    except psycopg.Error as exc:
        raise EtlError(f"{table}: load failed ({safe(exc)}); the table was rolled back") from None
    return digest


def sequence_target(pg, src, table, col):
    """(sequence name, the value it must have reached): max(id, highest id SQLite ever issued), None if unused."""
    top = pg.execute(sql.SQL("SELECT MAX({}) FROM eva.{}").format(sql.Identifier(col.name), sql.Identifier(table))
                     ).fetchone()[0]
    known = [v for v in (top, sequence_history(src, table) if col.name == "id" else None) if v is not None and v >= 1]
    name = pg.execute("SELECT pg_get_serial_sequence(%s, %s)", (f"eva.{table}", col.name)).fetchone()[0]
    return name, (max(known) if known else None)


def reset_sequences(pg, src, catalog):
    for table in TABLES:
        for col in (c for c in catalog[table] if c.identity):
            name, want = sequence_target(pg, src, table, col)
            if want is None:
                pg.execute("SELECT setval(%s, 1, false)", (name,))
            else:
                pg.execute("SELECT setval(%s, %s, true)", (name, want))


def check_sequences(pg, src, catalog, problems):
    for table in TABLES:
        for col in (c for c in catalog[table] if c.identity):
            name, want = sequence_target(pg, src, table, col)
            last = pg.execute("SELECT last_value FROM pg_sequences WHERE schemaname || '.' || sequencename = %s",
                              (name,)).fetchone()[0]
            if (want is None) != (last is None) or (want is not None and last < want):
                problems.append(f"{table}.{col.name}: sequence is behind the data")


# --- verification ------------------------------------------------------------------------------------------------

FK_SQL = ("SELECT cl.relname, ca.attname, pl.relname, pa.attname, array_length(k.conkey, 1) FROM pg_constraint k "
          "JOIN pg_class cl ON cl.oid = k.conrelid JOIN pg_class pl ON pl.oid = k.confrelid "
          "JOIN pg_namespace n ON n.oid = cl.relnamespace "
          "JOIN pg_attribute ca ON ca.attrelid = k.conrelid AND ca.attnum = k.conkey[1] "
          "JOIN pg_attribute pa ON pa.attrelid = k.confrelid AND pa.attnum = k.confkey[1] "
          "WHERE k.contype = 'f' AND n.nspname = 'eva' ORDER BY 1, 2")


def check_foreign_keys(pg, problems):
    for child, ccol, parent, pcol, width in pg.execute(FK_SQL).fetchall():
        if width != 1:
            problems.append(f"{child}: composite foreign key not checked")
            continue
        query = sql.SQL("SELECT COUNT(*) FROM eva.{c} x WHERE x.{cc} IS NOT NULL AND NOT EXISTS "
                        "(SELECT 1 FROM eva.{p} y WHERE y.{pc} = x.{cc})").format(
            c=sql.Identifier(child), cc=sql.Identifier(ccol), p=sql.Identifier(parent), pc=sql.Identifier(pcol))
        orphans = pg.execute(query).fetchone()[0]
        if orphans:
            problems.append(f"{child}.{ccol}: {orphans} rows without a parent in {parent}")


def check_digests(pg, src, catalog, keys, size, known, problems, log):
    for table in TABLES:
        started = time.time()
        theirs = target_digest(pg, table, catalog[table], keys[table], size)
        mine = known.get(table) or source_digest(src, table, catalog[table], keys[table], size)
        problem = compare_digests(table, mine, theirs)
        if problem:
            problems.append(problem)
        log(f"verify {table} rows={theirs.rows} sha256={theirs.sha256[:16]} {'ok' if not problem else 'MISMATCH'} "
            f"{time.time() - started:.1f}s")


def snapshot(src, folder):
    path = os.path.join(folder, "snapshot.db")
    copy = sqlite3.connect(path)
    try:
        src.backup(copy)
    finally:
        copy.close()
    return path


def golden_calls():
    import db
    start, end = GOLDEN_RANGE
    calls = [("list_categories", db.list_categories), ("list_conversations", lambda: db.list_conversations(limit=200)),
             ("outcome_stats", db.outcome_stats), ("list_tickets", db.list_tickets), ("list_ratings", db.list_ratings),
             ("list_feedback", db.list_feedback), ("list_lessons", db.list_lessons),
             ("list_erasures", db.list_erasures), ("list_tool_calls", db.list_tool_calls),
             ("list_publications", db.list_publications), ("list_budget_alerts", db.list_budget_alerts),
             ("list_eval_runs", db.list_eval_runs), ("open_handoffs", db.open_handoffs),
             ("usage_by_model", lambda: db.usage_by_model(start, end)),
             ("usage_by_day", lambda: db.usage_by_day(start, end)),
             ("spend_between", lambda: db.spend_between(start, end)),
             ("admin_conversations", lambda: db.admin_conversations(start, end)),
             ("ui_languages", db.ui_languages), ("ui_translation_rows", lambda: db.ui_translation_rows("el")),
             ("schema_version", db.schema_version)]
    for now in GOLDEN_NOWS:
        calls += [(f"active_lessons {now}", lambda now=now: db.active_lessons(now)),
                  (f"current_content {now}", lambda now=now: db.current_content(now)),
                  (f"expiry_queue {now}", lambda now=now: db.expiry_queue(now))]
    return calls


def canonical(value):
    """A result in one comparable form: rows as dicts, floats rounded, date-only strings as midnight, lists sorted."""
    if hasattr(value, "keys"):
        return {str(k): canonical(value[k]) for k in sorted(value.keys(), key=str)}
    if isinstance(value, (list, tuple)):
        items = [canonical(v) for v in value]
        return sorted(items, key=repr) if items and not isinstance(items[0], (int, float)) else items
    if isinstance(value, float):
        return round(value, 6) + 0.0
    if isinstance(value, str) and DATE.fullmatch(value):
        return value + " 00:00:00"
    return value


def run_golden(path, target_url):
    """Run the read-only db.* sample on the snapshot (SQLite) and on the target; returns {name: (equal, ...)}."""
    import db
    import dbcore
    saved = (config.DATABASE_URL, config.DATABASE_MIGRATOR_URL, config.DB_PATH)
    timeout = config.DB_STATEMENT_TIMEOUT_MS
    config.DB_STATEMENT_TIMEOUT_MS = 0  # the analytics queries may run past the app's 15 s on a large database
    results = {}
    try:
        for side, (url, file) in (("sqlite", ("", path)), ("postgres", (target_url, saved[2]))):
            config.DATABASE_URL, config.DATABASE_MIGRATOR_URL, config.DB_PATH = url, "", file
            for name, call in golden_calls():
                try:
                    value = canonical(call())
                except Exception as exc:  # compared too: both sides must fail the same way
                    value = {"raises": type(exc).__name__}
                results.setdefault(name, {})[side] = repr(value)
            dbcore.close_all()
    finally:
        config.DATABASE_URL, config.DATABASE_MIGRATOR_URL, config.DB_PATH = saved
        config.DB_STATEMENT_TIMEOUT_MS = timeout
        dbcore.close_all()
    return results


def check_golden(src, target_url, problems, log):
    started = time.time()
    with tempfile.TemporaryDirectory(prefix="eva-etl-") as folder:
        results = run_golden(snapshot(src, folder), target_url)
    differ = [name for name, sides in results.items() if sides["sqlite"] != sides["postgres"]]
    for name in differ:
        sides = results[name]
        raised = {side: v for side, v in sides.items() if v.startswith("{'raises'")}
        problems.append(f"golden query differs: {name}" + "".join(f" ({side} {v})" for side, v in raised.items()))
    log(f"verify golden queries={len(results)} different={len(differ)} {time.time() - started:.1f}s")


def verify(pg, src, catalog, keys, size, known, target_url, log, golden=True):
    """All checks; returns the list of problems (empty = verified)."""
    problems = []
    counts, theirs = source_counts(src), target_counts(pg, TABLES)
    problems += [f"{t}: {counts[t]} rows in the source, {theirs[t]} in the target" for t in TABLES if counts[t] != theirs[t]]
    check_digests(pg, src, catalog, keys, size, known, problems, log)
    check_foreign_keys(pg, problems)
    check_triggers(pg, src, problems)
    check_sequences(pg, src, catalog, problems)
    if golden:
        check_golden(src, target_url, problems, log)
    return problems


# --- the run -----------------------------------------------------------------------------------------------------

def estimate(src, counts):
    total = 0
    for table in TABLES:
        sample = src.execute(f"SELECT * FROM {quoted(table)} LIMIT 1000").fetchall()
        size = sum(len(v.encode()) if isinstance(v, str) else 8 for row in sample for v in row if v is not None)
        total += size / max(len(sample), 1) * counts[table]
    return total, total / (EST_MB_PER_SECOND * 1_000_000)


def plan_tables(pg, catalog, resume, fp, counts, log):
    """Which tables still need loading. Refuses anything that is not an empty target or this tool's own half-load."""
    started = progress_schema_exists(pg)
    if started and not resume:
        raise EtlError("a load was started on this target: use --resume, or drop and recreate the database")
    if not started and resume:
        log("resume: no earlier load found, starting a new one")
    done = progress_rows(pg) if started else {}
    if started and run_value(pg, "fingerprint") != fp:
        raise EtlError("the source changed since the load started: drop and recreate the target database")
    for table, (rows, _) in done.items():
        if target_counts(pg, [table])[table] != rows or rows != counts[table]:
            raise EtlError(f"{table}: the target no longer matches the finished load")
    todo = [t for t in TABLES if t not in done]
    for table, rows in target_counts(pg, todo).items():
        if rows and not (table == "ui_languages" and languages_are_seed(pg)):
            raise EtlError(f"{table}: the target is not empty")
    return todo, started


def lock_target(pg):
    if not pg.execute("SELECT pg_try_advisory_lock(%s, %s)", (EVA_CLASSID, K_ETL)).fetchone()[0]:
        raise EtlError("another ETL is running on this target")


def run(source, target_url="", *, resume=False, dry_run=False, verify_only=False, batch=10_000, after_batch=None,
        golden=True, log=print):
    """The whole tool. Returns {"ok": bool, "problems": [...], "timings": {...}}; refusals raise EtlError."""
    timings, started = {}, time.time()
    src = open_source(source)
    try:
        version = check_source(src, source, log)
        counts = source_counts(src)
        log("source " + " ".join(f"{t}={n}" for t, n in counts.items() if n))
        if not target_url:
            if not dry_run:
                raise EtlError("set DATABASE_MIGRATOR_URL (the eva_migrator role) in the environment")
            return dry_run_report(src, counts, None, log)
        pg = connect_target(target_url)
        try:
            return run_target(src, pg, target_url, version, counts, resume, dry_run, verify_only, batch, after_batch,
                              golden, timings, started, log)
        finally:
            pg.close()
    finally:
        src.close()


def dry_run_report(src, counts, todo, log):
    size, seconds = estimate(src, counts)
    log(f"dry run: {sum(counts.values())} rows, about {size / 1e6:.0f} MB, estimated load time {seconds:.0f}s "
        f"at {EST_MB_PER_SECOND} MB/s (rough; see docs/postgres/DRILLS.md)")
    log("dry run: nothing was written" + ("" if todo is not None else "; target checks skipped (no target URL)"))
    return {"ok": True, "problems": [], "timings": {}}


def run_target(src, pg, target_url, version, counts, resume, dry_run, verify_only, batch, hook, golden, timings, t0, log):
    try:
        lock_target(pg)
        check_target_version(pg)
        catalog, keys = target_catalog(pg)
        check_shapes(src, catalog)
        check_triggers(pg, src)
        fp = fingerprint(version, counts)
        if verify_only:
            return finish_verify(src, pg, catalog, keys, batch, {}, target_url, golden, timings, t0, log)
        todo, started = plan_tables(pg, catalog, resume, fp, counts, log)
        timings["preflight"] = time.time() - t0
        if dry_run:
            return dry_run_report(src, counts, todo, log)
        known = load_all(src, pg, catalog, keys, todo, started, fp, batch, hook, timings, log)
        return finish_verify(src, pg, catalog, keys, batch, known, target_url, golden, timings, t0, log)
    except psycopg.Error as exc:
        raise EtlError("database error: " + safe(exc)) from None
    except DBError as exc:  # our own migration messages ("database is newer than this code", ...)
        raise EtlError(str(exc)) from None


def load_all(src, pg, catalog, keys, todo, started, fp, batch, hook, timings, log):
    if not started:
        create_progress(pg, fp)
    known = {}
    for table in todo:
        began = time.time()
        known[table] = load_table(pg, src, table, catalog[table], keys[table], batch, hook)
        timings[f"load {table}"] = time.time() - began
        log(f"load {table} rows={known[table].rows} sha256={known[table].sha256[:16]} {timings[f'load {table}']:.1f}s")
    began = time.time()
    reset_sequences(pg, src, catalog)
    for table in todo:
        pg.execute(sql.SQL("ANALYZE eva.{}").format(sql.Identifier(table)))
    timings["sequences and analyze"] = time.time() - began
    log(f"sequences reset and tables analysed {timings['sequences and analyze']:.1f}s")
    return known


def finish_verify(src, pg, catalog, keys, batch, known, target_url, golden, timings, t0, log):
    if not progress_schema_exists(pg) or len(progress_rows(pg)) != len(TABLES):
        raise EtlError("the load is not finished on this target: run with --resume first")
    began = time.time()
    problems = verify(pg, src, catalog, keys, batch, known, target_url, log, golden)
    timings["verify"] = time.time() - began
    if not problems:
        pg.execute("INSERT INTO eva_etl.run VALUES ('verified', %s) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                   (time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()),))
    for problem in problems:
        log("PROBLEM " + problem)
    timings["total"] = time.time() - t0
    log(("verified" if not problems else f"NOT verified: {len(problems)} problem(s)") + f" in {timings['total']:.1f}s total")
    return {"ok": not problems, "problems": problems, "timings": timings}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("source", help="the SQLite file (opened read-only)")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--batch", type=int, default=10_000)
    args = parser.parse_args(argv)
    try:
        result = run(args.source, config.DATABASE_MIGRATOR_URL, resume=args.resume, dry_run=args.dry_run,
                     verify_only=args.verify_only, batch=args.batch)
    except EtlError as exc:
        print("refused: " + str(exc))
        return 1
    except Exception as exc:  # never a traceback: a driver message can hold values
        print("failed: " + safe(exc))
        return 1
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
