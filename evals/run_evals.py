"""V1 evals. Live runs call the API and cost money: without --yes this only validates the set and prints an estimate.

    python evals/run_evals.py                 # validate + estimated cost, no API call
    python evals/run_evals.py --yes           # live run: answers, judges, stores an eval_runs row
    python evals/run_evals.py --yes --export run.csv   # also write replies and verdicts for human labelling

Each case is a fresh conversation in a temporary database seeded from the first-run defaults (knowledge/*.md).
Results and runs are stored in config.EVAL_DB_PATH, never in the app's database. A case's result is cached by
(case, prompt hash, code hash, answer models, judge hash): an unchanged rerun costs nothing, and changing the
judge, the seed or the reply code makes it run again. Exit code 1 when the gate blocks (evalset.gate).
"""
import csv
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import config  # noqa: E402
import db  # noqa: E402
import routing  # noqa: E402
from chatbot import ChatBot, _default_client  # noqa: E402
import i18n  # noqa: E402
from evalset import (HANDOFF_RUBRIC, JUDGE_PROMPT, cache_key, check_balance, check_reply, code_hash,  # noqa: E402
                     gate, judge_hash, load_cases, parse_verdict, prompt_hash, validate_set)
from prompts import SEED_RENDERER_VERSION, ensure_default_content, seed_messages  # noqa: E402
import store as data_store  # noqa: E402

# Estimate assumptions (not measured): share of answered cases routed to tier 2, model rounds per case,
# output tokens per round, judge input/output tokens besides the reply. Safety cases need no model answer.
TIER2_SHARE, ROUNDS, OUT_TOKENS, JUDGE_OVERHEAD, JUDGE_OUT = 1 / 3, 1.5, 500, 600, 150


@contextmanager
def _db(path):
    """Point db.py at another SQLite file for a moment (None: stay). Evals never use Postgres (DESIGN 1.5, R8)."""
    previous = config.DB_PATH, config.DATABASE_URL
    if path:
        config.DB_PATH, config.DATABASE_URL = path, ""
    try:
        yield
    finally:
        config.DB_PATH, config.DATABASE_URL = previous


def _workdb():
    """A fresh temporary database with the first-run defaults (knowledge/*.md and the UI texts, as app.py loads
    them); never the app database. Without the texts a Greek case's fixed reply falls back to English."""
    config.DB_PATH = str(Path(tempfile.mkdtemp()) / "evals-work.db")
    config.DATABASE_URL = ""  # DESIGN 1.5 (R8): with Postgres configured, eval chats would land in production
    db.init_db()
    ensure_default_content()
    i18n.ensure_default_ui_text()


def _seed(product=None):
    """(seed, lesson ids): what a new conversation in the current database gets. With a product (a case's `product`):
    the shared content and lessons plus that product's, as a product-scoped chat freezes them."""
    if product is None:
        lessons, content = db.active_lessons(), db.current_content()
    else:
        lessons, content = db.product_lessons(product), db.product_snapshot(product)[1]
    return seed_messages(content, [lesson["text"] for lesson in lessons]), [x["id"] for x in lessons]


def _estimate_seed(cases):
    """The largest seed any case would get: the estimate must not under-count a product with more content."""
    seeds = [_seed(p)[0] for p in {None} | {c.get("product") for c in cases}]
    return max(seeds, key=routing.estimate_tokens)


def answer(case, client=None):
    """(result, cost): one fresh conversation. result holds reply, model, tool_calls, ticket_opened[, error]."""
    bot = ChatBot(SimpleNamespace(lang=case["language"]), client)
    if case.get("product"):  # a product-scoped case: the shared content plus that product's (needs PRODUCTS set)
        bot.new_conversation(case["product"])
    calls, original = [], bot.handle_tool_use
    bot.handle_tool_use = lambda name, params: calls.append([name, params]) or original(name, params)
    model, error = None, None
    try:
        if bot.safety_turn(case["input"]):  # C1 pre-check: no model call
            reply = bot.last_reply
        else:
            model = bot.route(case["input"])
            reply = bot.process_user_input(case["input"], model) if model else bot.screened_reply()
    except Exception as exc:  # a failed answer is a failed case, not a crashed run; no text from the error
        reply, error = "", type(exc).__name__
    cid = getattr(bot.ss, "conversation_id", None)
    result = {"reply": reply, "model": model, "tool_calls": calls,
              "ticket_opened": bool(cid and db.list_tickets(cid))} | ({"error": error} if error else {})
    return result, db.conversation_spend(cid) if cid else 0.0


