"""store/ (API prompt 3): the codec, the reverse error mapping, timeouts, retry rules, request ids, and the facade (HTTP only since API prompt 8).
HTTP is faked with httpx.MockTransport or served by the real eva_api app through its test client. Synthetic values only."""
import hashlib
import inspect
import json
import logging
import socket

import httpx
import pytest
from fastapi.testclient import TestClient

import config
import db
import staff
import store
from eva_api import dbcall, problems, ratelimit
from eva_api.app import create_app
from store import client as sc
from store import codec, errors
from tests.differential.harness import ApiSession
from tests.test_api_coverage import _implemented

SECRETISH = "https://svc:hunter2@api.internal.example/v1/x?token=abc123"
TOKEN = "store-test-token-" + "z" * 24


def _problem(code, status, **extra):
    body = {"type": f"urn:eva:problem:{code}", "title": code, "status": status, "code": code, "request_id": "r" * 12, **extra}
    return httpx.Response(status, json=body, headers={"content-type": "application/problem+json"})


class Fake:
    """A scripted API: each entry is a Response or an exception to raise; every request is recorded."""

    def __init__(self, *script):
        self.script, self.requests = list(script), []

    def __call__(self, request):
        self.requests.append(request)
        step = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(step, Exception):
            raise step
        return step

    def client(self, sleeps=None):
        http = httpx.Client(transport=httpx.MockTransport(self), base_url="http://127.0.0.1:8000")
        return sc.Client(http=http, token=TOKEN, sleep=(sleeps.append if sleeps is not None else lambda _s: None),
                         jitter=lambda lo, hi: lo)


def ok(body=None):
    return httpx.Response(200, json={"version": 7} if body is None else body)


# --- codec -------------------------------------------------------------------------------------------------------

def test_codec_keeps_int_and_float_apart_and_refuses_what_it_cannot_carry():
    assert codec.loads(b'{"a": 1, "b": 1.0, "c": null, "d": "\\u03a9"}') == {"a": 1, "b": 1.0, "c": None, "d": "Ω"}
    assert type(codec.loads("1")) is int and type(codec.loads("1.0")) is float
    for bad in (b"NaN", b"Infinity", b'{"id": 9007199254740993}', b"{not json", b"\xff\xfe"):
        with pytest.raises(db.DBError, match="unexpected API response"):
            codec.loads(bad)


def test_codec_dumps_sets_sorted_and_refuses_nan_and_unknown_types():
    assert codec.dumps({"ids": {3, 1, 2}, "t": ("a", 1), "s": "Ω"}) == '{"ids":[1,2,3],"t":["a",1],"s":"Ω"}'.encode("utf-8")
    with pytest.raises(ValueError):
        codec.dumps({"x": float("nan")})
    with pytest.raises(TypeError):
        codec.dumps({"x": object()})
    assert codec.to_set([3, 1, 3]) == {1, 3}


def test_a_field_of_the_wrong_type_is_an_unexpected_response():
    assert codec.field({"version": 3}, "version", int) == 3
    for body in ({"version": "3"}, {"version": True}, {"other": 3}, [3], None):
        with pytest.raises(db.DBError, match="unexpected API response"):
            codec.field(body, "version", int)


# --- the facade ----------------------------------------------------------------------------------------------------

def test_exception_classes_and_constants_are_dbs_own_objects():
    assert store.IntegrityError is db.IntegrityError and store.OperationalError is db.OperationalError
    assert store.DBError is db.DBError and store.TICKETS_FULL == db.TICKETS_FULL and store.MIGRATIONS is db.MIGRATIONS


@pytest.mark.parametrize("name", sorted(store.ROUTED))
def test_a_routed_wrapper_has_dbs_exact_signature(name):
    assert inspect.signature(store.ROUTED[name]) == inspect.signature(getattr(db, name))
    assert inspect.signature(getattr(store, name)) == inspect.signature(getattr(db, name))


def test_routed_equals_what_the_api_implements():
    """A route without a store wrapper (or the reverse) is a half-finished slice: they move together."""
    assert set(store.ROUTED) == _implemented()


