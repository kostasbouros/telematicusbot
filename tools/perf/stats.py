"""Bloat, autovacuum and pg_stat_statements report for the perf database (prompt 9, items 4 and 5). Read-only.

    python tools/perf/stats.py --out <json>

Statement texts come from pg_stat_statements already normalised ($1, $2): no parameter values. Table and index names,
counts, sizes and times only.
"""
import argparse
import json

import common  # noqa: E402

APPEND_ONLY = ("messages", "usage_log", "takeover_events", "tool_audit", "content_revisions", "settings_revisions",
               "conversation_scores", "reviews", "ratings", "feedback")

TABLES = ("SELECT s.relname, s.n_live_tup, s.n_dead_tup, s.n_tup_ins, s.n_tup_upd, s.n_tup_del, "
          "s.last_autovacuum, s.last_autoanalyze, s.autovacuum_count, s.autoanalyze_count, "
          "pg_total_relation_size(s.relid), pg_relation_size(s.relid) FROM pg_stat_user_tables s "
          "WHERE s.schemaname = 'eva' AND s.relname = ANY(%s) ORDER BY pg_total_relation_size(s.relid) DESC")
BLOAT = "SELECT table_len, approx_tuple_count, dead_tuple_count, approx_free_space, approx_free_percent, approx_tuple_percent FROM pgstattuple_approx(%s::regclass)"
INDEXES = ("SELECT i.relname, pg_relation_size(i.oid), s.idx_scan FROM pg_index x JOIN pg_class i ON i.oid = x.indexrelid "
           "JOIN pg_class t ON t.oid = x.indrelid JOIN pg_namespace n ON n.oid = t.relnamespace "
           "JOIN pg_stat_user_indexes s ON s.indexrelid = i.oid WHERE n.nspname = 'eva' AND t.relname = %s ORDER BY 2 DESC")
TOP = ("SELECT left(query, 300), calls, round(total_exec_time::numeric, 1), round(mean_exec_time::numeric, 2), "
       "round(max_exec_time::numeric, 1), rows, shared_blks_hit, shared_blks_read FROM public.pg_stat_statements "
       "WHERE dbid = (SELECT oid FROM pg_database WHERE datname = %s) AND query NOT ILIKE '%%pg_stat%%' "
       "AND query NOT ILIKE 'EXPLAIN%%' ORDER BY {} DESC LIMIT 20")
SETTINGS = ("autovacuum_vacuum_scale_factor", "autovacuum_vacuum_insert_scale_factor", "autovacuum_analyze_scale_factor",
            "autovacuum_naptime", "autovacuum_max_workers", "log_min_duration_statement", "shared_buffers", "work_mem",
            "track_io_timing", "shared_preload_libraries")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    srv = common.server()
    out = {}
    with common.admin(srv) as conn:
        conn.execute("SET search_path = eva, public")
        try:
            conn.execute("CREATE EXTENSION IF NOT EXISTS pgstattuple")
        except Exception as exc:
            out["pgstattuple"] = type(exc).__name__
        out["tables"] = []
        for row in conn.execute(TABLES, (list(APPEND_ONLY),)).fetchall():
            entry = dict(zip(("table", "live", "dead", "ins", "upd", "del", "last_autovacuum", "last_autoanalyze",
                              "autovacuum_count", "autoanalyze_count", "total_bytes", "heap_bytes"), map(str, row)))
            try:
                b = conn.execute(BLOAT, (row[0],)).fetchone()
                entry["bloat"] = dict(zip(("len", "tuples", "dead_tuples", "free", "free_pct", "tuple_pct"), map(str, b)))
            except Exception as exc:
                entry["bloat"] = type(exc).__name__
            entry["indexes"] = [[r[0], r[1], r[2]] for r in conn.execute(INDEXES, (row[0],)).fetchall()]
            out["tables"].append(entry)
        out["settings"] = {n: conn.execute("SELECT current_setting(%s)", (n,)).fetchone()[0] for n in SETTINGS}
        out["unused_indexes"] = [list(r) for r in conn.execute(
            "SELECT s.relname, s.indexrelname, pg_relation_size(s.indexrelid) FROM pg_stat_user_indexes s "
            "JOIN pg_index x ON x.indexrelid = s.indexrelid WHERE s.schemaname = 'eva' AND s.idx_scan = 0 "
            "AND NOT x.indisunique ORDER BY 3 DESC").fetchall()]
        out["top_total"] = [list(map(str, r)) for r in conn.execute(TOP.format("total_exec_time"), (common.DBNAME,)).fetchall()]
        out["top_mean"] = [list(map(str, r)) for r in conn.execute(TOP.format("mean_exec_time"), (common.DBNAME,)).fetchall()]
    with open(args.out, "w", encoding="utf8") as handle:
        json.dump(out, handle, indent=1)
    print("written", args.out)


if __name__ == "__main__":
    main()
