"""What the data API adds to a chat turn over REAL HTTP, with concurrent clients (API prompt 7; budget docs/api/DESIGN.md 6.4a).

    python tools/perf/api_http.py --turns 100 --clients 1,4,8 --workers 1,2 [--postgres]

Starts `uvicorn eva_api.app:create_app --factory` as its own process on 127.0.0.1 (a throw-away SQLite file, or with --postgres a
throw-away database on the perf container, DATABASE_URL_PERF, tools/perf/common.py), then runs the same 8 routed calls per turn
(api_overhead.turn) from N threads through the real store client (httpx, keep-alive). The baseline is the same turn through db in
this process. SQLite needs --workers 1. Loopback has no real network latency: add the round trip of the deployment times 8 calls.
Prints percentiles and throughput only: no row, value, token or URL. The tokens exist only in this process and its child.
"""
import argparse
import hashlib
import os
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import api_overhead  # noqa: E402  (turn(), percentile(), TOKEN)

SCRATCH = "eva_perf_http"


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def wait_ready(port, child):
    import httpx
    deadline = time.time() + 60
    while time.time() < deadline:
        if child.poll() is not None:
            sys.exit("the API process exited during start-up")
        try:
            if httpx.get(f"http://127.0.0.1:{port}/readyz", timeout=2).status_code == 200:
                return
        except httpx.HTTPError:
            time.sleep(0.5)
    sys.exit("the API did not become ready in 60 s")


def start_api(port, workers, env):
    command = [sys.executable, "-m", "uvicorn", "eva_api.app:create_app", "--factory", "--host", "127.0.0.1", "--port", str(port),
               "--workers", str(workers), "--log-level", "warning", "--no-access-log"]
    child = subprocess.Popen(command, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             cwd=str(Path(__file__).resolve().parents[2]))
    wait_ready(port, child)
    return child


def stop_api(child):
    """The whole tree: on Windows terminate() kills only uvicorn's supervisor and leaves --workers N children running."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(child.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        child.terminate()
    try:
        child.wait(timeout=20)
    except subprocess.TimeoutExpired:
        child.kill()


def run_clients(store, config, db, count, turns):
    """`count` threads, each with its own chat, each doing `turns` turns; returns (per-turn ms list, wall seconds)."""
    run = uuid.uuid4().hex[:8]  # a resume hash is unique: every run gets its own
    hashes = [f"{api_overhead.HASH}-{run}-{n}" for n in range(count)]
    chats = [db.create_conversation("perf", language="en", resume_hash=h) for h in hashes]
    timings, errors, lock = [], [], threading.Lock()

    def worker(n):
        bound = store.client.bind_proofs([hashes[n]])
        mine = []
        try:
            for _ in range(turns):
                start = time.perf_counter()
                api_overhead.turn(store, chats[n])
                mine.append((time.perf_counter() - start) * 1000)
        except Exception as exc:  # noqa: BLE001  the class name is all that is kept
            errors.append(type(exc).__name__)
        finally:
            store.client.reset_proofs(bound)
        with lock:
            timings.extend(mine)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(count)]
    started = time.perf_counter()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    wall = time.perf_counter() - started
    if errors:
        print(f"  errors: {sorted(set(errors))} x{len(errors)}")
    return timings, wall


def row(label, values, wall=None):
    p = api_overhead.percentile
    text = f"{label:>26}: p50={statistics.median(values):6.1f} p95={p(values, .95):6.1f} p99={p(values, .99):6.1f} ms"
    return text + (f"  throughput={len(values) / wall:5.1f} turns/s" if wall else "")


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--turns", type=int, default=100, help="turns per client")
    parser.add_argument("--clients", default="1,4,8")
    parser.add_argument("--workers", default="1")
    parser.add_argument("--postgres", action="store_true")
    args = parser.parse_args(argv)
    clients = [int(x) for x in args.clients.split(",")]
    workers = [int(x) for x in args.workers.split(",")]
    if not args.postgres and workers != [1]:
        parser.error("SQLite is a single-writer file: use --workers 1")
    with tempfile.TemporaryDirectory(prefix="eva-perf-http-") as folder:
        env = dict(os.environ, DB_PATH=str(Path(folder) / "perf.db"), DATABASE_URL="",
                   EVA_API_CHAT_TOKEN_SHA256=hashlib.sha256(api_overhead.TOKEN.encode()).hexdigest(),
                   EVA_API_RATE_CHAT_READ="6000000,1000000", EVA_API_RATE_CHAT_WRITE="6000000,1000000")
        scratch = None
        if args.postgres:
            import common
            scratch = common.server()
            scratch.drop(SCRATCH)
            scratch.create_database(SCRATCH)
            env["DATABASE_URL"] = scratch.conninfo(SCRATCH, "eva_app")
            env["DATABASE_MIGRATOR_URL"] = scratch.conninfo(SCRATCH, "eva_migrator")
        os.environ.update({k: env[k] for k in ("DB_PATH", "DATABASE_URL") + (("DATABASE_MIGRATOR_URL",) if args.postgres else ())})
        try:
            measure(args, env, clients, workers)
        finally:
            if scratch is not None:
                import dbcore
                dbcore.close_all()
                scratch.drop(SCRATCH)


def measure(args, env, clients, workers):
    import config
    import db
    import httpx
    import store
    config.DB_PATH = env["DB_PATH"]
    if args.postgres:
        config.DATABASE_URL, config.DATABASE_MIGRATOR_URL = env["DATABASE_URL"], env["DATABASE_MIGRATOR_URL"]
    db.init_db()
    print(f"backend={'postgres' if args.postgres else 'sqlite'} turns/client={args.turns} (8 routed calls per turn)")
    direct = []
    cid = db.create_conversation("perf", language="en", resume_hash=api_overhead.HASH)
    for _ in range(args.turns):
        start = time.perf_counter()
        api_overhead.turn(db, cid)
        direct.append((time.perf_counter() - start) * 1000)
    print(row("direct, 1 client", direct, sum(direct) / 1000))
    for count in workers:
        port = free_port()
        child = start_api(port, count, env)
        http = httpx.Client(base_url=f"http://127.0.0.1:{port}", limits=httpx.Limits(
            max_connections=64, max_keepalive_connections=32, keepalive_expiry=store.client.KEEPALIVE_EXPIRY_S))  # production's policy
        previous = store.client.install(store.client.Client(http=http, token=api_overhead.TOKEN, sleep=lambda _s: None))
        config.DATA_ACCESS = "api"
        try:
            for n in clients:
                timings, wall = run_clients(store, config, db, n, args.turns)
                print(row(f"API workers={count} clients={n}", timings, wall))
        finally:
            store.client.install(previous)
            http.close()
            stop_api(child)
            config.DATA_ACCESS = "direct"


if __name__ == "__main__":
    main()
