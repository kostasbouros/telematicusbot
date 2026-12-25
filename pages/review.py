"""Staff page (V2): the weekly review sample and the KPI dashboard.

Reviewers read real conversations and record findings (tag, severity, disposition) in the append-only `reviews`
table; a correction is a new row. Transcripts are shown as stored (display only). Customer-deleted chats are not
sampled ([COUNSEL] docs/OPEN_ITEMS.md: lawful basis for staff reading transcripts).
"""
from datetime import datetime, timezone

import streamlit as st

import config
import lesson_policy
import store as db
import kpi
import staff_grid
from staff import can, friendly_error, require_staff, staff_email, staff_nav, transcript

st.title("Weekly review")
require_staff(read="review:read")
EDITOR = can("review:write")  # findings are attributed to a person
AUDIT = can("audit:read")  # the week's sample and KPIs read conversation facts
staff_nav()

_LABEL = {t: t.replace("_", " ") for t in config.REVIEW_TAGS + config.DISPOSITIONS + config.SAMPLE_REASONS}


def _pct(metric):
    return "n/a" if metric["value"] is None else f"{metric['value']:.0%}"


_HELP = {
    "Confirmed resolved": "Chats where the customer answered “yes, solved” at End chat.",
    "Assumed resolved": "Chats ended without the customer saying whether it was solved (or before that question "
                        "existed).",
    "Not solved": "Chats where the customer said the problem was not solved.",
    "No outcome": "Chats the customer left by closing the tab, without ending them.",
    "Handoff rate": "Chats handed to a person: button, request, escalation or ticket.",
    "Missed handoffs": "Reviewed chats tagged as needing a person when none was offered.",
    "Escalation precision": "Of the reviewed escalations, the share a reviewer agreed were needed.",
    "Thumbs response rate": "Chats where the customer rated the chat or at least one reply.",
    "Thumbs-down rate": "Rated chats with a thumbs-down on the chat or any reply.",
    "Fallback rate": "Checked replies that were the static fallback instead of a real answer.",
    "Repeat contact": "Chats followed by another chat from the same contact within the window.",
    "Cost per confirmed": "Model cost of all chats in the week divided by the confirmed-resolved ones.",
}


def _tile(col, label, metric, fmt=_pct):
    """A rate with its denominator. Below config.KPI_MIN_N the value is greyed and marked low n."""
    help_text = next((h for k, h in _HELP.items() if label.startswith(k)), None)
    value = fmt(metric)
    caption = f"{metric['num']:g} / {metric['den']}" if fmt is _pct else f"{metric['den']} confirmed"
    if metric["low_n"] and metric["value"] is not None:
        col.markdown(f":gray[**{label}**]  \n:gray[{value}]", help=help_text)
        col.caption(f"{caption} · low n (< {config.KPI_MIN_N})")
    else:
        col.metric(label, value, help=help_text)
        col.caption(caption)


def _rows(rates):
    return [{"": k.replace("_", " "), "rate": _pct(m), "n": f"{m['num']} / {m['den']}",
             "low n": "yes" if m["low_n"] else ""} for k, m in rates.items()]


def _week_picker():
    this = kpi.week_of(datetime.now(timezone.utc))
    weeks = [this]
    for _ in range(11):
        weeks.append(kpi.previous_week(weeks[-1]))
    names = {w: w + (" · this week, in progress" if i == 0 else " · last week" if i == 1 else "")
             for i, w in enumerate(weeks)}
    week = st.selectbox("Week (ISO, UTC)", weeks, index=1, key="review_week",  # last complete week by default
                        format_func=names.get)
    if not kpi.weekly_sample(week):
        busy = next((w for w in weeks if w != week and kpi.weekly_sample(w)), None)
        if busy:
            st.info(f"No conversations in {week}. Conversations exist in {busy}.", icon=":material/info:")
    return week


def _short(text, n=70):
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[:n - 1] + "…"


