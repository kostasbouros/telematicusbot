"""tools/sqlite_to_pg.py (PostgreSQL prompt 8): SQLite -> PostgreSQL, synthetic data only.

Unit tests run on both test backends. Tests that need a Postgres server use pg_server / pg_template (conftest) and are
skipped in a SQLite run: bash tools/test_all.sh runs both. The 1M-message rehearsal is opt-in: EVA_ETL_1M=1.
Nothing here reads data/eva.db."""
import hashlib
import multiprocessing
import os
import shutil
import sqlite3
import time

import psycopg
import pytest

import config
from tests.conftest import _pin_config
from tests.support import etl_bulk, etl_data

etl = etl_data.load_etl()
SECRET = "SECRET-MARKER-7f3a"


# --- fixtures ----------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def edge_db(tmp_path_factory):
    """The edge-case SQLite database, built once (it holds a 5 MB message). Tests only read it, or copy it first."""
    path = tmp_path_factory.mktemp("etl-source") / "edge.db"
    with pytest.MonkeyPatch.context() as mp:
        _pin_config(mp)
        ids = etl_data.build_edge_db(path)
    return path, ids


@pytest.fixture
def source(edge_db, tmp_path):
    """A private copy of the edge database that a test may change."""
    path = tmp_path / "source.db"
    shutil.copyfile(edge_db[0], path)
    return str(path)


def owner(server, name):
    return psycopg.connect(server.conninfo(name, "eva_migrator"), autocommit=True,
                           options="-c search_path=eva -c TimeZone=UTC")


def migrator(server, name):
    return server.conninfo(name, "eva_migrator")


def go(server, name, path, **options):
    lines = []
    result = etl.run(str(path), migrator(server, name), log=lines.append, **options)
    return result, lines


def scalar(server, name, query):
    with owner(server, name) as conn:
        return conn.execute(query).fetchone()[0]


@pytest.fixture(scope="module")
def loaded(pg_server, pg_template, edge_db):
    """One database with the edge data loaded and verified, built once; tests clone it (CREATE DATABASE ... TEMPLATE)."""
    name, _ = pg_server.clone(pg_template)
    with pytest.MonkeyPatch.context() as mp:
        _pin_config(mp)
        result, lines = go(pg_server, name, edge_db[0])
    assert result["ok"], result["problems"]
    yield name, lines
    pg_server.drop(name)


@pytest.fixture
def copy_of_loaded(pg_server, loaded):
    name, _ = pg_server.clone(loaded[0])
    yield name
    pg_server.drop(name)


# --- converters and digests (no server) -------------------------------------------------------------------------

def col(kind, typmod=-1, notnull=False, name="c"):
    oid = {"int2": 21, "int4": 23, "int8": 20, "text": 25, "bool": 16, "float": 701, "ts": 1184}[kind]
    return etl.Col(name, oid, typmod, notnull, False)


def test_timestamps_are_strict_and_date_only_is_midnight():
    seconds, millis = etl.converter("t", col("ts", 0)), etl.converter("t", col("ts", 3))
    assert seconds("2026-12-12 01:02:03") == "2026-12-12 01:02:03"
    assert millis("2026-12-12 01:02:03.123") == "2026-12-12 01:02:03.123"
    date_only = etl.converter("content_revisions", col("ts", 0, name="review_due"))
    assert date_only("2090-06-01") == "2090-06-01 00:00:00"
    for bad in ("2026-12-12T01:02:03", "2026-12-12 01:02:03.123", "2026-13-01 00:00:00", "2026-12-12", "", 5):
        with pytest.raises(etl.BadValue):
            seconds(bad)
    with pytest.raises(etl.BadValue):
        millis("2026-12-12 01:02:03")


@pytest.mark.parametrize("kind, good, bad", [
    ("int4", [0, 2 ** 31 - 1, -5], [2 ** 31, 1.0, "1", True]),
    ("int8", [2 ** 63 - 1], [2 ** 63, None.__class__]),
    ("bool", [0, 1], [2, True, "1", 1.0]),
    ("text", ["", "Ελληνικά 🔋"], ["a\x00b", b"bytes", 5]),
    ("float", [0, 1.5, -2], [float("nan"), float("inf"), "1.5"]),
])
def test_converters_accept_and_refuse(kind, good, bad):
    convert = etl.converter("t", col(kind))
    for value in good:
        convert(value)
    for value in bad:
        with pytest.raises(etl.BadValue):
            convert(value)
    assert etl.converter("t", col("bool"))(1) is True and etl.converter("t", col("float"))(2) == 2.0


