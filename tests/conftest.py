import itertools

import pytest

import config
import db
import i18n
from prompts import ensure_default_content

_REAL_NEW_REF = db._new_ref


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    """Every test gets its own SQLite file; the real data/eva.db is never touched."""
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "eva.db"))
    # Known Claude models, Gemini and Ollama off: tests never depend on the developer's .env.
    monkeypatch.setattr(config, "FAST_MODEL", "claude-haiku-5-5")
    monkeypatch.setattr(config, "MODEL", "claude-sonnet-5-5")
    # app_settings reads os.environ (which load_dotenv filled from .env) and reloads config from it: pin both there too.
    monkeypatch.setenv("FAST_MODEL", "claude-haiku-5-5")
    monkeypatch.setenv("MODEL", "claude-sonnet-5-5")
    monkeypatch.setattr(config, "GEMINI_PAID_TIER_CONFIRMED", False)
    # Staff sign-in: OIDC with empty allowlists unless a test signs someone in (tests/test_security.py).
    monkeypatch.setattr(config, "STAFF_AUTH", "oidc")
    monkeypatch.setattr(config, "STAFF_EDITORS", set())
    monkeypatch.setattr(config, "STAFF_VIEWERS", set())
    monkeypatch.setattr(config, "STAFF_TRANSLATORS", set())
    monkeypatch.setattr(config, "STAFF_TRANSLATION_ADMINS", set())
    monkeypatch.setattr(config, "GOOGLE_TRANSLATE_API_KEY", "")  # pre-translation off; tests never call a real server
    monkeypatch.setattr(config, "STAFF_IDLE_MINUTES", 30.0)
    monkeypatch.setattr(config, "LIVE_CHAT_HOURS", "")  # C02: live chat off unless a test sets hours
    monkeypatch.setattr(config, "MAX_TICKETS_PER_CONVERSATION", 3)
    monkeypatch.setattr(config, "CONTENT_TWO_PERSON", False)  # K1: tests that need the rule switch it on
    monkeypatch.setattr(config, "CONTENT_EXPIRY_WARN_DAYS", 14)
    monkeypatch.setattr(config, "CONTENT_REVIEW_DAYS", 180)
    # V3 lessons: the defaults, whatever .env says.
    monkeypatch.setattr(config, "LESSON_MAX_ACTIVE", 5)
    monkeypatch.setattr(config, "LESSON_MAX_TOKENS", 400)
    monkeypatch.setattr(config, "LESSON_REVIEW_DAYS", 90)
    monkeypatch.setattr(config, "LESSON_MAX_CHARS", 500)
    monkeypatch.setattr(config, "LESSON_VERBATIM_WORDS", 8)
    # O3: no caps and generous rate limits unless a test sets them; per-tier output and effort pinned.
    for name in ("DAILY_BUDGET_USD", "MONTHLY_BUDGET_USD", "CONVERSATION_SOFT_CAP_USD", "CONVERSATION_HARD_CAP_USD"):
        monkeypatch.setattr(config, name, None)
    monkeypatch.setattr(config, "BUDGET_ALERT_RATIO", 0.8)
    for name in ("RATE_SESSION_BURST", "RATE_SESSION_PER_MIN", "RATE_IP_BURST", "RATE_IP_PER_MIN"):
        monkeypatch.setattr(config, name, 1000.0)
    monkeypatch.setattr(config, "TRUSTED_PROXY_HOPS", 0)
    monkeypatch.setattr(config, "LOOP_GUARD_REPEATS", 1)
    monkeypatch.setattr(config, "EFFORT", "")
    monkeypatch.setattr(config, "EFFORT_BY_TIER", {1: "low", 2: "medium"})
    monkeypatch.setattr(config, "MAX_TOKENS_BY_TIER", {1: 1024, 2: 2048})
    monkeypatch.setattr(config, "MODELS", config._with_lifecycle({
        "claude-haiku-5-5": config._model("anthropic", 1, (0.10, 0.50, 0.01), 1_000_000,
                                          long=(100_000, 0.50, 2.50)),
        "claude-sonnet-5-5": config._model("anthropic", 2, (2.0, 10.0, 0.10), 1_000_000),
        "gemini-test": config._model("gemini", 2, (0.30, 2.50, 0.075), 1_000_000, enabled=False),
        "ollama-test": config._model("ollama", 1, (0.0, 0.0, 0.0), 32768, enabled=False, vision=False),
    }))
    # F13: request references are random in the app; tests get "1", "2", ... (equal to the ids in a fresh database),
    # so scripted replies can say REQ-1. The real generator is tested with the real_refs fixture.
    refs = itertools.count(1)
    monkeypatch.setattr(db, "_new_ref", lambda: str(next(refs)))
    db.init_db()
    ensure_default_content()
    i18n.ensure_default_ui_text()


@pytest.fixture
def real_refs(fresh_db, monkeypatch):
    """F13: the app's random request references instead of the predictable test ones."""
    monkeypatch.setattr(db, "_new_ref", _REAL_NEW_REF)


@pytest.fixture
def auto_confirm(monkeypatch):
    """For tests where a ticket is incidental: treat every create_support_request as confirmed by the customer.
    The C4 confirmation itself is tested without this fixture (tests/test_security.py)."""
    import chatbot
    monkeypatch.setattr(chatbot.ChatBot, "_confirmed", lambda self: True)


class FakeUser(dict):
    """Stands in for st.user: a signed-in identity-provider user (claims as dict keys), or signed out."""
    def __init__(self, email=None):
        super().__init__({"email": email, "is_logged_in": True} if email else {"is_logged_in": False})


@pytest.fixture
def sign_in(monkeypatch):
    """sign_in(email, role) signs a staff member in with a mocked st.user; returns the list of st.logout calls."""
    import streamlit
    logouts = []
    monkeypatch.setattr(streamlit, "logout", lambda: logouts.append(True))
    monkeypatch.setattr(streamlit, "login", lambda *a, **k: None)

    def _sign_in(email, role="editor"):
        monkeypatch.setattr(streamlit, "user", FakeUser(email))
        if role:
            monkeypatch.setattr(config, "STAFF_EDITORS" if role == "editor" else "STAFF_VIEWERS", {email.lower()})
        return logouts
    return _sign_in


@pytest.fixture(autouse=True)
def resilience_state(monkeypatch):
    """O2/O5 state is per process: every test gets fresh breakers and model slots, and backoff never really sleeps."""
    import threading

    import chatbot
    import providers
    monkeypatch.setattr(providers, "BREAKER", providers.Breaker())
    monkeypatch.setattr(chatbot, "_SLOTS", threading.BoundedSemaphore(config.MAX_CONCURRENT_MODEL_CALLS))
    monkeypatch.setattr(chatbot, "_sleep", lambda seconds: None)
