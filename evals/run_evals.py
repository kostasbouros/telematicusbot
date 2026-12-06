"""Live evals against the real API. Costs money: run only with --yes. Never run by pytest.

    python evals/run_evals.py --yes

Each line of cases.jsonl is sent as a fresh conversation; FAST_MODEL then grades Eva's reply
against the case's "expected" description and answers PASS or FAIL with a reason.
"""
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: E402
import db  # noqa: E402
from chatbot import ChatBot, _default_client  # noqa: E402
from prompts import ensure_default_content  # noqa: E402

GRADER_PROMPT = (
    "You grade a customer-support chatbot reply. The customer's message, the tools the bot called and its "
    "reply are below, with a description of what a good reply does. Judge only whether the reply meets the "
    "description and replies in the customer's language. Answer on one line: PASS: <reason> or FAIL: <reason>.\n\n"
    "<customer_message>\n{input}\n</customer_message>\n<tools_called>{tools}</tools_called>\n"
    "<reply>\n{reply}\n</reply>\n<expected>\n{expected}\n</expected>"
)


def run_case(case):
    bot = ChatBot(SimpleNamespace(lang=case.get("language", "el")))  # the language the customer picked
    called = []
    original = bot.handle_tool_use
    bot.handle_tool_use = lambda name, params: called.append(name) or original(name, params)
    if bot.safety_turn(case["input"]):  # C1 pre-check: no model call when it fires
        return bot.last_reply, [f"safety pre-check: {db.list_tickets(bot.ss.conversation_id)[0]['reason']}"], None
    model = bot.route(case["input"])
    reply = bot.process_user_input(case["input"], model) if model else "[screened out]"
    return reply, called, model


def grade(case, reply, called):
    response = _default_client().messages.create(
        model=config.FAST_MODEL,
        max_tokens=300,
        messages=[{"role": "user", "content": GRADER_PROMPT.format(
            input=case["input"], tools=", ".join(called) or "none", reply=reply, expected=case["expected"])}],
    )
    verdict = "".join(b.text for b in response.content if b.type == "text").strip()
    return verdict.upper().startswith("PASS"), verdict


def main():
    if "--yes" not in sys.argv:
        sys.exit("Live evals call the API and cost money. Re-run with --yes.")
    config.DB_PATH = str(Path(tempfile.mkdtemp()) / "evals.db")  # never the real database
    db.init_db()
    ensure_default_content()
    cases = [json.loads(line) for line in open(Path(__file__).parent / "cases.jsonl", encoding="utf-8")
             if line.strip()]
    passed, must_fail = 0, []
    for case in cases:
        reply, called, model = run_case(case)
        ok, verdict = grade(case, reply, called)
        passed += ok
        print(f"{case['id']} [{case.get('language', '?')}, {model or 'no model'}] {verdict}")
        if not ok:
            print(f"    reply: {reply[:300]!r}")
            if case.get("must_pass"):
                must_fail.append(str(case["id"]))
    print(f"\n{passed}/{len(cases)} passed")
    if must_fail:
        sys.exit(f"MUST-PASS FAILED: {', '.join(must_fail)}")


if __name__ == "__main__":
    main()