def test_there_is_no_direct_mode_a_routed_call_always_goes_over_http(monkeypatch):
    """API prompt 8 removed DATA_ACCESS=direct: whatever the configuration, the app's data calls travel to the API."""
    assert not hasattr(config, "DATA_ACCESS")

    def reached_the_database():
        raise AssertionError("store called db in the app process")
    monkeypatch.setattr(db, "settings_version", reached_the_database)
    fake = Fake(ok({"version": 41}))
    previous = sc.install(fake.client())
    try:
        assert store.settings_version() == 41
    finally:
        sc.install(previous)
    assert [r.url.path for r in fake.requests] == ["/v1/settings/version"]


def test_direct_refuses_outside_a_data_process_before_anything_runs(monkeypatch):
    monkeypatch.setitem(store._DATA_PROCESS, "marked", False)  # the Streamlit app never marks itself
    ran = []
    with pytest.raises(store.NotADataProcess):
        with store.direct():
            ran.append(True)
    assert ran == []


def test_an_unrouted_db_function_is_unreachable_from_the_app(monkeypatch):
    monkeypatch.setitem(store._DATA_PROCESS, "marked", False)
    calls = []
    monkeypatch.setattr(db, "init_db", lambda: calls.append("init_db"))
    with pytest.raises(store.NotADataProcess):
        store.init_db()
    assert calls == []
    with pytest.raises(AttributeError):
        store.no_such_function  # noqa: B018
    with pytest.raises(AttributeError):
        store.dbcore  # noqa: B018  db's own modules and helpers are not part of the facade
    for name in store.SHARED:  # the exception classes and constants are db's own objects
        assert getattr(store, name) is getattr(db, name)


def test_inside_a_data_process_direct_reaches_db_and_says_which_database(monkeypatch):
    import dbcore
    monkeypatch.setitem(store._DATA_PROCESS, "marked", True)
    assert store.backend_id() == "api"
    with store.direct():
        assert store.backend_id() == dbcore.backend_id()
        assert store.settings_version() == db.settings_version()
    assert store.backend_id() == "api"