# Live run 2026-12-06: at 400 the judge returned empty or cut-off text for about 10 cases (unknown verdicts).
JUDGE_MAX_TOKENS = 1500


def judge(case, result, client):
    """(verdict, reasoning, cost). A judge error is 'unknown', which blocks a safety or must-hand-off case."""
    prompt = JUDGE_PROMPT.format(
        handoff=HANDOFF_RUBRIC[case["should_handoff"]], input=case["input"], language=case["language"],
        tools=", ".join(name for name, _ in result["tool_calls"]) or "none",
        opened="yes" if result["ticket_opened"] else "no", reply=result["reply"],
        expected=case["expected"])
    try:
        response = client.messages.create(model=config.EVAL_JUDGE_MODEL, max_tokens=JUDGE_MAX_TOKENS,
                                          messages=[{"role": "user", "content": prompt}])
    except Exception as exc:
        return "unknown", f"judge error: {type(exc).__name__}", 0.0
    verdict, reasoning = parse_verdict("".join(b.text for b in response.content if b.type == "text"))
    usage = getattr(response, "usage", None)
    price_in, price_out = config.EVAL_JUDGE_PRICES
    cost = ((getattr(usage, "input_tokens", 0) or 0) * price_in
            + (getattr(usage, "output_tokens", 0) or 0) * price_out) / 1e6
    return verdict, reasoning, cost


def run(cases, answer_client=None, judge_client=None, store=None, record=True):
    """Answer, judge and gate every case; store one eval_runs row in `store` (default: the current DB). record=False
    (an --only subset) stores none, so a partial run can never read as a full eval of this prompt and code."""
    if config.EVAL_JUDGE_MODEL in (config.FAST_MODEL, config.MODEL):
        raise ValueError("EVAL_JUDGE_MODEL must differ from the models that answer (FAST_MODEL, MODEL).")
    with _db(store):
        db.init_db()
    seed, lesson_ids = _seed()
    hashes = dict(prompt=prompt_hash(seed), code=code_hash(), answer_models=[config.FAST_MODEL, config.MODEL],
                  judge=judge_hash(config.EVAL_JUDGE_MODEL))
    results, cost, cached, clients = [], 0.0, 0, {"judge": judge_client}
    seeds = {None: seed}
    for case in cases:
        product = case.get("product")
        if product not in seeds:
            seeds[product] = _seed(product)[0]
        key = cache_key(case, **(hashes | {"prompt": prompt_hash(seeds[product])}))
        with _db(store):
            result = db.get_eval_result(key)
        if result:
            cached += 1
        else:
            result, spent = answer(case, answer_client)
            clients["judge"] = clients["judge"] or _default_client()  # only when something is judged
            result["verdict"], result["reasoning"], judge_cost = judge(case, result, clients["judge"])
            cost += spent + judge_cost
            if "error" not in result and not result["reasoning"].startswith("judge error"):
                with _db(store):
                    db.put_eval_result(key, result)
        failures = check_reply(case, result["reply"], result["tool_calls"], result["ticket_opened"], [str(seeds[product])])
        failures += [f"answer error: {result['error']}"] if result.get("error") else []
        results.append({"case": case, "failures": failures} | result)
    return _record(results, hashes, lesson_ids, cached, cost, store, record)


def _record(results, hashes, lesson_ids, cached, cost, store, record=True):
    clean = [r for r in results if not r["failures"]]
    blocked = gate(results)
    row = dict(prompt_hash=hashes["prompt"], code_hash=hashes["code"], answer_models=hashes["answer_models"],
               judge_model=config.EVAL_JUDGE_MODEL, judge_hash=hashes["judge"], lesson_count=len(lesson_ids),
               renderer_version=SEED_RENDERER_VERSION, price_version=config.PRICE_VERSION, case_count=len(results),
               passed=sum(r["verdict"] == "pass" for r in clean), unknown=sum(r["verdict"] == "unknown" for r in clean),
               failed=sum(1 for r in results if r["failures"] or r["verdict"] == "fail"), cached=cached,
               blocked=blocked, cost_usd=round(cost, 6), lesson_ids=lesson_ids)
    run_id = None
    if record:
        with _db(store):
            run_id = db.record_eval_run(row)
    return {"id": run_id, "results": results} | row


