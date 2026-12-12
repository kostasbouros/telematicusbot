"""The one way a route calls db.*: counts and times the call, maps db exceptions to problems.
Counters live in a mutable dict held by a ContextVar, so a handler running in the thread pool still updates the
request's own counts."""
import contextvars
import time

from eva_api import problems

_STATS = contextvars.ContextVar("eva_api_db_stats", default=None)


def start_request():
    stats = {"calls": 0, "seconds": 0.0}
    _STATS.set(stats)
    return stats


def call(function, *args, **kwargs):
    stats = _STATS.get()
    started = time.perf_counter()
    try:
        return function(*args, **kwargs)
    except Exception as exc:
        problem = problems.from_db(exc)
        if problem is None:
            raise
        raise problem from None  # the db message (already sanitised) travels in problem.detail only
    finally:
        if stats is not None:
            stats["calls"] += 1
            stats["seconds"] += time.perf_counter() - started