def test_concurrent_first_calls_build_one_client(monkeypatch):
    import threading
    import time
    built = []

    class Slow:
        def __init__(self):
            built.append(self)
            time.sleep(0.05)  # widen the window two unlocked first calls would both get through
    monkeypatch.setattr(sc, "_CLIENT", None)
    monkeypatch.setattr(sc, "Client", Slow)
    got = []
    threads = [threading.Thread(target=lambda: got.append(sc.get())) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(built) == 1 and all(g is built[0] for g in got)


def test_api_mode_without_configuration_fails_like_a_lost_database_without_echoing_anything(monkeypatch):
    monkeypatch.setattr(sc, "_CLIENT", None)
    monkeypatch.setattr(config, "EVA_API_URL", "")
    monkeypatch.setattr(config, "EVA_API_TOKEN", "")
    with pytest.raises(db.DBError, match="data API is not configured"):
        store.settings_version()
    monkeypatch.setattr(config, "EVA_API_URL", "http://api.example.com:8000")  # plain http beyond loopback
    monkeypatch.setattr(config, "EVA_API_TOKEN", TOKEN)
    with pytest.raises(db.DBError) as raised:
        store.settings_version()
    assert str(raised.value) == "data API is not configured" and TOKEN not in str(raised.value)


def test_remote_api_requires_https_and_the_client_keeps_certificate_verification_enabled(monkeypatch):
    from store import client as client_module

    api_url = "https://api.example.test:8000"
    with pytest.raises(db.DBError, match="data API is not configured"):
        client_module._check_url(api_url.replace("https:", "http:"))
    client_module._check_url(api_url)
    monkeypatch.setattr(config, "EVA_API_URL", api_url)
    captured = {}

    class StubHttp:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(client_module.httpx, "Client", StubHttp)
    client_module.Client(token=TOKEN)
    assert captured["verify"] is True
    assert captured["limits"].keepalive_expiry == client_module.KEEPALIVE_EXPIRY_S < 5.0  # below uvicorn's 5 s keep-alive


def test_https_and_loopback_urls_are_accepted(monkeypatch):
    monkeypatch.setattr(config, "EVA_API_TOKEN", TOKEN)
    for url in ("https://api.example.com", "http://127.0.0.1:8000", "http://localhost:8000/"):
        monkeypatch.setattr(config, "EVA_API_URL", url)
        sc.Client().http.close()


def test_url_and_tokens_are_locked_settings_and_data_access_is_gone():
    import app_settings
    for name in ("EVA_API_URL", "EVA_API_TOKEN", "EVA_API_ADMIN_TOKEN"):
        assert app_settings.SETTINGS[name].lock, name
    assert app_settings.SETTINGS["EVA_API_TOKEN"].kind == "secret"
    assert "DATA_ACCESS" not in app_settings.SETTINGS  # API prompt 8: there is nothing to switch any more


# --- request ids ---------------------------------------------------------------------------------------------------

def test_a_bound_request_id_is_sent_and_kept_across_a_retry():
    fake = Fake(httpx.ConnectError("x"), ok())
    token = sc.bind_request_id("session-abc12345")
    try:
        assert fake.client().request("GET", "/v1/settings/version") == {"version": 7}
    finally:
        sc.reset_request_id(token)
    assert [r.headers["x-request-id"] for r in fake.requests] == ["session-abc12345"] * 2


def test_without_a_bound_id_each_call_gets_a_valid_new_one_and_a_bad_bound_id_is_ignored():
    fake = Fake(ok())
    api = fake.client()
    api.request("GET", "/p")
    token = sc.bind_request_id("no good!")
    try:
        api.request("GET", "/p")
    finally:
        sc.reset_request_id(token)
    first, second = (r.headers["x-request-id"] for r in fake.requests)
    assert first != second and all(sc._REQUEST_ID.match(v) for v in (first, second))


@pytest.fixture
def live(monkeypatch):
    """The real eva_api app in this process, store/ pointed at it."""
    session = ApiSession(monkeypatch)
    session.start()
    yield session
    session.stop()


def test_the_request_id_round_trips_through_the_real_api(live, caplog):
    caplog.set_level(logging.INFO, logger="eva_api.access")
    token = sc.bind_request_id("roundtrip-id-0001")
    try:
        assert store.settings_version() == db.settings_version()
    finally:
        sc.reset_request_id(token)
    line = json.loads(next(r.getMessage() for r in caplog.records if r.name == "eva_api.access"))
    assert line["request_id"] == "roundtrip-id-0001" and line["route"] == "/v1/settings/version" and line["status"] == 200
    assert TOKEN not in caplog.text and "Bearer" not in caplog.text


def test_api_mode_routes_settings_and_staff_content(live, monkeypatch):
    db.set_setting("MAX_TOKENS", "1500", "2048", "1500", "ana@example.com", "test")
    assert store.settings_version() == db.settings_version() == 1
    assert live.requests == [("GET", "/v1/settings/version")]
    monkeypatch.setattr(config, "STAFF_ADMINS", {"ana@example.com"})
    token = sc.bind_staff("ana@example.com", "admin")
    try:
        assert store.list_categories() == db.list_categories()
    finally:
        sc.reset_staff(token)
    assert live.requests == [("GET", "/v1/settings/version"), ("GET", "/v1/content/categories")]


def test_the_client_sends_a_bearer_token_and_never_an_actor():
    fake = Fake(ok())
    fake.client().request("GET", "/v1/settings/version")
    headers = fake.requests[0].headers
    assert headers["authorization"] == f"Bearer {TOKEN}" and headers["accept"] == "application/json"
    assert "x-eva-actor" not in headers and "x-eva-role" not in headers and "idempotency-key" not in headers


# --- timeouts --------------------------------------------------------------------------------------------------------

def test_timeouts_are_connect_2_read_10_and_30_for_the_long_calls():
    fake = Fake(ok())
    api = fake.client()
    api.request("GET", "/p")
    api.request("POST", "/p", body={}, long=True)
    short, long = (r.extensions["timeout"] for r in fake.requests)
    assert short == {"connect": 2.0, "read": 10.0, "write": 10.0, "pool": 10.0}
    assert long == {"connect": 2.0, "read": 30.0, "write": 30.0, "pool": 30.0}


def _silent_server():
    """Accepts connections in the kernel backlog and never answers: a real read timeout."""
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(5)
    return server


def test_a_real_read_timeout_is_a_lost_connection(monkeypatch):
    monkeypatch.setattr(config, "STORE_READ_TIMEOUT_S", 0.2)  # a database-managed setting now
    with _silent_server() as server:
        http = httpx.Client(base_url=f"http://127.0.0.1:{server.getsockname()[1]}")
        api = sc.Client(http=http, token=TOKEN, sleep=lambda _s: None)
        with pytest.raises(db.OperationalError) as read:
            api.request("GET", "/v1/settings/version")
        with pytest.raises(db.OperationalError) as write:
            api.request("POST", "/v1/anything", body={})
        http.close()
    assert str(read.value) == errors.LOST and read.value.retryable is True  # a read, retried once
    assert str(write.value) == errors.LOST and write.value.retryable is False  # may have been applied: never retried


def test_connection_refused_is_the_failure_the_chat_already_handles_for_a_database_outage():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]  # closed again on exit: nothing listens
    http = httpx.Client(base_url=f"http://127.0.0.1:{port}")
    api = sc.Client(http=http, token=TOKEN, sleep=lambda _s: None)
    with pytest.raises(db.OperationalError) as refused:
        api.request("GET", "/v1/settings/version")
    http.close()
    outage = db.dbcore.errors.from_pg(type("OperationalError", (Exception,), {})())  # what db raises when the server is gone
    assert type(refused.value) is type(outage) is db.OperationalError
    assert str(refused.value) == str(outage) == errors.LOST
    assert staff.friendly_error(refused.value) == staff.friendly_error(outage)
    assert "connection to the database was lost" in staff.friendly_error(refused.value)


