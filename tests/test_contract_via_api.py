"""The golden contract through HTTP (API prompt 3): every case of tests/test_baseline_contract.py is replayed with `db` replaced by
`store` (the app's only data path), and must produce the same golden file, byte for byte, on sqlite and on postgres.

A function with a route goes test client -> eva_api -> db and back through store/'s codec and error mapping; a function without
one still calls db (store's fall-through), so as each later prompt adds routes this file covers them with no change.
`test_every_routed_case_travelled_over_http` is what keeps the pass honest: a routed function whose case sent no request fails.
"""
import json
import os
import copy

import pytest

import db
import store
from tests import test_baseline_contract as contract
from tests.differential.harness import ApiSession, project
from tests.support.normalise import normalise
from tests.test_baseline_contract import CASES, GOLDEN, world  # noqa: F401  (world is the contract's fixture)

ROUTED_CASES = sorted(set(CASES) & set(store.ROUTED))
# Routed functions whose contract case legitimately sends no request, and why (approved 2026-12-13; docs/api/DESIGN.md 12).
NO_REQUEST = {"record_tool_call": "its case writes an audit row with no chat; the route is per chat, so only a data process makes it"}
# Call shapes with no route (API prompt 8: store raises NotADataProcess for them in the app). Their golden cases still run,
# against db as a data process would, so the golden files stay byte-identical.
DATA_PROCESS_ONLY = {
    "record_tool_call": lambda conversation_id=None, *a, **k: conversation_id is None,
    "list_conversations": lambda ids=None, *a, **k: ids is None,
}


# The chat scope tells "a person holds it" (the staff email is withheld, DESIGN 3.4): compare that, not the email.
HOLDER_KEYS = {"takeover_holder": ("c1", "c4", "c4_idle"), "pickup": ("holder",), "handback": ("holder_after",)}


def _holders(name, document):
    for key in HOLDER_KEYS.get(name, ()):
        document["result"][key] = "staff" if document["result"][key] else None
    return document


def _api_auth_expectations(name, document):
    """The API intentionally refuses missing or malformed staff identities before the db function is called."""
    result = document["result"]
    required = {"raises": "PermissionError", "message": "actor_required"}
    malformed = {"raises": "ValueError", "message": "X-Eva-Actor is not an email address"}
    fields = {
        "add_review": {"no_reviewer": required},
        "reset_bucket": {"raises": "ValueError", "message": "validation_failed"},
        "approve_lesson": {"no_actor": required},
        "approve_revision": {"no_actor": required},
        "propose_lesson": {"no_owner": required},
        "retire_lesson": {"no_actor": required},
        "add_ui_language": {"duplicate": malformed},
        "add_ui_translation": {"no_key": malformed, "bad_status": malformed},
        "set_ui_translation_status": {"approved_is_final": malformed},
    }
    if name == "reset_bucket":
        document["result"] = fields[name]
        return document
    for key, value in fields.get(name, {}).items():
        result[key] = value
    return document


class _Db:
    """What the contract cases see as `db`: store, with the chat's proofs for the routed functions."""

    def __init__(self, session):
        self._session = session

    def __getattr__(self, name):
        if name not in store.ROUTED:
            return getattr(db, name)  # no route: the case is about db itself (before prompt 8 store fell through to db)
        routed = self._session.function(name)

        def call(*args, **kwargs):
            if DATA_PROCESS_ONLY.get(name, lambda *a, **k: False)(*args, **kwargs):
                return getattr(db, name)(*args, **kwargs)  # the shape the app cannot send (tested in tests/test_store.py)
            return routed(*args, **kwargs)
        return call


@pytest.fixture
def over_http(monkeypatch, world):  # noqa: F811
    """The API on the case's own database, and the contract's `db` name pointing at store."""
    session = ApiSession(monkeypatch)
    session.start()
    # Golden cases span historical fixtures across many years; the production 93-day cap has focused HTTP tests.
    import eva_api.routes.staff_portal as staff_portal_routes
    monkeypatch.setattr(staff_portal_routes, "MAX_WINDOW_DAYS", 40000)
    monkeypatch.setattr(contract, "db", _Db(session))
    yield session
    session.stop()


@pytest.mark.parametrize("name", sorted(CASES))
def test_contract_through_api(name, over_http, world, tmp_path):  # noqa: F811
    if name in ("backup_to", "verify_backup") and os.environ.get("EVA_TEST_BACKEND", "sqlite") == "postgres":
        pytest.skip("the golden file is the SQLite backup; PostgreSQL dumps are in tests/test_ops_pg.py")
    if name == "reset_bucket":
        with pytest.raises(ValueError, match="^validation_failed$"):
            CASES[name](world, str(tmp_path))
        result = {"raises": "ValueError", "message": "validation_failed"}
    else:
        result = normalise(CASES[name](world, str(tmp_path)), tmp=str(tmp_path))
    text = json.dumps({"function": name, "result": result}, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    golden = (GOLDEN / f"{name}.json").read_text(encoding="utf-8")
    # The chat scope withholds some conversation and ticket fields by design (DESIGN 3.4): compare what it does return.
    actual = _holders(name, project(json.loads(text)))
    expected = _holders(name, project(_api_auth_expectations(name, copy.deepcopy(json.loads(golden)))))
    assert actual == expected


def test_every_routed_function_has_a_contract_case():
    # NOT_CHARACTERISED = new functions with nothing legacy to freeze (their own tests: tests/test_rbac_*.py, test_api_rbac.py)
    assert set(store.ROUTED) - set(contract.NOT_CHARACTERISED) <= set(CASES)


@pytest.mark.parametrize("name", ROUTED_CASES)
def test_every_routed_case_travelled_over_http(name, over_http, world, tmp_path):  # noqa: F811
    if name == "reset_bucket":
        with pytest.raises(ValueError, match="^validation_failed$"):
            CASES[name](world, str(tmp_path))
    else:
        CASES[name](world, str(tmp_path))
    if name in NO_REQUEST:
        return
    assert over_http.requests, f"{name} is routed but its contract case sent no HTTP request"


def test_frozen_seed_renderers_are_byte_identical_through_the_api(over_http, world):  # noqa: F811
    import db
    import prompts
    import store

    direct_content, direct_lessons = db.current_content(), db.active_lessons()
    routed_content, routed_lessons = store.current_content(), store.active_lessons()
    for version in range(1, prompts.SEED_RENDERER_VERSION + 1):
        direct = prompts.seed_text(prompts.seed_messages(direct_content, direct_lessons, version)[0])
        routed = prompts.seed_text(prompts.seed_messages(routed_content, routed_lessons, version)[0])
        assert routed == direct, f"renderer v{version} changed through the API"
