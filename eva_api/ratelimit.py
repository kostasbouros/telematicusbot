"""In-process token buckets per (token, class) for the API itself (DESIGN 6.3). Separate from the customer limits in
limits.py. With several Postgres workers each worker has its own buckets, so the effective limit is times the worker count."""
import threading
import time

from eva_api import settings

_LOCK = threading.Lock()
_BUCKETS = {}  # (token id, class) -> [tokens, updated monotonic]


def take(token_id, name, now=None):
    """None when allowed, else the seconds to wait."""
    per_minute, burst = settings.rate_limit(name)
    now = time.monotonic() if now is None else now
    with _LOCK:
        entry = _BUCKETS.setdefault((token_id, name), [burst, now])
        entry[0] = min(burst, entry[0] + (now - entry[1]) * per_minute / 60.0)
        entry[1] = now
        if entry[0] >= 1:
            entry[0] -= 1
            return None
        return max(1, int((1 - entry[0]) * 60.0 / per_minute) + 1)


def reset():
    with _LOCK:
        _BUCKETS.clear()