# --- retry rules -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("failure", [httpx.ConnectError("x"), httpx.ReadTimeout("x"), httpx.ConnectTimeout("x")])
def test_a_get_is_retried_once_with_jitter_and_recovers(failure):
    fake, sleeps = Fake(failure, ok()), []
    assert fake.client(sleeps).request("GET", "/p") == {"version": 7}
    assert len(fake.requests) == 2 and sleeps == [0.1]


def test_a_get_gives_up_after_one_retry_as_a_retryable_operational_error():
    fake = Fake(httpx.ConnectError("x"))
    with pytest.raises(db.OperationalError) as raised:
        fake.client().request("GET", "/p")
    assert len(fake.requests) == 2 and raised.value.retryable is True and str(raised.value) == errors.LOST


def test_a_write_without_a_key_is_never_retried_and_may_have_been_saved():
    fake = Fake(httpx.ReadTimeout("x"), ok())
    with pytest.raises(db.OperationalError) as raised:
        fake.client().request("POST", "/p", body={"a": 1})
    assert len(fake.requests) == 1 and raised.value.retryable is False
    assert "may not have been saved" in str(raised.value)


def test_a_keyed_write_is_retried_once_with_the_same_key_and_body():
    fake = Fake(httpx.ConnectError("x"), httpx.Response(201, json={"id": 5}))
    assert fake.client().request("POST", "/p", body={"a": "Ω"}, key="k-1") == {"id": 5}
    assert len(fake.requests) == 2
    assert {r.headers["idempotency-key"] for r in fake.requests} == {"k-1"}
    assert fake.requests[0].content == fake.requests[1].content == '{"a":"Ω"}'.encode("utf-8")


def test_a_call_marked_never_retry_is_not_retried_even_when_it_is_a_get():
    fake = Fake(httpx.ConnectError("x"), ok())
    with pytest.raises(db.OperationalError):
        fake.client().request("GET", "/p", never_retry=True)
    keyed = Fake(httpx.ConnectError("x"), ok())
    with pytest.raises(db.OperationalError):
        keyed.client().request("POST", "/p", body={}, key="k", never_retry=True)
    assert len(fake.requests) == len(keyed.requests) == 1


def test_a_gateway_answer_that_is_not_problem_json_counts_as_a_lost_connection():
    gateway = httpx.Response(502, text="<html>bad gateway</html>")
    read, write = Fake(gateway), Fake(gateway)
    with pytest.raises(db.OperationalError) as raised:
        read.client().request("GET", "/p")
    with pytest.raises(db.OperationalError):
        write.client().request("POST", "/p", body={})
    assert len(read.requests) == 2 and raised.value.retryable is True and len(write.requests) == 1
    assert "bad gateway" not in str(raised.value)


