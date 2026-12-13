"""Differential tests (PostgreSQL prompt 2): the same scripted scenario on two backends must give the same trace.

- sqlite vs sqlite runs now. It proves the harness is deterministic (ids mapped, clock frozen, order explicit), so a
  difference found later against Postgres is a backend difference, not harness noise.
- sqlite vs postgres skips with "postgres schema not built" until prompt 4 adds the Postgres migrations.
- direct vs api (API prompt 3): the same scenario on one backend, once calling db and once through the HTTP path
  (test client -> eva_api -> db, back through store/). The two traces must be identical on sqlite and on postgres.
"""
import copy

import pytest

from tests.differential import harness
from tests.differential.scenarios import SCENARIOS


@pytest.fixture
def sqlite_target(tmp_path, monkeypatch, clock):
    return harness.SqliteTarget(tmp_path, monkeypatch)


@pytest.fixture(params=["sqlite", "postgres"])
def base_target(request, tmp_path, monkeypatch, clock):
    """One backend, the sqlite file or a postgres clone (the postgres one skips in a sqlite run, as the other tests do)."""
    if request.param == "sqlite":
        return harness.SqliteTarget(tmp_path, monkeypatch)
    return harness.postgres_target(request, monkeypatch)


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_direct_vs_api(name, base_target):
    direct = harness.run(SCENARIOS[name], base_target)
    api = harness.ApiTarget(base_target)
    over_http = harness.run(SCENARIOS[name], api)
    if name == "settings_polling":
        # A missing staff actor is a DB constraint error directly, but the API facade rejects it before sending a write.
        index = next(i for i, (label, _) in enumerate(direct) if label == "write without an actor is refused")
        assert direct[index][1] == {"raises": "IntegrityError", "message": None}
        assert over_http[index][1] == {"raises": "PermissionError", "message": "actor_required"}
        direct.pop(index)
        over_http.pop(index)
    harness.compare(direct, over_http, (base_target.name, api.name))


def test_the_routed_function_really_travels_over_http(base_target):
    """A passing comparison proves settings reads and writes made the HTTP round trip."""
    api = harness.ApiTarget(base_target)
    trace = harness.run(SCENARIOS["settings_polling"], api)
    steps = sum("version" in label for label, _ in trace)
    assert steps >= 7
    assert api.requests.count(("GET", "/v1/settings/version")) == steps
    assert {path for _, path in api.requests} == {
        "/v1/settings/version", "/v1/settings/overrides", "/v1/settings/history",
        "/v1/settings/MAX_TOKENS", "/v1/settings/RETENTION_DAYS", "/v1/settings/EFFORT",
    }


def test_api_backend_catches_a_difference(base_target, monkeypatch):
    """Mutation check: a store wrapper that changes one value makes the comparison fail, naming the step."""
    import store
    direct = harness.run(SCENARIOS["settings_polling"], base_target)
    real = store.ROUTED["settings_version"]
    monkeypatch.setitem(store.ROUTED, "settings_version", lambda: real() + 1)
    api = harness.ApiTarget(base_target)
    with pytest.raises(AssertionError, match="step 0 differs"):
        harness.compare(direct, harness.run(SCENARIOS["settings_polling"], api))


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_sqlite_vs_sqlite(name, sqlite_target):
    first = harness.run(SCENARIOS[name], sqlite_target)
    second = harness.run(SCENARIOS[name], sqlite_target)
    assert len(first) >= 15, "a scenario should exercise a real sequence of calls"
    harness.compare(first, second, ("sqlite run 1", "sqlite run 2"))


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_sqlite_vs_postgres(name, request, sqlite_target, monkeypatch):
    postgres = harness.postgres_target(request, monkeypatch)  # skips until the Postgres schema exists
    expected = harness.run(SCENARIOS[name], sqlite_target)
    actual = harness.run(SCENARIOS[name], postgres)
    harness.compare(expected, actual, ("sqlite", "postgres"))


def test_every_scenario_raises_and_refuses_something(sqlite_target):
    """The scripts include refusals on purpose: a scenario that never records an error compares only happy paths."""
    for name, scenario in SCENARIOS.items():
        trace = harness.run(scenario, sqlite_target)
        refusals = [label for label, value in trace if isinstance(value, dict) and "raises" in value]
        assert refusals, f"{name} records no refusal"


def test_compare_catches_a_changed_value(sqlite_target):
    """Mutation check: one changed value anywhere in a trace fails the comparison, naming the step."""
    trace = harness.run(SCENARIOS["customer_chat"], sqlite_target)
    changed = copy.deepcopy(trace)
    index = [label for label, _ in trace].index("spend")
    label, value = changed[index]
    changed[index] = (label, value + 0.000001)
    with pytest.raises(AssertionError, match="step"):
        harness.compare(trace, changed)
    shorter = trace[:-1]
    with pytest.raises(AssertionError, match="<missing>"):
        harness.compare(trace, shorter)


def test_ids_map_by_creation_order_not_by_value():
    """Two backends that number rows differently (a burned identity value) compare equal; a swapped reference
    does not."""
    left, right = harness.Ids(), harness.Ids()
    a = left.map([{"id": 1, "conversation_id": 7}, {"id": 2, "conversation_id": 7}], kind="message")
    b = right.map([{"id": 5, "conversation_id": 9}, {"id": 6, "conversation_id": 9}], kind="message")
    assert a == b == [{"id": "#message:1", "conversation_id": "#conversation:1"},
                      {"id": "#message:2", "conversation_id": "#conversation:1"}]
    swapped = harness.Ids().map([{"id": 6, "conversation_id": 9}, {"id": 5, "conversation_id": 8}], kind="message")
    assert swapped != a


def test_flags_and_counts_are_not_mapped_as_ids():
    ids = harness.Ids()
    assert ids.map({"hidden": True, "attempt_no": 2, "turn_id": 3, "cost_usd": 1}, kind="row") == \
        {"hidden": True, "attempt_no": 2, "turn_id": 3, "cost_usd": 1}
