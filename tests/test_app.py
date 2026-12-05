from pathlib import Path

from streamlit.testing.v1 import AppTest

import chatbot
import config
import db
from fakes import FakeClient, message, text, tool_use

APP = str(Path(__file__).parent.parent / "app.py")
QUESTION = "My tracker on IKX-1234 stopped updating, call me on 6912345678 after 5pm, I'm Maria"
SHOWN = "My tracker on [PLATE_1] stopped updating, call me on [PHONE_1] after 5pm, I'm Maria"
ANSWER = "I've opened request REQ-1. A colleague will call you after 5pm."
REQUEST = {"request_type": "no_communication", "plate": "[PLATE_1]", "summary": "Unit not updating",
           "contact_name": "Maria", "contact_phone": "[PHONE_1]", "preferred_contact_time": "after 5pm",
           "language": "en", "urgency": "medium"}


def test_request_routed_to_sonnet_shows_number_then_resumed_after_restart(monkeypatch):
    client = FakeClient(
        message(text("C")),  # Haiku screen: complex -> Sonnet
        message(tool_use("create_support_request", REQUEST)),
        message(text(ANSWER + " [CONFIRM: callback window]")),
    )
    monkeypatch.setattr(chatbot, "_default_client", lambda: client)

    at = AppTest.from_file(APP).run(timeout=30)
    assert at.title[0].value == "Eva, virtual support assistant"
    at.chat_input[0].set_value(QUESTION).run(timeout=30)
    assert not at.exception
    # The redacted text is what was stored, so the conversation re-renders from the database identically.
    assert [m.markdown[0].value for m in at.chat_message] == [QUESTION, ANSWER]
    assert client.calls[1]["model"] == config.MODEL
    assert "Sonnet" in at.chat_message[1].caption[0].value
    assert all(s in at.info[0].value for s in ("REQ-1", "IKX-1234", "6912345678"))
    assert db.list_tickets()[0]["kind"] == "request"

    restarted = AppTest.from_file(APP).run(timeout=30)  # fresh session, same database
    assert len(restarted.chat_message) == 0
    restarted.sidebar.button(key="open_1").click().run(timeout=30)
    assert [m.markdown[0].value for m in restarted.chat_message] == [SHOWN, ANSWER]
    assert "REQ-1" in restarted.info[0].value


def test_staff_page_needs_password(monkeypatch):
    page = str(Path(APP).parent / "pages" / "feedback.py")
    monkeypatch.setattr(config, "STAFF_PASSWORD", "")
    assert "STAFF_PASSWORD" in AppTest.from_file(page).run(timeout=30).info[0].value
    monkeypatch.setattr(config, "STAFF_PASSWORD", "s3cret")
    at = AppTest.from_file(page).run(timeout=30)
    at.text_input[0].set_value("nope").run(timeout=30)
    assert at.error and "staff" not in at.session_state
    at.text_input[0].set_value("s3cret").run(timeout=30)
    assert at.subheader[0].value.startswith("Accuracy")
