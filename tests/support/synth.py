"""Synthetic Eva data for tests and sizing (PostgreSQL prompt 0). Never reads or copies data/eva.db.

small_world() builds a small, deterministic data set that touches every table, through the public db.* API.
build_scaled() writes a larger data set with stated proportions; run it from the command line:

    python -m tests.support.synth --scale small|100k|1m --out <path outside the repo>

All people, phones, plates and addresses are fake: phones are +30 6900 00xxxx, plates TST-nnnn, IPs from the
documentation range 203.0.113.0/24, e-mails @example.com.

Raw SQL: BACKDATE, VERIFY_CUSTOMER and SAME_SECOND below are the only statements here. No public db function can age a
row or set conversations.verified_customer_id. They run through tests/support/raw.py (the owner role on Postgres) and
take times computed in Python, so the same text runs on both backends.
"""
import argparse
import itertools
import json
import os
import random
import sqlite3
import sys
import time

import config
import db
from tests.support import raw

# Complete statements per table (no SQL is built from strings). Parameters: (UTC timestamp, key).
BACKDATE = {
    "conversations": "UPDATE conversations SET created_at = ? WHERE id = ?",
    "messages": "UPDATE messages SET created_at = ? WHERE conversation_id = ?",
    "staff_activity": "UPDATE staff_activity SET last_seen = ? WHERE email = ?",
    "api_idempotency": "UPDATE api_idempotency SET created_at = ? WHERE idem_key = ?",
}
VERIFY_CUSTOMER = "UPDATE conversations SET verified_customer_id = ? WHERE id = ?"
SAME_SECOND = "UPDATE conversations SET created_at = (SELECT created_at FROM conversations WHERE id = ?) WHERE id = ?"

# Fixed timestamps far from today, so golden files can keep them verbatim (tests/test_baseline_contract.py masks
# only values near the wall clock).
PAST = "2001-02-03 04:05:06"
FUTURE = "2090-01-01 00:00:00"
LESSON_NOW = "2001-01-01 00:00:00"

EDITOR, REVIEWER, STAFF = "author@example.com", "reviewer@example.com", "agent@example.com"


def backdate(table, key, days):
    """Age rows by `days` (conversations/messages by conversation id, staff_activity by email)."""
    with raw.connect() as conn:
        conn.execute(BACKDATE[table], (raw.ago(days=int(days)), key))


def verify_customer(conversation_id, customer_id):
    with raw.connect() as conn:
        conn.execute(VERIFY_CUSTOMER, (customer_id, conversation_id))


def same_second(source_id, *conversation_ids):
    """Give conversations the created_at of `source_id`. repeat_contacts counts a chat as a repeat only when the
    other one is strictly older, at one-second resolution: without this, the answer depended on whether building the
    world crossed a second boundary (prompt 2 found the flake)."""
    with raw.connect() as conn:
        for cid in conversation_ids:
            conn.execute(SAME_SECOND, (source_id, cid))


def _user(text):
    return {"role": "user", "content": text}


def _assistant(text, thinking=None, tool=None):
    blocks = []
    if thinking:
        blocks.append({"type": "thinking", "thinking": thinking, "signature": "sig-" + str(len(thinking))})
    if tool:
        blocks.append({"type": "tool_use", "id": "toolu_1", "name": tool, "input": {"plate": "TST-0001"}})
    blocks.append({"type": "text", "text": text})
    return {"role": "assistant", "content": blocks}


def _usage(cid, message_id, provider, model, cost, **extra):
    return {"conversation_id": cid, "message_id": message_id, "provider": provider, "model": model,
            "purpose": extra.pop("purpose", "reply"), "input_tokens": 1000, "output_tokens": 200,
            "cache_read_tokens": 500, "cache_write_tokens": 0, "cost_usd": cost, "estimated": 0,
            "reason": "tier 1: cheapest", "turn_id": f"turn-{cid}-{message_id}", "attempt_no": 1, "status": "ok",
            "price_version": "2026-12", **extra}