def _links(cid, key):
    """The three optional links of a finding, as pickers: the lessons and knowledge this chat was given (frozen on it
    when it started) and the golden-set cases. Returns (case id, lesson id, revision id), each None when not picked."""
    chat = db.get_conversation(cid) or {}
    used = set(chat.get("lesson_ids") or [])
    lessons = {x["id"]: x for x in db.list_lessons() if x["id"] in used} if can("lessons:read") else {}
    revisions = {x["revision_id"]: x for x in db.content_by_revision_ids(chat.get("content_revision_ids") or [])}
    cases = lesson_policy.case_labels()
    st.caption("Links are optional. Leave a link empty unless this finding led to a fix. Pick, never type: the lists "
               "show only what this chat used, or the golden-set cases.")
    cols = st.columns(3)
    case = cols[0].selectbox(
        "Regression case", list(cases), format_func=cases.get, index=None, key=f"case_{key}",
        placeholder="None", help="A golden-set test that now covers this problem, so it cannot come back unnoticed. "
                                 "Pick one when you added or found a test for it.")
    lesson = cols[1].selectbox(
        "Lesson used in this chat", list(lessons), index=None, key=f"lesson_{key}", placeholder="None",
        format_func=lambda i: f"L{i} · {lessons[i]['status']} · {_short(lessons[i]['text'], 50)}",
        help="A short rule staff taught the bot (Lessons page) that was part of this chat's instructions. Pick it if "
             "it caused or should have prevented this problem.")
    revision = cols[2].selectbox(
        "Knowledge entry used in this chat", list(revisions), index=None, key=f"rev_{key}", placeholder="None",
        format_func=lambda i: f"r{i} · {revisions[i]['category']} · {revisions[i]['title']}",
        help="A knowledge entry (Admin > Content) the bot read in this chat. Pick it if its wording led to the wrong "
             "answer and needs editing.")
    if not lessons and not revisions:
        st.caption("This chat has no lessons or knowledge entries on record.")
    return case, lesson, revision


def _finding_form(cid, week, reason, supersedes=None):
    key = f"{cid}_{supersedes or 'new'}"
    tag = st.selectbox("Tag", config.REVIEW_TAGS, format_func=_LABEL.get, index=None, key=f"tag_{key}")
    failure = tag in config.FAILURE_TAGS
    cols = st.columns(3)
    severity = cols[0].selectbox("Severity", config.SEVERITIES, index=None, key=f"sev_{key}", disabled=not failure)
    disposition = cols[1].selectbox("Disposition", config.DISPOSITIONS, format_func=_LABEL.get, index=None,
                                    key=f"disp_{key}", disabled=not failure)
    intent = cols[2].selectbox("Intent", config.REVIEW_INTENTS, index=None, key=f"intent_{key}")
    case_id, lesson_id, revision_id = _links(cid, key)
    ready = tag is not None and (not failure or (severity is not None and disposition is not None))
    if failure and not ready:
        st.caption("A failure needs a severity and one disposition (“none” is a choice).")
    if st.button("Save finding" if supersedes is None else "Save correction", key=f"save_{key}", disabled=not ready):
        try:
            db.add_review({"conversation_id": cid, "week": week, "sample_reason": reason, "reviewer": staff_email(),
                           "tag": tag, "severity": severity if failure else None,
                           "disposition": disposition if failure else None, "intent": intent,
                           "linked_case_id": case_id, "linked_lesson_id": lesson_id,
                           "linked_revision_id": revision_id, "supersedes": supersedes})
        except (ValueError, db.DBError) as exc:
            st.error(friendly_error(exc))
        else:
            st.rerun()


def _findings(cid, week, reason):
    history = db.review_history(cid)
    editor = EDITOR and staff_email()
    fix = None
    if history:
        rows = [{"#": r["id"], "current": "yes" if r["current"] else "corrected", "tag": _LABEL[r["tag"]],
                       "severity": r["severity"], "disposition": _LABEL.get(r["disposition"]), "intent": r["intent"],
                       "case": r["linked_case_id"], "lesson": r["linked_lesson_id"],
                       "revision": r["linked_revision_id"], "replaces": r["supersedes"], "by": r["reviewer"],
                       "at (UTC)": r["created_at"]} for r in history]
        if editor:
            fix = staff_grid.pick("review.1", rows, [r["id"] for r in history])
        else:
            staff_grid.grid("review.1", rows)
    if not editor:
        st.caption("Only editors can record findings.")
        return
    st.markdown("**New finding**")
    _finding_form(cid, week, reason)
    if fix in [r["id"] for r in history if r["current"]]:
        st.markdown(f"**Correct finding #{fix}**")
        _finding_form(cid, week, reason, supersedes=fix)
    elif fix:
        st.caption(f"Finding #{fix} was already corrected: click the current one to correct it.")


def _sample(week):
    sample = kpi.weekly_sample(week)
    if not sample:
        st.caption("No conversations this week.")
        return
    reviewed = {r["conversation_id"] for r in db.current_reviews([s["conversation_id"] for s in sample])}
    st.caption(f"{len(sample)} conversations, {len(reviewed & {s['conversation_id'] for s in sample})} reviewed. "
               f"Every thumbs-down, handoff, not-solved and abandoned chat, plus {config.REVIEW_RANDOM_SAMPLE} "
               "random ones stratified by language.")
    by_id = {s["conversation_id"]: s for s in sample}
    chosen = staff_grid.pick("review.2", [{"#": s["conversation_id"], "language": s["language"], "started (UTC)": s["created_at"],
                   "why": ", ".join(_LABEL[r] for r in s["reasons"]),
                   "reviewed": "yes" if s["conversation_id"] in reviewed else ""} for s in sample],
                             list(by_id))
    if chosen:
        st.markdown(f"**Conversation #{chosen}**")
        transcript(db.get_conversation(chosen), continuations=can("inbox:read"))
        _findings(chosen, week, by_id[chosen]["reasons"][0])


