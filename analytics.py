"""Admin page "Analytics": one overview of a date range, compared with the range just before it.

Counts and ids only (db.py does the SQL); no customer or model text. Days are UTC, both ends inclusive.
Rates use kpi.rate, so every one carries its numerator, denominator and a low-sample flag.
"""
from collections import Counter
from datetime import timedelta

import store as db
import kpi

_FMT = "%Y-%m-%d 00:00:00"


def bounds(first, last):
    """[start, end) stored-timestamp strings for the days first..last (dates)."""
    return first.strftime(_FMT), (last + timedelta(days=1)).strftime(_FMT)


def previous(first, last):
    """The range of the same length that ends the day before `first`."""
    days = (last - first).days + 1
    return first - timedelta(days=days), first - timedelta(days=1)


def _days(first, last):
    return [(first + timedelta(days=i)).isoformat() for i in range((last - first).days + 1)]


def _volume(facts, first, last):
    per_day = {d: {"day": d, "el": 0, "en": 0} for d in _days(first, last)}
    for f in facts:
        row = per_day.get(f["created_at"][:10])
        if row is not None:
            row["en" if f["language"] == "en" else "el"] += 1
    hours = Counter(int(f["created_at"][11:13]) for f in facts)
    turns = sum(f["user_turns"] for f in facts)
    return {"per_day": list(per_day.values()),
            "hours": [{"hour": h, "chats": hours.get(h, 0)} for h in range(24)],
            "languages": dict(Counter("English" if f["language"] == "en" else "Greek" for f in facts)),
            "messages_per_chat": turns / len(facts) if facts else None}


_OUTCOME = {"confirmed_resolved": "Confirmed resolved", "assumed_resolved": "Assumed resolved",
            "resolved": "Assumed resolved", "not_solved": "Not solved", "escalated": "Escalated", None: "No outcome"}


def _outcomes(facts):
    trend = Counter((f["created_at"][:10], _OUTCOME.get(f["outcome"], f["outcome"])) for f in facts)
    return [{"day": day, "outcome": outcome, "chats": n} for (day, outcome), n in sorted(trend.items())]


def _cost(usage, chats):
    total = sum(r["cost_usd"] or 0 for r in usage)
    calls = sum(r["calls"] for r in usage)
    errors = sum(r["calls"] for r in usage if r["status"] != "ok")
    by_day, by_model, reasons = Counter(), Counter(), Counter()
    for r in usage:
        by_day[(r["day"], r["model"])] += r["cost_usd"] or 0
        by_model[r["model"]] += r["calls"]
        if r["purpose"] == "reply" and r["reason"]:
            reasons[r["reason"]] += r["calls"]
    return {"total": total, "calls": calls, "per_chat": total / chats if chats else None,
            "errors": kpi.rate(errors, calls), "fallbacks": sum(r["calls"] for r in usage if r["fallback"]),
            "per_day": [{"day": d, "model": m, "cost_usd": c} for (d, m), c in sorted(by_day.items())],
            "models": [{"model": m, "calls": n} for m, n in by_model.most_common()],
            "reasons": [{"reason": r, "replies": n} for r, n in reasons.most_common(10)]}


def _content(sources, tools, facts):
    cited = Counter(i for ids in sources for i in ids)
    titles = {c["revision_id"]: c for c in db.content_by_revision_ids(list(cited))}
    top = [{"item": titles[i]["title"] if i in titles else f"r{i}", "category": titles.get(i, {}).get("category", ""),
            "revision": f"r{i}", "citations": n} for i, n in cited.most_common(10)]
    return {"top": top, "no_source": kpi.rate(sum(not ids for ids in sources), len(sources)),
            "tools": tools, "tickets": sum(bool(f["has_ticket"]) for f in facts)}


def overview(first, last):
    """Every section for the days first..last."""
    start, end = bounds(first, last)
    facts = db.conversation_facts(start, end)
    d = kpi.dashboard(start, end)
    return {"chats": len(facts), "kpi": d, "volume": _volume(facts, first, last), "outcomes": _outcomes(facts),
            "handoff_by_cause": [{"cause": c.replace("_", " "), "share": m["value"], "chats": m["num"]}
                                 for c, m in d["handoff_by_cause"].items()],
            "cost": _cost(db.usage_breakdown(start, end), len(facts)),
            "content": _content(db.reply_sources(start, end), db.tool_counts(start, end), facts)}


def delta(current, before, money=False):
    """Text for st.metric's delta, or None when the two cannot be compared (missing or low sample)."""
    if isinstance(current, dict):
        if current["value"] is None or before["value"] is None or current["low_n"] or before["low_n"]:
            return None
        return f"{(current['value'] - before['value']) * 100:+.1f} pts"
    if current is None or before is None or current == before:
        return None  # no arrow for "no change"
    return f"{current - before:+,.4f} USD" if money else f"{current - before:+,}"