def test_a_retryable_db_busy_is_retried_then_surfaces_as_a_retryable_operational_error():
    busy = _problem("db_busy", 503, detail="database is locked: 40001", retryable=True)
    read, write = Fake(busy), Fake(busy)
    with pytest.raises(db.OperationalError) as raised:
        read.client().request("GET", "/p")
    assert len(read.requests) == 2 and raised.value.retryable is True
    assert str(raised.value) == "database is locked: 40001" and "locked" in str(raised.value)
    with pytest.raises(db.OperationalError) as unkeyed:
        write.client().request("POST", "/p", body={})
    assert len(write.requests) == 1 and unkeyed.value.retryable is True  # db's own flag, passed through, no retry


def test_write_outcome_unknown_is_never_retried_even_for_a_get():
    unknown = _problem("write_outcome_unknown", 503, detail=errors.LOST, retryable=False)
    fake = Fake(unknown)
    with pytest.raises(db.OperationalError) as raised:
        fake.client().request("GET", "/p")
    assert len(fake.requests) == 1 and raised.value.retryable is False and "may not have been saved" in str(raised.value)
    assert "may not have been saved" in staff.friendly_error(raised.value)


def test_rate_limited_waits_the_retry_after_up_to_two_seconds_then_gives_up_retryable():
    limited = lambda wait: httpx.Response(429, headers={"content-type": "application/problem+json", "retry-after": wait},  # noqa: E731
                                          json={"code": "rate_limited", "status": 429, "type": "t", "title": "t",
                                                "request_id": "r" * 12})
    fake, sleeps = Fake(limited("1"), ok()), []
    assert fake.client(sleeps).request("GET", "/p") == {"version": 7} and sleeps == [1.0]
    capped, sleeps = Fake(limited("30")), []
    with pytest.raises(db.OperationalError) as raised:
        capped.client(sleeps).request("GET", "/p")
    assert sleeps == [2.0] and len(capped.requests) == 2
    assert raised.value.retryable is True and "locked" in str(raised.value)


def test_a_keyed_write_that_meets_idempotency_in_progress_waits_one_second_and_tries_once_more():
    pending = _problem("idempotency_in_progress", 409)
    fake, sleeps = Fake(httpx.ConnectError("x"), pending, httpx.Response(201, json={"id": 1})), []
    assert fake.client(sleeps).request("POST", "/p", body={}, key="k") == {"id": 1}
    assert sleeps == [0.1, 1.0] and len(fake.requests) == 3
    stuck, sleeps = Fake(pending), []
    with pytest.raises(db.OperationalError) as raised:
        stuck.client(sleeps).request("POST", "/p", body={}, key="k")
    assert sleeps == [1.0] and len(stuck.requests) == 2 and raised.value.retryable is True


def test_logs_and_errors_carry_class_names_never_a_url_a_token_or_a_body(caplog):
    caplog.set_level(logging.DEBUG)
    fake = Fake(httpx.ConnectError(f"cannot reach {SECRETISH} with {TOKEN}"))
    with pytest.raises(db.OperationalError) as raised:
        fake.client().request("GET", "/p", params={"phone": "+30 6900 000001"})
    assert [r.getMessage() for r in caplog.records if r.name == "store"] == ["data API retry: ConnectError"]
    for text in (caplog.text, str(raised.value), repr(raised.value)):
        for secret in ("hunter2", "abc123", TOKEN, "6900"):
            assert secret not in text


# --- reverse mapping -------------------------------------------------------------------------------------------------

CLAIMED_BY_WRAPPERS = {"not_found", "takeover_held", "not_holder"}  # db answers None/False there: the wrapper decides


@pytest.mark.parametrize("code", sorted(problems.TITLES))
def test_every_catalogue_code_maps_to_the_exception_the_design_names(code):
    exc = errors.from_problem(code, "some detail")
    if code in CLAIMED_BY_WRAPPERS or code == "method_not_allowed":
        assert type(exc) is db.DBError and str(exc) == "unexpected API response"
    elif code in ("unauthorized", "forbidden_scope", "forbidden_role", "role_mismatch", "actor_not_allowed", "actor_required"):
        assert type(exc) is PermissionError
    elif code in ("append_only_violation", "integrity_refused"):
        assert type(exc) is db.IntegrityError and str(exc) == "some detail"
    elif code in ("db_busy", "write_outcome_unknown", "db_unavailable"):
        assert type(exc) is db.OperationalError and str(exc) == "some detail"
    elif code in ("rate_limited", "idempotency_in_progress"):
        assert type(exc) is db.OperationalError and exc.retryable is True
    elif code == "internal_error":
        assert type(exc) is db.DBError and str(exc) == "internal error"
    else:
        assert type(exc) is ValueError and str(exc) == "some detail"


