import json
from html import escape
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import chatbot
import config
import db
from fakes import FakeClient, message, text, tool_use
from i18n import SUGGESTIONS, TEXT
from prompts import identity

APP = str(Path(__file__).parent.parent / "app.py")
QUESTION = "My tracker on IKX-1234 stopped updating, call me on 6912345678 after 5pm, I'm Maria"
SHOWN = "My tracker on [PLATE_1] stopped updating, call me on [PHONE_1] after 5pm, I'm Maria"
ANSWER = "I've opened request REQ-1. A colleague will call you after 5pm."
REQUEST = {"request_type": "no_communication", "plate": "[PLATE_1]", "summary": "Unit not updating",
           "contact_name": "Maria", "contact_phone": "[PHONE_1]", "preferred_contact_time": "after 5pm",
           "language": "en", "urgency": "medium"}


def _fake(monkeypatch, *replies):
    client = FakeClient(*replies)
    monkeypatch.setattr(chatbot, "_default_client", lambda: client)
    return client


def _hero(at):
    return next((m.value for m in at.markdown if m.value.startswith('<div class="eva-hero"')), None)


def _messages(at):
    return [m.markdown[0].value for m in at.chat_message]


def test_request_routed_to_sonnet_shows_number_and_reopens_in_same_session(monkeypatch, auto_confirm):
    client = _fake(monkeypatch,
                   message(text("C")),  # Haiku screen: complex -> Sonnet
                   message(tool_use("create_support_request", REQUEST)),
                   message(text(ANSWER + " [CONFIRM: callback window]")))

    at = AppTest.from_file(APP).run(timeout=30)
    assert at.title[0].value == "MatiX, virtual support assistant"
    at.chat_input[0].set_value(QUESTION).run(timeout=30)
    assert not at.exception
    # The redacted text is what was stored, so the conversation re-renders from the database identically.
    assert _messages(at) == [QUESTION, ANSWER]
    assert client.calls[1]["model"] == config.MODEL
    assert at.session_state.display[-1]["model"] == config.MODEL  # recorded for staff, not shown
    assert all(s in at.info[0].value for s in ("REQ-1", "IKX-1234", "6912345678"))
    assert db.list_tickets()[0]["kind"] == "request"

    at.sidebar.button[0].click().run(timeout=30)  # New chat
    assert _messages(at) == []
    at.sidebar.button(key="open_1").click().run(timeout=30)
    assert _messages(at) == [SHOWN, ANSWER]
    assert "REQ-1" in at.info[0].value


def test_an_english_message_gets_an_english_reply_and_the_page_language_stays(monkeypatch):
    """Evaluation 2026-12-18 #4: no toggle choice, so the reply follows the message; the toggle is untouched."""
    client = _fake(monkeypatch, message(text("S")), message(text("Sure.")), message(text("S")), message(text("Done.")))
    at = AppTest.from_file(APP).run(timeout=30)
    at.chat_input[0].set_value("hw do i instal teh trakcer in my car").run(timeout=30)
    assert not at.exception
    assert client.calls[1]["system"] == identity("en") and at.session_state.lang == "el"
    at.chat_input[0].set_value("ok").run(timeout=30)  # no signal: the language stays English
    assert not at.exception and client.calls[3]["system"] == identity("en")


def test_history_lists_only_this_sessions_chats(monkeypatch):
    other = db.create_conversation("another customer's chat")  # e.g. a different browser
    _fake(monkeypatch, message(text("S")), message(text("Γεια σας!")))
    at = AppTest.from_file(APP).run(timeout=30)
    assert not any(b.key == f"open_{other}" for b in at.sidebar.button)
    assert TEXT["el"]["history_empty"] in [c.value for c in at.sidebar.caption]

    at.chat_input[0].set_value("Γεια").run(timeout=30)
    keys = [b.key for b in at.sidebar.button if b.key and b.key.startswith("open_")]
    assert keys == [f"open_{at.session_state.conversation_id}"]

    restarted = AppTest.from_file(APP).run(timeout=30)  # a fresh session sees no history
    assert not any(b.key and b.key.startswith("open_") for b in restarted.sidebar.button)


