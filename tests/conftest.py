import itertools
import logging
import os
import sys
import time
from datetime import datetime, timezone

import pytest

import boot_guard
import config
import db
import i18n
import store
from prompts import ensure_default_content
from tests.support import pg, raw

_REAL_NEW_REF = db._new_ref

# PostgreSQL prompt 2: which database the suite runs on. sqlite (default) is exactly the old behaviour; postgres
# needs DATABASE_URL_TEST (tools/test_all.sh starts a server and sets it). docs/postgres/DESIGN.md 1.7.
BACKEND = os.environ.get("EVA_TEST_BACKEND", "sqlite")


def pytest_configure(config):  # the hook's argument must be called config; the module is not used here
    config.addinivalue_line("markers", "no_eva_db: the test manages its own databases (on postgres, fresh_db only "
                                       "pins config and does not clone the MatiX template)")
    config.addinivalue_line("markers", "direct_data: the test runs an offline tool that owns its database by design "
                                       "(evals/lesson_ab.py, D9): no in-process API is started for it")
    config.addinivalue_line("markers", "proofs_enforced: the test keeps the chat proof rule (D11) instead of the "
                                       "existence-only check the other tests run with")
    config.addinivalue_line("markers", "own_api: the test builds and starts its own eva_api app (lifespan, tokens, "
                                       "settings refresh): no shared in-process API session")
    config.addinivalue_line("markers", "staff_identity_enforced: a staff call with nobody signed in is refused by the API, "
                                       "instead of signing in the actor it names")
    if BACKEND not in ("sqlite", "postgres"):
        raise pytest.UsageError(f"EVA_TEST_BACKEND must be sqlite or postgres, not {BACKEND!r}")
    if BACKEND == "postgres" and not os.environ.get("DATABASE_URL_TEST"):
        raise pytest.UsageError("EVA_TEST_BACKEND=postgres needs DATABASE_URL_TEST (tools/test_all.sh sets it)")


@pytest.fixture(scope="session")
def backend():
    return BACKEND


@pytest.fixture(scope="session")
def pg_server():
    """The PostgreSQL test server, its roles ready. Only in a postgres run."""
    if BACKEND != "postgres":
        pytest.skip("EVA_TEST_BACKEND=sqlite: no PostgreSQL server in this run")
    server = pg.Server(os.environ["DATABASE_URL_TEST"])
    try:
        server.check()
    except Exception as exc:  # the URL may hold a password: report the class only
        pytest.exit(f"PostgreSQL test server not reachable ({type(exc).__name__}); start it with tools/test_all.sh",
                    returncode=4)
    server.ensure_roles()
    yield server
    server.drop_all()


def _migrate_eva(app_url, migrator_url):
    """Builds the MatiX schema in the template database the way the app will (DESIGN 5.2: init_db runs the
    migrations when DATABASE_MIGRATOR_URL is set), then closes every pooled connection so it can be cloned."""
    import dbcore
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(config, "DATABASE_URL", app_url, raising=False)
        mp.setattr(config, "DATABASE_MIGRATOR_URL", migrator_url, raising=False)
        try:
            db.init_db()
        finally:
            dbcore.close_all()


@pytest.fixture(scope="session")
def pg_template(pg_server):
    """The migrated MatiX template database, built once per session."""
    if not pg.schema_built():
        pytest.skip(pg.SCHEMA_NOT_BUILT)
    return pg_server.make_template("eva_template", _migrate_eva)


def _postgres_db(request, monkeypatch):
    """A clone of the MatiX template for this test, as eva_app; returns a cleanup callable."""
    if not pg.schema_built():
        pytest.skip(pg.SCHEMA_NOT_BUILT)
    server = request.getfixturevalue("pg_server")
    name, url = server.clone(request.getfixturevalue("pg_template"))
    monkeypatch.setattr(config, "DATABASE_URL", url, raising=False)
    monkeypatch.setattr(raw, "OWNER_URL", server.conninfo(name, "eva_migrator"))  # raw test SQL as the owner

    def cleanup():
        import dbcore
        dbcore.close_all()
        server.drop(name)
    return cleanup


@pytest.fixture(autouse=True)
def real_main_module():
    """Streamlit's AppTest runs app.py as __main__ and leaves it in sys.modules. A later "spawn" process (the race and
    parallel-migration tests) would then re-run app.py as its main module; since API prompt 8 that needs the data API, so
    every worker died at start-up and the pool replaced it forever (the PostgreSQL run hung). Put pytest's back."""
    main = sys.modules.get("__main__")
    yield
    if main is not None:
        sys.modules["__main__"] = main


