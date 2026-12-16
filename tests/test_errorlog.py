"""Admin > Errors: the error log table, the logging handler that fills it, its routes and the page's rights.
Only critical and functional failures are recorded; never text. Synthetic data only."""
import logging
from datetime import datetime, timedelta, timezone

import pytest

import config
import db
import errorlog
import store
from tests.differential.harness import ADMIN_TOKEN, CHAT_TOKEN, ApiSession

DAY = datetime.now(timezone.utc).date()
TODAY = (DAY - timedelta(days=1)).isoformat()  # the API caps a window at 93 days
WIDE = (TODAY, (DAY + timedelta(days=1)).isoformat())


@pytest.fixture(autouse=True)
def fresh_handler(monkeypatch):
    """Rows are written inline (no thread), the throttle starts empty, and the handler is removed afterwards."""
    monkeypatch.setattr(errorlog, "_spawn", lambda target, *args: target(*args))
    errorlog._recent.clear()
    errorlog._window.clear()
    for h in [h for h in logging.getLogger().handlers if isinstance(h, errorlog.ErrorHandler)]:
        logging.getLogger().removeHandler(h)  # the API fixture installs its own ("api"); these tests choose theirs
    yield
    for h in [h for h in logging.getLogger().handlers if isinstance(h, errorlog.ErrorHandler)]:
        logging.getLogger().removeHandler(h)


@pytest.fixture
def log():
    errorlog.install("chat")
    return logging.getLogger("test.errorlog")


def rows(**filters):
    return db.list_errors(*WIDE, **filters)


# --- the table --------------------------------------------------------------------------------------------------------
def test_an_error_is_recorded_and_listed_newest_first():
    first = db.record_error("functional", "mail", "handoff_mail_failed", "SMTPException")
    second = db.record_error("critical", "api", "api_unhandled", None, conversation_id=7, request_id="req-1")
    listed = rows()
    assert [r["id"] for r in listed] == [second, first]
    assert listed[0]["severity"] == "critical" and listed[0]["conversation_id"] == 7 and listed[0]["acknowledged_at"] is None


def test_only_the_two_severities_and_known_sources_are_accepted():
    with pytest.raises(db.IntegrityError):
        db.record_error("info", "api", "x")
    with pytest.raises(db.IntegrityError):
        db.record_error("critical", "somewhere", "x")


def test_filters_narrow_the_list():
    db.record_error("critical", "api", "a")
    db.record_error("functional", "mail", "b")
    assert [r["code"] for r in rows(severity="critical")] == ["a"]
    assert [r["code"] for r in rows(source="mail")] == ["b"]
    assert len(rows(status="open")) == 2 and rows(status="acknowledged") == []


def test_acknowledging_is_final_and_recorded_with_the_actor():
    error_id = db.record_error("functional", "tool", "tool_failed")
    assert db.acknowledge_error(error_id, "ed@example.test", "restarted the tool") is True
    assert db.acknowledge_error(error_id, "other@example.test", "again") is False
    row = rows(status="acknowledged")[0]
    assert (row["acknowledged_by"], row["ack_note"]) == ("ed@example.test", "restarted the tool")
    assert rows(status="open") == []
    with pytest.raises(ValueError):
        db.acknowledge_error(999999, "ed@example.test")


@pytest.mark.usefixtures("on_sqlite")
def test_error_rows_cannot_be_edited(tmp_path):
    error_id = db.record_error("critical", "api", "a")
    db.acknowledge_error(error_id, "ed@example.test")
    with db.connect(write=True) as conn:
        with pytest.raises(db.IntegrityError):
            conn.execute("UPDATE error_events SET code = 'b' WHERE id = ?", (error_id,))
    with db.connect(write=True) as conn:
        with pytest.raises(db.IntegrityError):
            conn.execute("UPDATE error_acks SET note = 'b' WHERE error_id = ?", (error_id,))


