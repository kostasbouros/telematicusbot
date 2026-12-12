"""A big synthetic SQLite database, fast (PostgreSQL prompt 8: the 1M-message rehearsal).

    python -m tests.support.etl_bulk --messages 1000000 --out <a new .db path outside the repository>

tests/support/synth.py goes through the public db.* API and needs 47 minutes for 1M messages. This writes the same
kind of rows with batched INSERTs and explicit ids, in a few minutes. Proportions follow synth.py: 10 messages per
conversation, about 1.1 usage rows per message, 5% tickets, 10% ratings, 20% scores, 20% of replies with a tool call.
All text is made of fixed fake words; phones, plates and addresses are fake.

Raw SQL: the INSERT_* statements below are the only ones (the public API cannot write this fast); the schema comes from
db.init_db()."""
import argparse
import json
import os
import random
import sqlite3
import sys
import time

import config
import db

WORDS = ("η μπαταρία του οχήματος συσκευή εντοπισμού πλατφόρμα κωδικός ειδοποίηση the device battery account "
         "password alert report install vehicle driver login platform").split()
TURNS = 5
CHUNK = 20_000
INSERT_CONVERSATION = ("INSERT INTO conversations (id, title, created_at, language, client_ip, user_agent, "
                       "seed_renderer_version, knowledge_tokens, resume_hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)")
INSERT_MESSAGE = ("INSERT INTO messages (id, conversation_id, role, content_json, created_at, model, source_ids) "
                  "VALUES (?, ?, ?, ?, ?, ?, ?)")
INSERT_USAGE = ("INSERT INTO usage_log (id, created_at, conversation_id, message_id, provider, model, purpose, "
                "input_tokens, output_tokens, cost_usd, turn_id, attempt_no, status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)")
INSERT_TOOL = "INSERT INTO tool_audit (id, created_at, conversation_id, tool, args_hash, status, model) VALUES (?, ?, ?, ?, ?, ?, ?)"
INSERT_RATING = "INSERT INTO ratings (conversation_id, value, created_at, comment) VALUES (?, ?, ?, ?)"
INSERT_SCORE = ("INSERT INTO conversation_scores (id, created_at, conversation_id, verdict, judge_model, rubric_hash, "
                "cost_usd) VALUES (?, ?, ?, ?, ?, ?, ?)")
INSERT_TICKET = ("INSERT INTO handoff_tickets (id, conversation_id, reason, summary, urgency, created_at, kind, "
                 "plate, contact_name, contact_phone, ref) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)")


def make_pool(rng, size, low, high):
    return [" ".join(rng.choice(WORDS) for _ in range(rng.randint(low, high))) for _ in range(size)]


def stamp(index, total, millis=False):
    """Spread rows over 90 days ending 2026-12-01 (fixed, so two runs make the same file)."""
    second = 1_788_220_800 + int(index / max(total, 1) * 90 * 86400)  # 2026-09-01 00:00:00 UTC
    text = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(second))
    return text + f".{index % 1000:03d}" if millis else text


def conversation_rows(rng, pools, start, count, total):
    """All rows of conversations start..start+count-1, as one dict of lists per table."""
    rows = {name: [] for name in ("conv", "msg", "usage", "tool", "rating", "score", "ticket")}
    for n in range(start, start + count):
        when, ms = stamp(n, total), stamp(n, total, True)
        rows["conv"].append((n, rng.choice(pools["user"])[:60], when, rng.choice(("el", "el", "en")),
                             f"203.0.113.{n % 250}", "Mozilla/5.0 (synthetic)", 4, 9000, f"rh-{n}"))
        add_turns(rng, pools, rows, n, when, ms)
        add_extras(rng, rows, n, when, ms)
    return rows


