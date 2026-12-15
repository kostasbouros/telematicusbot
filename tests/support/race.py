"""Race harness for tests/concurrency (PostgreSQL prompt 6, DESIGN 7): N threads released together by a barrier,
each after a random 0-5 ms jitter, for ROUNDS rounds. EVA_RACE_ROUNDS=200 is the definition-of-done run."""
import multiprocessing
import os
import random
import threading
import time

ROUNDS = int(os.environ.get("EVA_RACE_ROUNDS", "20"))


def race(fns):
    """Runs each fn in its own thread, all released together. Returns one (result, exception) pair per fn."""
    barrier, out = threading.Barrier(len(fns)), [None] * len(fns)

    def run(i, fn):
        barrier.wait()
        time.sleep(random.random() * 0.005)
        try:
            out[i] = (fn(), None)
        except Exception as exc:  # the test decides which exceptions are the documented loser's answer
            out[i] = (None, exc)

    threads = [threading.Thread(target=run, args=(i, fn)) for i, fn in enumerate(fns)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return out


def results(out):
    """The results, failing on any exception (a lock timeout or deadlock included)."""
    errors = [exc for _, exc in out if exc is not None]
    if errors:
        raise errors[0]
    return [r for r, _ in out]


def in_processes(worker, args, n):
    """Runs worker(*args, start_at) in n spawned processes that start together (round i at start_at + i * GAP)."""
    start_at = time.time() + 3  # every process is up by then
    with multiprocessing.get_context("spawn").Pool(n) as pool:
        return pool.starmap(worker, [(*args, start_at)] * n)


GAP = 1.5  # seconds between rounds of start_worker: one first start finishes well inside it


def start_worker(targets, start_at):
    """One data API instance starting up, once per round (since API prompt 8 only the API runs init_db and the first-run
    defaults, in a data process, as eva_api.app._startup does): targets are (DATABASE_URL, DB_PATH) pairs, round i starts
    at start_at + i * GAP in every process. Module level, because Windows starts processes by importing the target."""
    import config
    import db
    import dbcore
    import i18n
    import prompts
    import store
    store.mark_data_process()
    for i, (url, path) in enumerate(targets):
        time.sleep(max(0.0, start_at + i * GAP - time.time()) + random.random() * 0.005)
        config.DATABASE_URL, config.DATABASE_MIGRATOR_URL, config.DB_PATH = url, "", path
        with store.direct():
            db.init_db()
            prompts.ensure_default_content()
            i18n.ensure_default_ui_text()
        dbcore.close_all()
