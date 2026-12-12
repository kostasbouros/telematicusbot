"""The JSON codec, both directions (docs/api/DESIGN.md section 2): stdlib json, so what db returned comes back as the
same Python types. A JSON `1` stays int and `1.0` stays float. NaN/Infinity and ints beyond 2^53 are refused, not rounded."""
import json

import db

MAX_SAFE_INT = 2 ** 53


def _int(text):
    value = int(text)
    if abs(value) >= MAX_SAFE_INT:
        raise ValueError("integer too large for the wire")
    return value


def _constant(_name):
    raise ValueError("NaN and Infinity are not valid values")


def loads(data):
    """bytes or str from the API -> Python. Any decoding problem is db.DBError('unexpected API response')."""
    try:
        return json.loads(data, parse_int=_int, parse_constant=_constant)
    except (ValueError, UnicodeDecodeError):  # json.JSONDecodeError is a ValueError
        raise db.DBError("unexpected API response") from None


def dumps(value):
    """Python -> request body bytes. A set becomes a sorted array (DESIGN 2); a tuple is an array."""
    return json.dumps(value, ensure_ascii=False, allow_nan=False, default=_default, separators=(",", ":")).encode("utf-8")


def _default(value):
    if isinstance(value, (set, frozenset)):
        return sorted(value)
    raise TypeError(f"{type(value).__name__} is not JSON serialisable")


def field(body, name, kind):
    """body[name], which must be a `kind` (bool is not an int): the route's declared return type, checked."""
    value = body.get(name) if isinstance(body, dict) else None
    if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
        raise db.DBError("unexpected API response")
    return value


def to_set(values):
    """A sorted array back into the set db returns (verified_customer_ids)."""
    if not isinstance(values, list):
        raise db.DBError("unexpected API response")
    return set(values)
