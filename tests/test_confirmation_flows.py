"""Multi-turn paths through the support-request confirmation (reply-flow review 2026-12-17). Every test scripts the
model's replies and checks only what the code decides: whether a ticket is filed, and how often the tool asked again."""
import pytest

import config
import db
import tools
from chatbot import ChatBot
from fakes import FakeClient, message, session, text, tool_use

REQUEST = {"request_type": "battery", "plate": "[PLATE_1]", "summary": "Low battery alerts every night",
           "contact_name": "Nikos", "contact_phone": "[PHONE_1]", "preferred_contact_time": "mornings",
           "language": "en", "urgency": "medium"}
READBACK = "Μπαταρία, [PLATE_1], [PHONE_1]. Είναι σωστά; Απαντήστε «ναι»."
DETAILS = "Μπαταρία στο ΙΚΧ-1234, 6912345678"


def _statuses():
    return [row["status"] for row in db.list_tool_calls()]


def _chat(*scripted):
    return ChatBot(session(), FakeClient(*scripted))


def _say(bot, words):
    list(bot.stream_reply(words, config.MODEL))


@pytest.mark.parametrize("yes", ["ναι", "Ναι.", "Ναί, σωστά", "nai", "yes", "ok", "εντάξει", "Ναι παρακαλώ", "σωστά"])
def test_a_plain_yes_after_a_readback_files_exactly_one_ticket(yes):
    bot = _chat(message(text(READBACK)), message(tool_use("create_support_request", REQUEST)), message(text("Έγινε.")))
    _say(bot, DETAILS)
    _say(bot, yes)
    assert len(db.list_tickets()) == 1 and _statuses() == ["ok"]


def test_a_yes_that_also_changes_the_phone_files_nothing():
    """The model passes the new phone token, which the readback never showed."""
    changed = REQUEST | {"contact_phone": "[PHONE_2]"}
    bot = _chat(message(text(READBACK)), message(tool_use("create_support_request", changed)), message(text("ok")))
    _say(bot, DETAILS)
    _say(bot, "ναι αλλά το τηλέφωνο είναι 6900000000")
    assert db.list_tickets() == [] and _statuses() == ["needs_confirmation"]


@pytest.mark.parametrize("words", ["ναι αλλά να γράψετε ότι είναι επείγον", "yes but make it urgent",
                                   "ok αλλά άλλαξε την περιγραφή", "ναι, όμως όχι αυτή την περιγραφή"])
def test_a_yes_that_continues_with_a_correction_is_not_a_yes(words):
    assert tools.is_yes(words) is False


@pytest.mark.parametrize("words", ["ναιιι", "yess", "okk", "φυσικά", "βεβαίως", "ασφαλώς", "προχωρήστε", "προχώρα",
                                   "ναι ναι", "yes please", "ναι, ευχαριστώ", "Ναι, προχωρήστε"])
def test_other_ways_customers_say_yes(words):
    assert tools.is_yes(words) is True


@pytest.mark.parametrize("words", ["όχι", "οχι ευχαριστώ", "no", "not now", "ακυρο", "περίμενε", "όχι, άλλαξε το τηλέφωνο"])
def test_no_is_never_a_yes(words):
    assert tools.is_yes(words) is False


def test_a_second_yes_after_the_ticket_is_filed_files_nothing_more():
    bot = _chat(message(text(READBACK)),
                message(tool_use("create_support_request", REQUEST)), message(text("Καταχωρήθηκε REQ-1.")),
                message(tool_use("create_support_request", REQUEST | {"summary": "Battery drains every night"},
                                 id="t2")), message(text("Το αίτημα είναι ήδη καταχωρημένο.")))
    _say(bot, DETAILS)
    _say(bot, "ναι")
    _say(bot, "ναι ευχαριστώ")  # the model wrongly calls the tool again, with a reworded summary
    assert len(db.list_tickets()) == 1
    assert _statuses() == ["ok", "use_update"]  # refused earlier now: this chat already has the request


def test_a_no_after_the_readback_files_nothing_and_a_later_yes_needs_a_new_readback():
    bot = _chat(message(text(READBACK)), message(text("Εντάξει, τι να αλλάξουμε;")),
                message(tool_use("create_support_request", REQUEST | {"summary": "Different summary"}, id="t2")),
                message(text("Θέλετε να το καταχωρήσω με την νέα περιγραφή;")))
    _say(bot, DETAILS)
    _say(bot, "όχι, άλλαξε την περιγραφή")
    _say(bot, "ναι")  # yes to a question about the old readback: the last reply did not show the details
    assert db.list_tickets() == [] and _statuses() == ["needs_confirmation"]


def _description(tool_name):
    return next(t["description"] for t in config.TOOLS if t["name"] == tool_name)


def test_every_instruction_for_filing_a_request_asks_for_the_readback_and_the_yes():
    """The prompt defaults and the tool description used to disagree (call once the details are complete, versus
    read back and wait for a yes); the model followed either one."""
    from pathlib import Path
    root = Path(__file__).parent.parent
    for words in (_description("create_support_request").lower(),
                  (root / "knowledge" / "tools_and_escalation.md").read_text(encoding="utf-8").lower(),
                  (root / "knowledge" / "reference_data.md").read_text(encoding="utf-8").lower()):
        assert "yes" in words and ("read back" in words or "readback" in words), words[:80]


def test_escalation_stays_free_of_any_confirmation_step():
    assert "confirm" not in _description("escalate_to_human").lower()
    assert "yes" not in _description("escalate_to_human").lower().split()


@pytest.mark.parametrize("words", ["προχωρημένος χρήστης είμαι", "βεβαιωμένο ότι δεν ήρθε", "προχωρημένο πακέτο"])
def test_words_that_only_start_like_a_yes_are_not_a_yes(words):
    assert tools.is_yes(words) is False


@pytest.mark.parametrize("words", ["βέβαια", "Βεβαίως!", "προχώρα", "προχωρήστε", "προχωράμε", "okay"])
def test_the_real_yes_forms_still_count(words):
    assert tools.is_yes(words) is True
