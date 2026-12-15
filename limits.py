"""O3 budgets and abuse limits. No SQL here (db.py) and no model calls (chatbot.ChatBot).

- Global budget: spend per UTC day and calendar month from usage_log against DAILY_BUDGET_USD / MONTHLY_BUDGET_USD.
  At BUDGET_ALERT_RATIO of a cap: one alert per period. At 100%: degraded mode (no model answers).
- Conversation caps: soft (tier 1 only, a person offered) and hard (no model answers).
- Rate limits: token buckets per browser session and per client IP, in SQLite so every Streamlit thread shares them.
- client_ip: the client address from proxy-set headers only.

Every number is a placeholder: [CONFIRM] docs/OPEN_ITEMS.md.
"""
import datetime
import hashlib
import logging

import config
import store as db  # the data API: the app has no other way to its data

log = logging.getLogger(__name__)
OK, ALERT, DEGRADED = "ok", "alert", "degraded"
_RANK = {OK: 0, ALERT: 1, DEGRADED: 2}


def _periods(now):
    """(period label, start, end) for today and this month, UTC, as usage_log.created_at compares them."""
    day = now.date()
    month = day.replace(day=1)
    next_month = (month + datetime.timedelta(days=32)).replace(day=1)
    return [(f"day:{day}", config.DAILY_BUDGET_USD, str(day), str(day + datetime.timedelta(days=1))),
            (f"month:{month:%Y-%m}", config.MONTHLY_BUDGET_USD, str(month), str(next_month))]


def budget_state(now=None):
    """{"level": ok | alert | degraded, "periods": [{period, spend, cap, level}]}. Records each crossing once
    (db.budget_alerts) and logs it once; staff pages show the rows. Caps that are not set are skipped."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    periods, level = [], OK
    for period, cap, start, end in _periods(now):
        if not cap:
            continue
        spend = db.spend_between(start, end)
        current = DEGRADED if spend >= cap else ALERT if spend >= cap * config.BUDGET_ALERT_RATIO else OK
        if current != OK and db.record_budget_alert(period, current, spend, cap):
            # Ids and amounts only. This line is the alert: route it to the on-call channel from the log pipeline.
            log.warning("budget_%s", current, extra={"period": period, "spend_usd": round(spend, 4), "cap_usd": cap})
        periods.append({"period": period, "spend": spend, "cap": cap, "level": current})
        level = max(level, current, key=_RANK.get)
    return {"level": level, "periods": periods}


def unset_budget_warnings():
    """Startup warnings for caps that are off (staff-facing, like routing.retirement_warnings)."""
    missing = [name for name in ("DAILY_BUDGET_USD", "MONTHLY_BUDGET_USD") if not getattr(config, name)]
    return [f"{name} is not set: no global spend cap, so the provider's own limit is the only stop."
            for name in missing]


def conversation_level(conversation_id):
    """ok | soft | hard for this conversation's logged spend. A chat with no id yet has spent nothing."""
    if conversation_id is None:
        return OK
    spend = db.conversation_spend(conversation_id)
    if config.CONVERSATION_HARD_CAP_USD and spend >= config.CONVERSATION_HARD_CAP_USD:
        return "hard"
    if config.CONVERSATION_SOFT_CAP_USD and spend >= config.CONVERSATION_SOFT_CAP_USD:
        return "soft"
    return OK


def ip_key(ip):
    """The bucket key for an IP: a hash, so rate_buckets never holds a raw address ([COUNSEL] it is still
    pseudonymous personal data; rows are pruned after a day)."""
    return "ip:" + hashlib.sha256(ip.encode()).hexdigest()[:32]


def admit(session_key, ip, now=None):
    """True if this request may go on: both the session's and the IP's bucket give a token.
    The session is charged first; a refused session does not spend the IP's token."""
    if not db.take_token(f"session:{session_key}", config.RATE_SESSION_BURST, config.RATE_SESSION_PER_MIN / 60, now):
        return False
    return not ip or db.take_token(ip_key(ip), config.RATE_IP_BURST, config.RATE_IP_PER_MIN / 60, now)


def client_ip(headers, direct_ip, hops=None):
    """The client's address, trusting only what our own proxies set. hops=0: the direct peer, and X-Forwarded-For is
    ignored (a browser can send any value). hops=N: the N-th entry from the right, the one our outermost proxy
    appended; entries left of it are whatever the client claimed. Too few entries: the leftmost one we have."""
    hops = config.TRUSTED_PROXY_HOPS if hops is None else hops
    direct = direct_ip if isinstance(direct_ip, str) and direct_ip else None
    if hops <= 0:
        return direct
    chain = [part.strip() for part in (headers.get("X-Forwarded-For") or "").split(",") if part.strip()]
    if not chain:
        return direct
    return chain[-min(hops, len(chain))]
