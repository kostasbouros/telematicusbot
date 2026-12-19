"""Admin data export: rows -> CSV, a zip of CSVs, or an Excel workbook. Pure functions, no data access.

The staff Export page fetches rows through store/ and hands them here. Nothing in this module reads the
database, a file or the network, so it is safe to import anywhere.
"""
import csv
import io
import json
import zipfile
from datetime import timezone
from zoneinfo import ZoneInfo

from openpyxl import Workbook

import guardrails

ATHENS = ZoneInfo("Europe/Athens")
STORED_FORMAT = "%Y-%m-%d %H:%M:%S"  # how every created_at is stored (UTC)
EXCEL_CELL_LIMIT = 32767
TRUNCATED = " …[cut]"
FORMATS = ("csv", "xlsx")
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def window_to_utc(start, end):
    """Naive Athens datetimes -> (from, to) strings in the stored UTC format. `from` is inclusive, `to` exclusive."""
    if start >= end:
        raise ValueError("The start must be before the end.")

    def convert(moment):
        return moment.replace(tzinfo=ATHENS).astimezone(timezone.utc).strftime(STORED_FORMAT)

    return convert(start), convert(end)


def resolve_ticket_tokens(rows):
    """Editors read tickets with the customer's real values back in place of the redaction tokens (as the Inbox does).
    The row's own token_map does it and is then dropped; a missing or unreadable map leaves the stored text as it is."""
    out = []
    for row in rows:
        row = dict(row)
        raw = row.pop("token_map", None)
        try:
            mapping = json.loads(raw) if raw else None
        except ValueError:
            mapping = None
        if isinstance(mapping, dict):
            for field in ("summary", "reason"):
                if isinstance(row.get(field), str):
                    row[field] = guardrails.unmask(row[field], mapping)
        out.append(row)
    return out


TICKET_TABLES = ("Tickets", "Privacy requests")


def finish(tables):
    """The fetched tables, ready to build: ticket text with real values for editors, token maps dropped."""
    return {name: resolve_ticket_tokens(rows) if name in TICKET_TABLES else rows for name, rows in tables.items()}


def _safe(value):
    """A text cell that a spreadsheet could read as a formula gets a leading apostrophe; numbers are left alone."""
    if isinstance(value, str) and value.startswith(_FORMULA_START):
        return "'" + value
    return value


def _cut(value):
    if isinstance(value, str) and len(value) > EXCEL_CELL_LIMIT:
        return value[:EXCEL_CELL_LIMIT - len(TRUNCATED)] + TRUNCATED
    return value


def _headers(rows, columns, name):
    if columns and name in columns:
        return list(columns[name])
    return list(rows[0]) if rows else []


def _csv_bytes(rows, headers):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(headers)
    for row in rows:
        writer.writerow(["" if row.get(h) is None else _safe(row.get(h)) for h in headers])
    return out.getvalue().encode("utf-8-sig")  # BOM: Excel opens Greek text as UTF-8


def _sheet_names(names):
    """Excel sheet names: at most 31 characters, none of []:*?/\\, unique."""
    used, result = set(), []
    for name in names:
        base = "".join("_" if c in "[]:*?/\\" else c for c in name)[:31] or "Sheet"
        candidate, n = base, 1
        while candidate.lower() in used:
            n += 1
            suffix = f"_{n}"
            candidate = base[:31 - len(suffix)] + suffix
        used.add(candidate.lower())
        result.append(candidate)
    return result


def _xlsx_bytes(tables, columns):
    wb = Workbook(write_only=True)
    for sheet_name, (name, rows) in zip(_sheet_names(list(tables)), tables.items()):
        ws = wb.create_sheet(sheet_name)
        headers = _headers(rows, columns, name)
        ws.append(headers)
        for row in rows:
            ws.append([_cut(_safe(row.get(h))) for h in headers])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def build(tables, fmt, start_label, end_label, columns=None):
    """tables = {name: [row dict]}. Returns (file name, mime type, bytes).

    csv: one table = one CSV, several = one zip of CSVs. xlsx: one workbook, one sheet per table.
    `columns` ({name: [header]}) keeps the headers of an empty table."""
    if fmt not in FORMATS:
        raise ValueError(f"Unknown export format: {fmt}")
    stem = f"eva-export-{start_label}_{end_label}"
    if fmt == "xlsx":
        return (f"{stem}.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                _xlsx_bytes(tables, columns))
    if len(tables) == 1:
        name, rows = next(iter(tables.items()))
        return f"{stem}.csv", "text/csv", _csv_bytes(rows, _headers(rows, columns, name))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, rows in tables.items():
            z.writestr(f"{name}.csv", _csv_bytes(rows, _headers(rows, columns, name)))
    return f"{stem}.zip", "application/zip", out.getvalue()
