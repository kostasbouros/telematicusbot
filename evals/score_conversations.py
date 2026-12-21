"""A07: score closed conversations with the judge model. A live run costs money: without --yes it only estimates.

    python evals/score_conversations.py                    # estimate for the unscored closed chats, no API call
    python evals/score_conversations.py --yes              # score them until SCORING_MONTHLY_BUDGET_USD is reached
    python evals/score_conversations.py --export labels.csv [run.csv]   # then: python evals/calibrate.py labels.csv run.csv

Closed = ended with End chat and not deleted by the customer. Each conversation is scored once per rubric (judge model
+ prompt). Scores go to conversation_scores, never to reviews. The judge sees only the chosen language and the stored
(already redacted) transcript text, without hidden turns. A failed API call stores nothing, so the next run retries it.
labels.csv: conversations with a current human finding and a score; human = fail if any current finding has a failure
tag, else pass. run.csv: every latest score under the current rubric (the pass rate calibrate.py corrects).
"""
import csv
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import config  # noqa: E402
import db  # noqa: E402
from chatbot import ChatBot  # noqa: E402
from evalset import CONVERSATION_JUDGE_PROMPT, _sha, parse_verdict  # noqa: E402
from guardrails import strip_language_note  # noqa: E402
import store as data_store  # noqa: E402

JUDGE_MAX_TOKENS = 1500  # as run_evals.py: lower caps cut the judge off
# Estimate assumptions (not measured): 3 characters per token errs high for Greek; judge output tokens per chat.
CHARS_PER_TOKEN, JUDGE_OUT = 3, 150


def rubric_hash():
    return _sha([config.EVAL_JUDGE_MODEL, CONVERSATION_JUDGE_PROMPT])


def _text(content, user=False):
    """Visible text: the F6 language note sent to the model is not the customer's words (cut from customer turns
    only; a reply that ends with one is judged as written)."""
    strip = strip_language_note if user else (lambda t: t)
    if isinstance(content, str):
        return strip(content)
    return "\n".join(strip(b.get("text", "")) for b in content if b.get("type") == "text")


def prompt_for(conversation):
    """The judge prompt: visible customer and MatiX text only (tool results, thinking and hidden turns left out)."""
    lines = [f"{'Customer' if m['role'] == 'user' else 'MatiX'}: {_text(m['content'], m['role'] == 'user').strip()}"
             for m in db.load_messages(conversation["id"])
             if not m["hidden"] and _text(m["content"], m["role"] == "user").strip()]
    return CONVERSATION_JUDGE_PROMPT.format(language=conversation["language"] or "unknown",
                                            transcript="\n\n".join(lines))


def estimate(prompts):
    price_in, price_out = config.EVAL_JUDGE_PRICES
    return sum(len(p) / CHARS_PER_TOKEN * price_in + JUDGE_OUT * price_out for p in prompts) / 1e6


def _cost(usage):
    price_in, price_out = config.EVAL_JUDGE_PRICES
    return ((getattr(usage, "input_tokens", 0) or 0) * price_in
            + (getattr(usage, "output_tokens", 0) or 0) * price_out) / 1e6


def month_start(now=None):
    return (now or datetime.now(timezone.utc)).strftime("%Y-%m-01")


def score_pending(client=None):
    """Score unscored closed chats, stopping before one would pass the month's budget. Returns the counts."""
    bot = ChatBot(SimpleNamespace(lang="en", messages=[]), client)
    rubric, cap = rubric_hash(), config.SCORING_MONTHLY_BUDGET_USD
    spent = db.score_spend_since(month_start())
    pending = db.unscored_closed_conversations(rubric)
    done = {"pass": 0, "fail": 0, "unknown": 0, "errors": 0, "left": 0, "cost": 0.0}
    for i, conversation in enumerate(pending):
        prompt = prompt_for(conversation)
        if spent + estimate([prompt]) > cap:
            done["left"] = len(pending) - i
            break
        try:
            text, usage = bot.judge(prompt, JUDGE_MAX_TOKENS)
        except ValueError:
            raise  # the judge is a reply model: a setup error, not a failed call
        except Exception:  # nothing stored, retried next run; no text from the error
            done["errors"] += 1
            continue
        verdict, cost = parse_verdict(text)[0], _cost(usage)
        db.add_score(conversation["id"], verdict, config.EVAL_JUDGE_MODEL, rubric, cost)
        spent += cost
        done[verdict] += 1
        done["cost"] += cost
    return done


def export(labels_path, run_path=None):
    """Write calibrate.py's inputs. Returns (labelled, scored)."""
    rubric = rubric_hash()
    scores = {s["conversation_id"]: s["verdict"] for s in db.latest_scores() if s["rubric_hash"] == rubric}
    human = {}
    for r in db.current_reviews(list(scores)):
        failed = r["tag"] in config.FAILURE_TAGS or human.get(r["conversation_id"]) == "fail"
        human[r["conversation_id"]] = "fail" if failed else "pass"
    with open(labels_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["case_id", "human", "judge"])
        writer.writerows([cid, h, scores[cid]] for cid, h in sorted(human.items()))
    if run_path:
        with open(run_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["case_id", "verdict"])
            writer.writerows(sorted(scores.items()))
    return len(human), len(scores)


def main(argv=None):
    """D9: an operator tool owns its database. The app modules it uses (chatbot, prompts, app_settings) reach db in this
    process inside store.local_process(); the chat and the portal never can (store/__init__.py)."""
    with data_store.local_process():
        return _main(argv)


def _main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    db.init_db()
    if args[:1] == ["--export"]:
        if len(args) < 2:
            sys.exit(__doc__)
        labelled, scored = export(*args[1:3])
        print(f"{labelled} conversations with a human finding and a score; {scored} scored under this rubric.")
        return
    pending = db.unscored_closed_conversations(rubric_hash())
    cap, spent = config.SCORING_MONTHLY_BUDGET_USD, db.score_spend_since(month_start())
    print(f"{len(pending)} closed conversations to score with {config.EVAL_JUDGE_MODEL}: "
          f"about ${estimate([prompt_for(c) for c in pending]):.2f}.")
    print(f"This month: ${spent:.2f} of the ${cap:.2f} scoring budget spent" + (" (0 = scoring off)." if not cap else "."))
    if "--yes" not in args:
        print("Estimate only, no API call. Add --yes to score (costs money).")
        return
    done = score_pending()
    print(f"Scored: {done['pass']} pass, {done['fail']} fail, {done['unknown']} unknown, ${done['cost']:.2f}. "
          f"Failed calls: {done['errors']}. Left for next month's budget: {done['left']}.")


if __name__ == "__main__":
    main()