def test_timestamp_without_precision_is_refused():
    with pytest.raises(etl.EtlError):
        etl.Col("c", 1184, -1, False, False)


def test_digest_names_the_block_and_nothing_else():
    rows = [(n, f"value {n}") for n in range(1, 25_001)]
    a, b = etl.Digest(0), etl.Digest(0)
    for row in rows:
        a.add(row)
    rows[12_345] = (12_346, "tampered")
    for row in rows:
        b.add(row)
    message = etl.compare_digests("messages", a.finish(), b.finish())
    assert message == "messages: content differs in block 1 (rows 10001 to 20000, first id 10001)"
    assert "tampered" not in message and etl.compare_digests("t", a, a) is None


def test_table_order_puts_every_parent_first(sqlite_ref):
    conn = sqlite3.connect(sqlite_ref)
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
    assert sorted(tables) == sorted(etl.TABLES)
    for table in etl.TABLES:
        for fk in conn.execute("SELECT * FROM pragma_foreign_key_list(?)", (table,)):
            parent = fk[2]
            assert parent == table or etl.TABLES.index(parent) < etl.TABLES.index(table), (table, parent)


def test_driver_errors_are_reduced_to_names(pg_server):
    with owner(pg_server, "postgres") as conn:
        conn.execute("CREATE TEMP TABLE leak (k text UNIQUE)")
        conn.execute("INSERT INTO leak VALUES (%s)", (SECRET,))
        with pytest.raises(psycopg.errors.UniqueViolation) as caught:
            conn.execute("INSERT INTO leak VALUES (%s)", (SECRET,))
    text = etl.safe(caught.value)
    assert SECRET not in text and "sqlstate=23505" in text and "table=leak" in text


# --- the edge database -------------------------------------------------------------------------------------------

def test_edge_database_covers_every_table(edge_db):
    conn = sqlite3.connect(edge_db[0])
    empty = [t for t in etl.TABLES if conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == 0]
    assert empty == []
    ids = edge_db[1]
    assert conn.execute("SELECT MAX(id) FROM usage_log").fetchone()[0] == etl_data.MAX_ID
    assert conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'conversations'").fetchone()[0] > \
        conn.execute("SELECT MAX(id) FROM conversations").fetchone()[0]
    assert conn.execute("SELECT COUNT(*) FROM conversations WHERE deleted_at IS NOT NULL").fetchone()[0] >= 1
    assert ids["big_conversation"] == etl_data.BIG_ID


# --- source checks and the dry run (no server needed) -------------------------------------------------------------

def test_dry_run_without_a_target_reads_the_source_only(source):
    before = hashlib.sha256(open(source, "rb").read()).hexdigest()
    lines = []
    result = etl.run(source, "", dry_run=True, log=lines.append)
    assert result["ok"] and any("dry run: nothing was written" in line for line in lines)
    assert any("estimated load time" in line for line in lines)
    assert hashlib.sha256(open(source, "rb").read()).hexdigest() == before


def test_wrong_source_version_and_missing_file_are_refused(source, tmp_path):
    with pytest.raises(etl.EtlError, match="not found"):
        etl.run(str(tmp_path / "nope.db"), "", dry_run=True, log=lambda s: None)
    conn = sqlite3.connect(source)
    conn.execute("PRAGMA user_version = 27")
    conn.close()
    with pytest.raises(etl.EtlError, match="source schema version 27"):
        etl.run(source, "", dry_run=True, log=lambda s: None)


def test_a_real_run_without_a_target_url_is_refused(source):
    with pytest.raises(etl.EtlError, match="DATABASE_MIGRATOR_URL"):
        etl.run(source, "", log=lambda s: None)


# --- load and verify (PostgreSQL) ---------------------------------------------------------------------------------

def test_etl_then_verify(pg_server, loaded, edge_db):
    name, lines = loaded
    source = sqlite3.connect(edge_db[0])
    for table in etl.TABLES:
        assert scalar(pg_server, name, f"SELECT count(*) FROM eva.{table}") == \
            source.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], table
    assert scalar(pg_server, name, "SELECT count(*) FROM eva_etl.progress") == len(etl.TABLES)
    assert scalar(pg_server, name, "SELECT value FROM eva_etl.run WHERE key = 'verified'")
    assert any(line.startswith("verify golden queries=") and "different=0" in line for line in lines)
    assert scalar(pg_server, name, "SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
                                   "JOIN pg_namespace n ON n.oid = c.relnamespace "
                                   "WHERE n.nspname = 'eva' AND NOT t.tgisinternal AND t.tgenabled <> 'O'") == 0


