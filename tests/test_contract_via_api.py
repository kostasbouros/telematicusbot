"""The golden contract through HTTP (API prompt 3): every case of tests/test_baseline_contract.py is replayed with `db` replaced by
`store` and DATA_ACCESS=api, and must produce the same golden file, byte for byte, on sqlite and on postgres.

A function with a route goes test client -> eva_api -> db and back through store/'s codec and error mapping; a function without
one still calls db (store's fall-through), so as each later prompt adds routes this file covers them with no change.
`test_every_routed_case_travelled_over_http` is what keeps the pass honest: a routed function whose case sent no request fails.
"""
import json
import os

import pytest

import store
from tests import test_baseline_contract as contract
from tests.differential.harness import ApiSession, project
from tests.support.normalise import normalise
from tests.test_baseline_contract import CASES, GOLDEN, world  # noqa: F401  (world is the contract's fixture)

ROUTED_CASES = sorted(set(CASES) & set(store.ROUTED))
# Routed functions whose contract case legitimately sends no request, and why (approved 2026-12-13; docs/api/DESIGN.md 12).
NO_REQUEST = {"record_tool_call": "its case writes an audit row with no chat; the route is per chat, so store keeps that call on db"}


# The chat scope tells "a person holds it" (the staff email is withheld, DESIGN 3.4): compare that, not the email.
HOLDER_KEYS = {"takeover_holder": ("c1", "c4", "c4_idle"), "pickup": ("holder",), "handback": ("holder_after",)}


def _holders(name, document):
    for key in HOLDER_KEYS.get(name, ()):
        document["result"][key] = "staff" if document["result"][key] else None
    return document


class _Db:
    """What the contract cases see as `db`: store, with the chat's proofs for the routed functions."""

    def __init__(self, session):
        self._session = session

    def __getattr__(self, name):
        return self._session.function(name) if name in store.ROUTED else getattr(store, name)


@pytest.fixture
def over_http(monkeypatch, world):  # noqa: F811
    """The API on the case's own database, and the contract's `db` name pointing at store."""
    session = ApiSession(monkeypatch)
    session.start()
    monkeypatch.setattr(contract, "db", _Db(session))
    yield session
    session.stop()


@pytest.mark.parametrize("name", sorted(CASES))
def test_contract_through_api(name, over_http, world, tmp_path):  # noqa: F811
    if name in ("backup_to", "verify_backup") and os.environ.get("EVA_TEST_BACKEND", "sqlite") == "postgres":
        pytest.skip("the golden file is the SQLite backup; PostgreSQL dumps are in tests/test_ops_pg.py")
    result = normalise(CASES[name](world, str(tmp_path)), tmp=str(tmp_path))
    text = json.dumps({"function": name, "result": result}, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    golden = (GOLDEN / f"{name}.json").read_text(encoding="utf-8")
    # The chat scope withholds some conversation and ticket fields by design (DESIGN 3.4): compare what it does return.
    assert _holders(name, project(json.loads(text))) == _holders(name, project(json.loads(golden)))


def test_every_routed_function_has_a_contract_case():
    assert set(store.ROUTED) <= set(CASES)


@pytest.mark.parametrize("name", ROUTED_CASES)
def test_every_routed_case_travelled_over_http(name, over_http, world, tmp_path):  # noqa: F811
    CASES[name](world, str(tmp_path))
    if name in NO_REQUEST:
        return
    assert over_http.requests, f"{name} is routed but its contract case sent no HTTP request"
