"""Load test: N simulated customers plus M staff sessions against the perf database (prompt 9, item 3).

    python tools/perf/load.py --customers 50 --staff 5 --minutes 10 --out <json>

Customers loop: start a chat or resume one, then turns, each turn = the per-turn db calls of chatbot.py/limits.py, with a
think time between turns (the model call is not simulated: no connection is held across it, DESIGN 6.1). Staff loop:
open a page (one of the staff page call sets), pause, next page. Latency is timed around each db.* call; a turn's DB time
is the sum of its calls. Pool wait comes from ConnectionPool.get_stats() deltas, connections from pg_stat_activity.
Output has function names, counts, milliseconds and error classes only.
"""
import argparse
import collections
import json
import random
import threading
import time

import common  # noqa: E402

import db  # noqa: E402
import dbcore  # noqa: E402
import catalog  # noqa: E402

LOCK = threading.Lock()
LAT = collections.defaultdict(list)       # (group, function) -> ms
TURN_MS, PAGE_MS = [], collections.defaultdict(list)
ERRORS = collections.Counter()
STOP = threading.Event()


def timed(group, name, call):
    started = time.perf_counter()
    try:
        call()
    except Exception as exc:  # class only: a driver message can hold values
        with LOCK:
            ERRORS[f"{group}/{name}: {type(exc).__name__}"] += 1
        return (time.perf_counter() - started) * 1000, False
    ms = (time.perf_counter() - started) * 1000
    with LOCK:
        LAT[(group, name)].append(ms)
    return ms, True


def customer(n, s, think):
    rng = random.Random(n)
    session = f"load-{n}"
    while not STOP.is_set():
        chat, box = catalog.new_chat_calls(s)
        opened = sum(timed("turn", name, call)[0] for name, call in chat)
        cid = box.get("cid")
        if cid is None:
            continue
        with LOCK:
            TURN_MS.append(opened)  # opening a chat is a db turn too
        for _ in range(rng.randint(3, 6)):
            total = 0.0
            calls = catalog.turn_calls(s, cid, session)
            calls = calls[:]  # take_token x2, spend x2, holder, load, append, usage, tool
            for name, call in calls:
                total += timed("turn", name, call)[0]
            if rng.random() < 0.1:
                total += sum(timed("turn", name, call)[0] for name, call in catalog.resume_calls(s, cid))
            with LOCK:
                TURN_MS.append(total)
            if STOP.wait(rng.uniform(*think)):
                return


def staff(n, s, think):
    rng = random.Random(1000 + n)
    pages = list(catalog.staff_pages(s).items())
    while not STOP.is_set():
        page, calls = rng.choice(pages)
        total = sum(timed("staff:" + page, name, call)[0] for name, call in calls)
        with LOCK:
            PAGE_MS[page].append(total)
        if STOP.wait(rng.uniform(*think)):
            return


def sampler(srv, out):
    """Connections per second from pg_stat_activity (application_name eva-app) and the pool's own wait counters."""
    import psycopg
    peak, active_peak, samples = 0, 0, 0
    with psycopg.connect(srv.conninfo(common.DBNAME), autocommit=True) as conn:
        while not STOP.wait(1.0):
            total, active = conn.execute(
                "SELECT count(*), count(*) FILTER (WHERE state <> 'idle') FROM pg_stat_activity "
                "WHERE application_name = 'eva-app' AND datname = %s", (common.DBNAME,)).fetchone()
            peak, active_peak, samples = max(peak, total), max(active_peak, active), samples + 1
    out.update(peak_connections=peak, peak_active=active_peak)


def pct(values, p):
    values = sorted(values)
    return round(values[min(len(values) - 1, int(len(values) * p))], 2) if values else None


def row(values):
    return {"n": len(values), "p50": pct(values, .5), "p95": pct(values, .95), "p99": pct(values, .99),
            "max": round(max(values), 2) if values else None}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--customers", type=int, default=50)
    ap.add_argument("--staff", type=int, default=5)
    ap.add_argument("--minutes", type=float, default=10)
    ap.add_argument("--customer-think", type=float, nargs=2, default=(3.0, 12.0), help="seconds between a customer's turns")
    ap.add_argument("--staff-think", type=float, nargs=2, default=(5.0, 20.0), help="seconds between a person's page loads")
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    srv = common.server()
    common.use_app(srv)
    s = catalog.sample()
    db.get_conversation(s["conv"])  # open the pool before the clock starts
    out = {}
    threads = [threading.Thread(target=sampler, args=(srv, out), daemon=True)]
    threads += [threading.Thread(target=customer, args=(i, s, args.customer_think), daemon=True) for i in range(args.customers)]
    threads += [threading.Thread(target=staff, args=(i, s, args.staff_think), daemon=True) for i in range(args.staff)]
    started = time.time()
    for t in threads:
        t.start()
    STOP.wait(args.minutes * 60)
    STOP.set()
    for t in threads:
        t.join(timeout=30)
    elapsed = time.time() - started
    pool = dbcore.backend()._get_pool()  # noqa: SLF001 (the load tool reads the pool's own counters)
    stats = pool.get_stats()
    result = {"seconds": round(elapsed), "customers": args.customers, "staff": args.staff, "pool_max": pool.max_size,
              "pool": {k: v for k, v in stats.items()},
              "pool_wait_avg_ms": round(stats.get("requests_wait_ms", 0) / max(1, stats.get("requests_num", 1)), 3),
              **out,
              "customer_turn_db_ms": row(TURN_MS), "staff_page_db_ms": {p: row(v) for p, v in sorted(PAGE_MS.items())},
              "functions": {f"{g}:{n}": row(v) for (g, n), v in sorted(LAT.items())},
              "errors": dict(ERRORS)}
    with open(args.out, "w", encoding="utf8") as handle:
        json.dump(result, handle, indent=1)
    print(json.dumps({k: result[k] for k in ("seconds", "pool_max", "peak_connections", "peak_active", "pool_wait_avg_ms",
                                              "customer_turn_db_ms", "staff_page_db_ms", "errors")}, indent=1))


if __name__ == "__main__":
    main()
