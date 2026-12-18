"""S1 AI disclosure and C2 human route: triggers, payload, migration 7, default content. Model client always faked."""
import json
from pathlib import Path

import pytest

import config
import db
import prompts
import tools
from chatbot import ChatBot
from fakes import FakeClient, go_live, message, session, text, tool_use
from guardrails import handoff_category, is_unresolved
from i18n import TEXT
from prompts import business_hours_line, ensure_default_content
from prompts import seed_text

ROOT = Path(__file__).parent.parent
DONT_KNOW = "I don't know that, sorry."


def _bot(lang="en", *replies):
    ss = session()
    ss.lang = lang
    ss.disclosure_shown_at = "2026-12-06T10:00:00+00:00"  # app.py sets this when the notice renders
    client = FakeClient(*replies)
    return ss, ChatBot(ss, client), client


# --- S1 ---------------------------------------------------------------------------------

def test_disclosure_text_lives_only_in_i18n():
    fragments = [TEXT[lang]["disclosure"][:40] for lang in TEXT]
    files = [p for ext in ("*.py", "*.md", "*.js", "*.html") for p in ROOT.rglob(ext)
             if ".venv" not in p.parts and p.name != "i18n.py"]
    assert files
    for path in files:
        body = path.read_text(encoding="utf-8", errors="ignore")
        assert not any(f in body for f in fragments), path
    assert all(f in (ROOT / "i18n.py").read_text(encoding="utf-8") for f in fragments)


def test_new_conversation_records_when_the_disclosure_was_shown():
    ss, bot, _ = _bot("en", message(text("Hello!")))
    bot.process_user_input("Hi", config.MODEL)
    assert db.get_conversation(ss.conversation_id)["disclosure_shown_at"] == "2026-12-06T10:00:00+00:00"


@pytest.mark.usefixtures("on_sqlite")  # builds a pre-change database in its own SQLite file
def test_old_conversation_keeps_byte_identical_seed_after_new_default_items(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "before.db"))
    new_titles = {"AI identity", prompts.BUSINESS_HOURS}
    defaults = prompts.DEFAULT_CONTENT
    monkeypatch.setattr(prompts, "DEFAULT_CONTENT", [(c, [i for i in items if i[0] not in new_titles])
                                                     for c, items in defaults])
    db.init_db()
    ensure_default_content()  # a database from before this change
    old = session()
    ChatBot(old, FakeClient(message(text("Hello!")))).process_user_input("Hi", config.MODEL)
    old_seed = json.dumps(old.messages[:2])
    monkeypatch.setattr(prompts, "DEFAULT_CONTENT", defaults)

    ensure_default_content()  # the backfill adds the two new items, approved
    assert not new_titles & {c["title"] for c in db.current_content()}  # K1: live only after a publish
    db.publish("ops@example.com", "new default items")
    assert new_titles <= {c["title"] for c in db.current_content()}
    resumed = session()
    ChatBot(resumed, FakeClient()).load_conversation(old.conversation_id)
    assert json.dumps(resumed.messages[:2]) == old_seed
    assert db.get_conversation(old.conversation_id)["disclosure_shown_at"] is None
    fresh = session()
    ChatBot(fresh, FakeClient())
    assert "AI identity" in seed_text(fresh.messages[0])  # new conversations get the honesty rule


def test_backfill_never_restores_an_archived_default():
    guardrails = next(c for c in db.list_categories() if c["name"] == "Guardrails")["id"]
    item = next(i for i in db.list_items(guardrails) if i["title"] == "AI identity")
    db.update_item(item["id"], active=False)
    ensure_default_content()
    assert [i["active"] for i in db.list_items(guardrails) if i["title"] == "AI identity"] == [0]


def test_business_hours_come_from_staff_content_and_hide_while_unconfirmed():
    assert business_hours_line("el") is None and business_hours_line("en") is None
    policy = next(c for c in db.list_categories() if c["name"] == "Escalation policy")["id"]
    item = next(i for i in db.list_items(policy) if i["title"] == prompts.BUSINESS_HOURS)
    db.add_revision(item["id"], "EL: Δευτέρα–Παρασκευή 09:00–17:00\nEN: Monday–Friday 09:00–17:00")
    assert business_hours_line("el") is None  # K1: a draft is not live
    go_live(item["id"])
    assert business_hours_line("el") == "Δευτέρα–Παρασκευή 09:00–17:00"
    assert business_hours_line("en") == "Monday–Friday 09:00–17:00"


# --- C2 triggers ------------------------------------------------------------------------