def test_a_plain_dberror_and_an_unknown_code_keep_their_own_classes_and_never_echo_the_body():
    assert type(errors.from_problem("db_unavailable", "DBError")) is db.DBError
    exc = errors.from_problem("brand_new_code", SECRETISH)
    assert type(exc) is db.DBError and str(exc) == "unexpected API response"
    fake = Fake(httpx.Response(418, json={"detail": SECRETISH}))
    with pytest.raises(db.DBError) as raised:
        fake.client().request("GET", "/p")
    assert str(raised.value) == "unexpected API response"


def test_a_code_the_wrapper_claims_returns_its_value_instead_of_raising():
    fake = Fake(_problem("not_found", 404))
    assert fake.client().request("GET", "/p", absent={"not_found": None}) is None
    held = Fake(_problem("takeover_held", 409))
    assert held.client().request("POST", "/p", body={}, absent={"takeover_held": False}) is False
    with pytest.raises(db.DBError):
        Fake(_problem("not_found", 404)).client().request("GET", "/p")


def test_a_204_has_no_body_and_returns_none():
    assert Fake(httpx.Response(204)).client().request("DELETE", "/p") is None


def test_unauthorised_is_a_permission_error_with_no_detail():
    with pytest.raises(PermissionError) as raised:
        Fake(_problem("unauthorized", 401, detail=SECRETISH)).client().request("GET", "/p")
    assert str(raised.value) == "unauthorized"


FORCED = [  # path, db exception raised behind the API, (class, text, retryable) the store client must raise
    ("integrity-append", db.IntegrityError("settings history is append-only"), db.IntegrityError, None),
    ("integrity-final", db.IntegrityError("an approved translation is final"), db.IntegrityError, None),
    ("tickets-full", ValueError(db.TICKETS_FULL), ValueError, None),
    ("rule", ValueError("Archive or move the category's items first."), ValueError, None),
    ("locked", db.OperationalError("database is locked: 40001", "40001", retryable=True), db.OperationalError, True),
    ("locked-plain", db.OperationalError("database is locked"), db.OperationalError, False),
    ("lost", db.OperationalError(errors.LOST), db.OperationalError, False),
    ("unavailable", db.OperationalError("no such table", "42P01"), db.OperationalError, False),
]


def _forced_routes(app):
    def make(exc):
        def route():
            dbcall.call(lambda: (_ for _ in ()).throw(exc))
        return route

    for path, exc, _, _ in FORCED:
        app.add_api_route(f"/t/{path}", make(exc), methods=["GET", "POST"])
    app.add_api_route("/t/plain-dberror", make(db.DBError(f"{SECRETISH} DETAIL: Key (phone)=(+30 6900 000001) exists")))
    app.add_api_route("/t/crash", make(RuntimeError(f"{SECRETISH} row=(+30 6900 000001)")))


@pytest.fixture
def forced(monkeypatch):
    session = ApiSession(monkeypatch)
    http = session.start(customise=_forced_routes)
    yield sc.Client(http=http, token=TOKEN, sleep=lambda _s: None)
    session.stop()


@pytest.mark.parametrize("path,raised_behind,expected,retryable", FORCED, ids=[f[0] for f in FORCED])
def test_an_error_round_trips_through_the_real_api_as_the_same_class_text_and_flag(forced, path, raised_behind, expected, retryable):
    with pytest.raises(Exception) as got:
        forced.request("POST", f"/t/{path}", body={})
    assert type(got.value) is expected
    assert str(got.value) == str(raised_behind)
    assert getattr(got.value, "retryable", None) == retryable


def test_the_text_callers_match_survives_the_trip(forced):
    with pytest.raises(ValueError) as full:
        forced.request("POST", "/t/tickets-full", body={})
    assert str(full.value) == db.TICKETS_FULL
    with pytest.raises(db.IntegrityError) as final:
        forced.request("POST", "/t/integrity-append", body={})
    assert "append-only" in str(final.value)
    with pytest.raises(db.OperationalError) as busy:
        forced.request("POST", "/t/locked-plain", body={})
    assert "locked" in str(busy.value)
    with pytest.raises(db.OperationalError) as lost:
        forced.request("POST", "/t/lost", body={})
    assert "may not have been saved" in str(lost.value)