def test_welcome_suggestion_starts_a_chat(monkeypatch):
    _fake(monkeypatch, message(text("S")), message(text("Χρησιμοποιήστε το «Forgot password».")))
    at = AppTest.from_file(APP).run(timeout=30)
    assert _hero(at)  # welcome card
    at.button(key="suggest_0").click().run(timeout=30)
    assert not at.exception
    assert _messages(at) == [SUGGESTIONS["el"][0][1], "Χρησιμοποιήστε το «Forgot password»."]
    assert not any(b.key and b.key.startswith("suggest_") for b in at.button)  # welcome is gone


def test_language_toggle_shows_one_language_and_reaches_the_model(monkeypatch):
    client = _fake(monkeypatch, message(text("S")), message(text("Use “Forgot password”.")))
    at = AppTest.from_file(APP).run(timeout=30)
    hero = _hero(at)
    assert TEXT["el"]["hero_title"] in hero and TEXT["en"]["hero_title"] not in hero

    at.segmented_control[0].set_value("en").run(timeout=30)
    hero = _hero(at)
    assert TEXT["en"]["hero_title"] in hero and TEXT["el"]["hero_title"] not in hero
    assert at.button(key="suggest_0").label == SUGGESTIONS["en"][0][1]
    assert at.chat_input[0].placeholder == TEXT["en"]["input"]

    at.button(key="suggest_0").click().run(timeout=30)
    assert client.calls[-1]["system"] == identity("en")
    assert db.get_conversation(at.session_state.conversation_id)["language"] == "en"


def _markdown_index(at, start):
    return next((i for i, m in enumerate(at.markdown) if m.value.startswith(start)), None)


@pytest.mark.parametrize("lang, other", [("el", "en"), ("en", "el")])
def test_first_screen_discloses_ai_before_any_model_call(monkeypatch, lang, other):
    client = _fake(monkeypatch)
    at = AppTest.from_file(APP)
    at.query_params["lang"] = lang
    at.run(timeout=30)
    notice = _markdown_index(at, '<div class="eva-footnote"')
    assert notice == len(at.markdown) - 1  # a footnote: the last item on the page
    value = at.markdown[notice].value
    assert escape(TEXT[lang]["disclosure"]) in value and escape(TEXT[other]["disclosure"]) not in value
    assert 'role="note"' in value and f'aria-label="{escape(TEXT[lang]["disclosure_label"])}"' in value
    assert any(TEXT[lang]["subtitle"] in m.value for m in at.markdown)  # repeated in the header
    assert client.calls == []
    assert at.session_state.disclosure_shown_at


def test_talk_to_person_works_when_the_model_is_down(monkeypatch):
    client = FakeClient(error=RuntimeError("provider down"))
    monkeypatch.setattr(chatbot, "_default_client", lambda: client)
    at = AppTest.from_file(APP).run(timeout=30)
    at.session_state.pii["[PHONE_1]"] = "6912345678"  # a phone from the chat: the button may file at once
    at.button(key="talk_to_person").click().run(timeout=30)
    assert not at.exception and client.calls == []
    assert "REQ-1" in at.info[0].value
    assert at.button(key="talk_to_person").disabled
    conversation = db.get_conversation(at.session_state.conversation_id)
    assert conversation["handoff_reason"] == "customer_button" and conversation["disclosure_shown_at"]


def test_talk_to_person_without_a_phone_opens_the_form_and_files_nothing():
    at = AppTest.from_file(APP).run(timeout=30)
    at.button(key="talk_to_person").click().run(timeout=30)
    assert not at.exception and db.list_tickets() == [] and at.session_state.support_form_open
    assert '["form"]' in _a11y_script(at)  # scrolled into view: on a phone the page is pinned to the bottom
    at.session_state.support_form_open = False  # the customer closes the form, then clicks again: it reopens
    at.button(key="talk_to_person").click().run(timeout=30)
    assert at.session_state.support_form_open and db.list_tickets() == []


def test_blank_message_is_ignored(monkeypatch):
    client = _fake(monkeypatch)
    at = AppTest.from_file(APP).run(timeout=30)
    at.chat_input[0].set_value("   ").run(timeout=30)
    assert not at.exception and client.calls == [] and not at.session_state.display