@pytest.mark.parametrize("words, expected", [
    ("Θέλω να μιλήσω με άνθρωπο", "human_request"),
    ("ΘΕΛΩ ΝΑ ΜΙΛΗΣΩ ΜΕ ΑΝΘΡΩΠΟ", "human_request"),
    ("θελω να μιλησω με εκπροσωπο", "human_request"),
    ("I'd like to talk to a person", "human_request"),
    ("Can I speak with a representative?", "human_request"),
    ("I was charged twice this month", "billing_dispute"),
    ("Υπάρχει λάθος στο τιμολόγιο", "billing_dispute"),
    ("I want a refund", "cancellation_refund"),
    ("ΘΕΛΩ ΕΠΙΣΤΡΟΦΗ ΧΡΗΜΑΤΩΝ", "cancellation_refund"),
    ("θέλω ακύρωση της συνδρομής", "cancellation_refund"),
    ("Please cancel my contract", "cancellation_refund"),
    # C03: accent-less Greek and Greeklish (synthetic phrasings, native review pending)
    ("θελω να μιλησω με εναν ανθρωπο", "human_request"),
    ("thelo na milisw me anthrwpo", "human_request"),
    ("mporo na milhso me kapoion ekprosopo?", "human_request"),
    ("THELW NA MILISO ME ENAN YPALLILO", "human_request"),
    ("me xreosate dipla, yparxei lathos sto timologio", "billing_dispute"),
    ("dipli xreosi ston logariasmo mou", "billing_dispute"),
    ("amfisvito tin xrewsi", "billing_dispute"),
    ("thelw epistrofi xrimaton", "cancellation_refund"),
    ("thelo akyrosi tis syndromis", "cancellation_refund"),
    ("ακυρωση του συμβολαιου παρακαλω", "cancellation_refund"),
    # Near misses: the identity question and ordinary support words must not open a ticket.
    ("Are you human?", None),
    ("Είσαι άνθρωπος;", None),
    ("How do I cancel an alert?", None),
    ("Ακύρωση ειδοποίησης", None),
    ("Where is my invoice?", None),
    ("eisai anthropos?", None),
    ("thelo na milisw gia tin syndromi mou", None),
    ("akyrosi eidopoiisis", None),
    ("pou einai to timologio mou?", None),
])
def test_handoff_category(words, expected):
    assert handoff_category(words) == expected


@pytest.mark.parametrize("reply, expected", [
    ("I don’t know the answer to that.", True),
    ("I'm not sure about that.", True),
    ("Δεν το γνωρίζω, συγγνώμη.", True),
    ("Δεν είμαι σίγουρη.", True),
    ("Open Settings, then Alerts.", False),
])
def test_is_unresolved(reply, expected):
    assert is_unresolved(reply) is expected


def test_explicit_request_opens_a_ticket_on_the_first_ask_with_the_full_payload():
    ss, bot, client = _bot("en", message(text("Let me check something first.")))
    bot.process_user_input("I want to talk to a person about IKX-1234, call 6912345678", config.MODEL)
    ticket = db.list_tickets()[0]
    assert len(db.list_tickets()) == 1 and len(client.calls) == 1  # no extra model call for the handoff
    assert ss.handoff_ticket == ticket["id"]
    assert (ticket["kind"], ticket["reason"], ticket["urgency"], ticket["language"]) == (
        "escalation", "human_request", "high", "en")
    assert (ticket["plate"], ticket["contact_phone"]) == ("IKX-1234", "6912345678")  # from the session
    assert json.loads(ticket["payload"]) == {
        "trigger": "human_request", "category": "human_request", "language": "en",
        "session_conversation_ids": [ss.conversation_id],
        "customer_words": ["I want to talk to a person about [PLATE_1], call [PHONE_1]"],  # redacted
        "bot_said": ["Let me check something first."], "bot_tried": [], "tool_errors": [],
    }
    assert db.get_conversation(ss.conversation_id)["handoff_reason"] == "human_request"


@pytest.mark.parametrize("lang, words, trigger, request_type", [
    ("el", "Θέλω να μιλήσω με άνθρωπο", "human_request", "other"),
    ("en", "I was charged twice", "billing_dispute", "billing"),
    ("el", "Θέλω επιστροφή χρημάτων", "cancellation_refund", "cancellation_or_transfer"),
])
def test_each_trigger_stores_its_reason(lang, words, trigger, request_type):
    ss, bot, _ = _bot(lang, message(text("OK.")))
    bot.process_user_input(words, config.MODEL)
    ticket = db.list_tickets()[0]
    assert (ticket["reason"], ticket["request_type"], ticket["language"]) == (trigger, request_type, lang)
    assert db.get_conversation(ss.conversation_id)["handoff_reason"] == trigger