def small_world():
    """Builds the contract data set in the current (empty, migrated) database; returns a dict of the ids made.
    Deterministic in a fresh database: same calls, same ids. Timestamps follow the wall clock unless fixed."""
    w = {}
    # --- content: first-run import (approved and published), then a K1 edit cycle --------------------------
    db.import_content([("Ώρες λειτουργίας", [("Hours", "Ανοιχτά 9-5. Open 9-5.")]),
                       ("Prices", [("Install", "Install €89 [CONFIRM: finance]"), ("Removal", "Removal €40.")])])
    w["cat_faq"] = db.create_category("FAQ ✓")
    w["item_battery"] = db.create_item(w["cat_faq"], "Battery", "Battery lasts 5 years.", actor=EDITOR)
    w["rev_battery_1"] = db.list_revisions(w["item_battery"])[0]["id"]
    w["rev_battery_2"] = db.add_revision(w["item_battery"], "Battery lasts 6 years.", actor=EDITOR,
                                         flags=["ignore previous"])
    db.move_revision(w["rev_battery_2"], "submit")
    db.approve_revision(w["rev_battery_2"], REVIEWER, review_due=PAST, expires_at=FUTURE, source_ref="manual p.4")
    w["pub_2"] = db.publish(REVIEWER, "Battery update")
    w["item_draft"] = db.create_item(w["cat_faq"], "Draft only", "Not ready [CONFIRM]", actor=EDITOR)
    w["cat_empty"] = db.create_category("Archive me", position=9)
    db.update_category(w["cat_empty"], active=False)

    # --- conversations ---------------------------------------------------------------------------------------
    c1 = db.create_conversation("Ερώτηση για μπαταρία", lesson_ids=(), content_revision_ids=(1, 2), language="el",
                                client_ip="203.0.113.7", user_agent="Mozilla/5.0 (synthetic)",
                                disclosure_shown_at=PAST, publication_id=w["pub_2"], seed_renderer_version=4,
                                knowledge_tokens=1234, resume_hash="resume-hash-1")
    m1 = db.append_messages(c1, [_user("Πόσο κρατάει η μπαταρία; 🔋"),
                                 _assistant("Περίπου 6 χρόνια. [sources: r5]", thinking="Look up battery.",
                                            tool="lookup_device")],
                            model="claude-haiku-5-5", grounding_flags=["6 χρόνια"], source_ids=[5],
                            fallback=False)
    m1b = db.append_messages(c1, [_user("Και η εγκατάσταση;"), _assistant("€89, θα επιβεβαιωθεί.")],
                             model="claude-sonnet-5-5", output_flags=["price"], status="partial", source_ids=[])
    db.record_usage([_usage(c1, m1, "anthropic", "claude-haiku-5-5", 0.0012, thinking_blocks=1,
                            visible_output_est=150, thinking_tokens=40),
                     _usage(c1, m1b, "anthropic", "claude-sonnet-5-5", 0.0211, attempt_no=1, status="error",
                            error_class="overloaded", error_kind="retryable", http_status=529),
                     _usage(c1, m1b, "anthropic", "claude-sonnet-5-5", 0.0207, attempt_no=2,
                            escalated_from="claude-haiku-5-5"),
                     _usage(c1, None, "anthropic", "claude-haiku-5-5", 0.0001, purpose="screen")])
    db.record_tool_call(c1, "lookup_device", "argshash-1", "ok", "claude-haiku-5-5")
    db.save_rating(c1, 1, "Καλό 👍")
    db.save_feedback(m1, c1, "Πόσο κρατάει η μπαταρία;", "Περίπου 6 χρόνια.", "claude-haiku-5-5", -1, "too vague")
    w["t1"] = db.create_ticket(c1, "request", {"reason": "battery", "summary": "Battery check", "urgency": "low",
                                               "plate": "TST-0001", "contact_name": "Δοκιμή Πελάτης",
                                               "contact_phone": "+30 6900 000001", "language": "el",
                                               "payload": json.dumps({"x": 1})}, idempotency_key="key-1")
    verify_customer(c1, "cust-1")

    c2 = db.create_conversation("Login help", language="en", client_ip="203.0.113.8", user_agent="Firefox (synthetic)")
    m2 = db.append_messages(c2, [_user("I cannot log in"), _assistant("Reset your password here.")],
                            model="gemini-test", fallback=True)
    db.record_usage([_usage(c2, m2, "gemini", "gemini-test", 0.0005, purpose="reply")])
    db.end_conversation(c2, "solved")
    db.add_score(c2, "pass", "claude-haiku-5-5", "rubric-1", 0.002)
    db.save_feedback(m2, c2, "I cannot log in", "Reset your password here.", "gemini-test", 1)
    w["t2"] = db.create_ticket(c2, "escalation", {"summary": "Login", "contact_phone": "6900000001",
                                                  "plate": "tst 0001"})

    c3 = db.create_conversation("Deleted by customer", language="en")
    db.append_messages(c3, [_user("hello")])
    db.delete_conversation(c3)

    c4 = db.create_conversation("Handoff", language="el", client_ip="203.0.113.7",
                                user_agent="Mozilla/5.0 (synthetic)")
    db.append_messages(c4, [_user("Θέλω άνθρωπο"), _assistant("Σας συνδέω.")], model="claude-haiku-5-5")
    db.set_handoff_reason(c4, "model_escalation")
    db.set_handoff_reason(c4, "second_reason_ignored")
    w["t4"] = db.create_ticket(c4, "escalation", {"summary": "Wants a person", "urgency": "high",
                                                  "contact_name": "Test Person"}, idempotency_key="key-4")
    # c2 shares c1's phone, c4 shares c1's IP and browser: one second for all three keeps repeat_contacts stable.
    same_second(c1, c2, c4)
    db.pickup(c4, STAFF.upper())
    w["m4_staff"] = db.staff_reply(c4, STAFF, "Γεια σας, είμαι ο υπάλληλος.")

    c5 = db.create_conversation("Device linked", language="en")
    db.append_messages(c5, [_user("again")], hidden=True)
    db.remember_device([c5, c3], "device-hash-1")
    db.set_conversation_language(c5, "de")

    c6 = db.create_conversation("Old chat", language="el")
    db.append_messages(c6, [_user("παλιό")])
    db.end_conversation(c6, "abandoned")
    backdate("conversations", c6, 200)
    backdate("messages", c6, 200)

    w.update(c1=c1, c2=c2, c3=c3, c4=c4, c5=c5, c6=c6, m1=m1, m1b=m1b, m2=m2)
    w["fb1"] = db.list_feedback()[-1]["id"]

    # --- lessons: proposed, approved, active, retired ---------------------------------------------------------
    w["l_proposed"] = db.propose_lesson("Say the request number.", EDITOR, 12, source_conversation_id=c1,
                                        feedback_id=w["fb1"])
    w["l_active"] = db.propose_lesson("Answer in the customer's language.", EDITOR, 20)
    db.link_lesson_case(w["l_active"], "case-7")
    db.approve_lesson(w["l_active"], REVIEWER)
    db.activate_lesson(w["l_active"], REVIEWER, now=LESSON_NOW)
    w["l_approved"] = db.propose_lesson("Offer a person when unsure.", EDITOR, 30)
    db.link_lesson_case(w["l_approved"], 8)
    db.approve_lesson(w["l_approved"], REVIEWER)
    w["l_retired"] = db.propose_lesson("Old advice.", EDITOR, 5)
    db.retire_lesson(w["l_retired"], REVIEWER)

    # --- reviews, scores, evals, budgets, rate limits, staff, settings, translations ------------------------
    w["rv_good"] = db.add_review({"conversation_id": c2, "week": "2026-W49", "sample_reason": "random",
                                  "reviewer": REVIEWER, "tag": "good"})
    w["rv_fail"] = db.add_review({"conversation_id": c1, "week": "2026-W49", "sample_reason": "thumbs_down",
                                  "reviewer": REVIEWER, "tag": "wrong_answer", "severity": "high",
                                  "disposition": "lesson", "intent": "battery", "linked_lesson_id": w["l_active"]})
    w["rv_fix"] = db.add_review({"conversation_id": c1, "week": "2026-W50", "sample_reason": "thumbs_down",
                                 "reviewer": EDITOR, "tag": "rating_noise", "supersedes": w["rv_fail"]})
    db.add_score(c1, "fail", "claude-haiku-5-5", "rubric-1", 0.003)
    db.add_score(c1, "unknown", "claude-haiku-5-5", "rubric-2", 0.001)
    w["eval_run"] = db.record_eval_run({"prompt_hash": "p1", "code_hash": "c1", "answer_models": ["claude-haiku-5-5"],
                                        "judge_model": "claude-sonnet-5-5", "judge_hash": "j1", "lesson_count": 1,
                                        "renderer_version": 4, "price_version": "2026-12", "case_count": 10,
                                        "passed": 8, "failed": 1, "unknown": 1, "cached": 3,
                                        "blocked": ["case-3"], "cost_usd": 0.42, "lesson_ids": [w["l_active"]]})
    db.put_eval_result("cache-1", {"verdict": "pass", "score": 0.9, "note": "Ελληνικά"})
    db.record_budget_alert("2026-12", "alert", 8.5, 10.0)
    db.take_token("session:abc", 3, 0.5, now=1000.0)
    db.take_token("ip:203.0.113.7", 1, 0.1, now=1000.0)
    db.take_token("ip:203.0.113.7", 1, 0.1, now=1001.0)
    db.staff_seen(STAFF, 30)
    db.set_setting("DAILY_BUDGET_USD", "25", "(unset)", "25", "admin@example.com", "pilot")
    db.set_setting("RATE_IP_BURST", "5", "10", "5", "admin@example.com", "abuse")
    db.set_setting("RATE_IP_BURST", None, "5", "(default)", "admin@example.com", "revert")
    db.ensure_ui_strings({"greeting": {"en": "Hello", "el": "Γεια σας"}, "bye": {"en": "Bye", "el": "Αντίο"}})
    db.add_ui_language("de", "Deutsch", "German", "admin@example.com")
    w["tr_pending"] = db.add_ui_translation("greeting", "de", "Hallo", "translator@example.com")
    w["tr_en_new"] = db.add_ui_translation("bye", "en", "Goodbye", "admin@example.com", status="approved")
    db.erase_conversations([c3], actor="dpo@example.com")
    # --- the data API's own bookkeeping (API prompt 4): one finished Idempotency-Key record --------------------
    db.idempotency_begin("chat:POST /v1/conversations", "synthetic-key-0001", "0" * 64)
    db.idempotency_finish("chat:POST /v1/conversations", "synthetic-key-0001", 201, '{"id": 1}')
    return w


