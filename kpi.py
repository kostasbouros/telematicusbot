"""V2: the weekly review sample and the KPI dashboard (pages/review.py). No SQL here: counts come from db.py.

Rules the dashboard keeps:
- Confirmed-resolved (the customer said yes at End chat) and assumed-resolved (ended without saying, or before V2)
  are separate numbers. Nothing here adds them together.
- Every rate carries its numerator and denominator; a denominator under config.KPI_MIN_N is marked low_n.
- A gain in handoff rate or cost is paired with thumbs-down, repeat contact and missed handoffs (paired_warnings).
Weeks are ISO weeks in UTC, matching the stored timestamps ([CONFIRM] docs/OPEN_ITEMS.md: Europe/Athens instead?).
"""
import random
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone

import config
import store as db

_FMT = "%Y-%m-%d %H:%M:%S"


def week_of(day):
    """'YYYY-Www' (ISO week) of a date or datetime."""
    year, week, _ = day.isocalendar()
    return f"{year}-W{week:02d}"


def week_bounds(week):
    """[start, end) of an ISO week as stored-timestamp strings (UTC)."""
    year, number = week.split("-W")
    monday = date.fromisocalendar(int(year), int(number), 1)
    return monday.strftime(_FMT), (monday + timedelta(days=7)).strftime(_FMT)


def previous_week(week):
    start, _ = week_bounds(week)
    return week_of(datetime.strptime(start, _FMT) - timedelta(days=1))


def rate(num, den):
    """A rate with its numerator and denominator. value is None when there is nothing to divide by."""
    return {"num": num, "den": den, "value": num / den if den else None, "low_n": den < config.KPI_MIN_N}


# --- weekly sample ------------------------------------------------------------------------------------------

def _now(now):
    return (now or datetime.now(timezone.utc)).strftime(_FMT)


def _handoff(f):
    return bool(f["handoff_reason"] or f["has_ticket"])


def sample_reasons(f, now=None):
    """Why a conversation must be in the sample (empty list: only by random draw)."""
    reasons = []
    if f["rating"] == -1 or f["reply_down"]:
        reasons.append("thumbs_down")
    if _handoff(f):
        reasons.append("handoff")
    if f["outcome"] == "not_solved":
        reasons.append("not_solved")
    idle_since = (datetime.strptime(_now(now), _FMT) - timedelta(hours=config.ABANDON_AFTER_HOURS)).strftime(_FMT)
    if (f["outcome"] is None and not _handoff(f) and f["user_turns"] >= config.ABANDON_MIN_TURNS
            and f["last_message_at"] < idle_since):
        reasons.append("abandoned")
    return reasons


def _stratified(pool, n, rng):
    """n conversations from pool, each language getting its share of n (largest remainder)."""
    if n >= len(pool):
        return list(pool)
    groups = defaultdict(list)
    for f in pool:
        groups[f["language"]].append(f)
    exact = {lang: n * len(g) / len(pool) for lang, g in groups.items()}
    quota = {lang: int(x) for lang, x in exact.items()}
    for lang in sorted(exact, key=lambda k: (quota[k] - exact[k], k))[: n - sum(quota.values())]:
        quota[lang] += 1
    return [f for lang in sorted(groups) for f in rng.sample(groups[lang], quota[lang])]


def weekly_sample(week, n=None, now=None):
    """Every thumbs-down, handoff, not-solved and abandoned conversation of the week, plus n random others
    stratified by language. The same week always gives the same draw. Customer-deleted chats are left out
    ([COUNSEL] docs/OPEN_ITEMS.md). Returns [{conversation_id, language, created_at, reasons}] by id."""
    n = config.REVIEW_RANDOM_SAMPLE if n is None else n
    start, end = week_bounds(week)
    facts = [f for f in db.conversation_facts(start, end) if not f["deleted_at"]]
    picked = {f["id"]: (f, r) for f in facts if (r := sample_reasons(f, now))}
    pool = [f for f in facts if f["id"] not in picked]
    for f in _stratified(pool, n, random.Random(week)):
        picked[f["id"]] = (f, ["random"])
    return [{"conversation_id": cid, "language": f["language"], "created_at": f["created_at"], "reasons": r}
            for cid, (f, r) in sorted(picked.items())]


# --- dashboard ----------------------------------------------------------------------------------------------

