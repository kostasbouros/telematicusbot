"""K2 cache-friendly seed (renderer v2) and the K4 first step (source ids per reply). Every model client is mocked."""
import hashlib
import json
import re

import pytest

import chatbot
import config
import db
import prompts
import providers
from chatbot import ChatBot
from fakes import FakeClient, message, session, text
from guardrails import source_ids, strip_confirm_stream, strip_markers
from prompts import SEED_RENDERER_VERSION, identity, knowledge_tokens, seed_messages, seed_text


def _sha(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _content():
    return db.current_content()


def _chat(reply, lang="el"):
    ss = session()
    ss.lang = lang
    client = FakeClient(message(text(reply)))
    bot = ChatBot(ss, client)
    shown = bot.process_user_input("hi")
    return ss, client, shown


def _reply_row(conversation_id):
    with db.connect() as conn:
        return dict(conn.execute("SELECT * FROM messages WHERE conversation_id = ? AND role = 'assistant' "
                                 "ORDER BY id DESC LIMIT 1", (conversation_id,)).fetchone())


# --- K3: knowledge block size per conversation, no retrieval tool ------------------------------------------

def test_conversation_stores_and_logs_knowledge_tokens(caplog):
    caplog.set_level("INFO", logger="chatbot")
    ss, _, _ = _chat("Hello [sources: none]")
    expected = knowledge_tokens(ss.messages)
    assert expected > 0 and db.get_conversation(ss.conversation_id)["knowledge_tokens"] == expected
    records = [r for r in caplog.records if r.getMessage() == "knowledge block"]
    assert len(records) == 1 and records[0].knowledge_tokens == expected
    assert [c["knowledge_tokens"] for c in db.admin_conversations("2000-01-01", "2999-12-31")] == [expected]


def test_no_search_knowledge_tool_yet():
    assert "search_knowledge" not in {t["name"] for t in config.TOOLS}


# --- K2: ordering, breakpoints, determinism ---------------------------------------------------------------

def test_same_revision_ids_render_byte_identically():
    ids = [c["revision_id"] for c in _content()]
    for version in (1, 2):
        first = seed_messages(db.content_by_revision_ids(ids), ["A lesson."], version)
        second = seed_messages(db.content_by_revision_ids(ids), ["A lesson."], version)
        assert _sha(first) == _sha(second)


def test_glossary_and_language_items_render_deterministically_in_the_seed():
    """C5: the default glossary, language rule and register items are staff content in the seed, byte-stable."""
    first, second = (seed_text(seed_messages(_content())[0]) for _ in range(2))
    assert first == second
    for title in ("Glossary (EL/EN)", "Language, Greeklish and mixed input", "Register"):
        assert f'title="{title}"' in first
    glossary = first.split('title="Glossary (EL/EN)">', 1)[1].split("</knowledge>", 1)[0]
    assert "use exactly the term" in glossary and "| EN | EL |" in glossary
    assert "[CONFIRM" not in glossary  # default exclude mode: unconfirmed Greek terms stay out until staff confirm


def test_knowledge_precedes_lessons_and_carries_breakpoint_1():
    seed = seed_messages(_content(), ["Never promise dates."], 2)
    knowledge, lessons = seed[0]["content"]
    assert knowledge["text"].startswith("<knowledge id=\"r") and knowledge["cache_control"] == {"type": "ephemeral"}
    assert "cache_control" not in lessons and "<approved_lessons>" in lessons["text"]
    assert "<approved_lessons>" not in knowledge["text"]  # a lesson edit leaves the cached knowledge intact
    assert seed[1]["content"][0]["text"] == "Understood"
    assert len(seed_messages(_content(), [], 2)[0]["content"]) == 1  # no empty lessons block


_DYNAMIC = re.compile(r"\d{4}-\d{2}-\d{2}|\d{2}:\d{2}:\d{2}|[0-9a-f]{8}-[0-9a-f]{4}-|[0-9a-f]{16,}|toolu_|req_",
                      re.IGNORECASE)


def test_no_date_or_dynamic_id_before_breakpoint_1():
    knowledge = seed_messages(_content(), ["x"], 2)[0]["content"][0]["text"]
    for lang in ("el", "en"):
        prefix = json.dumps(config.TOOLS, ensure_ascii=False) + identity(lang) + knowledge
        assert _DYNAMIC.findall(prefix) == []
    assert re.search(r'<knowledge id="r\d+"', knowledge)  # frozen revision ids are the only ids allowed


def test_tool_order_is_fixed():
    # Changing tools invalidates every cached prefix: reorder only on purpose, with a renderer bump.
    assert [t["name"] for t in config.TOOLS] == ["create_support_request", "escalate_to_human", "update_request"]


def test_anthropic_request_places_cache_control_and_holds_settings_constant():
    ss = session()
    client = FakeClient(message(text("One [sources: none]")), message(text("Two [sources: none]")))
    bot = ChatBot(ss, client)
    bot.process_user_input("first")
    bot.process_user_input("second")
    first, second = client.calls
    assert first["messages"][0]["content"][0]["cache_control"] == {"type": "ephemeral"}
    assert first["cache_control"] == {"type": "ephemeral"}
    for key in ("tools", "system", "thinking", "betas", "cache_control"):
        assert first[key] == second[key]
    assert first["messages"][:2] == second["messages"][:2]
    assert not {"tool_choice", "citations"} & (set(first) | set(second))


def test_gemini_and_ollama_get_no_cache_control():
    seed = seed_messages(_content(), ["A lesson."], 2) + [{"role": "user", "content": "hi"}]
    assert "cache_control" not in json.dumps(providers.to_ollama(seed, identity("el")), ensure_ascii=False)
    assert "cache_control" not in repr(providers.to_gemini(seed))
    assert "A lesson." in providers.to_ollama(seed, identity("el"))[1]["content"]


def test_renderer_v4_keeps_the_verified_part_of_a_line_with_a_confirm_note():
    """Audit F9: 'exclude' dropped every line containing [CONFIRM, so 15 of 17 FAQ answers (FAQ 1's "Forgot
    password" route among them) never reached MatiX. v4 drops only the [CONFIRM: ...] note; a line starting with a bare
    [CONFIRM] (wholly unverified) or holding nothing but a note is still left out. v3 is unchanged."""
    content = db.current_content()
    v3, v4 = seed_text(seed_messages(content, [], 3)[0]), seed_text(seed_messages(content, [], 4)[0])
    answer = '- **Answer:** Use "Forgot password" on the login page first.'
    assert answer in v4 and answer not in v3
    assert "[CONFIRM" not in v4 and "exact reset page names" not in v4
    assert "Support hours, response time" not in v4  # "EN: [CONFIRM] Support hours...": the whole line is unverified
    body = "Fact one.\n- **Answer:** **[CONFIRM: only a question]**\nFact two **[CONFIRM: detail?]** and more."
    assert prompts.rendered_body_v4(body, "exclude") == "Fact one.\nFact two and more."
    # A label left with no value, and a line that only describes the marker ("[CONFIRM: ...]"), are left out too.
    assert prompts.rendered_body_v4("Contact: **[CONFIRM: phone?]**.\nText in [CONFIRM: ...] is NOT verified.\nKept.",
                                    "exclude") == "Kept."
    assert "Contact:." not in v4 and "Text in is NOT verified" not in v4
    assert set(v3.splitlines()) <= set(v4.splitlines())  # v4 only adds lines; the rest is byte-for-byte v3
    # A note in a table cell qualifies that cell (glossary: "[CONFIRM: preferred Greek term]"): the row stays out.
    assert prompts.rendered_body_v4("| keypad | πληκτρολόγιο [CONFIRM: term] |\n| a | b |", "exclude") == "| a | b |"
    assert "μονάδα εντοπισμού" not in v4
    assert prompts.rendered_body_v4(body, "mark") == body
    assert seed_messages(content, ["A lesson."], 4)[1] == seed_messages(content, ["A lesson."], 3)[1]


def test_old_v1_conversation_keeps_its_seed_hash():
    content = _content()
    ids = [c["revision_id"] for c in content]
    cid = db.create_conversation("old", [], ids, "el", seed_renderer_version=1)
    v1 = seed_messages(db.content_by_revision_ids(ids), [], 1)
    assert SEED_RENDERER_VERSION == 4 and isinstance(v1[0]["content"], str)
    resumed = session()
    ChatBot(resumed, FakeClient()).load_conversation(cid)
    assert _sha(resumed.messages[:2]) == _sha(v1)


# --- K4: source ids per reply --------------------------------------------------------------------------

def test_reply_stores_named_ids_verbatim_and_hides_the_marker():
    rid = _content()[0]["revision_id"]
    reply = f"Open 9 to 5. [sources: r{rid}, r999999]"
    ss, client, shown = _chat(reply)
    row = _reply_row(ss.conversation_id)
    assert json.loads(row["content_json"]) == [{"type": "text", "text": reply}]  # stored as sent
    assert shown == "Open 9 to 5." and "[sources" not in shown
    assert json.loads(row["source_ids"]) == [rid]  # the unknown id is dropped
    assert chatbot.NO_SOURCE not in json.loads(row["grounding_flags"])


def test_reply_without_an_id_goes_to_the_review_queue():
    ss, _, _ = _chat("Hello! [sources: none]")
    row = _reply_row(ss.conversation_id)
    assert json.loads(row["source_ids"]) == []
    assert [(q["id"], q["grounding_flags"]) for q in db.list_grounding_flags()] == [(row["id"], [chatbot.NO_SOURCE])]


def test_reply_in_the_other_language_goes_to_the_review_queue():
    """Audit F6: the toggle sets the chat's one language; a Greek or English reply in the other script is flagged
    for staff review (stored and shown as sent). Short replies have too few letters to judge."""
    ss, _, _ = _chat("Η πλατφόρμα δείχνει τη θέση του οχήματος κάθε λεπτό. [sources: none]", lang="en")
    assert chatbot.WRONG_LANGUAGE in json.loads(_reply_row(ss.conversation_id)["grounding_flags"])
    ss, _, _ = _chat("The platform shows the vehicle's position every minute. [sources: none]", lang="el")
    assert chatbot.WRONG_LANGUAGE in json.loads(_reply_row(ss.conversation_id)["grounding_flags"])
    for reply, lang in [("Η πλατφόρμα δείχνει τη θέση (Live tracking) κάθε λεπτό. [sources: none]", "el"),
                        ("The platform shows the vehicle's position every minute. [sources: none]", "en"),
                        ("OK, thanks! [sources: none]", "el")]:
        ss, _, _ = _chat(reply, lang=lang)
        assert chatbot.WRONG_LANGUAGE not in json.loads(_reply_row(ss.conversation_id)["grounding_flags"])


def test_v1_conversation_is_never_flagged_for_a_missing_id():
    ids = [c["revision_id"] for c in _content()]
    cid = db.create_conversation("old", [], ids, "el", seed_renderer_version=1)
    ss = session()
    bot = ChatBot(ss, FakeClient(message(text("Hello"))))
    bot.load_conversation(cid)
    bot.process_user_input("hi")
    assert chatbot.NO_SOURCE not in json.loads(_reply_row(cid)["grounding_flags"])


def test_marker_split_across_stream_chunks_is_stripped():
    chunks = ["Open 9 to 5.", "\n\n[sour", "ces: r1", "2]"]
    assert "".join(strip_confirm_stream(chunks, strip_markers)) == "Open 9 to 5."
    assert source_ids("x [sources: r12, r40] y") == [12, 40] and source_ids("[sources: none]") == []
    assert strip_markers("A **[CONFIRM: x]** b [Sources: r3]") == "A b"


@pytest.mark.usefixtures("on_sqlite")  # SQLite's migration history: Postgres starts at baseline 28
def test_migration_19_adds_only_source_ids():
    with db.connect() as conn:
        columns = {r["name"] for r in conn.execute("PRAGMA table_info(messages)")}
        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS) >= 19
    assert "source_ids" in columns
    assert "source_ids" in db.MIGRATIONS[18] and db.MIGRATIONS[18].count("ALTER TABLE") == 1