def test_two_unknown_answers_offer_a_person_and_the_third_opens_a_ticket(monkeypatch):
    dont_know = "I don't know that, sorry."
    client = _fake(monkeypatch, *[r for _ in range(3) for r in (message(text("S")), message(text(dont_know)))])
    at = AppTest.from_file(APP)
    at.query_params["lang"] = "en"
    at.run(timeout=30)
    for question in ("Q1", "Q2"):
        at.chat_input[0].set_value(question).run(timeout=30)
    assert TEXT["en"]["offer_human"] in [i.value for i in at.info] and not db.list_tickets()
    at.chat_input[0].set_value("Q3").run(timeout=30)
    assert db.list_tickets()[0]["reason"] == "unresolved"
    assert TEXT["en"]["offer_human"] not in [i.value for i in at.info] and "REQ-1" in at.info[0].value
    # Display-only: the notice never reaches the model or the stored history.
    stored = json.dumps([m["content"] for m in db.load_messages(at.session_state.conversation_id)])
    sent = json.dumps([c["messages"] for c in client.calls if "messages" in c], ensure_ascii=False)
    assert TEXT["en"]["disclosure"] not in stored and TEXT["en"]["disclosure"] not in sent


def test_staff_page_needs_password_in_password_mode(monkeypatch):
    page = str(Path(APP).parent / "pages" / "feedback.py")
    import staff
    monkeypatch.setattr(config, "STAFF_AUTH", "password")
    monkeypatch.setattr(config, "STAFF_PASSWORD_HASHES", {})
    assert "STAFF_PASSWORD_HASHES" in AppTest.from_file(page).run(timeout=30).info[0].value
    monkeypatch.setattr(config, "STAFF_PASSWORD_HASHES", {"vic@example.com": staff.hash_password("s3cret-password")})
    monkeypatch.setattr(config, "STAFF_VIEWERS", {"vic@example.com"})
    at = AppTest.from_file(page).run(timeout=30)

    def sign_in(password):
        at.text_input[0].set_value("vic@example.com")
        at.text_input[1].set_value(password)
        next(b for b in at.button if b.label == "Sign in").click().run(timeout=30)
    sign_in("nope")
    assert at.error and "staff_seen" not in at.session_state
    sign_in("s3cret-password")
    assert at.subheader[0].value.startswith("Accuracy")
    assert not any(b.label == "Retire" or b.label.startswith("Approve") for b in at.button)  # read-only


def test_widget_mode_is_compact_and_takes_the_page_language(monkeypatch):
    _fake(monkeypatch)
    at = AppTest.from_file(APP)
    at.query_params["widget"] = "1"
    at.query_params["lang"] = "en"
    at.run(timeout=30)
    assert not at.exception
    assert not at.title  # the chat panel's header shows MatiX's name instead
    assert TEXT["en"]["hero_title"] in _hero(at)
    assert [b.label for b in at.button if b.key and b.key.startswith("suggest_")] == [q for _, q in SUGGESTIONS["en"]]


def test_widget_script_and_demo_page_are_served_from_static():
    static = Path(APP).parent / "static"
    widget = (static / "eva-widget.js").read_text(encoding="utf-8")
    for option in ("data.evaUrl", "data.lang", "data.color", "data.position", "data.teaser"):
        assert option in widget
    assert 'searchParams.set("widget", "1")' in widget
    assert 'src="eva-widget.js"' in (static / "demo.html").read_text(encoding="utf-8")


def _a11y_script(at):
    """The srcdoc of app._page_a11y's zero-height component frame."""
    return next(e.proto.srcdoc for e in at.get("iframe") if "eva-live" in e.proto.srcdoc)


def test_accessibility_page_language_reply_announcement_and_delete_name(monkeypatch):
    """C05: A3 sets <html lang> from the toggle, A1 announces a new reply once with fixed i18n text (never the
    model's words), A2 gives the icon-only delete button a name."""
    _fake(monkeypatch, message(text("S")), message(text("Γεια σας!")))
    at = AppTest.from_file(APP).run(timeout=30)
    script = _a11y_script(at)
    assert 'documentElement.lang = "el"' in script and 'const say = "";' in script
    assert '["top"]' in script  # no conversation yet: show the page top, not Streamlit's pinned bottom

    at.chat_input[0].set_value("Γεια").run(timeout=30)
    assert not at.exception
    script = _a11y_script(at)
    assert f"const say = {json.dumps(TEXT['el']['replied'])};" in script and "Γεια σας" not in script
    cid = at.session_state.conversation_id
    assert at.sidebar.button(key=f"delete_{cid}").label == TEXT["el"]["delete"]

    at.run(timeout=30)  # a later run with no new reply says nothing
    assert 'const say = "";' in _a11y_script(at)


