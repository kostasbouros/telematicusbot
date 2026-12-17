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
- an exception is recorded as its class, plus its message when the message is ours (normalise.attempt);
- **chat projections** (DESIGN 3.4): the chat scope withholds client_ip, user_agent, resume_hash, device_hash and
  verified_customer_id from a conversation row, and everything but CHAT_TICKET from a ticket row. Both sides are projected
  before comparing (project()), so those fields are not compared here; tests/test_api_chat.py checks them directly.

Third backend (API prompt 3): ApiTarget wraps a SqliteTarget or PostgresTarget. The database is the same one; the difference
is the path: a db.* function that store.ROUTED routes goes test client -> eva_api -> db, and comes back through store/'s codec
and error mapping. A function with no route yet still calls db (store's fall-through), so `api` equals `direct` byte for
byte, and `target.requests` lists what really travelled over HTTP.
"""
import contextlib
import functools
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


HIDDEN_CONVERSATION = ("client_ip", "user_agent", "resume_hash", "device_hash", "verified_customer_id")
CHAT_TICKET = ("id", "ref", "kind", "created_at", "plate", "contact_phone", "contact_name", "contact_email",
               "preferred_contact_time")


def project(value):
    """The chat scope's view of a result, applied to both sides of a comparison (DESIGN 3.4). Written out here on purpose:
    the test must not import the list the API uses."""
    if isinstance(value, list):
        return [project(v) for v in value]
    if not isinstance(value, dict):
        return value
    if "content_revision_ids" in value and "seed_renderer_version" in value:
        value = {k: (None if k in HIDDEN_CONVERSATION else v) for k, v in value.items()}
    elif "ref" in value and "idempotency_key" in value:
        value = {k: (v if k in CHAT_TICKET else None) for k, v in value.items()}
    return {k: project(v) for k, v in value.items()}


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
        shown = RESULT_PROJECTION.get(getattr(fn, "__name__", ""), lambda v: v)(raw)
        value = self.ids.map(project(normalise(shown)), kind)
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


# Routed, but name no existing conversation (nothing to prove): lookups by a secret, global reads and the limiter.
NO_CONVERSATION = {"create_conversation", "settings_version", "resumable_conversation", "device_conversations", "forget_device",
                   "spend_between", "take_token", "record_budget_alert", "record_error", "current_content", "published_snapshot",
                   "content_by_revision_ids", "active_lessons", "lessons_by_ids"}
# The chat scope's answer differs from db's by design (DESIGN 3.4): the staff email is withheld, only "a person holds it" is told.
RESULT_PROJECTION = {"takeover_holder": lambda holder: "staff" if holder else None}
CHAT_TOKEN = "chat-token-for-differential-" + "c" * 20
ADMIN_TOKEN = "admin-token-for-differential-" + "d" * 20


class ApiSession:
    """The eva_api app in this process (test client), store/ pointed at it. start() / stop().
    The API shares config and the database with the test, exactly like the two-process deployment shares one .env."""

    def __init__(self, monkeypatch):
        self.monkeypatch = monkeypatch
        self.requests = []
        self._stack = None
        self._lent = None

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
        for name in ("CHAT_READ", "CHAT_WRITE", "ADMIN_READ", "ADMIN_WRITE"):  # the API's own limits are tested in test_api_skeleton:
            self.monkeypatch.setenv("EVA_API_RATE_" + name, "6000000,1000000")  # a loop of 1000s of calls is not what they are for
        import eva_api.app
        self.monkeypatch.setattr(eva_api.app, "_first_run_and_retention", lambda: None)  # the synthetic worlds have no first-run content and old chats
        ratelimit.reset()
        self._stack = contextlib.ExitStack()
        app = create_app()
        if customise:
            customise(app)  # tests add routes that force a failure
        http = self._stack.enter_context(TestClient(app, raise_server_exceptions=False))
        http.event_hooks["request"].append(lambda request: self.requests.append((request.method, request.url.path)))
        previous = store.client.install(store.client.Client(http=http, token=CHAT_TOKEN, sleep=lambda _s: None))
        self._stack.callback(store.client.install, previous)
        self.monkeypatch.setattr(config, "EVA_API_ADMIN_TOKEN", ADMIN_TOKEN, raising=False)
        self.http = http
        return http

    def stop(self):
        if self._stack is not None:
            self._stack.close()
            self._stack = None
        self._restore_settings_state()

    def bind_staff_for(self, name, args, kwargs):
        """Sign in, for this one call, the staff member the call names (its actor/owner/email argument; a fixed admin when it
        names none), on the allowlist the route needs: what staff.require_staff does in the portal before such a call.
        Returns the token for store.client.reset_staff."""
        import inspect

        import store
        bound = inspect.signature(getattr(store.db, name)).bind_partial(*args, **kwargs).arguments
        actor_key = ("actor" if "actor" in bound else "owner" if "owner" in bound else
                     "email" if name in ("staff_seen", "staff_idle") else None)
        actor = bound.get(actor_key) if actor_key else None
        if name == "add_review":
            actor = bound["row"].get("reviewer")
        if actor is None and name not in _REQUIRED_ACTOR_FUNCTIONS:
            actor = "api-admin@example.com"
        if isinstance(actor, str) and actor.startswith("mt:google for "):
            actor = actor.removeprefix("mt:google for ")
        if actor is None:
            return None  # nobody to sign in: the API refuses the call (actor_required), as it would refuse the portal
        actor = actor.lower()
        role = "admin" if name in _ADMIN_FUNCTIONS else "translator" if name in _TRANSLATION_FUNCTIONS else "editor"
        allowlist = {"admin": "STAFF_ADMINS", "editor": "STAFF_EDITORS", "translator": "STAFF_TRANSLATORS"}[role]
        self.monkeypatch.setattr(config, allowlist, set(getattr(config, allowlist)) | {actor})
        if name in _TRANSLATION_FUNCTIONS:
            self.monkeypatch.setattr(config, "STAFF_TRANSLATION_ADMINS", set(config.STAFF_TRANSLATION_ADMINS) | {actor})
        return store.client.bind_staff(actor, role)

    def sign_in_staff_per_call(self):
        """Every staff function called with nobody signed in first signs in the staff member it names, as staff.require_staff
        does in the portal. Someone on an allowlist is signed in with the role the test configured, and no list changes, so
        rights tests keep their meaning (the API refuses what the role may not do). Only an actor on NO list (a test of db
        rules that never set up staff) is put on the list the route needs, for that one call only. A test that binds an
        identity itself is left alone; the API's own identity rules are tested with explicit identities."""
        import inspect

        import store

        def configured_role(actor):
            for role, names in (("admin", config.STAFF_ADMINS), ("editor", config.STAFF_EDITORS),
                                ("translator", config.STAFF_TRANSLATORS), ("viewer", config.STAFF_VIEWERS)):
                if actor in {n.lower() for n in names}:
                    return role
            return None

        def actor_of(name, args, kwargs):
            bound = inspect.signature(getattr(db, name)).bind_partial(*args, **kwargs).arguments
            key = ("actor" if "actor" in bound else "owner" if "owner" in bound else
                   "email" if name in ("staff_seen", "staff_idle") else None)
            actor = bound["row"].get("reviewer") if name == "add_review" else bound.get(key) if key else None
            if actor is None and name not in _REQUIRED_ACTOR_FUNCTIONS:
                actor = "api-admin@example.com"
            if isinstance(actor, str) and actor.startswith("mt:google for "):
                actor = actor.removeprefix("mt:google for ")
            return actor.lower() if isinstance(actor, str) else None

        for name in _STAFF_FUNCTIONS & set(store.ROUTED):
            routed = store.ROUTED[name]

            def call(*args, __name=name, __routed=routed, **kwargs):
                if store.client.staff_identity() is not None or (
                        __name == "list_tickets" and (args[:1] or [kwargs.get("conversation_id")])[0] is not None):
                    return __routed(*args, **kwargs)
                actor = actor_of(__name, args, kwargs)
                if actor is None:
                    return __routed(*args, **kwargs)  # nobody named: the API refuses, as it would refuse the portal
                role, lent = configured_role(actor), []
                if role is None:
                    role = "admin" if __name in _ADMIN_FUNCTIONS else "translator" if __name in _TRANSLATION_FUNCTIONS else "editor"
                    lists = [{"admin": "STAFF_ADMINS", "editor": "STAFF_EDITORS", "translator": "STAFF_TRANSLATORS"}[role]]
                    lists += ["STAFF_TRANSLATION_ADMINS"] if __name in _TRANSLATION_FUNCTIONS else []
                    for attr in lists:
                        lent.append((attr, getattr(config, attr)))
                        setattr(config, attr, set(getattr(config, attr)) | {actor})
                token = store.client.bind_staff(actor, role)
                try:
                    return __routed(*args, **kwargs)
                finally:
                    store.client.reset_staff(token)
                    for attr, previous in reversed(lent):
                        setattr(config, attr, previous)
            self.monkeypatch.setitem(store.ROUTED, name, functools.wraps(routed)(call))

    def function(self, name):
        """store.<name> as the chat would call it: with the proofs of the conversation it names (see _proof)."""
        import store
        import inspect

        routed = getattr(store, name)
        if name not in store.ROUTED:
            return routed

        def call(*args, **kwargs):
            proof_token = staff_token = None
            try:
                if name not in NO_CONVERSATION and (
                        name not in _STAFF_FUNCTIONS or name == "list_tickets" and args and args[0] is not None):
                    proof_token = store.client.bind_proofs(self._proof(name, args, kwargs))
                if name in _STAFF_FUNCTIONS:
                    staff_token = self.bind_staff_for(name, args, kwargs)
                return routed(*args, **kwargs)
            finally:
                if staff_token is not None:
                    store.client.reset_staff(staff_token)
                if proof_token is not None:
                    store.client.reset_proofs(proof_token)
                    self._release()
        call.__name__ = name
        return call

    @staticmethod
    def _conversation_ids(name, args, kwargs):
        """The conversations a routed call names: what a session would hold the proofs of."""
        import inspect

        import store
        bound = inspect.signature(getattr(store.db, name)).bind_partial(*args, **kwargs).arguments
        if name in ("list_conversations", "remember_device"):
            return list(bound.get("ids") or bound.get("conversation_ids") or [])
        if name == "record_usage":
            return [r.get("conversation_id") for r in (bound.get("rows") or [])]
        first = next(iter(bound.values()), None)
        return [bound.get("conversation_id")] if name == "save_feedback" else [first] if first is not None else []

    def _proof(self, name, args, kwargs=None):
        """The scenario's chats were made by db directly, mostly with no resume hash: give each one this call names a throw-away
        proof (undone after the call), so the chat scope can open it. A chat that does not exist gets none."""
        from tests.support import raw
        self._lent = []
        proofs = []
        with raw.connect() as conn:
            for target in self._conversation_ids(name, args, kwargs or {}):
                if target is None or isinstance(target, bool) or not isinstance(target, int):
                    continue
                if name == "request_number":
                    row = conn.execute("SELECT conversation_id FROM handoff_tickets WHERE id = ?", (target,)).fetchone()
                    target = row["conversation_id"] if row else None
                row = conn.execute("SELECT resume_hash, device_hash FROM conversations WHERE id = ?", (target,)).fetchone()
                if row is None:
                    continue
                if row["resume_hash"] or row["device_hash"]:
                    proofs.append(row["resume_hash"] or row["device_hash"])
                    continue
                self._lent.append(target)
                conn.execute("UPDATE conversations SET resume_hash = ? WHERE id = ?", (f"proof-{target}", target))
                proofs.append(f"proof-{target}")
        return proofs

    def _release(self):
        from tests.support import raw
        if self._lent:
            with raw.connect() as conn:
                for target in self._lent:
                    conn.execute("UPDATE conversations SET resume_hash = NULL WHERE id = ?", (target,))
        self._lent = None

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


_ADMIN_FUNCTIONS = {"settings_history", "set_setting"}
_REQUIRED_ACTOR_FUNCTIONS = {
    "set_setting", "propose_lesson", "approve_lesson", "retire_lesson", "approve_revision",
}
_TRANSLATION_FUNCTIONS = {
    "ui_translation_rows", "ui_translation", "add_ui_translation", "set_ui_translation_status",
    "add_ui_language", "set_ui_language_enabled",
}
_STAFF_FUNCTIONS = {
    "settings_history", "set_setting", "list_categories", "create_category", "update_category", "list_items",
    "create_item", "update_item", "add_revision", "move_revision", "approve_revision", "publish",
    "list_publications", "publish_preview", "expiry_queue", "unverified_items", "never_verified", "list_revisions",
    "lesson_usage", "list_lessons", "propose_lesson", "link_lesson_case", "approve_lesson", "activate_lesson",
    "retire_lesson", "promote_lesson", *_TRANSLATION_FUNCTIONS,
    "open_handoffs", "pickup", "staff_reply", "reply_templates", "add_reply_template", "archive_reply_template", "grid_layout", "save_grid_layout", "reset_grid_layout", "create_staff_session", "resume_staff_session", "end_staff_session",
    "past_staff_replies", "handback", "takeover_events", "conversation_continuations", "list_tickets",
    "count_tickets", "count_feedback", "list_feedback", "get_feedback", "dismiss_feedback",
    "list_grounding_flags", "mark_grounding_reviewed", "accuracy_stats", "outcome_stats", "list_ratings",
    "add_review", "current_reviews", "review_history", "latest_scores", "score_spend_since",
    "admin_conversations", "message_timeline", "usage_by_model", "usage_by_day", "usage_rows",
    "usage_breakdown", "thinking_billing_stats", "tool_counts", "reply_sources", "conversation_facts",
    "repeat_contacts", "repeat_contacts_by_device", "list_budget_alerts", "list_errors", "acknowledge_error",
    "list_eval_runs", "get_eval_result",
    "find_conversations", "verified_customer_ids", "export_conversations", "erase_conversations",
    "list_erasures", "purge_older_than", "staff_seen", "staff_idle", "reset_bucket",
}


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

    def resolve(self, fn):
        """db.<name> -> store.<name> (with the chat's proofs): store decides, per function, between HTTP and its fall-through."""
        if getattr(fn, "__module__", None) == "db" and getattr(db, fn.__name__, None) is fn:
            return self.session.function(fn.__name__)
        return fn


def compare(left, right, names=("left", "right")):
    """Asserts two traces are equal, pointing at the first step that differs."""
    for index, (a, b) in enumerate(itertools.zip_longest(left, right)):
        if a != b:
            raise AssertionError(f"step {index} differs:\n  {names[0]}: {_show(a)}\n  {names[1]}: {_show(b)}")


def _show(step):
    return "<missing>" if step is None else json.dumps(step, ensure_ascii=False, sort_keys=True)[:2000]
