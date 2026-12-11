"""Result normalisation shared by the golden contract (tests/test_baseline_contract.py) and the differential
harness (tests/differential/). Moved unchanged from the contract test in PostgreSQL prompt 2; see the contract's
docstring for the rules. Changing anything here changes what both of them accept.
"""
import json
import re
import sqlite3
from datetime import datetime, timezone

import db

NEAR_DAYS = 400
TRIGGER_MESSAGES = set(re.findall(r"RAISE\s*\(\s*ABORT\s*,\s*'((?:[^']|'')*)'", "".join(db.MIGRATIONS)))

_TS = [(re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$"), "ts"),
       (re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3}$"), "ts.ms"),
       (re.compile(r"^\d{4}-\d{2}-\d{2}$"), "date"),
       (re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?([+-]\d{2}:?\d{2}|Z)?$"), "iso")]


def _when(text):
    for pattern, kind in _TS:
        if pattern.match(text):
            try:
                parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            except ValueError:
                return text
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            near = abs((parsed - datetime.now(timezone.utc)).days) < NEAR_DAYS
            return f"<now:{kind}>" if near else text
    return text


def normalise(value, tmp=None):
    if isinstance(value, sqlite3.Row):
        value = dict(value)
    if isinstance(value, dict):
        return {str(k): normalise(v, tmp) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [normalise(v, tmp) for v in value]
    if isinstance(value, (set, frozenset)):
        return {"__set__": sorted((normalise(v, tmp) for v in value), key=json.dumps)}
    if isinstance(value, float):
        return round(value, 6) + 0.0
    if isinstance(value, str):
        if tmp and tmp in value:
            value = value.replace(tmp, "<tmp>")
        return _when(value)
    if isinstance(value, bytes):
        return {"__bytes__": value.hex()}
    return value


def attempt(fn, *args, **kwargs):
    """The result, or {"raises": class name, "message": ours or None}."""
    try:
        return fn(*args, **kwargs)
    except (ValueError, PermissionError) as exc:
        return {"raises": type(exc).__name__, "message": str(exc)}
    except sqlite3.Error as exc:
        text = str(exc)
        return {"raises": type(exc).__name__, "message": text if text in TRIGGER_MESSAGES else None}