def test_a_too_long_paste_is_cut_to_the_limit_with_a_note(monkeypatch):
    """Audit F4: st.chat_input ignores a change longer than max_chars, so a long paste vanished silently. The page
    script cuts the paste to config.MAX_INPUT_CHARS and shows (and announces) the language's note."""
    _fake(monkeypatch)
    at = AppTest.from_file(APP).run(timeout=30)
    script = _a11y_script(at)
    note = TEXT["el"]["input_too_long"].format(max=f"{config.MAX_INPUT_CHARS:,}")
    assert f"limit = {config.MAX_INPUT_CHARS}, note = {json.dumps(note)};" in script
    assert 'addEventListener("paste"' in script and 'stChatInputTextArea' in script


def test_widget_teaser_is_a_button_and_phone_is_marked_required():
    """C05: A7 the greeting is a real button, hidden from the Tab order when not shown; A8 phone says required."""
    widget = (Path(APP).parent / "static" / "eva-widget.js").read_text(encoding="utf-8")
    assert '<button class="msg" type="button">' in widget and 'role="status"' not in widget
    assert "pointer-events:none;visibility:hidden" in widget
    assert "#93C5FD" not in widget  # A5: the old 1.8:1 focus ring
    assert "(υποχρεωτικό)" in TEXT["el"]["form_phone"] and "(required)" in TEXT["en"]["form_phone"]


def test_a_model_outage_keeps_the_message_on_screen_and_offers_a_retry(monkeypatch):
    """O2/F2: when every model fails, the customer's words stay on screen (and stored), a warning and a Retry
    button show, no ticket opens, and Retry re-runs the turn from SQLite without storing the message twice."""
    class Outage(FakeClient):
        down = True

        def stream(self, **params):
            if self.down:
                self.calls.append(params)
                raise RuntimeError("provider down")
            return super().stream(**params)

    client = Outage(message(text("S")), message(text("Back again.")))
    monkeypatch.setattr(chatbot, "_default_client", lambda: client)
    at = AppTest.from_file(APP)
    at.query_params["lang"] = "en"
    at.run(timeout=30)
    at.chat_input[0].set_value("Is my tracker online?").run(timeout=30)
    assert not at.exception
    assert _messages(at) == ["Is my tracker online?"]
    assert [w.value for w in at.warning] == [TEXT["en"]["unavailable_saved"]]
    cid = at.session_state.conversation_id
    assert [r["content"] for r in db.load_messages(cid)] == ["Is my tracker online?"]
    assert db.list_tickets(cid) == [] and not at.button(key="talk_to_person").disabled

    client.down = False
    at.button(key="retry_turn").click().run(timeout=30)
    assert not at.exception
    assert _messages(at) == ["Is my tracker online?", "Back again."]
    assert not at.warning and at.session_state.retry_pending is None
    assert [r["role"] for r in db.load_messages(cid)] == ["user", "assistant"]  # one user row, not two


def test_rate_limited_and_degraded_messages_never_reach_the_model(monkeypatch):
    """O3 in the UI: app.py runs ChatBot.gate after the safety check and before route()."""
    monkeypatch.setattr(config, "SCREEN_INPUTS", True)
    monkeypatch.setattr(config, "RATE_SESSION_BURST", 1.0)
    monkeypatch.setattr(config, "RATE_SESSION_PER_MIN", 0.001)
    client = _fake(monkeypatch, message(text("S")), message(text("First answer")))
    at = AppTest.from_file(APP)
    at.query_params["lang"] = "en"
    at.run(timeout=30)
    at.chat_input[0].set_value("Q1").run(timeout=30)
    at.chat_input[0].set_value("Q2").run(timeout=30)
    assert not at.exception and len(client.calls) == 2  # Q1's screen and reply only
    assert at.chat_message[-1].markdown[0].value == TEXT["en"]["rate_limited"]

    monkeypatch.setattr(config, "RATE_SESSION_BURST", 1000.0)
    monkeypatch.setattr(config, "DAILY_BUDGET_USD", 0.000001)  # Q1's logged cost already exceeds it
    at = AppTest.from_file(APP)
    at.query_params["lang"] = "en"
    at.run(timeout=30)
    at.chat_input[0].set_value("Q3").run(timeout=30)
    assert len(client.calls) == 2 and TEXT["en"]["degraded"] in at.chat_message[-1].markdown[0].value
    assert "REQ-" in at.info[0].value  # the degraded turn opened a ticket