def _dashboard(week):
    start, end = kpi.week_bounds(week)
    d = kpi.dashboard(start, end)
    previous = kpi.dashboard(*kpi.week_bounds(kpi.previous_week(week)))
    st.caption(f"{d['engaged']} conversations with a customer message, {start[:10]} to {end[:10]} (UTC). "
               "Denominators are shown under each rate.")
    for warning in kpi.paired_warnings(d, previous):
        st.warning(warning, icon=":material/balance:")
    st.subheader("Outcome")
    st.caption("Confirmed: the customer answered “yes” at End chat. Assumed: ended without saying (or before the "
               "question existed). The two are never added together.")
    cols = st.columns(4)
    _tile(cols[0], "Confirmed resolved", d["confirmed_resolved"])
    _tile(cols[1], "Assumed resolved", d["assumed_resolved"])
    _tile(cols[2], "Not solved", d["not_solved"])
    _tile(cols[3], "No outcome (tab closed)", d["no_outcome"])
    st.subheader("Handoffs")
    cols = st.columns(3)
    _tile(cols[0], "Handoff rate", d["handoff"])
    _tile(cols[1], "Missed handoffs (sample)", d["missed_handoff"])
    _tile(cols[2], "Escalation precision (sample)", d["escalation_precision"])
    if d["handoff_by_cause"]:
        staff_grid.grid("review.3", _rows(d["handoff_by_cause"]))
    st.subheader("Feedback, fallback, repeat contact, cost")
    cols = st.columns(4)
    _tile(cols[0], "Thumbs response rate", d["thumbs_response"])
    _tile(cols[1], "Thumbs-down rate", d["thumbs_down"])
    _tile(cols[2], "Fallback rate (replies)", d["fallback"])
    _tile(cols[3], f"Repeat contact in {config.REPEAT_CONTACT_DAYS} days", d["repeat_contact"])
    st.caption("Repeat contact is counted from ticket phone, plate or name only: a lower bound.")
    if d["repeat_contact_device"] is not None:
        _tile(st, "Repeat contact (IP + browser hash)", d["repeat_contact_device"])
    cost = d["cost_per_confirmed"]
    _tile(st, "Cost per confirmed-resolved conversation", cost,
          fmt=lambda m: "n/a" if m["value"] is None else f"${m['value']:,.4f}")
    st.caption(f"Total model cost of these conversations: ${d['cost_usd']:,.4f}.")
    st.markdown("**Fallback rate by intent** (reviewed conversations only; intent is set by the reviewer)")
    if d["fallback_by_intent"]:
        staff_grid.grid("review.4", _rows(d["fallback_by_intent"]))
    else:
        st.caption("No reviewed conversations with an intent yet.")


def _scores():
    """A07: judge verdicts on closed chats. Read-only; human findings above are never changed by them."""
    scores = db.latest_scores()
    spent = db.score_spend_since(datetime.now(timezone.utc).strftime("%Y-%m-01"))
    cap = config.SCORING_MONTHLY_BUDGET_USD
    st.caption(f"Judge ({config.EVAL_JUDGE_MODEL}) spend this month: ${spent:,.2f} of ${cap:,.2f}"
               + (" (0 = scoring off)." if not cap else ".")
               + " Scores are run by an operator with python evals/score_conversations.py and checked against "
                 "your findings with evals/calibrate.py. Trust the pass rate only after calibration.")
    if not scores:
        st.caption("No conversations scored yet.")
        return
    cols = st.columns(3)
    for col, verdict in zip(cols, ("pass", "fail", "unknown")):
        col.metric(verdict.capitalize(), sum(s["verdict"] == verdict for s in scores))
    staff_grid.grid("review.5", [{"#": s["conversation_id"], "verdict": s["verdict"], "judge": s["judge_model"],
                   "at (UTC)": s["created_at"]} for s in reversed(scores)])


if AUDIT:
    WEEK = _week_picker()
    sample_tab, kpi_tab, score_tab = st.tabs(["Weekly sample", "KPIs", "Judge scores"])
    with sample_tab:
        _sample(WEEK)
    with kpi_tab:
        _dashboard(WEEK)
else:  # the sample and the KPIs read conversation facts (audit:read); the judge scores need only review:read
    st.caption("The weekly sample and the KPIs need the audit permission.")
    (score_tab,) = st.tabs(["Judge scores"])
with score_tab:
    _scores()