def add_turns(rng, pools, rows, n, when, ms):
    base = (n - 1) * 2 * TURNS
    for k in range(TURNS):
        mid = base + 2 * k + 1
        rows["msg"].append((mid, n, "user", json.dumps(rng.choice(pools["user"])), when, None, None))
        blocks = [{"type": "text", "text": rng.choice(pools["assistant"])}]
        if rng.random() < 0.3:
            blocks.insert(0, {"type": "thinking", "thinking": rng.choice(pools["thinking"]), "signature": "sig"})
        rows["msg"].append((mid + 1, n, "assistant", json.dumps(blocks), when, "claude-haiku-5-5", "[1, 2]"))
        uid = (n - 1) * 11 + 2 * k + 1
        rows["usage"].append((uid, ms, n, mid + 1, "anthropic", "claude-haiku-5-5", "screen", 300, 5, 0.001,
                              f"t{n}-{k}", 1, "ok"))
        rows["usage"].append((uid + 1, ms, n, mid + 1, "anthropic", "claude-haiku-5-5", "reply", 9000, 400, 0.002,
                              f"t{n}-{k}", 1, "ok"))
        if rng.random() < 0.2:
            rows["tool"].append(((n - 1) * TURNS + k + 1, ms, n, "lookup_device", f"h{n}-{k}", "ok", "claude-haiku-5-5"))
    rows["usage"].append(((n - 1) * 11 + 11, ms, n, base + 10, "anthropic", "claude-haiku-5-5", "reply", 9000, 100,
                          0.0005, f"t{n}-r", 2, "ok"))


def add_extras(rng, rows, n, when, ms):
    if rng.random() < 0.10:
        rows["rating"].append((n, rng.choice((-1, 1)), when, "ok"))
    if rng.random() < 0.20:
        rows["score"].append((n, ms, n, "pass", "claude-haiku-5-5", "rubric-1", 0.002))
    if rng.random() < 0.05:
        rows["ticket"].append((n, n, "model_request", "Synthetic request", "low", when, "request", f"TST-{n % 10000:04d}",
                               "Synthetic Person", f"+30 6900 {n % 1000000:06d}", f"B{n}"))


def write_chunk(conn, rows):
    conn.executemany(INSERT_CONVERSATION, rows["conv"])
    conn.executemany(INSERT_MESSAGE, rows["msg"])
    conn.executemany(INSERT_USAGE, rows["usage"])
    conn.executemany(INSERT_TOOL, rows["tool"])
    conn.executemany(INSERT_RATING, rows["rating"])
    conn.executemany(INSERT_SCORE, rows["score"])
    conn.executemany(INSERT_TICKET, rows["ticket"])


def build(path, messages, seed=1, log=print):
    """Creates `path` (migrated, with about `messages` messages) and returns the row counts."""
    saved = (config.DATABASE_URL, config.DB_PATH)
    config.DATABASE_URL, config.DB_PATH = "", str(path)
    try:
        db.init_db()
    finally:
        config.DATABASE_URL, config.DB_PATH = saved
    rng = random.Random(seed)
    pools = {"user": make_pool(rng, 3000, 5, 40), "assistant": make_pool(rng, 3000, 80, 300),
             "thinking": make_pool(rng, 1000, 150, 300)}
    chats = messages // (2 * TURNS)
    conn = sqlite3.connect(str(path))
    conn.execute("PRAGMA synchronous = OFF")
    try:
        for start in range(1, chats + 1, CHUNK // 10):
            count = min(CHUNK // 10, chats - start + 1)
            with conn:
                write_chunk(conn, conversation_rows(rng, pools, start, count, chats))
            if start // (CHUNK // 10) % 10 == 0:
                log(f"{start + count - 1} of {chats} conversations")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in ("conversations", "messages", "usage_log", "tool_audit", "handoff_tickets")}
    finally:
        conn.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--messages", type=int, required=True)
    parser.add_argument("--out", required=True, help="a new .db path outside the repository")
    args = parser.parse_args(argv)
    out = os.path.abspath(args.out)
    if os.path.exists(out):
        sys.exit("refusing to overwrite an existing file")
    if os.path.commonpath([out, os.path.abspath(".")]) == os.path.abspath("."):
        sys.exit("write the database outside the repository")
    started = time.time()
    counts = build(out, args.messages)
    print(f"{counts} in {time.time() - started:.0f}s, {os.path.getsize(out) / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