@pytest.fixture(autouse=True)
def fresh_db(request, tmp_path, monkeypatch):
    """Every test gets its own database: a SQLite file (default), or a Postgres clone with EVA_TEST_BACKEND=postgres.
    The real data/eva.db is never touched."""
    _pin_config(monkeypatch)
    # Both backends: a test that switches to SQLite in a postgres run must still never reach data/eva.db.
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "eva.db"))
    cleanup = None
    if BACKEND == "postgres":
        if request.node.get_closest_marker("no_eva_db"):
            yield
            return
        cleanup = _postgres_db(request, monkeypatch)
    # F13: request references are random in the app; tests get "1", "2", ... (equal to the ids in a fresh database),
    # so scripted replies can say REQ-1. The real generator is tested with the real_refs fixture.
    refs = itertools.count(1)
    monkeypatch.setattr(db, "_new_ref", lambda: str(next(refs)))
    try:
        store.mark_data_process()  # this process hosts the in-process API too: the first-run defaults are its work
        with store.direct():
            db.init_db()
            ensure_default_content()
            i18n.ensure_default_ui_text()
        yield
    finally:
        if cleanup:
            cleanup()


@pytest.fixture(autouse=True)
def data_access_api(request, fresh_db, monkeypatch):
    """Every test's app code reaches its data over HTTP (test client -> eva_api -> db), as in production (API prompt 8:
    there is no direct mode). Not for tests that manage their own databases or run a D9 offline tool."""
    if any(request.node.get_closest_marker(m) for m in ("no_eva_db", "direct_data", "own_api")):
        yield
        return
    from tests.differential.harness import ApiSession
    session = ApiSession(monkeypatch)
    # The API runs in this process here (two processes in production): its access log must not land in a chat test's caplog.
    monkeypatch.setattr(logging.getLogger("eva_api.access"), "level", logging.WARNING)
    if not request.node.get_closest_marker("proofs_enforced"):
        # Most chat tests open a chat by id from a brand-new session. In production that is a 404 (D11: the browser must hold the
        # chat's resume or device token), so here the proof check is reduced to "the chat exists". The rule itself is tested,
        # unbypassed, in tests/test_api_chat.py and tests/test_store.py.
        from eva_api import chat

        monkeypatch.setattr(chat, "permitted", lambda request, conversation_id: db.get_conversation(conversation_id) is not None)
    session.start()
    if not request.node.get_closest_marker("staff_identity_enforced"):
        session.sign_in_staff_per_call()  # a staff call with nobody signed in signs in the actor it names (see the harness)
    try:
        yield
    finally:
        session.stop()


def _pin_config(monkeypatch):
    """Config every test starts from, whatever .env says."""
    # store/uidata keeps UI text and languages for STORE_CACHE_TTL_S seconds (by design: read every turn, change monthly).
    # Tests read their own writes at once, as the direct path did; the cache has its own tests.
    monkeypatch.setattr(config, "STORE_CACHE_TTL_S", 0.0)
    # The app's boot guard stops a process whose environment names a database (API prompt 8). A developer's .env (loaded by
    # config) usually does, for the API; the test process plays the app too, and its databases come from config, not env.
    # app_settings.refresh() reloads config, which runs load_dotenv() again: point it at no file, or the reload would put
    # the .env database variables back (and the app's guard would stop the test process).
    monkeypatch.setenv("EVA_ENV_FILE", os.path.join(os.path.dirname(__file__), "no-such-env-file.env"))
    for name in [n for n in os.environ if boot_guard._relevant(n)]:
        monkeypatch.delenv(name)
    # Never a real database: a developer's .env may point DATABASE_URL at one. fresh_db sets the test's own.
    monkeypatch.setattr(config, "DATABASE_URL", "")
    monkeypatch.setattr(config, "DATABASE_MIGRATOR_URL", "")
    # Known Claude models, Gemini and Ollama off: tests never depend on the developer's .env.
    monkeypatch.setattr(config, "FAST_MODEL", "claude-haiku-5-5")
    monkeypatch.setattr(config, "MODEL", "claude-sonnet-5-5")
    # app_settings reads os.environ (which load_dotenv filled from .env) and reloads config from it: pin both there too.
    monkeypatch.setenv("FAST_MODEL", "claude-haiku-5-5")
    monkeypatch.setenv("MODEL", "claude-sonnet-5-5")
    monkeypatch.setattr(config, "GEMINI_PAID_TIER_CONFIRMED", False)
    # Product scoping off unless a test turns it on (tests/test_products*.py): the chat behaves as before the picker.
    monkeypatch.setattr(config, "PRODUCTS", [])
    monkeypatch.setenv("PRODUCTS", "")
    # Handoff email off unless a test turns it on (tests/test_handoff_mail.py): no test ever reaches a mail server.
    for name, value in (("HANDOFF_NOTIFY_EMAILS", []), ("SMTP_HOST", ""), ("SMTP_FROM", ""), ("SMTP_USERNAME", ""),
                        ("SMTP_PASSWORD", ""), ("HANDOFF_MCP_URL", ""), ("HANDOFF_MCP_ORG_ID", ""),
                        ("HANDOFF_MCP_DEPARTMENT_ID", ""), ("HANDOFF_MCP_CONTACT_ID", "")):
        monkeypatch.setattr(config, name, value)
        monkeypatch.setenv(name, "")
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