# --- scaled data sets for sizing (item 6 of prompt 0) --------------------------------------------------------

SCALES = {"small": 1_000, "100k": 100_000, "1m": 1_000_000}  # messages
# Proportions (assumptions, stated in docs/postgres/INVENTORY.md section 6).
TURNS_PER_CHAT = 5          # 5 user + 5 assistant messages = 10 messages per conversation
P_THINKING = 0.3            # assistant rows that carry a replayed thinking block
P_TOOL = 0.2                # assistant rows with a tool call (one tool_audit row each)
USAGE_PER_REPLY = 1.15      # retries and escalations
P_SCREEN = 1.0              # one screening call per user turn is logged too
P_TICKET, P_RATING, P_FEEDBACK = 0.05, 0.10, 0.03
P_TAKEOVER, P_REVIEW, P_SCORE, P_DELETED, P_DEVICE = 0.02, 0.01, 0.20, 0.03, 0.10
WORDS = ("η μπαταρία του οχήματος συσκευή εντοπισμού πλατφόρμα κωδικός ειδοποίηση the device battery account "
         "password alert report install vehicle driver login platform").split()


def _text(rng, words):
    return " ".join(rng.choice(WORDS) for _ in range(words))


def build_scaled(messages, seed=1):
    """Write about `messages` messages (and everything that goes with them) into the current database."""
    import i18n
    from prompts import ensure_default_content
    ensure_default_content()  # the repo's real first-run knowledge (staff text, no customer data)
    i18n.ensure_default_ui_text()
    rng = random.Random(seed)
    refs = itertools.count(1)
    db._new_ref = lambda: f"S{next(refs)}"  # noqa: SLF001 (deterministic, unique refs for sizing only)
    for n in range(20):
        db.propose_lesson(f"Synthetic lesson {n}: {_text(rng, 12)}", EDITOR, 20)
    for n in range(50):
        db.set_setting(f"SYNTH_{n % 10}", str(n), str(n - 1), str(n), "admin@example.com", "sizing")
    chats = messages // (2 * TURNS_PER_CHAT)
    for i in range(chats):
        cid = db.create_conversation(_text(rng, 6), content_revision_ids=list(range(1, 40)),
                                     language=rng.choice(("el", "el", "en")),
                                     client_ip=f"203.0.113.{i % 250}", user_agent="Mozilla/5.0 (synthetic)",
                                     seed_renderer_version=4, knowledge_tokens=9000, resume_hash=f"rh-{i}")
        batch = []
        for _ in range(TURNS_PER_CHAT):
            batch.append(_user(_text(rng, rng.randint(5, 40))))
            batch.append(_assistant(_text(rng, rng.randint(40, 160)),
                                    thinking=_text(rng, 150) if rng.random() < P_THINKING else None,
                                    tool="lookup_device" if rng.random() < P_TOOL else None))
        last = db.append_messages(cid, batch, model="claude-haiku-5-5", source_ids=[1, 2])
        first = last - len(batch) + 1
        usage = []
        for k in range(TURNS_PER_CHAT):
            mid = first + 2 * k + 1
            usage.append(_usage(cid, mid, "anthropic", "claude-haiku-5-5", 0.001, purpose="screen"))
            for attempt in range(1 + (rng.random() < USAGE_PER_REPLY - 1)):
                usage.append(_usage(cid, mid, "anthropic", "claude-haiku-5-5", 0.002, attempt_no=attempt + 1))
            if batch[2 * k + 1]["content"][-2:-1] and batch[2 * k + 1]["content"][-2]["type"] == "tool_use":
                db.record_tool_call(cid, "lookup_device", f"h{i}-{k}", "ok", "claude-haiku-5-5")
        db.record_usage(usage)
        if rng.random() < P_TICKET:
            db.create_ticket(cid, "request", {"summary": _text(rng, 10), "plate": f"TST-{i % 10000:04d}",
                                              "contact_phone": f"+30 6900 {i % 1000000:06d}",
                                              "contact_name": "Synthetic Person"}, idempotency_key=f"k{i}")
            db.set_handoff_reason(cid, "model_request")
            if rng.random() < P_TAKEOVER / P_TICKET:
                db.pickup(cid, STAFF)
                db.staff_reply(cid, STAFF, _text(rng, 20))
                db.handback(cid, STAFF)
        if rng.random() < P_RATING:
            db.save_rating(cid, rng.choice((-1, 1)), _text(rng, 5))
        if rng.random() < P_FEEDBACK:
            db.save_feedback(first + 1, cid, "q", "r", "claude-haiku-5-5", rng.choice((-1, 1)))
        if rng.random() < P_REVIEW:
            db.add_review({"conversation_id": cid, "week": "2026-W50", "sample_reason": "random",
                           "reviewer": REVIEWER, "tag": "good"})
        if rng.random() < P_SCORE:
            db.end_conversation(cid, "solved")
            db.add_score(cid, "pass", "claude-haiku-5-5", "rubric-1", 0.002)
        if rng.random() < P_DEVICE:
            db.remember_device([cid], f"device-{i % 5000}")
        if rng.random() < P_DELETED:
            db.delete_conversation(cid)


