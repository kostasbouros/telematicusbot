"""API prompt 6: staff workflows, role projections, audited erasure and retention, session idle checks."""
import json
from datetime import datetime, timedelta, timezone

import pytest

import config
import db
import store
from tests.differential.harness import ADMIN_TOKEN, ApiSession
from tests.support import synth
from tests.support.race import race


@pytest.fixture
def api(monkeypatch):
    session = ApiSession(monkeypatch)
    session.start()
    yield session
    session.stop()


def headers(actor, role="editor", key=None):
    result = {"Authorization": f"Bearer {ADMIN_TOKEN}", "X-Eva-Actor": actor, "X-Eva-Role": role}
    if key:
        result["Idempotency-Key"] = key
    return result


def test_viewer_redaction_is_applied_by_the_api(api, monkeypatch):
    actor = "viewer@example.com"
    monkeypatch.setattr(config, "STAFF_VIEWERS", {actor})
    cid = db.create_conversation("Synthetic viewer test", client_ip="203.0.113.12", user_agent="Synthetic-UA/1.0")
    db.create_ticket(cid, "request", {
        "reason": "Synthetic reason", "summary": "Synthetic summary", "plate": "TST-0123",
        "contact_phone": "+30 6900 000012", "contact_name": "Synthetic Name",
        "preferred_contact_time": "morning", "payload": '{"detail":"synthetic"}',
    })
    message_id = db.append_messages(cid, [{"role": "assistant", "content": "Synthetic reply"}])
    db.save_feedback(message_id, cid, "Synthetic question", "Synthetic reply", "test-model", -1)

    tickets = api.http.get("/v1/tickets", headers=headers(actor, "viewer")).json()["items"]
    assert len(tickets) == 1
    assert all(tickets[0][field] is None for field in (
        "plate", "contact_phone", "contact_name", "preferred_contact_time", "payload"))
    assert tickets[0]["summary"] == "Synthetic summary"

    feedback = api.http.get("/v1/feedback", headers=headers(actor, "viewer")).json()["items"][0]
    assert feedback["client_ip"] is None and feedback["user_agent"] is None
    today = datetime.now(timezone.utc).date().isoformat()
    audit = api.http.get("/v1/audit/conversations", params={"start": today, "end": today},
                         headers=headers(actor, "viewer")).json()["items"][0]
    assert audit["client_ip"] is None and audit["user_agent"] is None


def test_token_map_reaches_editors_only(api, monkeypatch):
    viewer, editor = "viewer@example.com", "editor@example.com"
    monkeypatch.setattr(config, "STAFF_VIEWERS", {viewer})
    monkeypatch.setattr(config, "STAFF_EDITORS", {editor})
    cid = db.create_conversation("Synthetic token map")
    db.create_ticket(cid, "request", {"summary": "call [PHONE_1]", "token_map": '{"[PHONE_1]": "+30 6900 000012"}'})
    as_viewer = api.http.get("/v1/tickets", headers=headers(viewer, "viewer")).json()["items"][0]
    as_editor = api.http.get("/v1/tickets", headers=headers(editor, "editor")).json()["items"][0]
    assert as_viewer["token_map"] is None and as_viewer["summary"] == "call [PHONE_1]"
    assert json.loads(as_editor["token_map"]) == {"[PHONE_1]": "+30 6900 000012"}


def test_takeover_race_has_one_winner_and_one_conflict(api, monkeypatch):
    first, second = "editor-one@example.com", "editor-two@example.com"
    monkeypatch.setattr(config, "STAFF_EDITORS", {first, second})
    cid = db.create_conversation("Synthetic takeover")
    db.set_handoff_reason(cid, "customer requested staff")
    db.create_ticket(cid, "request", {"summary": "Synthetic handoff"})

    responses = race([
        lambda: api.http.post(f"/v1/conversations/{cid}/takeover-claims", headers=headers(first)),
        lambda: api.http.post(f"/v1/conversations/{cid}/takeover-claims", headers=headers(second)),
    ])
    statuses = sorted(response.status_code for response, error in responses if error is None)
    assert statuses == [200, 409]
    assert all(error is None for _, error in responses)
    assert sum(response.json().get("code") == "takeover_held" for response, _ in responses) == 1
    assert db.takeover_holder(cid) in {first, second}


