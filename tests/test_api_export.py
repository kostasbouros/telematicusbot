"""POST /v1/export-datasets: editors only, the window and cap are checked, one audit row per export."""
import pytest

import config
import db
from tests.differential.harness import ADMIN_TOKEN, ApiSession

EDITOR, VIEWER, TRANSLATOR = "ed@example.com", "vi@example.com", "tr@example.com"
BODY = {"datasets": ["conversations"], "start": "2000-01-01 00:00:00", "end": "2100-01-01 00:00:00", "format": "csv"}


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setattr(config, "STAFF_EDITORS", {EDITOR})
    monkeypatch.setattr(config, "STAFF_VIEWERS", {VIEWER})
    monkeypatch.setattr(config, "STAFF_TRANSLATORS", {TRANSLATOR})
    session = ApiSession(monkeypatch)
    session.start()
    yield session
    session.stop()


def _headers(actor, role="editor"):
    return {"Authorization": f"Bearer {ADMIN_TOKEN}", "X-Eva-Actor": actor, "X-Eva-Role": role}


def _post(api, body=BODY, actor=EDITOR, role="editor"):
    return api.http.post("/v1/export-datasets", json=body, headers=_headers(actor, role))


def _chat_with_ticket():
    cid = db.create_conversation("t", client_ip="203.0.113.9")
    db.create_ticket(cid, "request", {"summary": "s", "contact_phone": "+30 691 234 5678", "plate": "IKX-1234"})
    return cid


def test_an_editor_gets_the_tables_with_real_ticket_details(api):
    _chat_with_ticket()
    response = _post(api)
    assert response.status_code == 200
    tables = response.json()["tables"]
    assert set(tables) == {"Conversations", "Messages", "Tickets", "Tool calls", "Errors"}
    assert tables["Tickets"][0]["contact_phone"] == "+30 691 234 5678"
    assert tables["Conversations"][0]["client_ip"] == "203.0.113.9"


@pytest.mark.parametrize("actor,role", [(VIEWER, "viewer"), (TRANSLATOR, "translator")])
def test_viewers_and_translators_are_refused_and_nothing_is_audited(api, actor, role):
    _chat_with_ticket()
    response = _post(api, actor=actor, role=role)
    assert response.status_code == 403
    assert db.list_export_events() == []


def test_a_request_without_a_signed_in_actor_is_refused(api):
    response = api.http.post("/v1/export-datasets", json=BODY, headers={"Authorization": f"Bearer {ADMIN_TOKEN}"})
    assert response.status_code in (401, 403)
    assert db.list_export_events() == []


def test_the_export_is_audited_with_the_callers_email_not_a_body_field(api):
    _post(api, BODY | {"format": "xlsx"})
    [event] = db.list_export_events()
    assert (event["actor"], event["format"]) == (EDITOR, "xlsx")


@pytest.mark.parametrize("change", [
    {"datasets": []}, {"datasets": ["secrets"]}, {"format": "pdf"},
    {"start": "2026-12-02 00:00:00", "end": "2026-12-01 00:00:00"}, {"start": "yesterday"},
    {"actor": "someone@else.gr"},
])
def test_bad_requests_are_refused(api, change):
    assert _post(api, BODY | change).status_code == 422
    assert db.list_export_events() == []


def test_over_the_cap_is_a_clear_refusal(api, monkeypatch):
    monkeypatch.setattr(db, "EXPORT_ROW_CAP", 1)
    for _ in range(2):
        db.create_conversation("t")
    response = _post(api)
    assert response.status_code == 409  # not bad input: the data in this window is too big
    assert "narrow the dates" in response.text
    assert db.list_export_events() == []