@pytest.mark.parametrize("answer, outcome", [("solved_yes", "confirmed_resolved"), ("solved_no", "not_solved"),
                                             ("solved_skip", "assumed_resolved")])
def test_end_chat_asks_whether_it_was_solved(monkeypatch, answer, outcome):
    """V2: confirmed and assumed resolution come from the customer's answer, one language at a time."""
    _fake(monkeypatch, message(text("S")), message(text("Use “Forgot password”.")))
    at = AppTest.from_file(APP)
    at.query_params["lang"] = "en"
    at.run(timeout=30)
    at.chat_input[0].set_value("I forgot my password").run(timeout=30)
    cid = at.session_state.conversation_id
    next(b for b in at.sidebar.button if b.label == TEXT["en"]["end_chat"]).click().run(timeout=30)
    assert db.get_conversation(cid)["outcome"] is None  # nothing is recorded until the customer answers
    assert TEXT["en"]["solved_question"] in [c.value for c in at.sidebar.caption]
    assert TEXT["el"]["solved_question"] not in [c.value for c in at.sidebar.caption]
    at.sidebar.button(key=f"end_{outcome}").click().run(timeout=30)
    assert not at.exception
    assert db.get_conversation(cid)["outcome"] == outcome
    assert at.session_state.conversation_id != cid


def test_end_chat_with_a_ticket_open_is_escalated_without_the_question(monkeypatch):
    monkeypatch.setattr(chatbot, "_default_client", lambda: FakeClient(error=RuntimeError("down")))
    at = AppTest.from_file(APP).run(timeout=30)
    at.session_state.pii["[PHONE_1]"] = "6912345678"
    at.button(key="talk_to_person").click().run(timeout=30)
    cid = at.session_state.conversation_id
    next(b for b in at.sidebar.button if b.label == TEXT["el"]["end_chat"]).click().run(timeout=30)
    assert not at.exception and db.get_conversation(cid)["outcome"] == "escalated"


def _fill(at, **values):
    if not at.expander:  # the form shows only after "Talk to a person"
        at.button(key="talk_to_person").click().run(timeout=30)
    for key, value in values.items():
        (at.text_area if key == "message" else at.text_input)(key=f"form_{key}").set_value(value)


def _submit(at):
    next(b for b in at.button if b.label == TEXT["en"]["send_request"]).click().run(timeout=30)


def test_support_form_opens_one_ticket_with_the_typed_contact_details(monkeypatch):
    client = _fake(monkeypatch)
    at = AppTest.from_file(APP)
    at.query_params["lang"] = "en"
    at.run(timeout=30)
    assert len(at.expander) == 0  # one entry point: the form shows only after "Talk to a person"
    at.button(key="talk_to_person").click().run(timeout=30)
    assert at.expander[0].label == TEXT["en"]["form_title"]
    _fill(at, name="Maria K", phone="+30 691 234 5678", email="maria.k@example.com", plate="IKX-1234",
          message="Tracker stopped. Call me on 6912345678")
    _submit(at)
    assert not at.exception and client.calls == []
    ticket = db.list_tickets()[0]
    assert (ticket["contact_name"], ticket["contact_phone"], ticket["plate"], ticket["contact_email"],
            ticket["preferred_contact_time"]) == \
        ("Maria K", "+30 691 234 5678", "IKX-1234", "maria.k@example.com", None)
    assert "6912345678" not in ticket["summary"] + ticket["payload"] and "[PHONE]" in ticket["summary"]
    assert db.get_conversation(at.session_state.conversation_id)["handoff_reason"] == "customer_form"
    assert "REQ-1" in at.info[0].value and len(at.expander) == 0  # the banner replaces the form
    assert len(db.list_tickets()) == 1


