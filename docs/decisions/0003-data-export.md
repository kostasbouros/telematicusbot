# 0003: Admin data export (CSV and Excel)

Date: 2026-12-19
Status: Accepted

## Context
Staff could download only the usage log as CSV and one customer's data as JSON (DSAR). They asked for one place to export
whole datasets (content, statistics, feedback, conversations) as CSV or Excel for a chosen from/to date and time.

## Decision
We will add an **Export** staff page backed by `POST /v1/export-datasets` and `db.export_datasets`.
- Datasets: Content (revisions in the window plus the published snapshot), Statistics (usage_log rows), Feedback (reply
  feedback, chat ratings, privacy requests), Conversations (chats, messages, tickets, tool calls, errors).
- Editors only (permission `audit:write`). The files contain real customer details, as the Inbox and ticket pages do for editors.
  No resume/device hashes, customer ids, argument hashes or raw message JSON are ever selected.
- The window is entered in Athens time, converted to UTC, from inclusive and to exclusive. Timestamps inside files stay UTC.
- At most 100,000 rows per table; over that the whole export is refused (409) and nothing is audited.
- Every export is recorded in the append-only `export_events` table (who, datasets, window, row counts, never rows).
- Excel uses `openpyxl` (MIT, pure Python, mature; the standard library cannot write .xlsx). Approved 2026-12-19.
- Cells starting `=`, `+`, `-`, `@` get a leading apostrophe (spreadsheet formula injection); cells over Excel's 32,767-character
  limit are cut with a marker.

## Status
Accepted.

## Consequences
- A person with `audit:write` can take personal data out of the system; the audit row records who and how much, not what.
- Empty tables export as empty sheets or files (no header row): the backends do not expose column names for empty results.
- Not included: scheduled or emailed exports, aggregates, settings, RBAC tables, the one-customer DSAR export (stays on Audit).