def test_edge_values_arrive_unchanged(pg_server, loaded, edge_db):
    name, ids = loaded[0], edge_db[1]
    assert scalar(pg_server, name, f"SELECT max(length(content_json)) FROM eva.messages") > etl_data.LARGE_BYTES
    assert scalar(pg_server, name, f"SELECT count(*) FROM eva.messages WHERE id = {ids['big_message']}") == 1
    assert scalar(pg_server, name, f"SELECT id FROM eva.usage_log WHERE id = {etl_data.MAX_ID}") == etl_data.MAX_ID
    assert scalar(pg_server, name, "SELECT to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS.MS') "
                                   f"FROM eva.usage_log WHERE id = {etl_data.MAX_ID}") == "2026-12-12 00:00:02.123"
    assert scalar(pg_server, name, "SELECT to_char(review_due AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS') "
                                   f"FROM eva.content_revisions WHERE id = {ids['date_only_revision']}") == "2090-06-01 00:00:00"
    assert scalar(pg_server, name, "SELECT count(*) FROM eva.conversations WHERE deleted_at IS NOT NULL") >= 1
    assert scalar(pg_server, name, "SELECT count(*) FROM eva.lessons WHERE expires_at < now()") >= 1
    assert scalar(pg_server, name, "SELECT count(*) FROM eva.conversations WHERE title LIKE '%Καλημέρα%'") == 1
    assert scalar(pg_server, name, "SELECT count(*) FROM eva.messages WHERE fallback IS NULL") > 0
    assert scalar(pg_server, name, "SELECT string_agg(code, ',' ORDER BY seq) FROM eva.ui_languages") == "el,en,de"


def test_sequences_continue_after_the_highest_id_ever_issued(pg_server, copy_of_loaded, edge_db):
    source = sqlite3.connect(edge_db[0])
    for table in ("conversations", "messages", "usage_log"):
        issued = source.execute("SELECT seq FROM sqlite_sequence WHERE name = ?", (table,)).fetchone()[0]
        with owner(pg_server, copy_of_loaded) as conn:
            if table == "usage_log":
                with pytest.raises(psycopg.errors.Error):  # the counter is at the largest bigint: nothing is left
                    conn.execute("INSERT INTO eva.usage_log (provider, model, purpose) VALUES ('p', 'm', 'reply')")
            elif table == "conversations":
                assert conn.execute("INSERT INTO eva.conversations DEFAULT VALUES RETURNING id").fetchone()[0] > issued
            else:
                cid = conn.execute("SELECT id FROM eva.conversations ORDER BY id LIMIT 1").fetchone()[0]
                new = conn.execute("INSERT INTO eva.messages (conversation_id, role, content_json) "
                                   "VALUES (%s, 'user', '\"x\"') RETURNING id", (cid,)).fetchone()[0]
                assert new > issued


def test_user_triggers_work_again_after_the_load(pg_server, copy_of_loaded):
    with owner(pg_server, copy_of_loaded) as conn:
        with pytest.raises(psycopg.errors.Error) as caught:
            conn.execute("UPDATE eva.lessons SET status = 'active' WHERE status = 'retired'")
        assert caught.value.sqlstate == "23E01"


def test_dry_run_with_a_target_writes_nothing(pg_server, pg_eva, source):
    server, name = pg_eva
    result, lines = go(server, name, source, dry_run=True)
    assert result["ok"] and any("nothing was written" in line for line in lines)
    assert scalar(server, name, "SELECT to_regclass('eva_etl.progress') IS NULL")
    assert scalar(server, name, "SELECT count(*) FROM eva.conversations") == 0


# --- running twice -----------------------------------------------------------------------------------------------

def test_second_run_is_refused_and_resume_changes_nothing(pg_server, copy_of_loaded, edge_db):
    name = copy_of_loaded
    before = {t: scalar(pg_server, name, f"SELECT count(*) FROM eva.{t}") for t in etl.TABLES}
    with pytest.raises(etl.EtlError, match="use --resume"):
        go(pg_server, name, edge_db[0])
    result, lines = go(pg_server, name, edge_db[0], resume=True)
    assert result["ok"]
    assert not any(line.startswith("load ") for line in lines)
    assert {t: scalar(pg_server, name, f"SELECT count(*) FROM eva.{t}") for t in etl.TABLES} == before