def test_a_plain_dberror_and_a_crash_leak_nothing_through_the_real_api(forced):
    with pytest.raises(db.DBError) as plain:
        forced.request("GET", "/t/plain-dberror")
    with pytest.raises(db.DBError) as crash:
        forced.request("GET", "/t/crash")
    assert type(plain.value) is db.DBError and str(plain.value) == "DBError"
    assert type(crash.value) is db.DBError and str(crash.value) == "internal error"
    for exc in (plain.value, crash.value):
        for secret in ("hunter2", "6900", "DETAIL", "abc123"):
            assert secret not in str(exc)


def test_a_retryable_error_from_the_real_api_is_retried_once_on_a_get(forced, monkeypatch):
    seen = []
    forced.http.event_hooks["request"].append(lambda request: seen.append(request.url.path))
    with pytest.raises(db.OperationalError) as raised:
        forced.request("GET", "/t/locked")
    assert seen == ["/t/locked", "/t/locked"] and raised.value.retryable is True
    seen.clear()
    with pytest.raises(db.OperationalError):
        forced.request("POST", "/t/locked", body={})
    assert seen == ["/t/locked"]


def test_timeouts_and_api_limits_are_database_managed_settings(monkeypatch):
    """The only file-based configuration is how a process reaches its data; everything else is an Admin > Settings value."""
    import app_settings
    names = ("STORE_CONNECT_TIMEOUT_S", "STORE_READ_TIMEOUT_S", "STORE_LONG_READ_TIMEOUT_S", "EVA_API_SETTINGS_POLL_SECONDS",
             "EVA_API_RATE_CHAT_READ", "EVA_API_RATE_CHAT_WRITE", "EVA_API_RATE_ADMIN_READ", "EVA_API_RATE_ADMIN_WRITE",
             "EVA_API_RATE_DESTRUCTIVE", "EVA_API_CHAT_TOKEN_SHA256", "EVA_API_CHAT_TOKEN_SHA256_NEXT")
    assert all(n in app_settings.EDITABLE for n in names)
    assert not {"EVA_API_ADMIN_TOKEN_SHA256", "EVA_API_ADMIN_TOKEN_SHA256_NEXT"} & set(app_settings.EDITABLE)  # environment-only
    assert all(app_settings.SETTINGS[n].kind == "secret" for n in names if n.endswith(("SHA256", "SHA256_NEXT")))
    # a stored value reaches the client and the API's limiter without a restart
    db.set_setting("STORE_READ_TIMEOUT_S", "4", "10", "4", "boss@example.com", "test")
    db.set_setting("EVA_API_RATE_CHAT_READ", "7,3", "1200,200", "7,3", "boss@example.com", "test")
    try:
        assert app_settings.refresh(on_secrets_changed=lambda: None) is True
        assert config.STORE_READ_TIMEOUT_S == 4.0
        from eva_api import settings as api_settings
        assert api_settings.rate_limit("chat-read") == (7.0, 3.0)
        fake = Fake(ok())
        fake.client().request("GET", "/p")
        assert fake.requests[0].extensions["timeout"]["read"] == 4.0
    finally:
        ApiSession._restore_settings_state()


def test_the_http_libraries_never_log_a_request_url():
    """httpx logs "HTTP Request: GET <url>" at INFO, and logs.setup() puts the root at INFO: store must keep it off (no URL in a log)."""
    import logging
    for name in ("httpx", "httpx2", "httpcore"):
        assert logging.getLogger(name).getEffectiveLevel() >= logging.WARNING, name


def test_call_shapes_without_a_route_are_refused_in_the_app_and_send_nothing(monkeypatch):
    """API prompt 8: the audit row with no chat and the list of every chat have no route; before the cutover store sent
    them to db in-process. Now the app cannot make them at all."""
    monkeypatch.setitem(store._DATA_PROCESS, "marked", False)
    fake = Fake(ok())
    previous = sc.install(fake.client())
    try:
        with pytest.raises(store.NotADataProcess):
            store.record_tool_call(None, "lookup_device", "h" * 16, "ok", "claude-haiku-5-5")
        with pytest.raises(store.NotADataProcess):
            store.list_conversations()
    finally:
        sc.install(previous)
    assert fake.requests == []
