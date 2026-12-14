"""EVA_API_* values, read at call time. They are database-managed settings (app_settings.SETTINGS, group Data API): the
API's own refresh puts the overrides into the environment, so a change reaches this process within the poll interval,
no restart. A value set in .env is only the default.
Tokens are configured as SHA-256 hashes only: the API never holds a raw token."""
import os

# class -> (requests per minute, burst). Defaults from docs/api/DESIGN.md 6.3; EVA_API_RATE_<CLASS>="per_minute,burst".
RATE_DEFAULTS = {"chat-read": (1200, 200), "chat-write": (600, 100), "admin-read": (600, 100),
                 "admin-write": (120, 30), "destructive": (10, 5)}
BODY_CAP_DEFAULT = 256 * 1024
# (path regex, cap in bytes): the exceptions to the default (DESIGN 6.2). Matched on the raw path, never logged.
BODY_CAPS = [(r"^/v1/conversations/\d+/messages$", 8 * 1024 * 1024)]
MAX_HEADER_BYTES = 8 * 1024


def _env(name, default=""):
    return os.environ.get(name, default).strip()


def token_hashes(kind):
    """The valid SHA-256 hex digests for 'CHAT' or 'ADMIN': the current one and the optional next one (rotation)."""
    return [h.lower() for h in (_env(f"EVA_API_{kind}_TOKEN_SHA256"), _env(f"EVA_API_{kind}_TOKEN_SHA256_NEXT")) if h]


def rate_limit(name):
    raw = _env("EVA_API_RATE_" + name.upper().replace("-", "_"))
    try:
        per_minute, burst = (float(x) for x in raw.split(","))
    except ValueError:
        return RATE_DEFAULTS[name]
    if per_minute > 0 and burst >= 1:  # 0 or negative would divide by zero in ratelimit.take; NaN fails too
        return per_minute, burst
    return RATE_DEFAULTS[name]


def settings_poll_seconds():
    try:
        return max(1.0, float(_env("EVA_API_SETTINGS_POLL_SECONDS", "5")))
    except ValueError:
        return 5.0