def test_support_form_rejects_a_bad_phone_and_creates_nothing():
    at = AppTest.from_file(APP)
    at.query_params["lang"] = "en"
    at.run(timeout=30)
    _fill(at, phone="call me", message="hello")
    _submit(at)
    assert [e.value for e in at.error] == [TEXT["en"]["form_phone_invalid"]] and db.list_tickets() == []


def test_support_form_email_is_optional(monkeypatch):
    _fake(monkeypatch)
    at = AppTest.from_file(APP)
    at.query_params["lang"] = "en"
    at.run(timeout=30)
    _fill(at, phone="6912345678")
    _submit(at)
    ticket = db.list_tickets()[0]
    assert not at.exception and not ticket["contact_email"] and not ticket["preferred_contact_time"]


@pytest.mark.parametrize("bad", ["maria", "maria@", "maria@example", "a b@example.com", "x" * 130 + "@example.com"])
def test_support_form_rejects_a_bad_email_and_creates_nothing(bad):
    at = AppTest.from_file(APP)
    at.query_params["lang"] = "en"
    at.run(timeout=30)
    _fill(at, phone="6912345678", email=bad)
    _submit(at)
    assert [e.value for e in at.error] == [TEXT["en"]["form_email_invalid"]] and db.list_tickets() == []


def test_the_form_does_not_ask_for_a_date_or_time():
    assert TEXT["en"]["form_email"].startswith("Email") and TEXT["el"]["form_email"].startswith("Email")
    at = AppTest.from_file(APP)
    at.query_params["lang"] = "en"
    at.run(timeout=30)
    assert len(at.get("datetime_input")) == 0


def test_feedback_form_saves_the_rating_on_submit(monkeypatch):
    _fake(monkeypatch, message(text("S")), message(text("Hello!")))
    at = AppTest.from_file(APP)
    at.query_params["lang"] = "en"
    at.run(timeout=30)
    at.chat_input[0].set_value("Hi").run(timeout=30)
    cid = at.session_state.conversation_id
    at.sidebar.feedback(key=f"rating_{cid}").set_value(1)
    at.sidebar.text_input(key=f"rating_{cid}_comment").set_value("fast")
    next(b for b in at.sidebar.button if b.label == TEXT["en"]["send_feedback"]).click().run(timeout=30)
    assert not at.exception
    assert [(r["value"], r["comment"]) for r in db.list_ratings()] == [(1, "fast")]


def test_reply_comment_has_a_send_button_and_a_sent_state(monkeypatch):
    """Audit F11: a thumb is saved at once ("Thanks, noted."); the optional comment goes with a Send button, and
    once sent the form is replaced by a confirmation."""
    _fake(monkeypatch, message(text("S")), message(text("Hello!")))
    at = AppTest.from_file(APP)
    at.query_params["lang"] = "en"
    at.run(timeout=30)
    at.chat_input[0].set_value("Hi").run(timeout=30)
    key = f"fb_{at.session_state.display[-1]['message_id']}"
    at.feedback(key=key).set_value(0).run(timeout=30)
    assert [(f["value"], f["comment"]) for f in db.list_feedback()] == [(-1, "")]
    assert TEXT["en"]["feedback_thanks"] in [c.value for c in at.caption]
    at.text_input(key=f"{key}_comment").set_value("wrong menu name")
    next(b for b in at.button if b.label == TEXT["en"]["send_feedback"]).click().run(timeout=30)
    assert not at.exception
    assert [(f["value"], f["comment"]) for f in db.list_feedback()] == [(-1, "wrong menu name")]
    assert TEXT["en"]["feedback_sent"] in [c.value for c in at.caption]
    assert not [w for w in at.text_input if w.key == f"{key}_comment"]


