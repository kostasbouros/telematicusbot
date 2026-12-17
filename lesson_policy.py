"""V3 lesson policy: what may become a lesson. No SQL here (db.py holds the lifecycle and its hard rules).

A lesson is staff-written text, never the customer's words: it reaches every new conversation's prompt.
"""
import json
from pathlib import Path

import config
import store as db
import routing
from guardrails import _word_runs, instruction_flags, redact_pii, url_hosts

# The app does not import evals/ (config.REVIEW_INTENTS): case ids are read from the file; a test checks they match
# evals.evalset.load_cases().
CASES_PATH = Path(__file__).parent / "evals" / "cases.jsonl"


def case_ids(path=CASES_PATH):
    """Golden-set case ids, as strings (lessons.linked_case_id is TEXT)."""
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    return [str(json.loads(line)["id"]) for line in lines if line.strip()]


def case_labels(path=CASES_PATH):
    """{case id: one line that says what the case tests}, for a picker: id, intent, then the start of the question."""
    out = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            c = json.loads(line)
            asked = " ".join(str(c.get("input") or "").split())
            out[str(c["id"])] = f"#{c['id']} · {c.get('intent') or 'no intent'} · {asked[:70]}"
    return out


def problems(text, customer_texts=()):
    """Reasons the text may not be a lesson (empty list = acceptable)."""
    text = (text or "").strip()
    if not text:
        return ["The lesson is empty."]
    found = []
    if len(text) > config.LESSON_MAX_CHARS:
        found.append(f"Keep a lesson under {config.LESSON_MAX_CHARS} characters.")
    if redact_pii(text) != text:
        found.append("The lesson contains personal data (phone, plate, email, name or similar).")
    if any(_copies(text, c) for c in customer_texts if c):
        found.append("The lesson repeats the customer's words. Write it in your own words.")
    return found


def _copies(text, customer):
    """True when the lesson repeats a run of LESSON_VERBATIM_WORDS words from the customer's text (accents, case and
    punctuation ignored). A shorter customer message cannot trip it: matching whole short messages would refuse any
    lesson that merely states the same fact ("wrong", "we do not sell dashcams"). A heuristic; review is the control."""
    size = config.LESSON_VERBATIM_WORDS
    return bool(_word_runs(text, size) & _word_runs(customer, size))


def flags(text):
    """S3 instruction-like patterns, for the editor to acknowledge before proposing (as admin content saves do)."""
    known = url_hosts("\n".join(c["body"] for c in db.current_content()))
    return instruction_flags(text, known)


def propose(text, owner, feedback_id=None, product=None):
    """Check and store a proposal. Raises ValueError with every problem found. Returns the lesson id. product: the
    product id the lesson is for, None = all products (it is fixed once approved)."""
    feedback = db.get_feedback(feedback_id) if feedback_id is not None else None
    customer = (feedback["question"], feedback["comment"]) if feedback else ()
    found = problems(text, customer)
    if found:
        raise ValueError(" ".join(found))
    text = text.strip()
    return db.propose_lesson(text, owner, routing.estimate_tokens(text),
                             source_conversation_id=feedback["conversation_id"] if feedback else None,
                             feedback_id=feedback_id, product=product)


def link_case(lesson_id, case_id):
    if str(case_id) not in case_ids():
        raise ValueError(f"Case {case_id} is not in the golden set (evals/cases.jsonl).")
    db.link_lesson_case(lesson_id, case_id)
