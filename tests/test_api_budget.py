"""The agreed latency budget (docs/api/DESIGN.md 6.4a), the part a test can hold: how many API calls a plain first turn makes.
The milliseconds are measured by tools/perf (docs/api/PERF.md), because they depend on the machine and the network."""
import pytest

import app_settings
import config
from chatbot import ChatBot
from fakes import FakeClient, message, session, text
from tests.differential.harness import ApiSession

CALL_BUDGET_FIRST_TURN = 13  # DESIGN 6.4a; direct db makes about 31 calls for the same turn


pytestmark = pytest.mark.own_api  # these tests start their own API and count its requests


@pytest.fixture
def api(monkeypatch):
    # The budget is for production: the UI-text cache on (conftest turns it off so most tests read their own writes).
    monkeypatch.setattr(config, "STORE_CACHE_TTL_S", float(app_settings.SETTINGS["STORE_CACHE_TTL_S"].default))
    s = ApiSession(monkeypatch)
    s.start()
    yield s
    s.stop()


def test_a_plain_first_turn_stays_inside_the_call_budget(api):
    bot = ChatBot(session(), FakeClient(message(text("hello"))))
    api.requests.clear()
    bot.process_user_input("hello", config.FAST_MODEL)
    calls = [f"{m} {p.split('/')[1]}/{p.split('/')[2] if p.count('/') > 1 else ''}".strip() for m, p in api.requests]
    print("first turn:", len(calls), sorted(calls))
    assert len(api.requests) <= CALL_BUDGET_FIRST_TURN, calls


def test_the_whole_page_for_a_first_question_stays_inside_the_budget(api, monkeypatch):
    """What a customer's first question really costs: the page load, the turn, and the re-run that shows the answer."""
    from pathlib import Path

    from streamlit.testing.v1 import AppTest

    import chatbot
    client = FakeClient(message(text("S")), message(text("Hello!")))
    monkeypatch.setattr(chatbot, "_default_client", lambda: client)
    at = AppTest.from_file(str(Path(__file__).parent.parent / "app.py")).run(timeout=30)
    api.requests.clear()
    at.chat_input[0].set_value("What are your opening hours?").run(timeout=30)
    assert not at.exception
    counts = {}
    for method, path in api.requests:
        counts[f"{method} {path.split('?')[0]}"] = counts.get(f"{method} {path.split('?')[0]}", 0) + 1
    print("first question:", len(api.requests), counts)
    assert len(api.requests) <= CALL_BUDGET_FIRST_TURN, counts