# --- killing the process mid-table -------------------------------------------------------------------------------

def kill_during(server, name, path, table, batch_no, batch=3):
    child = multiprocessing.get_context("spawn").Process(
        target=etl_data.kill_worker, args=(str(path), migrator(server, name), table, batch_no, batch))
    child.start()
    child.join(120)
    assert child.exitcode == 137, "the worker should die inside the table"


def test_kill_mid_table_then_resume(pg_server, pg_eva, source):
    server, name = pg_eva
    kill_during(server, name, source, "messages", 2)
    assert scalar(server, name, "SELECT count(*) FROM eva.messages") == 0  # the whole table rolled back
    assert scalar(server, name, "SELECT count(*) FROM eva.conversations") > 0  # earlier tables committed
    done = [r[0] for r in owner(server, name).execute("SELECT table_name FROM eva_etl.progress").fetchall()]
    assert "conversations" in done and "messages" not in done
    assert scalar(server, name, "SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
                                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                                "WHERE n.nspname = 'eva' AND NOT t.tgisinternal AND t.tgenabled <> 'O'") == 0
    with pytest.raises(etl.EtlError, match="use --resume"):
        go(server, name, source)
    result, lines = go(server, name, source, resume=True, batch=3)
    assert result["ok"], result["problems"]
    loaded_now = [line.split()[1] for line in lines if line.startswith("load ")]
    assert "messages" in loaded_now and "conversations" not in loaded_now
    assert scalar(server, name, "SELECT count(*) FROM eva.messages") == \
        sqlite3.connect(source).execute("SELECT COUNT(*) FROM messages").fetchone()[0]


def test_resume_refuses_a_source_that_changed(pg_server, pg_eva, source):
    server, name = pg_eva
    kill_during(server, name, source, "messages", 2)
    conn = sqlite3.connect(source)
    conn.execute("INSERT INTO content_categories (name) VALUES ('added after the load started')")
    conn.commit()
    conn.close()
    with pytest.raises(etl.EtlError, match="source changed"):
        go(server, name, source, resume=True)


# --- refusals ----------------------------------------------------------------------------------------------------

def test_a_target_with_data_is_refused(pg_server, pg_eva, source):
    server, name = pg_eva
    with owner(server, name) as conn:
        conn.execute("INSERT INTO eva.content_categories (name) VALUES ('already here')")
    with pytest.raises(etl.EtlError, match="content_categories: the target is not empty"):
        go(server, name, source)
    assert scalar(server, name, "SELECT to_regclass('eva_etl.progress') IS NULL")


def test_a_target_with_an_extra_language_is_refused(pg_server, pg_eva, source):
    server, name = pg_eva
    with owner(server, name) as conn:
        conn.execute("INSERT INTO eva.ui_languages (code, label, name_en, created_by) VALUES ('fr', 'F', 'French', 'x')")
    with pytest.raises(etl.EtlError, match="ui_languages: the target is not empty"):
        go(server, name, source)


def test_a_source_column_the_target_lacks_is_refused(pg_server, pg_eva, source):
    server, name = pg_eva
    conn = sqlite3.connect(source)
    conn.execute("ALTER TABLE conversations ADD COLUMN extra TEXT")
    conn.close()
    with pytest.raises(etl.EtlError, match="conversations: columns differ.*extra"):
        go(server, name, source)


def test_a_disabled_trigger_on_the_target_is_refused(pg_server, pg_eva, source):
    server, name = pg_eva
    with owner(server, name) as conn:
        conn.execute("ALTER TABLE eva.lessons DISABLE TRIGGER lessons_no_delete")
    with pytest.raises(etl.EtlError, match="triggers not enabled: lessons_no_delete"):
        go(server, name, source)


