"""Analytics overview: counts per section, previous-period comparison, empty periods, admin page tab."""
from datetime import date, timedelta
from pathlib import Path

from streamlit.testing.v1 import AppTest

import analytics
import db

PAGE = str(Path(__file__).parent.parent / "pages" / "admin.py")


def _chat(language="el", outcome=None, sources=None):
    cid = db.create_conversation(language=language)
    db.append_messages(cid, [{"role": "user", "content": "hello"}])
    db.append_messages(cid, [{"role": "assistant", "content": [{"type": "text", "text": "hi"}]}],
                       model="claude-haiku-5-5", source_ids=sources)
    db.record_usage([{"conversation_id": cid, "provider": "anthropic", "model": "claude-haiku-5-5",
                      "purpose": "reply", "input_tokens": 10, "output_tokens": 5,
                      "cache_read_tokens": 0, "cache_write_tokens": 0, "cost_usd": 0.01, "reason": "cheapest capable", "status": "ok"}])
    if outcome:
        db.end_conversation(cid, outcome)
    return cid


def test_overview_counts_each_section():
    revision = db.current_content()[0]["revision_id"]
    _chat("el", "confirmed_resolved", [revision])
    _chat("en", "not_solved", [])
    cid = _chat("el")
    db.record_tool_call(cid, "escalate_to_human", "h", "ok", "claude-haiku-5-5")
    today = date.today()
    o = analytics.overview(today - timedelta(days=6), today)
    assert o["chats"] == 3
    assert o["volume"]["languages"] == {"Greek": 2, "English": 1}
    assert sum(r["el"] + r["en"] for r in o["volume"]["per_day"]) == 3
    assert o["volume"]["messages_per_chat"] == 1
    assert o["kpi"]["confirmed_resolved"]["num"] == 1
    assert abs(o["cost"]["total"] - 0.03) < 1e-9 and abs(o["cost"]["per_chat"] - 0.01) < 1e-9
    assert o["cost"]["reasons"] == [{"reason": "cheapest capable", "replies": 3}]
    assert o["content"]["top"][0]["revision"] == f"r{revision}"
    assert (o["content"]["no_source"]["num"], o["content"]["no_source"]["den"]) == (1, 2)  # NULL = not checked
    assert o["content"]["tools"] == [{"tool": "escalate_to_human", "status": "ok", "calls": 1}]


def test_empty_period_and_low_sample_deltas():
    today = date.today()
    o = analytics.overview(today - timedelta(days=29), today)
    assert o["chats"] == 0 and o["cost"]["per_chat"] is None and o["volume"]["messages_per_chat"] is None
    assert analytics.delta(o["kpi"]["handoff"], o["kpi"]["handoff"]) is None  # nothing to compare
    assert analytics.delta(5, 3) == "+2"
    assert analytics.delta(None, 3) is None
    assert analytics.delta(0, 0) is None  # no green arrow for no change
    assert analytics.previous(date(2026, 12, 8), date(2026, 12, 14)) == (date(2026, 12, 1), date(2026, 12, 7))


def test_viewer_opens_the_analytics_tab(sign_in):
    _chat("el", "confirmed_resolved")
    sign_in("ana@example.com", "viewer")
    at = AppTest.from_file(PAGE).run(timeout=30)
    assert not at.metric or "Conversations" not in [m.label for m in at.metric]  # only the chosen section runs
    at.segmented_control(key="admin_section").set_value("Analytics").run(timeout=30)
    assert not at.exception
    labels = [m.label for m in at.metric]
    assert {"Conversations", "Confirmed resolved", "Handoff rate", "Cost per conversation"} <= set(labels)
    assert all(m.help for m in at.metric)  # every number explains itself on hover
