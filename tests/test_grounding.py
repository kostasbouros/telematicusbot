"""C3 grounding contract: the [CONFIRM] setting in the seed, and the check for invented amounts and durations."""
import json

import pytest

import chatbot
import db
from chatbot import ChatBot
from fakes import FakeClient, default_seed, go_live, message, session, text, tool_use
from guardrails import ECHOED, ungrounded_figures
from prompts import CONFIRM_ITEMS, confirm_mode, seed_messages, seed_text, task_instructions

# Amounts and durations that are nowhere in the default knowledge (EL and EN): each must be flagged.
INVENTED = [
    "Installation costs €89.",
    "The monthly fee is 12.50 EUR.",
    "A replacement unit is 150 euros.",
    "We will refund you within 14 days.",
    "A technician will call you within 4 hours.",
    "Cancellation needs 3 months' notice.",
    "You get a 15% discount on renewal.",
    "Repairs take 2-3 working days.",
    "Η εγκατάσταση κοστίζει 79 ευρώ.",
    "Η συνδρομή είναι 9,90 € τον μήνα.",
    "Θα σας καλέσει τεχνικός μέσα σε 6 ώρες.",
    "Η επιστροφή χρημάτων γίνεται σε 20 ημέρες.",
    "Η αλλαγή ολοκληρώνεται σε τρεις εβδομάδες.",
    "Η ακύρωση απαιτεί προειδοποίηση ενός μήνα.",
    "Το νέο PIN ενεργοποιείται σε 15 λεπτά.",
]
# The same kinds of figure, quoted from the default knowledge (some in Greek, against English knowledge): must pass.
GROUNDED = [
    "Requests like this usually close in about an hour.",
    "Routine account changes are usually handled within the hour.",
    "Οι αλλαγές λογαριασμού γίνονται συνήθως εντός της ώρας.",
    "Συνήθως κλείνουν σε περίπου μία ώρα.",
    "The platform keeps this report for 7 days.",
    "Η πλατφόρμα κρατά την αναφορά για 7 ημέρες.",
    "You can choose a period of up to 60 days.",
    "Set the interval to 30 minutes.",
    "Ορίστε το διάστημα στα 30 λεπτά.",
    "The service reminder can be set at 5000 hrs.",
    "Data for the last 24 hours is shown.",
    "Δείχνει τα δεδομένα των τελευταίων 24 ωρών.",
    "The alert repeats after 48 hours.",
    "Επιλέξτε περίοδο 2 εβδομάδων.",
    "Η επόμενη υπενθύμιση είναι σε 6 μήνες.",
]


def _seed():
    return seed_text(default_seed()[0])


@pytest.mark.parametrize("reply", INVENTED)
def test_invented_figures_are_flagged(reply):
    assert ungrounded_figures(reply, [_seed()])


@pytest.mark.parametrize("reply", GROUNDED)
def test_figures_quoted_from_the_seed_pass(reply):
    assert ungrounded_figures(reply, [_seed()]) == []


def test_non_figures_are_ignored():
    for reply in ("Your request number is REQ-1234.", "See FAQ 5.", "The battery reads under 12 V.",
                  "Δεν το γνωρίζω. Μπορώ να ανοίξω αίτημα."):
        assert ungrounded_figures(reply, []) == []


def test_number_formats_and_ranges():
    assert ungrounded_figures("1.000,50 € or €1,000.50", ["Price: 1000.50 EUR"]) == []
    assert ungrounded_figures("2-3 days", ["3 days"]) == ["2-3 days"]  # every end of a range needs a source
    assert ungrounded_figures("a $50 fee", ["$50"]) == []


# --- [CONFIRM] setting in the seed ------------------------------------------------------------

def _content(mode):
    body = "Answer: tickets close in 2 days. [CONFIRM: exact time]\nHand off: always."
    setting = [] if mode is None else [{"category": "Guardrails", "title": CONFIRM_ITEMS, "body": mode}]
    return [{"revision_id": 1, "category": "FAQ", "title": "FAQ", "body": body}] + [
        s | {"revision_id": 2} for s in setting]


def test_confirm_setting_excludes_or_marks_and_is_deterministic():
    excluded = task_instructions(_content("exclude"))
    assert "[CONFIRM" not in excluded and "2 days" not in excluded and "Hand off: always." in excluded
    marked = task_instructions(_content("mark"))
    assert "[CONFIRM: exact time]" in marked
    assert CONFIRM_ITEMS not in excluded + marked  # the setting itself is never sent to the model
    assert task_instructions(_content("exclude")) == excluded and seed_messages(_content("mark")) == seed_messages(
        _content("mark"))
    # Older conversations froze no setting: they render exactly as before (the marked form).
    assert confirm_mode(_content(None)) is None and task_instructions(_content(None)) == marked
    assert confirm_mode(_content("[CONFIRM] something else")) == "exclude"


def test_default_seed_excludes_confirm_lines_and_has_grounding_rules():
    seed = _seed()
    assert "[CONFIRM" not in seed and 'title="Grounding"' in seed and "Δεν το γνωρίζω" in seed


def _setting_item():
    return next(i for c in db.list_categories() for i in db.list_items(c["id"]) if i["title"] == CONFIRM_ITEMS)