def test_remember_device_box_sets_and_clears_the_cookie(monkeypatch):
    """Audit F12: unticked by default; ticking links the chat to a device token (only its hash is stored) and
    writes the cookie; unticking unlinks it and clears the cookie."""
    _fake(monkeypatch, message(text("S")), message(text("Hello!")))
    at = AppTest.from_file(APP)
    at.query_params["lang"] = "en"
    at.run(timeout=30)
    at.chat_input[0].set_value("Hi").run(timeout=30)
    cid = at.session_state.conversation_id
    box = at.sidebar.checkbox(key="remember_device_box")
    assert box.label == TEXT["en"]["remember_device"] and not box.value
    box.check().run(timeout=30)
    token = at.session_state.device_token
    cookie = next(e.proto.srcdoc for e in at.get("iframe") if "eva_device" in e.proto.srcdoc)
    assert json.dumps(token) in cookie and f"Max-Age={config.RETENTION_DAYS * 86400}" in cookie
    assert '"__Host-eva_device"' in cookie and '"; Secure"' in cookie  # HTTPS pages use the __Host- name
    assert db.get_conversation(cid)["device_hash"] and token not in str(db.get_conversation(cid))
    at.sidebar.checkbox(key="remember_device_box").uncheck().run(timeout=30)
    cookie = next(e.proto.srcdoc for e in at.get("iframe") if "eva_device" in e.proto.srcdoc)
    assert "Max-Age=0" in cookie and db.get_conversation(cid)["device_hash"] is None


def test_refresh_reopens_the_chat_from_the_address_bar_token(monkeypatch):
    """C06: the URL carries a random token (never the id); a new session with it shows the same chat."""
    _fake(monkeypatch, message(text("S")), message(text("Hello Maria")))
    at = AppTest.from_file(APP)
    at.query_params["lang"] = "en"
    at.run(timeout=30)
    at.chat_input[0].set_value("Hi").run(timeout=30)
    token = at.query_params["chat"]
    token = token[0] if isinstance(token, list) else token
    assert token and token != str(at.session_state.conversation_id)

    again = AppTest.from_file(APP)  # a refresh: new session, same URL
    again.query_params.update({"lang": "en", "chat": token})
    again.run(timeout=30)
    assert not again.exception and _messages(again) == ["Hi", "Hello Maria"]
    assert again.session_state.conversation_id == at.session_state.conversation_id

    again.sidebar.button[0].click().run(timeout=30)  # New chat: the token leaves the URL
    assert "chat" not in again.query_params


def test_image_uploads_on_shows_the_notice_and_text_still_works(monkeypatch):
    """C08: the admin switch adds the notice and a file-accepting input; a text-only message is unchanged."""
    monkeypatch.setattr(config, "IMAGE_UPLOADS", True)
    _fake(monkeypatch, message(text("S")), message(text("Hello!")))
    at = AppTest.from_file(APP).run(timeout=30)
    assert TEXT["el"]["image_notice"] in [c.value for c in at.caption]
    at.chat_input[0].set_value("hi").run(timeout=30)
    assert not at.exception
    assert _messages(at) == ["hi", "Hello!"]


def test_privacy_screen_shows_the_third_party_reply_and_stores_it(monkeypatch):
    # Value: protects=a question about someone else's car gets the privacy reply on screen (N18); fails_when=app.py
    # shows t["screened"] again; why_new=only ChatBot.screened_reply is tested; seam=none; no_claim=screen prompt quality
    from types import SimpleNamespace
    screen = message(text("P"))
    screen.usage = SimpleNamespace(input_tokens=40, output_tokens=1, cache_read_input_tokens=0,
                                   cache_creation_input_tokens=0)
    client = _fake(monkeypatch, screen)
    at = AppTest.from_file(APP)
    at.query_params["lang"] = "en"
    at.run(timeout=30)
    at.chat_input[0].set_value("Where is my neighbour's car right now?").run(timeout=30)
    assert not at.exception and len(client.calls) == 1  # the screen only; no model answered
    assert _messages(at) == ["Where is my neighbour's car right now?", TEXT["en"]["third_party"]]
    rows = db.load_messages(at.session_state.conversation_id)
    assert chatbot._text_of(rows[-1]["content"]) == TEXT["en"]["third_party"]
    with db.connect() as conn:
        reason = conn.execute("SELECT reason FROM usage_log ORDER BY id DESC LIMIT 1").fetchone()["reason"]
    assert reason.startswith("Privacy screen:")