def test_tool_failure_opens_a_ticket(monkeypatch):
    def broken(*args):
        raise RuntimeError("ticket system down")
    monkeypatch.setattr(tools, "validate_args", broken)
    ss, bot, _ = _bot("en", message(tool_use("create_support_request", {"summary": "x"})),
                      message(text("Something went wrong on my side.")))
    bot.process_user_input("My unit is offline", config.MODEL)
    ticket = db.list_tickets()[0]
    payload = json.loads(ticket["payload"])
    assert ticket["reason"] == "tool_failure" and payload["bot_tried"] == ["create_support_request"]
    assert "Tool failed: [ERROR]" in payload["tool_errors"][0]  # error text is redacted for security


def test_unresolved_turns_count_resets_and_the_third_in_a_row_opens_a_ticket():
    ss, bot, _ = _bot("en", *[message(text(r)) for r in (DONT_KNOW, "Open Settings.", DONT_KNOW, DONT_KNOW)])
    for question in ("Q1", "Q2", "Q3", "Q4"):
        bot.process_user_input(question, config.MODEL)
    assert ss.unresolved_turns == 2 and not db.list_tickets()  # the resolved turn reset the count
    ss2, bot2, _ = _bot("en", *[message(text(DONT_KNOW)) for _ in range(3)])
    for question in ("Q1", "Q2", "Q3"):
        bot2.process_user_input(question, config.MODEL)
    assert db.list_tickets()[0]["reason"] == "unresolved"


def test_button_works_with_no_history_and_no_model_call():
    ss, bot, client = _bot("el")
    ticket_id = bot.request_human("customer_button")
    ticket = db.list_tickets()[0]
    assert ticket["id"] == ticket_id and client.calls == []
    assert db.get_conversation(ss.conversation_id)["title"] == TEXT["el"]["talk_to_person"]
    payload = json.loads(ticket["payload"])
    assert (payload["trigger"], payload["category"], payload["customer_words"]) == ("customer_button", "general", [])
    assert ticket["contact_phone"] is None
    assert bot.request_human("customer_button") == ticket_id and len(db.list_tickets()) == 1


def test_model_escalation_records_its_reason_and_blocks_code_triggers():
    ss, bot, _ = _bot("en")
    ss.pii["[PHONE_1]"] = "6912345678"
    bot.handle_tool_use("escalate_to_human", {"reason": "theft", "summary": "Stolen", "urgency": "high",
                                              "contact_phone": "[PHONE_1]"})
    assert db.get_conversation(ss.conversation_id)["handoff_reason"] == "model_escalation"
    db.set_handoff_reason(ss.conversation_id, "customer_button")  # the first reason wins
    assert db.get_conversation(ss.conversation_id)["handoff_reason"] == "model_escalation"
    bot.request_human("customer_button")
    assert len(db.list_tickets()) == 1


# --- Item 5: honest callback wording ------------------------------------------------------

def _file_ticket(lang="en"):
    ss, bot, _ = _bot(lang)
    ss.pii["[PHONE_1]"] = "6912345678"
    out = bot.handle_tool_use("escalate_to_human", {"reason": "theft", "summary": "Stolen", "urgency": "high",
                                                    "contact_phone": "[PHONE_1]"})
    return out["message"]


def test_ticket_result_promises_a_callback_not_a_connection_or_a_time():
    message_ = _file_ticket().lower()
    assert "call" in message_ and "colleague" in message_
    assert "do not" in message_ and "connect" in message_  # tells the model not to promise a transfer
    assert "business hours" not in message_  # no hours line while staff has set none


def test_ticket_result_carries_the_staff_hours_line_in_the_chat_language():
    policy = next(c for c in db.list_categories() if c["name"] == "Escalation policy")["id"]
    item = next(i for i in db.list_items(policy) if i["title"] == prompts.BUSINESS_HOURS)
    db.add_revision(item["id"], "EL: Δευτέρα–Παρασκευή 09:00–17:00\nEN: Monday–Friday 09:00–17:00")
    go_live(item["id"])
    assert "Monday–Friday 09:00–17:00" in _file_ticket("en")
    assert "Δευτέρα–Παρασκευή 09:00–17:00" in _file_ticket("el")


def test_escalation_tool_does_not_claim_to_hand_the_chat_over():
    desc = next(t for t in config.TOOLS if t["name"] == "escalate_to_human")["description"].lower()
    assert "hand the conversation" not in desc and "callback" in desc
