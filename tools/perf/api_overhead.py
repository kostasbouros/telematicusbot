"""What the data API adds to one chat turn (API prompt 4; budget in docs/api/DESIGN.md 6.4a).

    python tools/perf/api_overhead.py --turns 300

Runs a throw-away SQLite database in a temp folder, and for each "turn" makes the chat's routed calls once through db and once
through store -> eva_api (in this process, test client): so the difference is the API layer itself (routing, auth, JSON codec,
proof check, middleware), WITHOUT network latency. Add the round trip of the real deployment (same host: well under 1 ms; same
region: 1-2 ms) times the call count for the real figure. Prints percentiles only: no row, value, token or URL.
"""
import argparse
import hashlib
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

TOKEN = "perf-chat-token-" + "p" * 24
HASH = "perf-resume-hash-0001"
SCRATCH = "eva_perf_api"


def percentile(values, q):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))]


def turn(db, cid):
    """The routed calls of a plain first question, in the order the app makes them (tests/test_api_budget.py counts them)."""
    db.take_token("session:perf", 100000, 1000)
    db.get_conversation(cid)
    db.takeover_holder(cid)
    db.list_conversations([cid])
    db.append_messages(cid, [{"role": "user", "content": "hello"}])
    db.record_usage([{"conversation_id": cid, "provider": "anthropic", "model": "m", "purpose": "reply", "input_tokens": 1,
                      "output_tokens": 1, "cache_read_tokens": 0, "cache_write_tokens": 0, "cost_usd": 0.0, "estimated": False}])
    db.append_messages(cid, [{"role": "assistant", "content": "hi"}])
    db.last_staff_message_id(cid)


def run(turns, folder, postgres=False):
    os.environ.update(DB_PATH=str(Path(folder) / "perf.db"), DATABASE_URL="", EVA_API_CHAT_TOKEN_SHA256=hashlib.sha256(TOKEN.encode()).hexdigest(),
                      EVA_API_RATE_CHAT_READ="6000000,1000000", EVA_API_RATE_CHAT_WRITE="6000000,1000000")
    import config
    import db
    config.DB_PATH = os.environ["DB_PATH"]
    scratch = None
    if postgres:  # a throw-away database on the perf container (DATABASE_URL_PERF): the seeded eva_perf is never touched
        import common
        scratch = common.server()
        scratch.drop(SCRATCH)
        scratch.create_database(SCRATCH)
        config.DATABASE_URL = scratch.conninfo(SCRATCH, "eva_app")
        config.DATABASE_MIGRATOR_URL = scratch.conninfo(SCRATCH, "eva_migrator")
    try:
        _measure(turns, db, config)
    finally:
        if scratch is not None:
            import dbcore
            dbcore.close_all()
            scratch.drop(SCRATCH)


def _measure(turns, db, config):
    db.init_db()
    from fastapi.testclient import TestClient

    import store
    from eva_api.app import create_app
    cid = db.create_conversation("perf", language="en", resume_hash=HASH)
    with TestClient(create_app()) as http:
        store.client.install(store.client.Client(http=http, token=TOKEN, sleep=lambda _s: None))
        config.DATA_ACCESS = "api"
        bound = store.client.bind_proofs([HASH])
        calls = []
        http.event_hooks["request"].append(lambda request: calls.append(1))
        direct, api = [], []
        for _ in range(turns):
            start = time.perf_counter()
            turn(db, cid)
            direct.append((time.perf_counter() - start) * 1000)
            calls.clear()
            start = time.perf_counter()
            turn(store, cid)
            api.append((time.perf_counter() - start) * 1000)
        store.client.reset_proofs(bound)
        per_call = len(calls)
    extra = [a - d for a, d in zip(api, direct)]
    print(f"turns={turns} api_calls_per_turn={per_call}")
    for name, values in (("direct ms", direct), ("api ms", api), ("added by API ms", extra)):
        print(f"{name:>16}: p50={statistics.median(values):.1f} p95={percentile(values, .95):.1f} p99={percentile(values, .99):.1f}")
    print(f"{'per call ms':>16}: p50={statistics.median(extra) / per_call:.2f} p95={percentile(extra, .95) / per_call:.2f}")
    print(f"{'throughput':>16}: direct={turns / (sum(direct) / 1000):.1f} turns/s api={turns / (sum(api) / 1000):.1f} turns/s")


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--turns", type=int, default=300)
    parser.add_argument("--postgres", action="store_true", help="use the perf container (needs DATABASE_URL_PERF) instead of SQLite")
    args = parser.parse_args(argv)
    turns = args.turns
    if turns < 2:
        parser.error("--turns must be at least 2")
    with tempfile.TemporaryDirectory(prefix="eva-perf-") as folder:
        run(turns, folder, args.postgres)


if __name__ == "__main__":
    main()
