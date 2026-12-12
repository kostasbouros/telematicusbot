"""Differential harness (PostgreSQL prompt 2): replay one scripted, seeded sequence of public db.* calls on two
backends and compare what came back.

A scenario is a function `scenario(s)`. It calls the API through `s.call(label, fn, *args, **kwargs)`, which runs the
call, records `(label, normalised result)` in a trace, and returns the raw result so the script can use the ids.

Normalisation (on top of tests/support/normalise.py, which the golden contract uses too):
- **ids are mapped by creation order**: an int under an id-like key (`id`, `*_id`, `*_ids`, `supersedes`, see
  NAMESPACES) becomes '#<namespace>:<n>', n counting first appearances per namespace. Two backends that number rows
  differently (a Postgres identity burns a value on a failed insert) still compare equal, while a wrong reference
  does not. A step that returns a new id names its namespace with `kind=`. Ids inside strings are not parsed;
- **timestamps**: db's Python clock is frozen by the `clock` fixture; the database's own clock (datetime('now') in
  SQL) is masked to a format token by normalise, so a backend that changes the format still fails;
- **floats** are rounded (normalise);
- **ordering is explicit**: a result whose order the API does not define is sorted by the harness when the step
  says `unordered=True`; every other list must come back in the same order.
- an exception is recorded as its class, plus its message when the message is ours (normalise.attempt).

Third backend (API prompt 3): ApiTarget wraps a SqliteTarget or PostgresTarget. The database is the same one; the difference
is the path: a db.* function that store.ROUTED routes goes test client -> eva_api -> db, and comes back through store/'s codec
and error mapping. A function with no route yet still calls db (store's fall-through), so `api` equals `direct` byte for
byte, and `target.requests` lists what really travelled over HTTP.
"""
import contextlib
import hashlib
import importlib
import itertools
import json
import os

import config
import db
from tests.support import pg, raw, synth
from tests.support.normalise import attempt, normalise

# Key -> namespace. A key not listed here is mapped by suffix: 'x_id' / 'x_ids' -> 'x'; plain 'id' -> the step's kind.
NAMESPACES = {
    "source_ids": "revision", "content_revision_ids": "revision", "revision_id": "revision",
    "promoted_revision_id": "revision", "lesson_ids": "lesson", "source_conversation_id": "conversation",
    "supersedes": "review", "item_id": "item", "category_id": "category", "ticket": "ticket",
    "publication": "publication",
}
NOT_IDS = {"turn_id", "linked_case_id", "idempotency_key", "args_hash", "error_class"}


def _namespace(key, kind):
    if key == "id":
        return kind
    if key in NAMESPACES:
        return NAMESPACES[key]
    if key in NOT_IDS:
        return None
    for suffix in ("_ids", "_id"):
        if key.endswith(suffix):
            return key[: -len(suffix)]
    return None


class Ids:
    """Maps raw ids to '#<namespace>:<n>' in order of first appearance."""

    def __init__(self):
        self._seen = {}
        self._counters = {}

    def label(self, namespace, raw):
        key = (namespace, raw)
        if key not in self._seen:
            counter = self._counters.setdefault(namespace, itertools.count(1))
            self._seen[key] = f"#{namespace}:{next(counter)}"
        return self._seen[key]

    def map(self, value, kind="row", key=None):
        namespace = _namespace(key, kind) if key is not None else None
        if isinstance(value, bool):
            return value
        if isinstance(value, int) and namespace:
            return self.label(namespace, value)
        if isinstance(value, dict):
            return {k: self.map(v, kind, k) for k, v in value.items()}
        if isinstance(value, list):
            return [self.map(v, kind, key) for v in value]
        return value


class Recorder:
    """What a scenario sees: call() and the target's raw hooks."""

    def __init__(self, target):
        self.target = target
        self.ids = Ids()
        self.trace = []

    def call(self, label, fn, *args, kind="row", unordered=False, **kwargs):
        fn = getattr(self.target, "resolve", lambda f: f)(fn)
        raw = attempt(fn, *args, **kwargs)
        value = self.ids.map(normalise(raw), kind)
        if kind != "row":  # a bare id, or a list of them, returned by the step is of its kind
            value = self._bare_ids(value, kind)
        if unordered and isinstance(value, list):
            value = sorted(value, key=lambda v: json.dumps(v, sort_keys=True, ensure_ascii=False))
        self.trace.append((label, value))
        return raw

    def setting(self, name, value):
        """A config value for the rest of the scenario (undone with the test's monkeypatch)."""
        self.target.monkeypatch.setattr(config, name, value)

    def _bare_ids(self, value, kind):
        if isinstance(value, int) and not isinstance(value, bool):
            return self.ids.label(kind, value)
        if isinstance(value, list):
            return [self._bare_ids(v, kind) if isinstance(v, int) else v for v in value]
        return value


class SqliteTarget:
    name = "sqlite"

    def __init__(self, directory, monkeypatch):
        self.directory, self.monkeypatch = directory, monkeypatch
        self._runs = itertools.count(1)

    def fresh(self):
        """An empty, migrated database without first-run content (like the golden contract's)."""
        self.monkeypatch.setattr(config, "DB_PATH", str(self.directory / f"differential-{next(self._runs)}.db"))
        self.monkeypatch.setattr(config, "DATABASE_URL", "")  # a postgres run's fresh_db set its clone here
        self.monkeypatch.setattr(raw, "OWNER_URL", None)
        refs = itertools.count(1)
        self.monkeypatch.setattr(db, "_new_ref", lambda: str(next(refs)))
        db.init_db()

    def backdate(self, table, key, days):
        synth.backdate(table, key, days)