def test_the_retention_purge_removes_old_errors_and_their_acknowledgements():
    old = db.record_error("functional", "tool", "old")
    db.acknowledge_error(old, "ed@example.test")
    with db.connect(write=True) as conn:  # the tests' own backdating: the append-only trigger guards UPDATE, so insert a row dated back
        conn.execute("INSERT INTO error_events (created_at, severity, source, code) VALUES ('2000-01-01 00:00:00.000', "
                     "'critical', 'api', 'ancient')")
    db.record_error("functional", "tool", "recent")
    db.purge_older_than(90)
    assert {r["code"] for r in rows()} == {"old", "recent"}  # the first is 'now'; only the dated-back row is past retention
    assert "ancient" not in {r["code"] for r in rows()}


# --- the handler ------------------------------------------------------------------------------------------------------
def test_info_and_warning_are_never_stored(log):
    log.info("started")
    log.warning("budget alert", extra={"error_code": "budget"})
    assert rows() == []


def test_an_error_becomes_a_functional_row_and_a_critical_one_stays_critical(log):
    log.error("x", extra={"error_code": "tool_failed", "source": "tool", "error_class": "KeyError"})
    log.critical("y", extra={"error_code": "api_unhandled", "source": "api"})
    by_code = {r["code"]: r for r in rows()}
    assert by_code["tool_failed"]["severity"] == "functional" and by_code["tool_failed"]["error_class"] == "KeyError"
    assert by_code["api_unhandled"]["severity"] == "critical" and by_code["api_unhandled"]["source"] == "api"


def test_no_message_text_exception_text_or_traceback_is_stored(log):
    secret = "customer phone +30 690 000 0000"
    try:
        raise ValueError(secret)
    except ValueError:
        log.exception("failed for %s", secret, extra={"error_code": "tool_failed", "source": "tool"})
    dump = repr(rows())
    assert secret not in dump and "failed for" not in dump and "Traceback" not in dump
    assert rows()[0]["error_class"] == "ValueError"


def test_unknown_or_malformed_fields_fall_back_to_safe_values(log):
    log.error("x", extra={"error_code": "has spaces; DROP TABLE", "source": "nowhere", "error_class": "bad class!",
                          "conversation_id": "7"})
    row = rows()[0]
    assert (row["code"], row["source"], row["error_class"], row["conversation_id"]) == ("logged_error", "chat", None, None)


def test_the_same_failure_is_stored_once_a_minute(log):
    for _ in range(5):
        log.error("x", extra={"error_code": "tool_failed", "source": "tool"})
    assert len(rows()) == 1
    log.error("x", extra={"error_code": "reply_failed", "source": "model"})
    assert len(rows()) == 2


def test_a_flood_of_different_failures_is_capped(log):
    for n in range(errorlog.MAX_PER_MINUTE + 10):
        log.error("x", extra={"error_code": f"code_{n}", "source": "tool"})
    assert len(rows()) == errorlog.MAX_PER_MINUTE


def test_the_store_and_http_loggers_never_feed_the_log(log):
    logging.getLogger("store.client").error("data API unreachable")
    logging.getLogger("httpx").error("x")
    assert rows() == []


def test_a_failed_write_is_dropped_and_never_raises(log, monkeypatch):
    def boom(**fields):
        raise db.OperationalError("down")
    monkeypatch.setattr(store, "record_error", boom)
    log.error("x", extra={"error_code": "tool_failed", "source": "tool"})  # must not raise
    assert rows() == []


def test_errors_logged_while_writing_are_not_recorded(log, monkeypatch):
    def noisy(**fields):
        logging.getLogger("driver").error("while writing")
    monkeypatch.setattr(store, "record_error", noisy)
    log.error("x", extra={"error_code": "tool_failed", "source": "tool"})
    assert rows() == []


def test_the_api_writes_to_its_own_database_through_its_own_writer():
    from eva_api import app as api_app
    errorlog.install("api", api_app._write_error)
    handler = next(h for h in logging.getLogger().handlers if isinstance(h, errorlog.ErrorHandler))
    assert handler.writer is api_app._write_error and handler.default_source == "api"


def test_install_adds_one_handler_however_often_it_runs():
    for _ in range(3):
        errorlog.install("chat")
    assert sum(isinstance(h, errorlog.ErrorHandler) for h in logging.getLogger().handlers) == 1