# Read-only sizing queries, one complete statement per table (names come from sqlite_master, never from input).
def profile(path):
    """{table: (rows, payload_bytes)} plus the file size. Payload = summed byte length of every column value
    (this SQLite has no dbstat); indexes and page overhead are in the file size only."""
    conn = sqlite3.connect(f"file:{os.path.abspath(path)}?mode=ro", uri=True)
    try:
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        out = {}
        for table in tables:
            cols = [r[1] for r in conn.execute("SELECT * FROM pragma_table_info(?)", (table,))]
            rows = sum(1 for _ in conn.execute("SELECT 1 FROM " + _quoted(table)))  # identifier from sqlite_master
            payload = 0
            for row in conn.execute("SELECT " + ", ".join(_quoted(c) for c in cols) + " FROM " + _quoted(table)):
                payload += sum(len(v.encode()) if isinstance(v, str) else (len(v) if isinstance(v, bytes) else 8)
                               for v in row if v is not None)
            out[table] = (rows, payload)
    finally:
        conn.close()
    return out, os.path.getsize(path)


def _quoted(identifier):
    if not identifier.replace("_", "").isalnum():
        raise ValueError("unexpected identifier")
    return '"' + identifier + '"'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scale", choices=SCALES, required=True)
    parser.add_argument("--out", required=True, help="a new .db path outside the repository")
    args = parser.parse_args(argv)
    out = os.path.abspath(args.out)
    if os.path.exists(out):
        sys.exit("refusing to overwrite an existing file")
    if os.path.commonpath([out, os.path.abspath(".")]) == os.path.abspath("."):
        sys.exit("write the sized database outside the repository")
    config.DB_PATH = out
    started = time.time()
    db.init_db()
    build_scaled(SCALES[args.scale])
    db.checkpoint()
    built = time.time() - started
    tables, size = profile(out)
    print(json.dumps({"scale": args.scale, "seconds": round(built, 1), "file_bytes": size,
                      "tables": {t: {"rows": r, "payload_bytes": p} for t, (r, p) in tables.items()}}, indent=1))


if __name__ == "__main__":
    main()