def test_staff_session_api_preserves_idle_timeout_and_argument(api, monkeypatch):
    actor = "viewer@example.com"
    monkeypatch.setattr(config, "STAFF_VIEWERS", {actor})
    start = datetime.now(timezone.utc).replace(microsecond=0)

    class FrozenDateTime(datetime):
        current = start

        @classmethod
        def now(cls, tz=None):
            return cls.current.astimezone(tz) if tz else cls.current.replace(tzinfo=None)

    monkeypatch.setattr(db, "datetime", FrozenDateTime)
    token = store.client.bind_staff(actor, "viewer")
    try:
        assert store.staff_seen(actor, 1)
        assert not store.staff_idle(actor, 1)
        FrozenDateTime.current += timedelta(minutes=2)
        assert store.staff_idle(actor, 1)
        assert not store.staff_seen(actor, 1)
        assert not store.staff_idle(actor, 1)
    finally:
        store.client.reset_staff(token)


@pytest.mark.staff_identity_enforced
def test_a_translator_records_only_their_own_session_and_reaches_no_other_staff_route(api, monkeypatch):
    """A translator signs in to the Translations page like anyone else: staff_seen/staff_idle accept every staff role, for
    the caller's own row only. Before API prompt 8 they needed viewer, so a translator could not sign in over the API."""
    me, other = "translator@example.com", "editor@example.com"
    monkeypatch.setattr(config, "STAFF_TRANSLATORS", {me})
    monkeypatch.setattr(config, "STAFF_EDITORS", {other})
    seen = api.http.put("/v1/staff-sessions/current", headers=headers(me, "translator"), params={"idle-minutes": 30})
    assert seen.status_code == 200 and seen.json() == {"active": True}
    assert api.http.get("/v1/staff-sessions/current", headers=headers(me, "translator"),
                        params={"idle-minutes": 30}).json() == {"idle": False}
    someone_else = api.http.get("/v1/staff-sessions/current", headers=headers(me, "translator"),
                                params={"email": other, "idle-minutes": 30})
    assert someone_else.status_code == 403
    for path in ("/v1/handoffs", "/v1/feedback"):  # a translator still reaches nothing else of the portal
        assert api.http.get(path, headers=headers(me, "translator")).status_code == 403, path


def test_audit_and_analytics_windows_reject_invalid_or_oversized_ranges(api, monkeypatch):
    actor = "viewer@example.com"
    monkeypatch.setattr(config, "STAFF_VIEWERS", {actor})
    today = datetime.now(timezone.utc).date()
    params = {"start": today.isoformat(), "end": (today + timedelta(days=93)).isoformat()}
    for path in ("/v1/audit/conversations", "/v1/analytics/usage-rows"):
        too_wide = api.http.get(path, params=params, headers=headers(actor, "viewer"))
        reversed_window = api.http.get(path, params={"start": params["end"], "end": params["start"]},
                                       headers=headers(actor, "viewer"))
        assert too_wide.status_code == 422 and too_wide.json()["code"] == "validation_failed"
        assert reversed_window.status_code == 422 and reversed_window.json()["code"] == "validation_failed"


@pytest.mark.staff_identity_enforced
def test_any_staff_role_clears_only_its_own_login_bucket_and_editors_any(api, monkeypatch):
    """The portal clears the signed-in person's failed-login counter after a password sign-in. Viewers and translators
    sign in too (before API prompt 8 this route needed an editor, so they could not); someone else's bucket stays editor-only."""
    viewer, translator, editor = "v@example.com", "t@example.com", "e@example.com"
    monkeypatch.setattr(config, "STAFF_VIEWERS", {viewer})
    monkeypatch.setattr(config, "STAFF_TRANSLATORS", {translator})
    monkeypatch.setattr(config, "STAFF_EDITORS", {editor})
    for actor, role in ((viewer, "viewer"), (translator, "translator")):
        own = api.http.post("/v1/rate-limit-resets", json={"key": f"login:{actor}"}, headers=headers(actor, role))
        assert own.status_code == 204, actor
        other = api.http.post("/v1/rate-limit-resets", json={"key": f"login:{editor}"}, headers=headers(actor, role))
        assert other.status_code == 403 and other.json()["code"] == "forbidden_role", actor
    assert api.http.post("/v1/rate-limit-resets", json={"key": f"login:{viewer}"},
                         headers=headers(editor)).status_code == 204


def test_rate_bucket_reset_is_login_only_and_does_not_log_the_key(api, monkeypatch, caplog):
    actor = "reset-editor@example.com"
    monkeypatch.setattr(config, "STAFF_EDITORS", {actor})
    forbidden_key = "ip:203.0.113.42"
    denied = api.http.post("/v1/rate-limit-resets", json={"key": forbidden_key}, headers=headers(actor))
    assert denied.status_code == 422 and denied.json()["code"] == "validation_failed"
    assert forbidden_key not in denied.text

    login_key = "login:synthetic@example.com"
    db.take_token(login_key, 1, 0.1)
    caplog.set_level("INFO", logger="eva_api.access")
    accepted = api.http.post("/v1/rate-limit-resets", json={"key": login_key}, headers=headers(actor))
    assert accepted.status_code == 204
    assert login_key not in caplog.text