def test_a_bad_value_stops_the_load_without_printing_it(pg_server, pg_eva, source, capsys, monkeypatch):
    server, name = pg_eva
    conn = sqlite3.connect(source)
    conn.execute("INSERT INTO messages (conversation_id, role, content_json) VALUES (1, 'user', ?)",
                 (SECRET + "\x00",))
    conn.commit()
    conn.close()
    lines = []
    with pytest.raises(etl.EtlError) as caught:
        etl.run(source, migrator(server, name), log=lines.append)
    shown = "\n".join(lines) + str(caught.value)
    assert "messages.content_json" in shown and "NUL" in shown and SECRET not in shown
    assert scalar(server, name, "SELECT count(*) FROM eva.messages") == 0
    monkeypatch.setattr(config, "DATABASE_MIGRATOR_URL", migrator(server, name))
    assert etl.main([source, "--resume"]) == 1
    out = capsys.readouterr().out
    assert SECRET not in out and server.passwords["eva_migrator"] not in out and "postgresql://" not in out


# --- the verifier catches damage -----------------------------------------------------------------------------------

CORRUPTIONS = {
    "text changed": ("UPDATE eva.messages SET content_json = content_json || 'x' WHERE id = (SELECT min(id) FROM eva.messages)",
                     "messages: content differs in block 0"),
    "number changed": ("UPDATE eva.usage_log SET cost_usd = cost_usd + 1e-9 WHERE id = (SELECT min(id) FROM eva.usage_log)",
                       "usage_log: content differs in block 0"),
    "flag flipped": ("UPDATE eva.messages SET hidden = NOT hidden WHERE id = (SELECT max(id) FROM eva.messages "
                     "WHERE id < 4611686018427387904)", "messages: content differs in block 0"),
    "time shifted": ("UPDATE eva.tool_audit SET created_at = created_at + interval '1 millisecond' "
                     "WHERE id = (SELECT min(id) FROM eva.tool_audit)", "tool_audit: content differs in block 0"),
    "row deleted": ("DELETE FROM eva.usage_log WHERE id = (SELECT min(id) FROM eva.usage_log)",
                    "usage_log: "),
}


@pytest.mark.parametrize("damage", CORRUPTIONS)
def test_verify_catches_one_damaged_row(pg_server, copy_of_loaded, edge_db, damage):
    statement, expected = CORRUPTIONS[damage]
    with owner(pg_server, copy_of_loaded) as conn:
        assert conn.execute(statement).rowcount == 1
    result, lines = go(pg_server, copy_of_loaded, edge_db[0], verify_only=True, golden=False)
    assert not result["ok"]
    assert [p for p in result["problems"] if not p.startswith(expected)] == [], result["problems"]
    assert any(p.startswith(expected) for p in result["problems"])
    assert etl.main.__name__ == "main"


def test_verify_exit_code_and_golden_catch_a_visible_change(pg_server, copy_of_loaded, edge_db, monkeypatch, capsys):
    with owner(pg_server, copy_of_loaded) as conn:
        conn.execute("UPDATE eva.content_categories SET name = name || '!' WHERE id = (SELECT min(id) FROM eva.content_categories)")
    monkeypatch.setattr(config, "DATABASE_MIGRATOR_URL", migrator(pg_server, copy_of_loaded))
    assert etl.main([str(edge_db[0]), "--verify-only"]) == 1
    out = capsys.readouterr().out
    assert "golden query differs: list_categories" in out and "content_categories: content differs" in out


def test_verify_only_passes_on_a_good_load(pg_server, copy_of_loaded, edge_db):
    result, _ = go(pg_server, copy_of_loaded, edge_db[0], verify_only=True)
    assert result["ok"], result["problems"]


def test_verify_only_refuses_an_unfinished_load(pg_server, pg_eva, source):
    server, name = pg_eva
    kill_during(server, name, source, "messages", 2)
    with pytest.raises(etl.EtlError, match="not finished"):
        go(server, name, source, verify_only=True)


# --- the rehearsal (opt-in) ------------------------------------------------------------------------------------------

@pytest.mark.skipif(not os.environ.get("EVA_ETL_1M"), reason="EVA_ETL_1M=1 runs the 1M-message rehearsal")
def test_one_million_messages(pg_server, pg_eva, tmp_path_factory, capsys):
    server, name = pg_eva
    path = tmp_path_factory.mktemp("etl-1m") / "big.db"
    built = time.time()
    counts = etl_bulk.build(path, 1_000_000, log=lambda s: None)
    built = time.time() - built
    result, lines = go(server, name, path)
    with capsys.disabled():
        print(f"\nbuilt {counts} in {built:.0f}s, {os.path.getsize(path) / 1e6:.0f} MB")
        print("\n".join(lines))
        print({k: round(v, 1) for k, v in result["timings"].items()})
    assert result["ok"], result["problems"]