class PostgresTarget:
    name = "postgres"

    def __init__(self, server, template, monkeypatch):
        self.server, self.template, self.monkeypatch = server, template, monkeypatch

    def fresh(self):
        import dbcore
        dbcore.close_all()
        name, url = self.server.clone(self.template)
        self.monkeypatch.setattr(config, "DATABASE_URL", url, raising=False)
        self.monkeypatch.setattr(raw, "OWNER_URL", self.server.conninfo(name, "eva_migrator"))
        refs = itertools.count(1)
        self.monkeypatch.setattr(db, "_new_ref", lambda: str(next(refs)))
        db.init_db()
        return name

    def backdate(self, table, key, days):
        synth.backdate(table, key, days)  # as the owner (raw.OWNER_URL, set by fresh())


def postgres_target(request, monkeypatch):
    """The Postgres side, or a skip with the reason the definition of done names."""
    import pytest
    if not pg.schema_built():
        pytest.skip(pg.SCHEMA_NOT_BUILT)
    return PostgresTarget(request.getfixturevalue("pg_server"), request.getfixturevalue("pg_template"), monkeypatch)


def run(scenario, target):
    target.fresh()
    recorder = Recorder(target)
    try:
        scenario(recorder)
    finally:
        getattr(target, "close", lambda: None)()
    return recorder.trace


CHAT_TOKEN = "chat-token-for-differential-" + "c" * 20
ADMIN_TOKEN = "admin-token-for-differential-" + "d" * 20


class ApiSession:
    """The eva_api app in this process (test client), store/ pointed at it with DATA_ACCESS=api. start() / stop().
    The API shares config and the database with the test, exactly like the two-process deployment shares one .env."""

    def __init__(self, monkeypatch):
        self.monkeypatch = monkeypatch
        self.requests = []
        self._stack = None

    def start(self, customise=None):
        from fastapi.testclient import TestClient

        import store
        from eva_api import ratelimit
        from eva_api.app import create_app
        sha = lambda text: hashlib.sha256(text.encode()).hexdigest()  # noqa: E731
        self.monkeypatch.setenv("EVA_API_CHAT_TOKEN_SHA256", sha(CHAT_TOKEN))
        self.monkeypatch.setenv("EVA_API_ADMIN_TOKEN_SHA256", sha(ADMIN_TOKEN))
        for name in ("EVA_API_CHAT_TOKEN_SHA256_NEXT", "EVA_API_ADMIN_TOKEN_SHA256_NEXT"):
            self.monkeypatch.delenv(name, raising=False)
        ratelimit.reset()
        self._stack = contextlib.ExitStack()
        app = create_app()
        if customise:
            customise(app)  # tests add routes that force a failure
        http = self._stack.enter_context(TestClient(app, raise_server_exceptions=False))
        http.event_hooks["request"].append(lambda request: self.requests.append((request.method, request.url.path)))
        previous = store.client.install(store.client.Client(http=http, token=CHAT_TOKEN, sleep=lambda _s: None))
        self._stack.callback(store.client.install, previous)
        self.monkeypatch.setattr(config, "DATA_ACCESS", "api")
        return http

    def stop(self):
        if self._stack is not None:
            self._stack.close()
            self._stack = None
        self.monkeypatch.setattr(config, "DATA_ACCESS", "direct")
        self._restore_settings_state()

    @staticmethod
    def _restore_settings_state():
        """The API start-up runs app_settings.refresh(): put its module state and the environment back as the test found them."""
        import app_settings as aps
        for name, value in aps._ORIGINAL.items():
            os.environ.pop(name, None) if value is None else os.environ.__setitem__(name, value)
        if aps._ORIGINAL:
            importlib.reload(config)
        aps._ORIGINAL.clear()
        aps._STATE.update(key=None, active=False)


class ApiTarget:
    """`base` (sqlite or postgres) with the routed functions sent over HTTP. Same database, same scenarios."""

    def __init__(self, base):
        self.base, self.monkeypatch = base, base.monkeypatch
        self.name = f"{base.name}+api"
        self.session = ApiSession(base.monkeypatch)

    @property
    def requests(self):
        return self.session.requests

    def fresh(self):
        self.close()
        result = self.base.fresh()
        self.session.start()
        return result

    def close(self):
        self.session.stop()

    def backdate(self, table, key, days):
        self.base.backdate(table, key, days)

    @staticmethod
    def resolve(fn):
        """db.<name> -> store.<name>: store decides, per function, between HTTP and its fall-through to db."""
        import store
        if getattr(fn, "__module__", None) == "db" and getattr(db, fn.__name__, None) is fn:
            return getattr(store, fn.__name__)
        return fn


def compare(left, right, names=("left", "right")):
    """Asserts two traces are equal, pointing at the first step that differs."""
    for index, (a, b) in enumerate(itertools.zip_longest(left, right)):
        if a != b:
            raise AssertionError(f"step {index} differs:\n  {names[0]}: {_show(a)}\n  {names[1]}: {_show(b)}")


def _show(step):
    return "<missing>" if step is None else json.dumps(step, ensure_ascii=False, sort_keys=True)[:2000]
