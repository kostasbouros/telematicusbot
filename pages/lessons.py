"""Staff page: the V3 lesson lifecycle. proposed -> approved -> active -> retired.

A lesson changes every new conversation's prompt, so each one needs a golden-set regression case and a second
editor's approval, and activation is capped. Prefer promoting a lesson into knowledge (one source of truth).
Conversations already started keep the lessons they froze, whatever happens here.
"""
from datetime import datetime, timezone
import sqlite3

import streamlit as st

import config
import db
import lessons
from guardrails import safe_markdown
from staff import friendly_error, require_staff, staff_email, staff_nav

st.title("Lessons")
EDITOR = require_staff() == "editor"
staff_nav()
db.init_db()
ME = staff_email()

active_count, tokens = db.lesson_usage()
st.caption(f"{active_count} of {config.LESSON_MAX_ACTIVE} active lessons · ~{tokens} of {config.LESSON_MAX_TOKENS} "
           f"estimated tokens. Retire one to add one. Active lessons leave new conversations "
           f"{config.LESSON_REVIEW_DAYS} days after activation.")
if notice := st.session_state.pop("lessons_notice", None):
    st.error(notice)


def _act(action, *args):
    """Run a db or lessons action; a refusal (ValueError) is shown after the rerun."""
    try:
        action(*args)
    except (ValueError, sqlite3.Error) as exc:
        st.session_state.lessons_notice = friendly_error(exc)
    st.rerun()


def _header(lesson):
    st.markdown(f"**L{lesson['id']}** · {safe_markdown(lesson['text'])}")
    parts = [f"author {lesson['owner'] or 'unknown'}", f"~{lesson['token_estimate'] or 0} tokens"]
    if lesson["linked_case_id"]:
        parts.append(f"case {lesson['linked_case_id']}")
    if lesson["approved_by"]:
        parts.append(f"approved by {lesson['approved_by']}")
    if lesson["source_conversation_id"]:
        parts.append(f"from conversation {lesson['source_conversation_id']}")
    if lesson["promoted_revision_id"]:
        parts.append(f"promoted to knowledge r{lesson['promoted_revision_id']}")
    st.caption(" · ".join(parts))


def _proposed(lesson):
    if not EDITOR:
        return
    case_col, link_col = st.columns([3, 1])
    ids = lessons.case_ids()
    case = case_col.selectbox("Regression case", ids, key=f"case_{lesson['id']}", index=None,
                              placeholder="Pick a golden-set case")
    if link_col.button("Link case", key=f"link_{lesson['id']}", disabled=case is None):
        _act(lessons.link_case, lesson["id"], case)
    own = (lesson["owner"] or "") == (ME or "-")
    if own:
        st.caption("You wrote this lesson: another editor must approve it.")
    approve, reject = st.columns(2)
    if approve.button("Approve", key=f"approve_{lesson['id']}", disabled=own or not lesson["linked_case_id"]):
        _act(db.approve_lesson, lesson["id"], ME)
    if reject.button("Reject (retire)", key=f"reject_{lesson['id']}"):
        _act(db.retire_lesson, lesson["id"], ME)


def _approved(lesson):
    if not EDITOR:
        return
    activate, retire = st.columns(2)
    if activate.button("Activate", key=f"activate_{lesson['id']}"):
        _act(db.activate_lesson, lesson["id"], ME)
    if retire.button("Retire", key=f"retire_{lesson['id']}"):
        _act(db.retire_lesson, lesson["id"], ME)


def _active(lesson, now, categories):
    expired = lesson["expires_at"] <= now
    (st.warning if expired else st.caption)(
        f"Review by {lesson['expires_at']} UTC" + (": expired, new conversations no longer get it. Retire it, "
                                                   "or re-propose it if it is still needed." if expired else ""))
    if not EDITOR:
        return
    retire, cat_col, promote = st.columns([1, 2, 1])
    if retire.button("Retire", key=f"retire_{lesson['id']}"):
        _act(db.retire_lesson, lesson["id"], ME)
    if lesson["promoted_revision_id"] or not categories:
        return
    category = cat_col.selectbox("Knowledge category", categories, format_func=lambda c: c["name"],
                                 key=f"cat_{lesson['id']}", index=None, placeholder="Promote into…")
    if promote.button("Promote to knowledge", key=f"promote_{lesson['id']}", disabled=category is None):
        _act(db.promote_lesson, lesson["id"], category["id"], ME)


now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")  # same format as lessons.expires_at
categories = db.list_categories(include_archived=False)
by_status = {s: [x for x in db.list_lessons() if x["status"] == s] for s in ("proposed", "approved", "active",
                                                                              "retired")}
for status, title in (("proposed", "Proposed"), ("approved", "Approved, not active"), ("active", "Active")):
    st.subheader(title)
    if not by_status[status]:
        st.caption("None.")
    for lesson in by_status[status]:
        with st.container(border=True):
            _header(lesson)
            if status == "proposed":
                _proposed(lesson)
            elif status == "approved":
                _approved(lesson)
            else:
                _active(lesson, now, categories)

with st.expander(f"Retired ({len(by_status['retired'])})"):
    for lesson in by_status["retired"]:
        _header(lesson)