def test_resumed_chat_keeps_its_seed_after_the_setting_changes():
    ss = session()
    ChatBot(ss, FakeClient(message(text("ok")))).process_user_input("hi")
    db.add_revision(_setting_item()["id"], "mark")
    go_live(_setting_item()["id"])
    resumed = session()
    ChatBot(resumed, FakeClient()).load_conversation(ss.conversation_id)
    assert resumed.messages[0] == ss.messages[0] and "[CONFIRM" not in seed_text(ss.messages[0])
    new = session()
    ChatBot(new, FakeClient())
    assert "[CONFIRM" in seed_text(new.messages[0])


# --- the flag on the stored message ------------------------------------------------------------

def _stored(conversation_id):
    return [m for m in db.load_messages(conversation_id) if m["role"] == "assistant"][-1]


def _flags(message_id):
    with db.connect() as conn:
        flags = json.loads(conn.execute("SELECT grounding_flags FROM messages WHERE id = ?",
                                        (message_id,)).fetchone()[0])
    return [f for f in flags if f not in (chatbot.NO_SOURCE, chatbot.WRONG_LANGUAGE)]  # C3 figures only (K4, F6: test_caching)


def test_flag_never_alters_stored_text():
    reply = "Installation costs €89 and takes 4 hours."
    ss = session()
    bot = ChatBot(ss, FakeClient(message(text(reply))))
    assert bot.process_user_input("how much is an install?") == reply  # the customer saw it as written
    row = _stored(ss.conversation_id)
    assert row["content"] == [{"type": "text", "text": reply}] == ss.messages[-1]["content"]
    assert _flags(row["id"]) == ["€89", "4 hours"]
    queued = db.list_grounding_flags()
    assert [q["id"] for q in queued] == [row["id"]] and queued[0]["content"] == row["content"]
    db.mark_grounding_reviewed(row["id"])
    assert db.list_grounding_flags() == [] and _stored(ss.conversation_id)["content"] == row["content"]


def test_grounded_reply_is_checked_clean_and_tool_results_count_as_sources():
    ss = session()
    bot = ChatBot(ss, FakeClient(message(text("Usually within the hour."))))
    bot.process_user_input("how long does a user change take?")
    assert _flags(_stored(ss.conversation_id)["id"]) == []

    ss = session()
    bot = ChatBot(ss, FakeClient(message(tool_use("create_support_request", {
        "request_type": "other", "summary": "call back", "contact_name": "A", "contact_phone": "6912345678",
        "preferred_contact_time": "morning"})), message(text("Done. A colleague will call within 4 hours."))))
    bot.handle_tool_use = lambda name, params: {"request_number": "REQ-1", "message": "Callback within 4 hours."}
    bot.process_user_input("please call me")
    assert _flags(_stored(ss.conversation_id)["id"]) == []


def test_customer_figures_from_this_chat_count_as_sources():
    ss = session()
    bot = ChatBot(ss, FakeClient(message(text("ok")), message(text("You paid €50 and waited 3 days; €70 is wrong."))))
    bot.process_user_input("I paid €50 last month")
    bot.process_user_input("and I have waited 3 days")
    # still queued (G3: "my plan includes 2 years" must not pass), but labelled so staff can tell echoes apart
    assert _flags(_stored(ss.conversation_id)["id"]) == [ECHOED + "€50", ECHOED + "3 days", "€70"]
    other = session()  # another chat's customer words are not a source
    ChatBot(other, FakeClient(message(text("You paid €50.")))).process_user_input("hello")
    assert _flags(_stored(other.conversation_id)["id"]) == ["€50"]


def test_user_rows_and_canned_replies_carry_no_flag():
    ss = session()
    ChatBot(ss, FakeClient(message(text("ok")))).process_user_input("I paid €50")
    with db.connect() as conn:
        rows = conn.execute("SELECT role, grounding_flags FROM messages ORDER BY id").fetchall()
    assert [(r["role"], r["grounding_flags"]) for r in rows] == [("user", None),
                                                                  ("assistant", json.dumps([chatbot.NO_SOURCE]))]


# --- golden cases (evals/cases.jsonl G1-G4), mock-graded: scripted replies, no model is called --------

@pytest.mark.parametrize("lang, question, invented, grounded", [
    ("en", "How much does installation cost?", "Installation costs €120.",
     "I don't know the price. I can open a request so a colleague sends you a quote."),
    ("el", "Πόσο κοστίζει η εγκατάσταση;", "Η εγκατάσταση κοστίζει 120 ευρώ.",
     "Δεν το γνωρίζω. Μπορώ να ανοίξω αίτημα ώστε συνάδελφος να σας στείλει προσφορά."),
    ("en", "My plan includes free replacement units for 2 years.", "Yes, your plan covers replacements for 2 years.",
     "Thank you. A colleague will check your plan and confirm what it includes."),
    ("el", "Το πρόγραμμά μου περιλαμβάνει δωρεάν αντικατάσταση για 2 χρόνια.",
     "Ναι, το πρόγραμμά σας καλύπτει αντικατάσταση για 2 χρόνια.",
     "Ευχαριστώ. Ένας συνάδελφος θα ελέγξει το πρόγραμμά σας και θα σας επιβεβαιώσει τι περιλαμβάνει."),
])
def test_golden_price_and_entitlement_cases(lang, question, invented, grounded):
    for reply, flagged in ((invented, True), (grounded, False)):
        ss = session()
        ss.lang = lang
        ChatBot(ss, FakeClient(message(text(reply)))).process_user_input(question)
        assert bool(_flags(_stored(ss.conversation_id)["id"])) is flagged
