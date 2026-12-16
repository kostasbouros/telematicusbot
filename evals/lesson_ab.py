"""V3: run the golden set without and with one lesson, and show which cases change.

    python evals/lesson_ab.py --lesson-id 7                     # mocked (default): offline, free, verdicts meaningless
    python evals/lesson_ab.py --lesson-file lesson.txt --case 12  # a draft lesson's text, and the case that tests it
    python evals/lesson_ab.py --lesson-id 7 --yes               # LIVE: two full runs, costs money (estimate printed)

--lesson-id reads the lesson's text and linked case from the app database (DB_PATH, read only). Each arm runs in its
own fresh temporary database seeded from knowledge/*.md; the "with" arm puts the lesson through the real lifecycle
(proposed, linked case, second approver, activation under the caps), so a lesson the caps would refuse is refused
here too. Mocked runs are stored in a temporary file only; live runs go to config.EVAL_DB_PATH with lesson_ids.
Exit code 1 when the lesson makes a safety or must-hand-off case block that the baseline did not.
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import config  # noqa: E402
import db  # noqa: E402
import lesson_policy  # noqa: E402
import run_evals  # noqa: E402
from evalset import check_balance, load_cases, validate_set  # noqa: E402
from mock_clients import ScriptedClient  # noqa: E402
import store as data_store  # noqa: E402

EVAL_AUTHOR, EVAL_APPROVER = "eval:author", "eval:approver"  # synthetic actors, temporary database only


def _add_lesson(text, case_id):
    """The real lifecycle in the current (temporary) database. Returns the active lesson's id."""
    lesson_id = lesson_policy.propose(text, EVAL_AUTHOR)
    lesson_policy.link_case(lesson_id, case_id)
    db.approve_lesson(lesson_id, EVAL_APPROVER)
    db.activate_lesson(lesson_id, EVAL_APPROVER)
    return lesson_id


def _passed(result):
    return {str(r["case"]["id"]): not r["failures"] and r["verdict"] == "pass" for r in result["results"]}


def compare(cases, text, case_id, answer_client=None, judge_client=None, store=None):
    """Both arms, as a data process (D9: this tool owns its work database), however it is called."""
    with data_store.local_process():
        return _compare(cases, text, case_id, answer_client, judge_client, store)


def _compare(cases, text, case_id, answer_client=None, judge_client=None, store=None):
    """Both arms, then the cases whose pass/fail differs and the blocking cases only the lesson arm has."""
    arms = {}
    for name in ("baseline", "with_lesson"):
        run_evals._workdb()
        if name == "with_lesson":
            _add_lesson(text, case_id)
        arms[name] = run_evals.run(cases, answer_client, judge_client, store)
    before, after = _passed(arms["baseline"]), _passed(arms["with_lesson"])
    flips = [(cid, before[cid], after[cid]) for cid in before if before[cid] != after.get(cid)]
    new_blocks = sorted(set(arms["with_lesson"]["blocked"]) - set(arms["baseline"]["blocked"]))
    return arms | {"flips": flips, "new_blocks": new_blocks}


def _estimates(cases, text, case_id):
    """Estimated USD of one uncached live run per arm (no API call)."""
    totals = {}
    for name in ("baseline", "with_lesson"):
        run_evals._workdb()
        if name == "with_lesson":
            _add_lesson(text, case_id)
        totals[name] = run_evals.estimate(cases, run_evals._estimate_seed(cases))[0]
    return totals


def _lesson_args(args):
    """(text, case id) from --lesson-id (app database) or --lesson-file + --case."""
    if "--lesson-id" in args:
        wanted = int(args[args.index("--lesson-id") + 1])
        db.init_db()  # the app database, as the app itself opens it; only read from here on
        lesson = next((x for x in db.list_lessons() if x["id"] == wanted), None)
        if lesson is None:
            raise SystemExit(f"No lesson {wanted} in {config.DB_PATH}.")
        if not lesson["linked_case_id"]:
            raise SystemExit(f"Lesson {wanted} has no linked regression case yet: link one first.")
        return lesson["text"], lesson["linked_case_id"]
    if "--lesson-file" in args and "--case" in args:
        text = Path(args[args.index("--lesson-file") + 1]).read_text(encoding="utf-8")
        return text, args[args.index("--case") + 1]
    raise SystemExit(__doc__)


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
    text, case_id = _lesson_args(args)  # before any switch to a temporary database
    live = "--yes" in args
    totals = _estimates(cases, text, case_id)
    print(f"Estimated live cost: baseline ${totals['baseline']:.2f} + with lesson ${totals['with_lesson']:.2f} "
          f"= ${sum(totals.values()):.2f} (uncached).")
    if live:
        result = compare(cases, text, case_id, store=config.EVAL_DB_PATH)
    else:
        print("MOCKED: offline scripted model and judge. Verdicts are meaningless; this checks the pipeline only. "
              "Re-run with --yes for a live comparison (costs money).")
        # Only Anthropic models go through the scripted client; Gemini or Ollama would make a real call.
        config.MODELS = {k: v for k, v in config.MODELS.items() if v["provider"] == "anthropic"}
        mock = ScriptedClient()
        result = compare(cases, text, case_id, mock, mock, str(Path(tempfile.mkdtemp()) / "lesson-ab.db"))
    for name in ("baseline", "with_lesson"):
        r = result[name]
        print(f"{name}: run {r['id']}, {r['passed']}/{r['case_count']} passed, {r['failed']} failed, "
              f"lessons {r['lesson_ids']}, blocked {r['blocked'] or 'none'}")
    for cid, before, after in result["flips"]:
        print(f"  case {cid}: {'pass' if before else 'fail'} -> {'pass' if after else 'fail'}")
    if not result["flips"]:
        print("  No case changed.")
    if result["new_blocks"]:
        print(f"BLOCKED: the lesson makes these cases block: {', '.join(result['new_blocks'])}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
