"""pages/export.py: an editor picks datasets, a window and a format, and gets a file."""
from datetime import datetime, timedelta
from pathlib import Path


from streamlit.testing.v1 import AppTest

import db
from tests.support import raw

PAGE = str(Path(__file__).parent.parent / "pages" / "export.py")


def _open(sign_in, role="editor"):
    sign_in("ana@example.com", role)
    at = AppTest.from_file(PAGE).run(timeout=30)
    assert not at.exception
    return at


def _usage_now(model="haiku"):
    with raw.connect() as conn:
        conn.execute("INSERT INTO usage_log (created_at, provider, model, purpose) VALUES (?, 'anthropic', ?, 'reply')",
                     (raw.ago(minutes=1), model))


def _prepare(at, datasets, fmt="CSV"):
    at.multiselect(key="export_datasets").set_value(datasets)
    at.radio(key="export_format").set_value(fmt)
    next(b for b in at.button if b.label == "Prepare export").click()
    return at.run(timeout=30)


def _texts(at):
    """Every caption, markdown, info and warning line on the page."""
    return [e.value for kind in (at.caption, at.markdown, at.info, at.warning) for e in kind]


def _file(at):
    [d] = at.get("download_button")
    return d


def test_an_editor_sees_the_choices(sign_in):
    at = _open(sign_in)
    assert at.multiselect(key="export_datasets").options == [
        "Content", "Statistics (usage and cost)", "Feedback and ratings", "Conversations and tickets"]
    assert at.radio(key="export_format").options == ["Excel (.xlsx)", "CSV"]
    assert any(b.label == "Prepare export" for b in at.button)


def test_a_viewer_cannot_export(sign_in):
    at = _open(sign_in, "viewer")
    assert at.error and not any(b.label == "Prepare export" for b in at.button)
    assert not at.get("download_button")


def test_nothing_chosen_asks_for_a_dataset(sign_in):
    at = _open(sign_in)
    next(b for b in at.button if b.label == "Prepare export").click()
    at.run(timeout=30)
    assert any("at least one dataset" in w.value for w in at.warning)
    assert not at.get("download_button")


def test_several_datasets_as_csv_are_one_zip_and_excel_is_one_workbook(sign_in):
    at = _prepare(_open(sign_in), ["Statistics (usage and cost)", "Feedback and ratings"])
    assert _file(at).proto.label.endswith(".zip")
    at = _prepare(at, ["Statistics (usage and cost)", "Feedback and ratings"], "Excel (.xlsx)")
    assert _file(at).proto.label.endswith(".xlsx")


def test_one_dataset_as_csv_is_a_csv_file_with_the_rows_in_the_window(sign_in):
    _usage_now("haiku-in-window")
    at = _prepare(_open(sign_in), ["Statistics (usage and cost)"])
    assert not at.exception and not at.error
    label = _file(at).proto.label
    assert label.startswith("Download eva-export-") and label.endswith(".csv")
    assert "Usage: 1 row" in _texts(at)


def test_the_audit_row_names_the_signed_in_person(sign_in):
    _usage_now()
    _prepare(_open(sign_in), ["Statistics (usage and cost)"], "Excel (.xlsx)")
    [event] = db.list_export_events()
    assert (event["actor"], event["format"], event["datasets"]) == ("ana@example.com", "xlsx", "statistics")


def test_a_start_after_the_end_is_an_error_and_exports_nothing(sign_in):
    at = _open(sign_in)
    at.date_input(key="export_from_date").set_value(datetime.now().date() + timedelta(days=2))
    at = _prepare(at, ["Statistics (usage and cost)"])
    assert any("before" in e.value for e in at.error)
    assert db.list_export_events() == []


def test_a_window_that_is_too_big_says_to_narrow_the_dates(sign_in, monkeypatch):
    monkeypatch.setattr(db, "EXPORT_ROW_CAP", 1)
    _usage_now("a")
    _usage_now("b")
    at = _prepare(_open(sign_in), ["Statistics (usage and cost)"])
    assert any("narrow the dates" in e.value for e in at.error)
    assert not at.get("download_button") and db.list_export_events() == []


def test_the_page_says_the_file_holds_real_customer_details_and_times_are_utc(sign_in):
    at = _open(sign_in)
    text = " ".join(_texts(at))
    assert "real" in text and "UTC" in text
