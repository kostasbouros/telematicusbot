"""V2: reviews table, weekly sample, KPI dashboard. Every expected number below is worked out by hand from FIXTURE."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import config
import db
import kpi
from chatbot import ChatBot
from fakes import FakeClient, message, session, text
from tests.support import raw
from tests.support.grids import pick

PAGE = str(Path(__file__).parent.parent / "pages" / "review.py")
WEEK = kpi.previous_week(kpi.week_of(datetime.now(timezone.utc)))  # the page's default week
BASE = datetime.strptime(kpi.week_bounds(WEEK)[0], "%Y-%m-%d %H:%M:%S")
NOW = BASE + timedelta(days=12)
FMT = "%Y-%m-%d %H:%M:%S"


def _conv(lang, at, fallback=(0,), outcome=None, handoff=None, ticket=None, rating=None, reply=None, cost=0.0,
          deleted=False, ip=None):
    """One conversation `at` (hours after BASE): a user and an assistant row per fallback flag, then the extras."""
    cid = db.create_conversation(language=lang, client_ip=ip, user_agent="UA" if ip else None)
    last = None
    for flag in fallback:
        last = db.append_messages(cid, [{"role": "user", "content": "q"},
                                        {"role": "assistant", "content": [{"type": "text", "text": "a"}]}],
                                  fallback=flag)
    created = (BASE + timedelta(hours=at)).strftime(FMT)
    with raw.connect() as conn:  # test-only: put the chat in the fixture week
        conn.execute("UPDATE conversations SET created_at = ? WHERE id = ?", (created, cid))
        conn.execute("UPDATE messages SET created_at = ? WHERE conversation_id = ?", (created, cid))
    if outcome:
        db.end_conversation(cid, outcome)
    if handoff:
        db.set_handoff_reason(cid, handoff)
    if ticket:
        db.create_ticket(cid, "escalation", ticket)
    if rating:
        db.save_rating(cid, rating)
    if reply:
        db.save_feedback(last, cid, "q", "a", "m", reply)
    if cost:
        db.record_usage([{"conversation_id": cid, "message_id": last, "provider": "anthropic", "model": "m",
                          "purpose": "reply", "input_tokens": 1, "output_tokens": 1,
                          "cache_read_tokens": 0, "cache_write_tokens": 0, "cost_usd": cost}])
    if deleted:
        db.delete_conversation(cid)
    return cid


def _review(cid, tag, **fields):
    row = {"conversation_id": cid, "week": WEEK, "sample_reason": "random", "reviewer": "ana@example.com",
           "tag": tag} | fields
    return db.add_review(row)


@pytest.fixture
def fixture():
    c = {}
    c[13] = _conv("el", -62, ticket={"contact_phone": "6912345678"})  # previous week: a contact before #6
    c[1] = _conv("el", 1, outcome="confirmed_resolved", rating=1, cost=0.10)
    c[2] = _conv("el", 2, fallback=(0, 0), outcome="confirmed_resolved", cost=0.20)
    c[3] = _conv("en", 3, fallback=(1,), outcome="assumed_resolved", cost=0.05)
    c[4] = _conv("el", 4, outcome="resolved", rating=-1, cost=0.05)  # before V2: counts as assumed
    c[5] = _conv("en", 5, fallback=(1, 1), outcome="not_solved", reply=-1, cost=0.10)
    c[6] = _conv("el", 10, outcome="escalated", handoff="customer_button", ticket={"contact_phone": "6912345678"},
                 cost=0.02)
    c[7] = _conv("el", 58, fallback=(1, 1, 1), handoff="unresolved", ticket={"contact_phone": "+30 691 234 5678"},
                 cost=0.08)
    c[8] = _conv("en", 60, fallback=(0, 0, 0))  # 3 turns, no outcome, idle: abandoned
    c[9] = _conv("el", 61)
    c[10] = _conv("el", 62, deleted=True)
    c[11] = _conv("en", 63, outcome="assumed_resolved", reply=1)
    c[12] = db.create_conversation(language="el")  # no customer message: not counted
    c[14] = _conv("el", 64, handoff="tool_failure", ticket={"contact_phone": "2101234567"})
    _review(c[6], "good", intent="login", sample_reason="handoff")
    _review(c[7], "unnecessary_handoff", severity="low", disposition="routing_change", intent="battery",
            sample_reason="handoff")
    _review(c[8], "missed_handoff", severity="high", disposition="regression_case", intent="battery",
            linked_case_id="x1", sample_reason="abandoned")
    wrong = _review(c[9], "wrong_answer", severity="medium", disposition="knowledge_edit")
    _review(c[9], "good", intent="login", supersedes=wrong)
    _review(c[5], "tone", severity="low", disposition="none", sample_reason="not_solved")
    return c


# --- KPIs against hand-computed values ----------------------------------------------------------------------

def _r(num, den):
    return {"num": num, "den": den, "value": pytest.approx(num / den) if den else None,
            "low_n": den < config.KPI_MIN_N}


def test_kpis_match_hand_computed_values(fixture):
    d = kpi.dashboard(*kpi.week_bounds(WEEK))
    assert d["engaged"] == 12  # 1-11 and 14; #12 has no customer message, #13 is the week before
    assert d["confirmed_resolved"] == _r(2, 12)
    assert d["assumed_resolved"] == _r(3, 12)  # 3, 4 (legacy 'resolved'), 11
    assert d["not_solved"] == _r(1, 12) and d["escalated"] == _r(1, 12)
    assert d["no_outcome"] == _r(5, 12)  # 7, 8, 9, 10, 14
    assert d["handoff"] == _r(3, 12)
    assert d["handoff_by_cause"] == {"customer_button": _r(1, 12), "tool_failure": _r(1, 12), "unresolved": _r(1, 12)}
    assert d["thumbs_response"] == _r(4, 12)  # 1, 4 (chat ratings), 5, 11 (reply ratings)
    assert d["thumbs_down"] == _r(2, 4)  # 4, 5
    assert d["fallback"] == _r(6, 18)
    assert d["fallback_by_intent"] == {"battery": _r(3, 6), "login": _r(0, 2)}  # 9's current intent is login
    assert d["reviewed"] == 5
    assert d["missed_handoff"] == _r(1, 3)  # reviewed without a handoff: 5, 8, 9
    assert d["escalation_precision"] == _r(1, 2)  # reviewed handoffs: 6 (good), 7 (unnecessary)
    assert d["repeat_contact"] == _r(2, 3)  # 6 (after 13) and 7 (after 6 and 13); 14 is new
    assert d["repeat_contact_device"] is None  # [COUNSEL] flag off
    assert d["cost_usd"] == pytest.approx(0.60)
    assert d["cost_per_confirmed"] == {"num": pytest.approx(0.60), "den": 2, "value": pytest.approx(0.30),
                                       "low_n": True}


def test_resolved_buckets_are_never_summed(fixture):
    d = kpi.dashboard(*kpi.week_bounds(WEEK))
    assert {k for k in d if "resolved" in k} == {"confirmed_resolved", "assumed_resolved"}
    assert d["confirmed_resolved"]["num"] != d["assumed_resolved"]["num"]  # a sum would be visible in the fixture


def test_repeat_contact_by_device_only_with_the_flag(fixture, monkeypatch):
    calls = []
    monkeypatch.setattr(db, "repeat_contacts_by_device", lambda *a: calls.append(a) or (0, 0))
    kpi.dashboard(*kpi.week_bounds(WEEK))
    assert calls == []
    monkeypatch.setattr(config, "REPEAT_CONTACT_USE_IP", True)
    assert kpi.dashboard(*kpi.week_bounds(WEEK))["repeat_contact_device"]["den"] == 0 and calls


def test_repeat_contact_by_device_hashes_ip_and_browser():
    first = _conv("el", 1, ip="203.0.113.5")
    _conv("el", 30, ip="203.0.113.5")
    _conv("el", 31, ip="198.51.100.7")
    assert first and db.repeat_contacts_by_device(*kpi.week_bounds(WEEK), 7) == (1, 3)


def test_rates_below_the_minimum_are_marked_low_n():
    assert kpi.rate(3, 9) == {"num": 3, "den": 9, "value": 3 / 9, "low_n": True}
    assert kpi.rate(0, 0)["value"] is None and not kpi.rate(1, 10)["low_n"]


def test_zero_data_dashboard_has_empty_rates():
    d = kpi.dashboard(*kpi.week_bounds(WEEK))
    assert d["engaged"] == 0 and d["confirmed_resolved"]["value"] is None and d["cost_per_confirmed"]["value"] is None
    assert kpi.weekly_sample(WEEK) == [] and kpi.paired_warnings(d, d) == []


def test_paired_warning_when_a_gain_comes_with_a_worse_guardrail():
    def week(handoff, down, repeat=(0, 20), missed=(0, 20), cost=(1.0, 20)):
        return {"handoff": kpi.rate(*handoff), "thumbs_down": kpi.rate(*down), "repeat_contact": kpi.rate(*repeat),
                "missed_handoff": kpi.rate(*missed), "cost_per_confirmed": kpi.rate(*cost)}
    before = week((10, 40), (2, 20))
    assert kpi.paired_warnings(week((5, 40), (6, 20)), before) == [
        "Handoff rate improved, but thumbs-down rate got worse."]
    assert kpi.paired_warnings(week((5, 40), (1, 20)), before) == []  # gain with no harm
    assert kpi.paired_warnings(week((1, 5), (6, 20)), before) == []  # low n: not compared


# --- weekly sample ------------------------------------------------------------------------------------------

def test_weekly_sample_has_every_flagged_chat_and_a_stratified_draw(fixture):
    c = fixture
    sample = kpi.weekly_sample(WEEK, n=2, now=NOW)
    reasons = {s["conversation_id"]: s["reasons"] for s in sample}
    assert reasons[c[4]] == ["thumbs_down"] and reasons[c[5]] == ["thumbs_down", "not_solved"]
    assert reasons[c[6]] == reasons[c[7]] == reasons[c[14]] == ["handoff"]
    assert reasons[c[8]] == ["abandoned"]
    drawn = [cid for cid, r in reasons.items() if r == ["random"]]
    langs = sorted(db.get_conversation(cid)["language"] for cid in drawn)
    assert langs == ["el", "en"]  # pool: el 1, 2, 9 and en 3, 11 -> quotas 1.2 / 0.8 -> 1 each
    assert c[10] not in reasons and c[12] not in reasons  # customer-deleted; no customer message
    assert len(reasons) == len(sample)  # no duplicates
    assert kpi.weekly_sample(WEEK, n=2, now=NOW) == sample  # the same week draws the same chats
    everyone = kpi.weekly_sample(WEEK, n=12, now=NOW)
    assert {s["conversation_id"] for s in everyone} == {c[i] for i in (1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 14)}


def test_a_chat_still_in_progress_is_not_abandoned(fixture):
    c = fixture
    soon = BASE + timedelta(hours=61)  # #8's last message is one hour old
    assert c[8] not in {s["conversation_id"] for s in kpi.weekly_sample(WEEK, n=0, now=soon)}


# --- reviews table ------------------------------------------------------------------------------------------

def test_a_failure_needs_a_disposition_in_code_and_in_the_table(fixture):
    with pytest.raises(ValueError, match="disposition"):
        _review(fixture[1], "hallucination", severity="high")
    with pytest.raises(db.IntegrityError), raw.connect() as conn:
        conn.execute("INSERT INTO reviews (conversation_id, week, sample_reason, reviewer, tag, severity) "
                     "VALUES (?, ?, 'random', 'x', 'hallucination', 'high')", (fixture[1], WEEK))
    _review(fixture[1], "rating_noise")  # not a failure: no disposition needed
    with pytest.raises(ValueError):
        _review(fixture[1], "weird")


def test_reviews_are_append_only_and_corrections_are_versioned(fixture):
    c = fixture
    history = db.review_history(c[9])
    assert [(r["tag"], r["current"]) for r in history] == [("wrong_answer", False), ("good", True)]
    assert [r["tag"] for r in db.current_reviews([c[9]])] == ["good"]
    for sql in ("UPDATE reviews SET tag = 'good' WHERE id = ?", "UPDATE reviews SET disposition = 'none' WHERE id = ?",
                "DELETE FROM reviews WHERE id = ?"):
        with pytest.raises(db.IntegrityError, match="append-only"), raw.connect() as conn:
            conn.execute(sql, (history[0]["id"],))
    with pytest.raises(ValueError, match="already corrected"):
        _review(c[9], "tone", severity="low", disposition="none", supersedes=history[0]["id"])
    with pytest.raises(ValueError, match="not on this conversation"):
        _review(c[8], "tone", severity="low", disposition="none", supersedes=history[1]["id"])


def test_erasure_and_purge_keep_reviews_without_the_conversation(fixture):
    c = fixture
    db.erase_conversations([c[8]])
    with raw.connect() as conn:
        conn.execute("UPDATE conversations SET created_at = ? WHERE id = ?", (raw.ago(days=400), c[7]))
    db.purge_older_than(90)
    rows = {r["tag"]: r["conversation_id"] for r in db.current_reviews()}
    assert rows["missed_handoff"] is None and rows["unnecessary_handoff"] is None
    assert db.get_conversation(c[8]) is None and db.get_conversation(c[7]) is None


def test_review_intents_match_the_eval_intents():
    from evals.evalset import INTENTS
    assert set(config.REVIEW_INTENTS) == INTENTS and len(config.REVIEW_INTENTS) == len(INTENTS)


# --- fallback flag on stored replies ------------------------------------------------------------------------

def test_fallback_flag_is_stored_next_to_an_unchanged_reply():
    reply = "I don't know the price of that add-on."
    client = FakeClient(message(text(reply)), message(text("It is free.")))
    ss = session()
    bot = ChatBot(ss, client)
    list(bot.stream_reply("How much is the add-on?"))
    list(bot.stream_reply("And the app?"))
    with db.connect() as conn:
        rows = conn.execute("SELECT role, content_json, fallback FROM messages WHERE conversation_id = ? ORDER BY id",
                            (ss.conversation_id,)).fetchall()
    assert [(r["role"], r["fallback"]) for r in rows] == [("user", None), ("assistant", 1), ("user", None),
                                                          ("assistant", 0)]
    assert reply in rows[1]["content_json"]  # stored as sent: the flag never edits the text


# --- the staff page -----------------------------------------------------------------------------------------

def _page(sign_in, role="editor"):
    sign_in("ana@example.com", role)
    at = AppTest.from_file(PAGE).run(timeout=30)
    assert not at.exception
    return at


def test_page_renders_with_no_data(sign_in):
    at = _page(sign_in)
    assert "No conversations this week." in [c.value for c in at.caption]
    assert {m.label: m.value for m in at.metric}["Confirmed resolved"] == "n/a"


def test_page_shows_separate_buckets_with_denominators(fixture, sign_in):
    at = _page(sign_in)
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Confirmed resolved"] == "17%" and metrics["Assumed resolved"] == "25%"
    assert not any("resolved" in label.lower() and value == "42%" for label, value in metrics.items())
    assert "2 / 12" in [c.value for c in at.caption] and "3 / 12" in [c.value for c in at.caption]
    assert any("low n" in c.value for c in at.caption)  # thumbs-down 2 / 4 is greyed


def test_editor_records_a_finding_and_a_failure_needs_a_disposition(fixture, sign_in):
    cid = fixture[11]  # drawn at random (the pool is smaller than REVIEW_RANDOM_SAMPLE)
    at = _page(sign_in)
    pick(at, "review.2", cid).run(timeout=30)
    at.selectbox(key=f"tag_{cid}_new").set_value("wrong_language").run(timeout=30)
    at.selectbox(key=f"sev_{cid}_new").set_value("medium").run(timeout=30)
    assert at.button(key=f"save_{cid}_new").disabled  # no disposition yet
    at.selectbox(key=f"disp_{cid}_new").set_value("lesson").run(timeout=30)
    at.button(key=f"save_{cid}_new").click().run(timeout=30)
    assert not at.exception
    [row] = db.current_reviews([cid])
    assert (row["tag"], row["disposition"], row["reviewer"], row["sample_reason"]) == (
        "wrong_language", "lesson", "ana@example.com", "random")


def test_viewer_cannot_record_findings(fixture, sign_in):
    cid = fixture[11]
    at = _page(sign_in, role="viewer")
    pick(at, "review.2", cid).run(timeout=30)
    assert not any(b.key == f"save_{cid}_new" for b in at.button)
    assert "Only editors can record findings." in [c.value for c in at.caption]


def test_clicking_a_current_finding_opens_its_correction(fixture, sign_in):
    cid = fixture[11]
    at = _page(sign_in)
    pick(at, "review.2", cid).run(timeout=30)
    at.selectbox(key=f"tag_{cid}_new").set_value("good").run(timeout=30)
    at.button(key=f"save_{cid}_new").click().run(timeout=30)
    [first] = db.current_reviews([cid])
    assert not [b for b in at.button if b.label == "Save correction"]  # nothing opens before a click
    pick(at, "review.1", first["id"]).run(timeout=30)
    at.selectbox(key=f"tag_{cid}_{first['id']}").set_value("good").run(timeout=30)
    at.button(key=f"save_{cid}_{first['id']}").click().run(timeout=30)
    assert not at.exception
    [current] = db.current_reviews([cid])
    assert current["supersedes"] == first["id"]
    assert any("already corrected" in c.value for c in at.caption)  # the old finding is still the open row
    assert not [b for b in at.button if b.label == "Save correction"]