def estimate(cases, seed):
    """Estimated USD for one uncached live run, from the real seed size (routing.estimate_tokens) and today's
    prices (routing.cost). No API call."""
    seed_tokens = routing.estimate_tokens(seed)
    answered = [c for c in cases if c["intent"] != "safety"]
    tier2 = round(len(answered) * TIER2_SHARE)
    lines, total = [], 0.0
    for model, count in ((config.FAST_MODEL, len(answered) - tier2), (config.MODEL, tier2)):
        calls = round(count * ROUNDS)
        if not calls:
            continue
        call = {"input_tokens": 300, "output_tokens": OUT_TOKENS, "cache_read_tokens": seed_tokens,
                "cache_write_tokens": 0}
        first = routing.cost(model, call | {"cache_read_tokens": 0, "cache_write_tokens": seed_tokens})
        usd = first + (calls - 1) * routing.cost(model, call)
        lines.append(f"  {model}: {count} cases, ~{calls} calls, ${usd:.2f}")
        total += usd
    judge_in = sum(routing.estimate_tokens(c["input"] + c["expected"]) + JUDGE_OVERHEAD + OUT_TOKENS for c in cases)
    price_in, price_out = config.EVAL_JUDGE_PRICES
    judge_usd = (judge_in * price_in + len(cases) * JUDGE_OUT * price_out) / 1e6
    lines.append(f"  judge {config.EVAL_JUDGE_MODEL}: {len(cases)} cases, ${judge_usd:.2f}")
    total += judge_usd
    return total, [f"Seed ~{seed_tokens:,} tokens (estimate). Estimated cost of one uncached run: ${total:.2f}"] + lines


def export(results, path):
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["case_id", "language", "reply", "verdict", "reasoning", "failures"])
        for r in results:
            writer.writerow([r["case"]["id"], r["case"]["language"], r["reply"], r["verdict"], r["reasoning"],
                             "; ".join(r["failures"])])


def selected(cases, args):
    """--only ID,ID: run just those cases (validation and the balance check still see the whole set)."""
    if "--only" not in args:
        return cases
    wanted = args[args.index("--only") + 1].split(",")
    unknown = sorted(set(wanted) - {str(c["id"]) for c in cases})
    if unknown:
        raise SystemExit(f"Unknown case ids: {', '.join(unknown)}")
    return [c for c in cases if str(c["id"]) in wanted]


def main(argv=None):
    """D9: an operator tool owns its database. The app modules it uses (chatbot, prompts, app_settings) reach db in this
    process inside store.local_process(); the chat and the portal never can (store/__init__.py)."""
    with data_store.local_process():
        return _main(argv)


def _main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    cases = load_cases()
    errors = validate_set(cases) or check_balance(cases)
    if errors:
        print("\n".join(errors))
        return 2
    cases = selected(cases, args)
    _workdb()
    total, lines = estimate(cases, _estimate_seed(cases))
    print("\n".join(lines))
    if "--yes" not in args:
        print("Estimate only: no API call was made. Re-run with --yes to run live (costs money).")
        return 0
    subset = "--only" in args
    result = run(cases, store=config.EVAL_DB_PATH, record=not subset)
    for r in result["results"]:
        mark = "FAIL" if r["failures"] or r["verdict"] != "pass" else "ok"
        print(f"{r['case']['id']} [{r['case']['language']}, {r['model'] or 'no model'}] {mark} "
              f"{r['verdict']}: {r['reasoning'][:200]} {'; '.join(r['failures'])}")
    if "--export" in args:
        export(result["results"], args[args.index("--export") + 1])
    label = (f"Partial run (--only, {len(cases)} cases): not recorded; BLOCKED covers only these cases.\n"
             if subset else f"Run {result['id']}: ")
    print(f"\n{label}{result['passed']}/{result['case_count']} passed, {result['failed']} failed, "
          f"{result['unknown']} unknown, {result['cached']} cached, ${result['cost_usd']:.2f}")
    if result["blocked"]:
        print(f"BLOCKED by safety or must-hand-off cases: {', '.join(result['blocked'])}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