# --- the routes -------------------------------------------------------------------------------------------------------
@pytest.fixture
def api(monkeypatch):
    session = ApiSession(monkeypatch)
    session.start()
    session.sign_in_staff_per_call()
    yield session
    session.stop()


def staff(actor="ed@example.test", role="editor"):
    return {"Authorization": f"Bearer {ADMIN_TOKEN}", "X-Eva-Actor": actor, "X-Eva-Role": role}


def test_a_chat_token_can_record_but_not_read_or_acknowledge(api):
    chat = {"Authorization": f"Bearer {CHAT_TOKEN}"}
    body = {"severity": "functional", "source": "chat", "code": "customer_turn_failed", "error_class": "KeyError"}
    assert api.http.post("/v1/error-events", json=body, headers=chat).status_code == 201
    assert api.http.get("/v1/error-events", params={"start": TODAY, "end": WIDE[1]}, headers=chat).status_code in (401, 403)
    assert api.http.post("/v1/error-events/1/acknowledgement", json={}, headers=chat).status_code in (401, 403)


def test_the_api_refuses_text_in_a_record(api):
    chat = {"Authorization": f"Bearer {CHAT_TOKEN}"}
    bad = {"severity": "functional", "source": "chat", "code": "free text with spaces"}
    assert api.http.post("/v1/error-events", json=bad, headers=chat).status_code == 422
    assert api.http.post("/v1/error-events", json={**bad, "code": "ok", "message": "text"}, headers=chat).status_code == 422
    assert api.http.post("/v1/error-events", json={"severity": "info", "source": "chat", "code": "ok"}, headers=chat).status_code == 422


def test_a_viewer_reads_and_only_an_editor_acknowledges(api, monkeypatch):
    monkeypatch.setattr(config, "STAFF_VIEWERS", {"view@example.test"})
    monkeypatch.setattr(config, "STAFF_EDITORS", {"ed@example.test"})
    error_id = db.record_error("critical", "api", "api_unhandled")
    window = {"start": TODAY, "end": WIDE[1]}
    viewer = api.http.get("/v1/error-events", params=window, headers=staff("view@example.test", "viewer"))
    assert viewer.status_code == 200 and viewer.json()["items"][0]["id"] == error_id
    assert api.http.post(f"/v1/error-events/{error_id}/acknowledgement", json={"note": "n"},
                         headers=staff("view@example.test", "viewer")).status_code == 403
    done = api.http.post(f"/v1/error-events/{error_id}/acknowledgement", json={"note": "fixed"}, headers=staff())
    assert done.json() == {"acknowledged": True}
    assert api.http.get("/v1/error-events", params={**window, "status": "open"}, headers=staff()).json()["items"] == []


def test_the_store_round_trip_over_http(api, monkeypatch):
    monkeypatch.setattr(config, "STAFF_EDITORS", {"ed@example.test"})
    error_id = store.record_error("functional", "mail", "handoff_mail_failed", "SMTPException")
    assert store.list_errors(*WIDE)[0]["id"] == error_id
    assert store.acknowledge_error(error_id, "ed@example.test", "checked the relay") is True
    assert store.list_errors(*WIDE, status="acknowledged")[0]["ack_note"] == "checked the relay"


# --- the 24-hour card: real times, whichever backend wrote them ---------------------------------------------

def test_recent_count_compares_times_in_both_stored_formats():
    from datetime import datetime, timedelta, timezone
    import staff_errors
    now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    rows = [{"created_at": "2026-12-16 11:00:00.000"},         # SQLite, 1 h ago
            {"created_at": "2026-12-15T13:00:00.000+00:00"},   # PostgreSQL, 23 h ago
            {"created_at": "2026-12-15T11:59:59+00:00"},       # 24 h and 1 s ago
            {"created_at": "2026-12-15 11:00:00.000"}]         # 25 h ago, same day as the cutoff
    assert staff_errors.recent_count(rows, now) == 2
    assert staff_errors.recent_count(rows, now, hours=2) == 1
    assert staff_errors._utc("2026-12-16T14:00:00+02:00") == now


def test_period_options_do_not_claim_24_hours():
    import staff_errors
    assert "Last 24 hours" not in staff_errors._PERIODS and staff_errors._PERIODS["Today (UTC)"] == 1
