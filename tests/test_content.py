"""Staff-managed content (categories, items, revisions), and how conversations freeze it; one language per chat."""
import pytest

import config
import db
from i18n import TEXT
from chatbot import ChatBot
from fakes import FakeClient, default_seed, go_live, message, session, text
from prompts import DEFAULT_CONTENT, KNOWLEDGE_DIR, ensure_default_content, identity, seed_messages
from prompts import seed_text


def _category(name):
    return next(c for c in db.list_categories() if c["name"] == name)


def test_defaults_imported_once_in_order():
    names = [c["name"] for c in db.list_categories()]
    assert names == [name for name, _ in DEFAULT_CONTENT]
    content = db.current_content()
    assert [c["category"] for c in content] == ["General", "General", "FAQ", "Manuals"] + ["Examples"] * 7 + [
        "Guardrails"] * 9 + ["Escalation policy"] * 3
    buttons = next(c for c in content if c["title"] == "Buttons without a name")  # audit F10
    assert "Never invent a name" in buttons["body"] and buttons["body"] in seed_text(seed_messages(content)[0])
    pending = next(c for c in content if c["title"] == "Pending requests")  # audit F8
    assert "answer the new question" in pending["body"] and pending["body"] in seed_text(seed_messages(content)[0])
    assert content[2]["body"] == (KNOWLEDGE_DIR / "faq.md").read_text(encoding="utf-8").strip()
    ensure_default_content()  # idempotent: never re-imports or duplicates
    assert len(db.list_categories()) == len(DEFAULT_CONTENT) and len(db.current_content()) == 23


@pytest.mark.usefixtures("on_sqlite")  # SQLite's migration history: Postgres starts at baseline 28
def test_migration_4_from_version_3_keeps_conversations(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "v3.db"))
    with db.connect() as conn:
        for migration in db.MIGRATIONS[:3]:
            conn.executescript(migration)
    with db.connect(write=True) as conn:
        conn.execute("INSERT INTO conversations (title) VALUES (?)", ("from v3",))
    db.init_db()
    old = db.get_conversation(1)
    assert (old["title"], old["content_revision_ids"], old["language"]) == ("from v3", [], "el")
    assert db.content_is_empty()


def test_categories_items_and_revisions():
    products = _category("Products")["id"]
    item = db.create_item(products, "Tracker X1", "Battery backup 8h.")
    assert db.add_revision(item, "Battery backup 8h.") is None  # unchanged: no new revision
    second = db.add_revision(item, "Battery backup 12h.")
    assert [r["id"] for r in db.list_revisions(item)][0] == second and len(db.list_revisions(item)) == 2
    assert not any(c["title"] == "Tracker X1" for c in db.current_content())  # drafts are not live
    go_live(item)
    assert any(c["body"] == "Battery backup 12h." for c in db.current_content())

    db.update_item(item, active=False)
    assert not any(c["title"] == "Tracker X1" for c in db.current_content())
    assert db.list_items(products, include_archived=False) == []
    assert db.list_items(products)[0]["body"] == "Battery backup 12h."


def test_category_rules():
    with pytest.raises(ValueError):
        db.create_category("faq")  # names are unique, ignoring case
    with pytest.raises(ValueError):
        db.update_category(_category("FAQ")["id"], active=False)  # still has an active item
    manuals = _category("Manuals")
    db.update_category(manuals["id"], name="User manuals", position=99)
    assert db.list_categories()[-1]["name"] == "User manuals"
    pid = _category("Products")["id"]
    db.update_category(pid, active=False)
    assert "Products" not in [c["name"] for c in db.list_categories(include_archived=False)]


def test_content_by_revision_ids_keeps_given_order_and_old_revisions():
    first = db.current_content()
    item = db.list_items(_category("FAQ")["id"])[0]["id"]
    db.add_revision(item, "New FAQ.")
    ids = [c["revision_id"] for c in first]
    assert db.content_by_revision_ids(ids) == first
    assert db.content_by_revision_ids(list(reversed(ids))) == list(reversed(first))


def test_list_conversations_filtered_by_ids():
    a, b, c = (db.create_conversation(t) for t in "abc")
    assert [r["id"] for r in db.list_conversations([a, c])] == [c, a]
    assert db.list_conversations([]) == []
    assert len(db.list_conversations()) == 3


def test_seed_built_from_content_and_frozen_per_conversation():
    ss = session()
    client = FakeClient(message(text("ok")))
    ChatBot(ss, client).process_user_input("hi")
    assert client.calls[0]["messages"][:2] == default_seed()
    assert 'category="Guardrails" title="Guardrails">' in seed_text(ss.messages[0])

    item = db.list_items(_category("FAQ")["id"])[0]["id"]
    db.add_revision(item, "Edited FAQ: we now open on Saturdays.")
    go_live(item)
    go_live(db.create_item(_category("Products")["id"], "Dashcam D2", "We sell the D2 dashcam."))

    resumed = session()  # the old conversation keeps exactly what it started with
    ChatBot(resumed, FakeClient()).load_conversation(ss.conversation_id)
    assert resumed.messages == ss.messages
    new = session()
    ChatBot(new, FakeClient())
    assert "Saturdays" in seed_text(new.messages[0]) and "D2 dashcam" in seed_text(new.messages[0])


def test_seed_is_never_empty():
    assert seed_text(seed_messages([])[0]).strip()


def test_session_history_and_language_saved_with_conversation():
    ss = session()
    ss.lang = "en"
    client = FakeClient(message(text("Hello!")), message(text("Γεια!")))
    bot = ChatBot(ss, client)
    bot.process_user_input("hi")
    assert client.calls[0]["system"] == identity("en") and "English only" in identity("en")
    assert ss.session_conversation_ids == [ss.conversation_id]
    assert db.get_conversation(ss.conversation_id)["language"] == "en"
    first = ss.conversation_id

    bot.new_conversation()
    ss.lang = "el"
    bot.process_user_input("γεια")
    assert client.calls[1]["system"] == identity("el")
    assert ss.session_conversation_ids == [first, ss.conversation_id]  # a new chat keeps the history

    bot.load_conversation(first)  # audit F7: opening an old chat keeps the chosen language; the chat takes it
    assert ss.lang == "el" and db.get_conversation(first)["language"] == "el"


@pytest.mark.parametrize("lang", ["el", "en"])
def test_fixed_replies_and_ticket_language_follow_the_chat(lang, auto_confirm):
    ss = session()
    ss.lang = lang
    bot = ChatBot(ss, FakeClient(message(stop_reason="refusal")))
    assert bot.process_user_input("something odd") == TEXT[lang]["fallback_reply"]

    ss.pii.update({"[PHONE_1]": "6912345678"})
    other = "en" if lang == "el" else "el"  # whatever the model claims, the session decides
    bot.handle_tool_use("create_support_request", {
        "request_type": "billing", "plate": "", "summary": "Invoice question", "contact_name": "N",
        "contact_phone": "[PHONE_1]", "preferred_contact_time": "any", "language": other, "urgency": "low"})
    assert db.list_tickets()[0]["language"] == lang