def _review_state(ids):
    """{conversation_id: (set of current tags, intent)}; the intent is the latest current one that is set."""
    state = {}
    for r in db.current_reviews(ids):
        tags, intent = state.get(r["conversation_id"], (set(), None))
        state[r["conversation_id"]] = (tags | {r["tag"]}, r["intent"] or intent)
    return state


def _sample_rates(facts, reviews):
    with_handoff = [f["id"] for f in facts if f["id"] in reviews and _handoff(f)]
    without = [f["id"] for f in facts if f["id"] in reviews and not _handoff(f)]
    return {
        "reviewed": len(reviews),
        "missed_handoff": rate(sum("missed_handoff" in reviews[c][0] for c in without), len(without)),
        "escalation_precision": rate(sum("unnecessary_handoff" not in reviews[c][0] for c in with_handoff),
                                     len(with_handoff)),
    }


def _fallback_by_intent(facts, reviews):
    sums = defaultdict(lambda: [0, 0])
    for f in facts:
        intent = reviews.get(f["id"], (None, None))[1]
        if intent:
            sums[intent][0] += f["fallback_replies"]
            sums[intent][1] += f["checked_replies"]
    return {intent: rate(*s) for intent, s in sorted(sums.items())}


def dashboard(start, end):
    """Every V2 KPI for conversations created in [start, end). Zero conversations give rates with value None."""
    facts = db.conversation_facts(start, end)
    engaged = len(facts)
    outcomes = Counter(f["outcome"] for f in facts)
    confirmed = sum(outcomes[o] for o in config.CONFIRMED_OUTCOMES)
    causes = Counter(f["handoff_reason"] or "ticket_only" for f in facts if _handoff(f))
    rated = [f for f in facts if f["rating"] is not None or f["reply_ratings"]]
    reviews = _review_state([f["id"] for f in facts])
    cost = sum(f["cost_usd"] for f in facts)
    out = {
        "engaged": engaged,
        "confirmed_resolved": rate(confirmed, engaged),
        "assumed_resolved": rate(sum(outcomes[o] for o in config.ASSUMED_OUTCOMES), engaged),
        "not_solved": rate(outcomes["not_solved"], engaged),
        "escalated": rate(outcomes["escalated"], engaged),
        "no_outcome": rate(outcomes[None], engaged),
        "handoff": rate(sum(causes.values()), engaged),
        "handoff_by_cause": {cause: rate(n, engaged) for cause, n in sorted(causes.items())},
        "thumbs_response": rate(len(rated), engaged),
        "thumbs_down": rate(sum(f["rating"] == -1 or f["reply_down"] > 0 for f in rated), len(rated)),
        "fallback": rate(sum(f["fallback_replies"] for f in facts), sum(f["checked_replies"] for f in facts)),
        "fallback_by_intent": _fallback_by_intent(facts, reviews),
        "repeat_contact": rate(*db.repeat_contacts(start, end, config.REPEAT_CONTACT_DAYS)),
        "repeat_contact_device": (rate(*db.repeat_contacts_by_device(start, end, config.REPEAT_CONTACT_DAYS))
                                  if config.REPEAT_CONTACT_USE_IP else None),
        "cost_usd": cost,
        "cost_per_confirmed": {"num": cost, "den": confirmed, "value": cost / confirmed if confirmed else None,
                               "low_n": confirmed < config.KPI_MIN_N},
    }
    return out | _sample_rates(facts, reviews)


PRIMARY = {"handoff": "Handoff rate", "cost_per_confirmed": "Cost per confirmed-resolved conversation"}
GUARDRAILS = {"thumbs_down": "thumbs-down rate", "repeat_contact": "repeat contact",
              "missed_handoff": "missed-handoff rate"}


def _comparable(a, b):
    return all(m["value"] is not None and not m["low_n"] for m in (a, b))


def paired_warnings(current, previous):
    """A gain (lower) in handoff rate or cost is suspect when a guardrail got worse (higher) in the same week.
    Low-n or empty metrics are not compared."""
    warnings = []
    for key, label in PRIMARY.items():
        if not _comparable(current[key], previous[key]) or current[key]["value"] >= previous[key]["value"]:
            continue
        worse = [name for g, name in GUARDRAILS.items()
                 if _comparable(current[g], previous[g]) and current[g]["value"] > previous[g]["value"]]
        if worse:
            warnings.append(f"{label} improved, but {', '.join(worse)} got worse.")
    return warnings