def test_staff_translated_text_cannot_close_the_page_script(monkeypatch):
    """Review fix: values in the page's inline scripts have < and > escaped, so a translation (approved by one
    translation admin) holding "</script>" stays inert text inside the script."""
    import i18n
    _fake(monkeypatch)
    real = i18n.texts
    monkeypatch.setattr(i18n, "texts", lambda lang: {**real(lang), "input_too_long": "</script><b>{max}"})
    script = _a11y_script(AppTest.from_file(APP).run(timeout=30))
    assert "</script><b>" not in script and "\\u003c/script\\u003e\\u003cb\\u003e" in script


def test_a_failed_reply_in_a_chat_with_a_request_still_says_so(monkeypatch):
    """F2: a failed turn shows no reply text, so the warning shows even when the chat already has a request
    (before F2 the degraded text said it; without the warning the customer saw only a bare Retry button)."""
    client = FakeClient(error=RuntimeError("provider down"))
    monkeypatch.setattr(chatbot, "_default_client", lambda: client)
    at = AppTest.from_file(APP)
    at.query_params["lang"] = "en"
    at.run(timeout=30)
    at.session_state.pii["[PHONE_1]"] = "6912345678"
    at.button(key="talk_to_person").click().run(timeout=30)
    assert at.session_state.handoff_ticket
    at.chat_input[0].set_value("Is my tracker online?").run(timeout=30)
    assert not at.exception
    assert TEXT["en"]["unavailable_saved"] in [w.value for w in at.warning]
    assert at.button(key="retry_turn")


def test_a_turn_that_fails_before_storing_is_logged_by_class_only(monkeypatch, caplog):
    def broken(self, prompt):
        raise db.OperationalError("secret detail 6912345678")
    monkeypatch.setattr(chatbot.ChatBot, "gate", broken)
    at = AppTest.from_file(APP).run(timeout=30)
    at.chat_input[0].set_value("hello").run(timeout=30)
    assert [e.value for e in at.error] == [TEXT["el"]["unavailable"]]  # the default language
    assert "customer turn failed: OperationalError" in caplog.text
    assert "6912345678" not in caplog.text


def test_the_app_never_purges_the_data_api_does(monkeypatch):
    """API prompt 8: there is no direct mode, so the app never runs the retention purge (or init_db); the API runs it at
    start-up and daily (tests/test_api_skeleton.py::test_lifespan_purges_idempotency_records)."""
    import streamlit as st
    import db as real_db
    calls = []
    monkeypatch.setattr(real_db, "purge_older_than", lambda days: calls.append(days))
    monkeypatch.setattr(real_db, "init_db", lambda: calls.append("init_db"))
    st.cache_resource.clear()
    at = AppTest.from_file(APP).run(timeout=30)
    at.run(timeout=30)
    assert not at.exception and calls == []
    source = (Path(APP).read_text(encoding="utf-8"))
    assert "purge_older_than" not in source and "db.init_db(" not in source


@pytest.mark.parametrize("lang, other", [("el", "en"), ("en", "el")])
def test_privacy_notice_shows_before_any_contact_is_asked_for(monkeypatch, lang, other):
    """Evaluation 2026-12-18 #11: the customer reads how a phone number is used before MatiX or the form asks for one."""
    client = _fake(monkeypatch)
    at = AppTest.from_file(APP)
    at.query_params["lang"] = lang
    at.run(timeout=30)
    notice = _markdown_index(at, '<div class="eva-disclosure eva-privacy"')
    assert notice is not None and notice < _markdown_index(at, '<div class="eva-hero"')
    value = at.markdown[notice].value
    assert escape(TEXT[lang]["privacy_notice"]) in value and escape(TEXT[other]["privacy_notice"]) not in value
    assert 'role="note"' in value and f'aria-label="{escape(TEXT[lang]["privacy_label"])}"' in value
    assert client.calls == []
    at.button(key="privacy_close").click().run(timeout=30)  # the customer may close it, and it stays closed
    assert _markdown_index(at, '<div class="eva-disclosure eva-privacy"') is None
    at.run(timeout=30)
    assert _markdown_index(at, '<div class="eva-disclosure eva-privacy"') is None