@pytest.fixture
def pg_eva(pg_server, pg_template):
    """A clone of the migrated MatiX template, empty (no first-run content): (server, database name). Dropped after."""
    name, _ = pg_server.clone(pg_template)
    yield pg_server, name
    pg_server.drop(name)


@pytest.fixture
def owner_conn(pg_eva):
    """A psycopg connection to pg_eva's database as eva_migrator, the owner (DESIGN 1.7): trigger probes and raw
    statements the grants refuse to eva_app. Autocommit off: each test's changes roll back."""
    import psycopg
    server, name = pg_eva
    with psycopg.connect(server.conninfo(name, "eva_migrator"), options="-c search_path=eva -c TimeZone=UTC") as conn:
        yield conn
        conn.rollback()


@pytest.fixture
def sqlite_ref(tmp_path, monkeypatch):
    """The path of a fresh, migrated, empty SQLite database, whichever backend the run uses: the reference the
    Postgres schema is compared with."""
    path = str(tmp_path / "reference.db")
    with monkeypatch.context() as mp:
        mp.setattr(config, "DATABASE_URL", "", raising=False)
        mp.setattr(config, "DB_PATH", path)
        db.init_db()
    return path


@pytest.fixture
def on_sqlite(monkeypatch):
    """For tests of SQLite itself (its migration history, PRAGMAs): they run on a seeded SQLite file in both runs, so
    a postgres run checks them too instead of skipping them. Postgres has its own: tests/test_pg_*.py."""
    monkeypatch.setattr(config, "DATABASE_URL", "")
    monkeypatch.setattr(raw, "OWNER_URL", None)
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
def no_staff_identity_between_tests():
    """session_active() leaves the checked person bound for a fragment's next call; in the app every staff run starts with
    clear_staff(), in a test nothing does, so one test's person must not reach the next."""
    import store
    store.client.clear_staff()
    yield
    store.client.clear_staff()


@pytest.fixture(autouse=True)
def resilience_state(monkeypatch):
    """O2/O5 state is per process: every test gets fresh breakers and model slots, and backoff never really sleeps."""
    import threading

    import chatbot
    import providers
    monkeypatch.setattr(providers, "BREAKER", providers.Breaker())
    monkeypatch.setattr(chatbot, "_SLOTS", threading.BoundedSemaphore(config.MAX_CONCURRENT_MODEL_CALLS))
    monkeypatch.setattr(chatbot, "_sleep", lambda seconds: None)


class _FrozenTime:
    """db.time with time() fixed; everything else is the real time module (only db sees this object)."""
    def __init__(self, now):
        self._now = now

    def time(self):
        return self._now

    def __getattr__(self, name):
        return getattr(time, name)


@pytest.fixture
def clock(monkeypatch):
    """Freezes db's Python clock (datetime.now, time.time) at the current second, for the differential harness.
    The database's own clock (datetime('now') in SQL) keeps running; the normalisers turn those values into format
    tokens. Returns the frozen UTC datetime."""
    frozen = datetime.now(timezone.utc).replace(microsecond=0)

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return frozen.astimezone(tz) if tz else frozen.replace(tzinfo=None)

    monkeypatch.setattr(db, "datetime", Frozen)
    monkeypatch.setattr(db, "time", _FrozenTime(frozen.timestamp()))
    return frozen
