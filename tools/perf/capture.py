"""Per-function SQL capture, timing and EXPLAIN (ANALYZE, BUFFERS) for every db call the app makes (prompt 9).

    python tools/perf/capture.py --label before --out <json>                  postgres perf database (DATABASE_URL_PERF)
    python tools/perf/capture.py --backend sqlite --sqlite <db file> --out <json>    the SQLite "today" timings (no plans)
    python tools/perf/capture.py --destructive ...                                   also purge_older_than / erase on a copy

A statement is recorded when Conn.execute runs it (monkeypatch here only, never in app code), then explained on a second
connection as eva_app inside a transaction that is always rolled back. Only node types, relation and index names, row
counts, buffers and times are kept: never a Filter or Index Cond (they hold values), never a parameter, never a row.
"""
import argparse
import json
import statistics
import sys
import time

import common  # noqa: E402

import config  # noqa: E402
import db  # noqa: E402
import catalog  # noqa: E402

BIG = 10_000  # rows: a seq scan of a table larger than this is a finding
RUNS = 5
SKIP_SQL = ("BEGIN", "COMMIT", "SAVEPOINT", "RELEASE", "ROLLBACK", "SELECT PG_ADVISORY", "SET ", "PRAGMA")


class Recorder:
    def __init__(self):
        self.on, self.items = False, []

    def install(self):
        from dbcore import pg_backend
        original = pg_backend.Conn.execute

        def execute(conn, sql, params=()):
            started = time.perf_counter()
            try:
                return original(conn, sql, params)
            finally:
                if self.on:
                    self.items.append((sql, params, (time.perf_counter() - started) * 1000))
        pg_backend.Conn.execute = execute


def walk(node, out):
    """Flatten a plan tree into rows without any value-bearing field."""
    out.append({"node": node["Node Type"], "relation": node.get("Relation Name"), "index": node.get("Index Name"),
                "rows": node.get("Actual Rows", 0), "loops": node.get("Actual Loops", 1),
                "removed": node.get("Rows Removed by Filter", 0), "ms": node.get("Actual Total Time"),
                "hit": node.get("Shared Hit Blocks", 0), "read": node.get("Shared Read Blocks", 0)})
    for child in node.get("Plans", []):
        walk(child, out)


def explain(cur, sql, params, reltuples):
    from dbcore.sql import to_pyformat
    try:
        cur.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + to_pyformat(sql), params)
        doc = cur.fetchone()[0][0]
    except Exception as exc:  # class only: a driver message can hold values
        cur.connection.rollback()
        return {"error": type(exc).__name__}
    finally:
        cur.connection.rollback()
    nodes = []
    walk(doc["Plan"], nodes)
    seq = [{"relation": n["relation"], "scanned": (n["rows"] + n["removed"]) * n["loops"], "ms": n["ms"]}
           for n in nodes if n["node"] == "Seq Scan" and reltuples.get(n["relation"], 0) > BIG]
    top = doc["Plan"]
    return {"exec_ms": doc.get("Execution Time"), "plan_ms": doc.get("Planning Time"), "rows": top.get("Actual Rows"),
            "hit": sum(n["hit"] for n in nodes if n["node"].endswith("Scan")), "read": sum(n["read"] for n in nodes if n["node"].endswith("Scan")),
            "seq_scans_big": seq, "indexes": sorted({n["index"] for n in nodes if n["index"]}),
            "nodes": [f"{n['node']} {n['relation'] or ''} {n['index'] or ''}".strip() for n in nodes][:12]}


def measure(name, group, call, rec, cur, reltuples, plans):
    call()  # warm-up (caches, plan cache); its writes count too, on a throw-away database
    rec.items, rec.on = [], True
    call()
    rec.on = False
    statements = list(rec.items)
    times = []
    for _ in range(RUNS):
        started = time.perf_counter()
        call()
        times.append((time.perf_counter() - started) * 1000)
    entry = {"name": name, "group": group, "median_ms": round(statistics.median(times), 2), "max_ms": round(max(times), 2),
             "statements": [], "statement_count": len(statements)}
    seen = set()
    for sql, params, ms in statements:
        key = " ".join(sql.split())
        if key.upper().startswith(SKIP_SQL) or key in seen or cur is None:
            continue
        seen.add(key)
        plan = explain(cur, sql, params, reltuples) if plans else {}
        entry["statements"].append({"sql": key[:400], "client_ms": round(ms, 2), **plan})
    return entry


def reltuples_map(conn):
    return {r[0]: r[1] for r in conn.execute(
        "SELECT c.relname, c.reltuples::bigint FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'eva' AND c.relkind = 'r'").fetchall()}


def build_calls(s):
    calls = []
    box_cid = s["conv"]
    chat, _ = catalog.new_chat_calls(s)
    calls += [(n, "turn", c) for n, c in chat]
    calls += [(n, "turn", c) for n, c in catalog.turn_calls(s, box_cid)]
    calls += [(n, "turn", c) for n, c in catalog.resume_calls(s)]
    calls += [(n, "turn", c) for n, c in catalog.extra_turn_calls(s)]
    for page, pcalls in catalog.staff_pages(s).items():
        calls += [(n, "staff:" + page, c) for n, c in pcalls]
    calls += [(n, "cron", c) for n, c in catalog.cron_calls(s)]
    calls += [(n, "gated(off by default)", c) for n, c in catalog.gated_calls(s)]
    return calls


def check_classified():
    import ast
    import pathlib
    tree = ast.parse(pathlib.Path(db.__file__).read_text(encoding="utf8"))
    public = {n.name for n in tree.body if isinstance(n, ast.FunctionDef) and not n.name.startswith("_")}
    missing = sorted(public - catalog.classified() - set(catalog.SKIP))
    if missing:
        sys.exit("unclassified db functions (add to tools/perf/catalog.py): " + ", ".join(missing))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--backend", choices=("postgres", "sqlite"), default="postgres")
    ap.add_argument("--sqlite")
    ap.add_argument("--label", default="run")
    ap.add_argument("--out", required=True)
    ap.add_argument("--destructive", action="store_true")
    args = ap.parse_args(argv)
    check_classified()
    rec, cur, reltuples, srv = Recorder(), None, {}, None
    if args.backend == "sqlite":
        config.DATABASE_URL, config.DB_PATH = "", args.sqlite
    else:
        import psycopg
        srv = common.server()
        common.use_app(srv)
        rec.install()
        raw = psycopg.connect(common.app_url(srv), options="-c search_path=eva -c statement_timeout=0")
        cur = raw.cursor()
        with common.admin(srv) as admin:
            admin.execute("SET search_path = eva")
            reltuples = reltuples_map(admin)
    s = catalog.sample()
    results = []
    for name, group, call in build_calls(s):
        try:
            entry = measure(name, group, call, rec, cur, reltuples, plans=args.backend == "postgres")
        except Exception as exc:  # class only
            entry = {"name": name, "group": group, "error": type(exc).__name__}
        results.append(entry)
        print(f"{group:18s} {name:28s} {entry.get('median_ms', 'ERR')}")
    doc = {"label": args.label, "backend": args.backend, "results": results,
           "tables": {k: v for k, v in reltuples.items() if v > BIG}}
    with open(args.out, "w", encoding="utf8") as handle:
        json.dump(doc, handle, indent=1)
    if args.backend == "postgres":
        bad = [(r["name"], st["seq_scans_big"]) for r in results for st in r.get("statements", []) if st.get("seq_scans_big")]
        print(f"\n{len(bad)} statements with a seq scan on a table over {BIG:,} rows")


if __name__ == "__main__":
    main()