def test_erasure_over_http_is_idempotent_audited_and_returns_no_erased_values(api, monkeypatch, caplog):
    actor = "dpo-editor@example.com"
    monkeypatch.setattr(config, "STAFF_EDITORS", {actor})
    marker = "ERASURE_SENTINEL_CUSTOMER_VALUE"
    cid = db.create_conversation("Synthetic erasure")
    message_id = db.append_messages(cid, [{"role": "assistant", "content": marker}])
    db.create_ticket(cid, "request", {"summary": marker, "contact_phone": "+30 6900 000099"})
    db.save_rating(cid, -1, marker)
    db.save_feedback(message_id, cid, "Synthetic question", marker, "test-model", -1)

    caplog.set_level("INFO", logger="eva_api.access")
    key = "erase-test-key-0001"
    first = api.http.post("/v1/erasures", json={"ids": [cid]}, headers=headers(actor, key=key))
    replay = api.http.post("/v1/erasures", json={"ids": [cid]}, headers=headers(actor, key=key))
    assert first.status_code == 201 and replay.status_code == 201
    assert first.json() == replay.json()
    assert first.headers.get("Idempotent-Replayed") is None
    assert replay.headers.get("Idempotent-Replayed") == "true"
    assert marker not in first.text and "+30 6900 000099" not in first.text
    assert db.get_conversation(cid) is None
    assert db.load_messages(cid) == [] and db.list_tickets(cid) == []
    erasures = db.list_erasures()
    assert len(erasures) == 1 and erasures[0]["actor"] == actor
    assert str(cid) in erasures[0]["conversation_ids"]
    assert marker not in caplog.text and "+30 6900 000099" not in caplog.text


def test_retention_purge_requires_key_and_emits_data_free_audit(api, monkeypatch, caplog):
    actor = "retention-editor@example.com"
    monkeypatch.setattr(config, "STAFF_EDITORS", {actor})
    cid = db.create_conversation("RETENTION_SENTINEL")
    synth.backdate("conversations", cid, config.RETENTION_DAYS + 1)
    days = config.RETENTION_DAYS

    caplog.set_level("INFO", logger="eva_api.access")
    url = "/v1/retention/purges"
    missing_key = api.http.post(url, json={"days": days}, headers=headers(actor))
    assert missing_key.status_code == 422
    key = "retention-test-key-0001"
    first = api.http.post(url, json={"days": days}, headers=headers(actor, key=key))
    replay = api.http.post(url, json={"days": days}, headers=headers(actor, key=key))
    assert first.status_code == 200 and first.json() == {"purged": 1}
    assert replay.status_code == 200 and replay.json() == first.json()
    assert replay.headers.get("Idempotent-Replayed") == "true"
    assert db.get_conversation(cid) is None

    audit_events = [json.loads(record.getMessage()) for record in caplog.records
                    if record.name == "eva_api.access" and "retention_purge" in record.getMessage()]
    assert audit_events and all(event["audit_action"] == "retention_purge" for event in audit_events)
    assert all(event.get("audit_count") == 1 for event in audit_events if "audit_count" in event)
    assert actor not in caplog.text and "RETENTION_SENTINEL" not in caplog.text


@pytest.mark.staff_identity_enforced
def test_grid_layouts_are_saved_per_person_over_the_api_for_every_staff_role(api, monkeypatch):
    me, other = "translator@example.com", "viewer@example.com"
    monkeypatch.setattr(config, "STAFF_TRANSLATORS", {me})
    monkeypatch.setattr(config, "STAFF_VIEWERS", {other})
    layout = [{"colId": "key", "width": 200, "sort": "asc", "sortIndex": 0}]
    url = "/v1/grid-layouts/translations.lines"
    assert api.http.get(url, headers=headers(me, "translator")).json() == {"layout": None}
    assert api.http.put(url, headers=headers(me, "translator"), json={"layout": layout}).status_code == 204
    assert api.http.get(url, headers=headers(me, "translator")).json() == {"layout": layout}
    assert api.http.get(url, headers=headers(other, "viewer")).json() == {"layout": None}  # someone else's: not shared
    bad = api.http.put(url, headers=headers(me, "translator"), json={"layout": [{"colId": "a", "sort": "sideways"}]})
    assert bad.status_code == 409  # a db ValueError: business rule, message in detail
    assert api.http.delete(url, headers=headers(me, "translator")).status_code == 204
    assert api.http.get(url, headers=headers(me, "translator")).json() == {"layout": None}
