import csv
import io
import zipfile
from datetime import datetime, timezone

import openpyxl
import pytest

import exporter

TABLES = {
    "Usage": [{"id": 1, "model": "haiku", "cost_usd": 0.5}, {"id": 2, "model": "sonnet", "cost_usd": 1.25}],
    "Ratings": [{"conversation_id": 7, "value": 1, "comment": "ok"}],
}


def _csv_rows(data):
    return list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))


def test_one_table_csv_is_a_plain_csv():
    name, mime, data = exporter.build({"Usage": TABLES["Usage"]}, "csv", "2026-12-01", "2026-12-02")
    assert name == "eva-export-2026-12-01_2026-12-02.csv"
    assert mime == "text/csv"
    assert _csv_rows(data) == [{"id": "1", "model": "haiku", "cost_usd": "0.5"},
                               {"id": "2", "model": "sonnet", "cost_usd": "1.25"}]


def test_several_tables_csv_is_a_zip_with_one_csv_each():
    name, mime, data = exporter.build(TABLES, "csv", "2026-12-01", "2026-12-02")
    assert name == "eva-export-2026-12-01_2026-12-02.zip"
    assert mime == "application/zip"
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert sorted(z.namelist()) == ["Ratings.csv", "Usage.csv"]
        assert _csv_rows(z.read("Ratings.csv")) == [{"conversation_id": "7", "value": "1", "comment": "ok"}]


def test_excel_has_one_sheet_per_table():
    name, mime, data = exporter.build(TABLES, "xlsx", "2026-12-01", "2026-12-02")
    assert name.endswith(".xlsx")
    wb = openpyxl.load_workbook(io.BytesIO(data))
    assert wb.sheetnames == ["Usage", "Ratings"]
    assert [c.value for c in wb["Usage"][1]] == ["id", "model", "cost_usd"]
    assert [c.value for c in wb["Usage"][3]] == [2, "sonnet", 1.25]


@pytest.mark.parametrize("fmt", ["csv", "xlsx"])
@pytest.mark.parametrize("payload", ["=1+1", "+cmd", "-2+3", "@SUM(A1)"])
def test_formula_like_text_is_stored_as_text(fmt, payload):
    _, _, data = exporter.build({"Messages": [{"text": payload}]}, fmt, "a", "b")
    if fmt == "csv":
        cell = _csv_rows(data)[0]["text"]
    else:
        c = openpyxl.load_workbook(io.BytesIO(data))["Messages"]["A2"]
        assert c.data_type == "s"
        cell = c.value
    assert not cell.startswith(("=", "+", "-", "@"))
    assert cell.endswith(payload)


def test_negative_numbers_stay_numbers():
    _, _, data = exporter.build({"T": [{"n": -3}]}, "xlsx", "a", "b")
    assert openpyxl.load_workbook(io.BytesIO(data))["T"]["A2"].value == -3


def test_long_text_is_cut_to_the_excel_cell_limit_with_a_marker():
    _, _, data = exporter.build({"T": [{"t": "x" * 40000}]}, "xlsx", "a", "b")
    value = openpyxl.load_workbook(io.BytesIO(data))["T"]["A2"].value
    assert len(value) <= 32767 and value.endswith(exporter.TRUNCATED)


def test_long_sheet_names_are_cut_to_31_and_stay_unique():
    tables = {"A" * 40: [{"a": 1}], "A" * 41: [{"a": 2}]}
    _, _, data = exporter.build(tables, "xlsx", "a", "b")
    names = openpyxl.load_workbook(io.BytesIO(data)).sheetnames
    assert len(names) == 2 and len(set(names)) == 2 and all(len(n) <= 31 for n in names)


def test_empty_table_keeps_its_headers():
    _, _, data = exporter.build({"T": []}, "csv", "a", "b", columns={"T": ["id", "model"]})
    assert data.decode("utf-8-sig").strip() == "id,model"


def test_unknown_format_is_refused():
    with pytest.raises(ValueError):
        exporter.build(TABLES, "pdf", "a", "b")


def test_athens_window_to_utc_handles_winter_and_summer_time():
    # Athens is UTC+2 in winter and UTC+3 in summer.
    assert exporter.window_to_utc(datetime(2026, 12, 1, 0, 0), datetime(2026, 12, 2, 0, 0)) == \
        ("2026-11-30 22:00:00", "2026-12-01 22:00:00")
    assert exporter.window_to_utc(datetime(2026, 7, 1, 0, 0), datetime(2026, 7, 2, 0, 0)) == \
        ("2026-06-30 21:00:00", "2026-07-01 21:00:00")


def test_window_must_have_from_before_to():
    with pytest.raises(ValueError):
        exporter.window_to_utc(datetime(2026, 12, 2), datetime(2026, 12, 1))


def test_ticket_text_gets_its_real_values_back_and_the_token_map_is_not_exported():
    rows = [{"id": 1, "summary": "call [PHONE_1] about [PLATE_1]", "reason": "r [PHONE_1]",
             "token_map": '{"[PHONE_1]": "+30 691 234 5678", "[PLATE_1]": "IKX-1234"}'}]
    [row] = exporter.resolve_ticket_tokens(rows)
    assert row["summary"] == "call +30 691 234 5678 about IKX-1234"
    assert row["reason"] == "r +30 691 234 5678"
    assert "token_map" not in row


@pytest.mark.parametrize("token_map", [None, "", "not json", "[1]"])
def test_a_ticket_without_a_usable_map_keeps_its_stored_text(token_map):
    [row] = exporter.resolve_ticket_tokens([{"summary": "call [PHONE_1]", "reason": "", "token_map": token_map}])
    assert row["summary"] == "call [PHONE_1]" and "token_map" not in row


def test_finish_resolves_tokens_in_both_ticket_sheets_and_leaves_other_sheets_alone():
    tickets = [{"summary": "[PHONE_1]", "reason": "", "token_map": '{"[PHONE_1]": "6912345678"}'}]
    tables = exporter.finish({"Tickets": tickets, "Privacy requests": tickets, "Usage": [{"id": 1}]})
    assert tables["Tickets"][0]["summary"] == tables["Privacy requests"][0]["summary"] == "6912345678"
    assert tables["Usage"] == [{"id": 1}]
