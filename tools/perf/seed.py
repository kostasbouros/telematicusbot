"""Build the perf database: SQLite 1M (tests.support.synth) -> migrated Postgres -> ETL -> ANALYZE.

    DATABASE_URL_PERF=postgresql://postgres:...@127.0.0.1:15433/postgres python tools/perf/seed.py <sqlite file> [--keep-roles]

Drops and recreates the database eva_perf. Prints table names, row counts and sizes only.
"""
import sys
import time

import psycopg
from psycopg import sql

import common  # noqa: E402

import config  # noqa: E402  (common put the repo root on sys.path)
import db  # noqa: E402
import dbcore  # noqa: E402
import sqlite_to_pg  # noqa: E402

SIZES = ("SELECT c.relname, c.reltuples::bigint, pg_total_relation_size(c.oid), pg_relation_size(c.oid) "
         "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
         "WHERE n.nspname = 'eva' AND c.relkind = 'r' ORDER BY 3 DESC")


SPAN_DAYS = 180
# Child tables with a conversation_id and their own created_at. The synth data is all "now"; real traffic is spread over
# months, which changes how selective every date-range predicate is. Shift each row by its conversation's shift.
CHILDREN = ("messages", "usage_log", "tool_audit", "takeover_events", "handoff_tickets", "ratings", "feedback",
            "conversation_scores", "reviews")
SHIFT = ("(now() - ((m.mx - c.id)::float8 / m.mx) * make_interval(days => %d)) - c.created_at")


def spread(srv):
    """Spread created_at uniformly over SPAN_DAYS as the owner, with the user triggers (append-only guards) off only
    for the load, then verified on again. Perf database only."""
    shift = SHIFT % SPAN_DAYS
    with psycopg.connect(common.migrator_url(srv), autocommit=True, options="-c search_path=eva -c statement_timeout=0") as conn:
        for table in CHILDREN:
            has = conn.execute("SELECT 1 FROM information_schema.columns WHERE table_schema = 'eva' AND table_name = %s "
                               "AND column_name = 'created_at'", (table,)).fetchone()
            if not has:
                continue
            t0 = time.time()
            with conn.transaction():
                conn.execute(sql.SQL("ALTER TABLE {} DISABLE TRIGGER USER").format(sql.Identifier(table)))
                n = conn.execute(sql.SQL("UPDATE {t} x SET created_at = x.created_at + (" + shift + ") FROM conversations c, "
                                         "(SELECT max(id) mx FROM conversations) m WHERE c.id = x.conversation_id")
                                 .format(t=sql.Identifier(table))).rowcount
                conn.execute(sql.SQL("ALTER TABLE {} ENABLE TRIGGER USER").format(sql.Identifier(table)))
            print(f"spread {table}: {n:,d} rows in {time.time() - t0:.0f}s")
        with conn.transaction():
            conn.execute("ALTER TABLE conversations DISABLE TRIGGER USER")
            conn.execute("UPDATE conversations c SET created_at = c.created_at + (" + shift + ") "
                         "FROM (SELECT max(id) mx FROM conversations) m")
            conn.execute("ALTER TABLE conversations ENABLE TRIGGER USER")
        off = conn.execute("SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid JOIN pg_namespace n "
                           "ON n.oid = c.relnamespace WHERE n.nspname = 'eva' AND NOT t.tgisinternal "
                           "AND t.tgenabled <> 'O'").fetchone()[0]
        if off:
            sys.exit(f"{off} triggers are not enabled after the spread")


def main(argv):
    if len(argv) < 2:
        sys.exit(__doc__)
    srv = common.server()
    t0 = time.time()
    srv.drop(common.DBNAME)
    srv.create_database(common.DBNAME)
    srv.created.discard(common.DBNAME)  # kept on exit: the other tools use it
    with common.admin(srv) as conn:
        conn.execute("CREATE EXTENSION IF NOT EXISTS pg_stat_statements")
        conn.execute("CREATE EXTENSION IF NOT EXISTS pgstattuple")
    common.use_app(srv)
    db.init_db()  # migrations as eva_migrator, grants included
    dbcore.close_all()
    print(f"migrated, schema {config.DATABASE_MIGRATOR_URL and 'ok'}, {time.time() - t0:.0f}s")
    result = sqlite_to_pg.run(argv[1], common.migrator_url(srv), log=print)
    if not result["ok"]:
        sys.exit("ETL verification failed: " + "; ".join(map(str, result["problems"])[:5]))
    spread(srv)
    with common.admin(srv) as conn:
        conn.execute("SET search_path = eva")
        conn.execute("ANALYZE")  # item 4: statistics right after the bulk load
        for name, rows, total, heap in conn.execute(SIZES).fetchall():
            print(f"{name:28s} ~{rows:>9,d} rows  total {total / 1e6:8.1f} MB  heap {heap / 1e6:8.1f} MB")
        conn.execute("SELECT public.pg_stat_statements_reset()")
    print(f"done in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main(sys.argv)
