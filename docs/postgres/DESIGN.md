# MatiX on PostgreSQL: target design (prompt 1)

Status: **approved by the owner, 2026-12-11** (O1 yes, O2 later, O3 yes: appendix B). Branch
`postgres/0-inventory`. No code changed. Inputs:
`postgres/DESIGN_BRIEF.md`, `postgres/PROMPTS.md`, `docs/postgres/INVENTORY.md` (the facts; section numbers below
like "inventory 5.13" point there). Companion file: `docs/postgres/schema.sql` (the full DDL).

`schema.sql` was applied to a throw-away `postgres:16` (16.16) container on 2026-12-11 and probed. Results are quoted
where they decided something. The container was removed afterwards and no repository data was used.

Owner decisions this design builds on: D1 both backends during the migration; D2 `timestamptz` in UTC with today's
strings; D3 Docker for development and tests, Cloud SQL when published, chosen by configuration only; D4
`psycopg[binary,pool]` 3.x; D5 cut-over under 5 minutes; D6 erasure without `secure_delete`, accepted; D7 the
`dbcore/` and ETL exceptions. Two contract changes were approved in this session (appendix A). Three points still
need a yes (appendix B).

Every section follows the same pattern: **Choice**, **Why**, **Rejected**.

---

## 1. Backend architecture

### 1.1 Package layout

```
db.py                 the only public database API (names, arguments, return shapes unchanged)
dbcore/
  __init__.py         backend(), connect(write), Conn, pick(), in_list(), limit(), retrying, advisory keys
  errors.py           DBError, IntegrityError, OperationalError (re-exported as db.DBError, ...)
  sql.py              placeholder translator (cached)
  sqlite_backend.py   today's connect() logic, moved unchanged; backup/verify/checkpoint/integrity hooks
  pg_backend.py       psycopg pool, session settings, row factory, error mapping
  pg_migrations.py    PG_MIGRATIONS list + runner (section 5)
tools/sqlite_to_pg.py the one-off ETL (prompt 8; approved exception D7)
```

CLAUDE.md changes in prompt 3, when `dbcore/` is created: SQL lives in `db.py` **and `dbcore/`**; `sqlite3` and
`psycopg` may be imported only there and in `tools/sqlite_to_pg.py`; db error classes are `db.DBError`,
`db.IntegrityError` and `db.OperationalError`.

**Why:** the CLAUDE.md rule "SQL only in db.py" stays true in spirit. Callers see one API, and the dialect knowledge
sits in one small package.
**Rejected:** SQLAlchemy Core or an ORM. It is a new dependency (D4 says no), it hides the exact SQL that the golden
tests freeze, and it brings its own pooling and typing semantics. Also rejected: two copies of db.py (one per
dialect), because they drift.

### 1.2 The Backend protocol

```python
class Backend(Protocol):
    name: str                                  # "sqlite" | "postgres"
    def connect(self, write: bool) -> ContextManager[Conn]: ...
    def schema_version(self) -> int: ...       # logical version (section 5.4)
    def migrate(self) -> None: ...             # init_db's work for this backend
    def backup_to(self, target) -> None: ...   # ops hooks; Postgres versions come in prompt 7
    def verify_backup(self, target) -> tuple[str, dict]: ...
    def checkpoint(self) -> bool: ...          # SQLite: wal_checkpoint(TRUNCATE); Postgres: no-op, True
    def close(self) -> None: ...               # closes the pool (tests, shutdown)
```

`Conn` is a thin wrapper that both backends return. Inside db.py only these members exist:
- `conn.execute(sql, params=())` returns a cursor with `fetchone()`, `fetchall()`, iteration and `rowcount`.
- `conn.executemany(sql, seq)`.
- `conn.insert_returning_id(sql, params)`: SQLite reads `lastrowid`; Postgres appends ` RETURNING id` and reads it.
  This is the only exception to "no SQL concatenation". The suffix is a constant, never a value.
- `conn.savepoint()`: a context manager, used by the `create_ticket` ref retry. On SQLite `SAVEPOINT` works inside
  `BEGIN IMMEDIATE`.
- `conn.lock(key)`: Postgres `pg_advisory_xact_lock(EVA, key)`; SQLite does nothing, because BEGIN IMMEDIATE already
  serialises.
- Row locks are ordinary statements in db.py: the `SELECT` with ` FOR UPDATE` on Postgres and without it on SQLite,
  chosen by `pick()` (1.6). SQLite has no row locks and does not need them.
- `conn.dialect` (`"sqlite"` | `"postgres"`).

`Conn.execute` translates every engine exception into the `db.*` classes (section 9), so code in db.py never sees
`sqlite3.*` or `psycopg.*` errors.

Rows: SQLite keeps `sqlite3.Row`. Postgres uses a row factory (1.6) that returns a `Row` supporting `r[0]`,
`r["name"]`, `keys()` and `dict(r)`, which is everything db.py uses today.

### 1.3 Selection by `DATABASE_URL`

- `config.DATABASE_URL = _env("DATABASE_URL", "")`. Empty means SQLite at `config.DB_PATH`, exactly as today.
  Otherwise it is a libpq URL (`postgresql://eva_app@host/eva?sslmode=verify-full&...`). Without a password in it,
  libpq reads `PGPASSWORD` or a passfile.
- `dbcore.backend()` reads `config.DATABASE_URL` **at call time** (CLAUDE.md: config.X at call time) and caches one
  backend object per key: `("sqlite", DB_PATH)` or `("postgres", sha256(url))`. The cache key holds a hash, never the
  URL, so the password never sits in a dict that might be logged.
- D3: nothing branches on where Postgres runs. Docker and Cloud SQL differ only in URL and TLS settings.

**Rejected:** a separate `DB_BACKEND=postgres` switch next to the URL. That is two settings that can disagree.

### 1.4 config and app_settings changes

| setting | kind | lock | default | help text (registry) |
|---|---|---|---|---|
| `DATABASE_URL` | secret | RESTART | `""` | Empty = SQLite at DB_PATH. A PostgreSQL URL for the app role (eva_app). |
| `DATABASE_MIGRATOR_URL` | secret | RESTART | `""` | Used only to apply schema migrations (eva_migrator). Empty = the app only checks the version. |
| `DB_POOL_MAX` | int | RESTART | `10` | Most PostgreSQL connections this process opens (section 6.1). |
| `DB_STATEMENT_TIMEOUT_MS` | int | RESTART | `15000` | Longest single query before PostgreSQL cancels it. |
| `DB_LOCK_TIMEOUT_MS` | int | RESTART | `3000` | Longest wait for a row or advisory lock. |
| `DB_SSLMODE` | text | RESTART | `""` | Empty = from the URL. Non-local and production connections: verify-full (prompt 7 enforces it). |
| `DB_SSLROOTCERT` | text | RESTART | `""` | Path of the server CA file (Cloud SQL server CA); required for non-local and production connections. |
| `DB_PATH` | text | RESTART | as today | Help text gains "(SQLite only; ignored when DATABASE_URL is set)". |

All of these are locked (the CLAUDE.md rule for settings that touch the guard rails). Secrets are shown only as
`app_settings.display` shows secrets today.

`app_settings.refresh()` changes in two lines:
- `except sqlite3.OperationalError` becomes `except db.OperationalError` (section 9).
- `key = (config.DB_PATH, version)` becomes `key = (dbcore.backend_id(), version)`, where `backend_id()` is the hashed
  cache key from 1.3.

### 1.5 Evals stay on SQLite

`evals/run_evals.py` `_db()` and `_workdb()` repoint `config.DB_PATH` at temporary files. With `DATABASE_URL` set,
that swap would be ignored and eval conversations would land in the production database. Both helpers must also set
`config.DATABASE_URL = ""` for the duration and restore it afterwards. `EVAL_DB_PATH` stays a SQLite file.
`evals/lesson_ab.py` reads the app database and keeps following `DATABASE_URL`. A test asserts that `_workdb()`
selects the sqlite backend while `DATABASE_URL` is set. This is risk R8.

### 1.6 Placeholders, dialect forks and type boundary

**Placeholders.** Shared SQL keeps SQLite's `?` and `:name`. `dbcore/sql.py` tokenises once per distinct SQL string
(cached with `functools.lru_cache`). It skips `'...'` literals, `"..."` identifiers and `--` comments. Outside those,
it rewrites `?` to `%s`, `:name` to `%(name)s` (only where `:` is followed by an identifier start and is not `::`),
and `%` to `%%`. The SQLite backend uses the text unchanged.
**Rejected:** rewriting db.py to `%s`, which SQLite does not accept; and sqlite3's `paramstyle`, which is fixed and
cannot be changed.

**Where the SQL must differ**, in order of preference:
1. Compute the value in Python and pass it as a parameter. This applies to every `datetime('now', ...)`,
   `datetime(?, '+N days')`, `date(?, '+1 day')` and `strftime(...)` used as a value. Use `_utcnow()` (seconds) or a
   new `_utcnow_ms()`, and Python `timedelta` arithmetic on the same strings.
2. Standard SQL that both engines accept. The SQLite floor is **3.39**, checked at the first connect:
   - `TRUE`/`FALSE`;
   - `NULLS FIRST/LAST` (3.30);
   - `IS DISTINCT FROM` (3.39), replacing `IS NOT`;
   - `ON CONFLICT ... DO UPDATE` (3.24), replacing `INSERT OR REPLACE`;
   - `CAST(? AS INTEGER)` for the untyped parameter in `_publish`;
   - `SUM(CASE WHEN value = 1 THEN 1 ELSE 0 END)`, replacing `SUM(value = 1)`;
   - a correct `GROUP BY` in `list_feedback`.
3. `pick(conn, sqlite="...", postgres="...")`: two complete literal strings, so nothing is built by concatenation.
   Needed in:

| function(s) | SQLite text | Postgres text |
|---|---|---|
| `list_conversations`, `remember_device`, `export_conversations`, `erase_conversations` + `_ERASE_COUNTS`, `lessons_by_ids`, `move_revision`, `content_by_revision_ids`, `current_reviews` | `x IN (SELECT value FROM json_each(?))` | `x = ANY(?)` |
| `usage_by_model`, `usage_by_day`, `usage_rows`, `admin_conversations`, `thinking_billing_stats`, `usage_breakdown` | `date(created_at)` | `created_at::date` (session TimeZone is UTC) |
| `admin_conversations`, `open_handoffs` | `GROUP_CONCAT(x)` | `string_agg(x, ',')` |
| `ui_languages` | `ORDER BY rowid` | `ORDER BY seq` |
| `conversation_facts` | `json_type(content_json) = 'text'` | `json_typeof(content_json::json) = 'string'` |
| `approve_revision`, `approve_lesson`, `pickup`, `staff_reply`, `handback`, `create_ticket`, `take_token`, `add_revision`, `erase_conversations` | the plain `SELECT` | the same `SELECT` + ` FOR UPDATE` (section 7) |

`in_list(conn, values)` builds the parameter: JSON text on SQLite, a Python list on Postgres (psycopg sends an
array). `limit(conn, n)` returns `n` on SQLite, and `None` for `n < 0` on Postgres (`LIMIT NULL` means no limit). This
fixes inventory 3b `list_tickets` (`LIMIT -1`).

**Type boundary (D2).** The Postgres row factory converts every value by its result column type, so db.py and the
golden files see what SQLite returns today:

| PostgreSQL result type | returned to Python as | rule |
|---|---|---|
| `timestamptz` with typmod 0 | `'YYYY-MM-DD HH:MM:SS'` | UTC |
| `timestamptz` with typmod 3 | `'YYYY-MM-DD HH:MM:SS.fff'` | UTC, always 3 digits, like `strftime('%f')` |
| `timestamptz` with **no typmod** | raises `db.DBError("timestamp without precision: <column>")` | fail loud, in tests and production alike |
| `date` | `'YYYY-MM-DD'` | `isoformat()` |
| `boolean` | `1` / `0` (int) | covers the 7 flag columns **and** `EXISTS(...)`, `(x > 0)`, `x IS NOT NULL` used as columns |
| `numeric` | `float` | `AVG(integer)` returns numeric |
| everything else | as psycopg loads it | |

The row factory reads the type from `cursor.pgresult.ftype(i)` and the typmod from `cursor.pgresult.fmod(i)`. Both
are always available in psycopg 3, whichever version it is.

Verified in the container: `MAX(created_at)` loses the typmod (`timestamp with time zone`), and
`MAX(created_at)::timestamptz(3)` keeps it. Every aggregate or expression that returns a timestamp therefore needs an
explicit cast in its Postgres text, through `pick()`. The cast cannot go in shared SQL, because a `CAST` in SQLite
changes the value's affinity. The known cases are `last_success_by_provider` (`MAX`) and `open_handoffs`
(`MIN(t.created_at)`). The strict raise makes the suite find any others the contract tests reach.

Other boundary rules:
- **Inputs.** Python passes timestamps as the same strings it passes today. psycopg sends `str` with the *unknown*
  type, so the server parses it as `timestamptz` in the session time zone (UTC). Prompt 4 adds a test that a
  `'YYYY-MM-DD HH:MM:SS'` parameter round-trips unchanged, and another for `'YYYY-MM-DD'` compared with a timestamp.
- **Booleans written.** Shared SQL passes Python `bool` (`bool(include_archived)`, not `int(...)`); SQLite stores
  `True` as 1. Conditions use `active = TRUE` or `enabled OR NOT ?`, never `= 1`. Postgres refuses
  `boolean = integer`, so the suite finds every one.
- **Empty sums.** SQLite's `COALESCE(SUM(real), 0)` returns int `0` on no rows, and the golden `spend_between.json`
  freezes that. The fix is in db.py, the same on both backends: `return value or 0`. This turns `0.0` into `0` and
  leaves every other float unchanged. It applies to `spend_between`, `conversation_spend`, `score_spend_since`, and
  the spend columns of `admin_conversations` and `message_timeline`.
- **Integer sums.** Metric columns stay `integer`, never `bigint`: `SUM(integer)` is `bigint` (Python int), while
  `SUM(bigint)` would be `numeric`, which becomes a float. No query sums ids.

### 1.7 Tests choose a backend with `EVA_TEST_BACKEND`

- `EVA_TEST_BACKEND=sqlite` (the default) means today's `fresh_db` runs unchanged.
- `EVA_TEST_BACKEND=postgres` needs `DATABASE_URL_TEST`, a superuser URL for a test server (the Docker container from
  inventory 8). The session fixture then does five things:
  1. Creates the roles `eva_migrator`, `eva_app` and `eva_ro` if they are missing, with random passwords kept in
     memory only.
  2. Creates `eva_template` (`LC_COLLATE 'C'`, `TEMPLATE template0`) and migrates it as `eva_migrator`.
  3. For each test, `fresh_db` creates `eva_t_<n>` with `CREATE DATABASE eva_t_<n> TEMPLATE eva_template`.
  4. It sets `config.DATABASE_URL` to that database **as `eva_app`**, so every test also exercises the grants, then
     runs the same first-run seeding as today.
  5. After the test, `dbcore.close_all()` closes the pools and the database is dropped with
     `DROP DATABASE ... WITH (FORCE)`.
- An `owner_conn` fixture (`eva_migrator`) exists for trigger probes, raw backdating in tests, and `synth.py`'s one
  marked raw UPDATE of `verified_customer_id`. Those are the statements the grants refuse to `eva_app` (section 4.3).

**Rejected:** `TRUNCATE ... RESTART IDENTITY` between tests. It is faster, but it skips the per-test isolation that
the parallel concurrency tests need, and it is easy to forget a table. Also rejected: running tests as the owner,
which would hide grant bugs until production.

---

## 2. Target DDL

The full text is in `docs/postgres/schema.sql` (parts 0 to 6). Applied in the container: **29 tables** (28 plus
`schema_migrations`), **25 triggers**, all FKs and CHECKs, in one transaction as `eva_migrator`.

### 2.1 Schema and ownership
- All objects live in schema `eva`, owned by `eva_migrator`. Each role has `search_path = eva` (`ALTER ROLE ... IN
  DATABASE`), and the pool sets it again in the connection options.
- `CREATE` on `public` is revoked.

**Why:** grants apply to one schema, so nothing lands in `public` by accident.
**Rejected:** `public`. It works, but it has a PUBLIC history and other tools write there.

### 2.2 Keys
- `bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY` on the 19 former AUTOINCREMENT tables.
- `ui_languages.seq` is also identity (2.6).
- The text, composite and single-row keys are as in the inventory (`health_check.id integer CHECK (id = 1)`).
- **ALWAYS, not BY DEFAULT:** no app path inserts an explicit id, so a stray explicit id is a bug and should fail. The
  ETL inserts with `OVERRIDING SYSTEM VALUE` and then calls `setval(pg_get_serial_sequence(t, 'id'), max(id))` per
  table (prompt 8).
- Identity values are never reused (like AUTOINCREMENT), but **can have gaps**: a rolled-back insert burns a value.
  Nothing in MatiX assumes gapless ids (inventory 5.17). The golden files assume fresh-database ids, which still holds
  as long as no insert fails in a contract case.
- **Rejected:** `serial` (legacy, separate sequence ownership) and UUIDs (ids are shown to staff and frozen in
  conversations as integers).

### 2.3 Timestamps (D2)

| SQLite storage | Postgres type | columns |
|---|---|---|
| `datetime('now')` / `_utcnow()`, `'YYYY-MM-DD HH:MM:SS'` | `timestamptz(0)`, default `eva_now_s()` | every `created_at` not listed below; `ended_at`, `deleted_at`, `grounding_reviewed_at`, `verified_at`, `review_due`, `expires_at` (revisions and lessons), `approved_at`, `activated_at`, `retired_at`, `reviewed_at`, `updated_at` (settings), `last_seen` |
| `strftime('%Y-%m-%d %H:%M:%f','now')`, ms | `timestamptz(3)`, default `eva_now_ms()` | `budget_alerts`, `conversation_scores`, `erasure_log`, `reviews`, `tool_audit`, `usage_log` `created_at`; `health_check.checked_at` |
| ISO string with offset written by app.py | **`text`** | `conversations.disclosure_shown_at` |
| REAL epoch | `double precision` | `rate_buckets.updated_at` |
| week label | `text` | `reviews.week` |

Notes:
- The ms list is read from the built schema (inventory 2, per table). The inventory's summary line lists
  `eval_runs` instead of `erasure_log`, `reviews` and `tool_audit`; the per-table data is right.
- `eva_now_s()` is `date_trunc('second', statement_timestamp())`, and `eva_now_ms()` truncates to milliseconds.
  SQLite truncates, while an assignment cast to `timestamptz(0)` **rounds**, which can put a value up to 0.5 s in the
  future. `now()` is fixed for the whole transaction, while SQLite's `'now'` is per statement.
- `disclosure_shown_at` stays text. app.py writes `datetime.isoformat(timespec="seconds")`
  (`2026-12-06T10:00:00+00:00`) and `tests/test_handoff.py:46` asserts that exact string. Nothing compares it in SQL.
  It is audit evidence, kept as written.
- `review_due` and `expires_at` follow contract change C2 (appendix A).

**Rejected:** `timestamp` without time zone (D2 says timestamptz; the session time zone is pinned anyway). Also
rejected: keeping every timestamp as text. Text sorts correctly only while every writer uses one format, and two
formats already coexist.

### 2.4 Other types
- **boolean** for `content_categories.active`, `content_items.active`, `lessons.active`, `messages.hidden`,
  `messages.fallback` (nullable), `ui_languages.enabled` and `usage_log.estimated`. They read back as 0/1 (1.6).
- **double precision** for every REAL (`cost_usd`, `spend_usd`, `cap_usd`, `tokens`). It is IEEE like SQLite, so
  sums match bit for bit when added in the same order.
  **Rejected:** `numeric`. It is exact but returns Decimal and changes every cost value the golden files freeze.
  Money here is an estimate, not a ledger.
- **text** for every JSON column, including `content_json`. No query filters or indexes inside JSON. The one read in
  SQL is `json_typeof(content_json::json)` in `conversation_facts`, where `json` (not `jsonb`) parses without
  rewriting. CLAUDE.md requires stored history to equal what was sent, byte for byte (replayed thinking blocks).
  **Rejected:** `jsonb` "where queried". Nothing qualifies, and jsonb reorders keys and drops duplicates, which would
  break that rule.
- **integer** for counts, tokens, positions and values; **bigint** for ids and FK columns.

### 2.5 Constraints and foreign keys
- Every CHECK, NOT NULL, DEFAULT and UNIQUE from the inventory is reproduced, including the cross-column CHECK on
  `reviews` and `CHECK (status IN ('partial'))` on `messages`.
- ON DELETE is exactly as in SQLite:
  - **CASCADE** from conversations to messages, handoff_tickets, ratings and feedback, and from messages to feedback;
  - **SET NULL** to usage_log, tool_audit, takeover_events, reviews, conversation_scores and
    lessons.source_conversation_id;
  - **RESTRICT** inside content;
  - **NO ACTION** for `conversations.publication_id`, `lessons.promoted_revision_id`, `reviews.linked_*`,
    `reviews.supersedes` and `ui_translations.*`.
- `usage_log.message_id` has no FK, on purpose.

Verified as `eva_app`: deleting a conversation cascaded into 4 child tables, and set the FK to NULL in usage_log,
takeover_events, reviews and conversation_scores. The column-specific append-only triggers did not fire, because the
FK action updates only `conversation_id`. `eva_app` holds no UPDATE or DELETE on those child tables, and still the
actions ran: referential actions run with the table owner's rights.

### 2.6 Indexes
- All 17 named SQLite indexes, with the same names, columns and partial predicates. All 10 automatic ones become PK
  or UNIQUE constraints.
- **Changed:** `content_categories` unique `name COLLATE NOCASE` becomes the expression index
  `content_categories_name_key` (2.7, contract change C1).
- **Changed:** `idx_reviews_supersedes` becomes `UNIQUE ... WHERE supersedes IS NOT NULL` (section 7, row 19).
- **New, justified by real queries:**
  - `idx_tickets_conversation (conversation_id)`: `list_tickets`, `open_handoffs`, `export_conversations`, and the
    cascade on erase and purge. The partial idempotency index cannot serve rows without a key, and Postgres does not
    index referencing columns.
  - `idx_feedback_conversation (conversation_id)`: the cascade and `export_conversations`. The `message_id` UNIQUE
    already serves the cascade from messages.
- **Not added, with reasons:**
  - `lessons.source_conversation_id`: tens of rows.
  - `content_items.category_id` and `content_publication_items.revision_id`: hundreds of rows, never on a customer
    path.
  - `messages(created_at)` (for `reply_sources`): **added in migration 29** (prompt 9, docs/postgres/PERF.md).
    `usage_log(conversation_id, created_at)`: **not added**: none of the captured statements filters on both columns (PERF.md), so no plan calls for it.
- `ui_languages.seq` (identity, UNIQUE) replaces SQLite's hidden `rowid` for "the order they were added". The ETL
  fills it in rowid order. **Rejected:** `ORDER BY created_at, code`, because the seeded languages share one second.

### 2.7 Case-insensitive category names (contract change C1)
- **Postgres:** a unique index on `replace(lower(name COLLATE "und-x-icu"), 'ς', 'σ')`.
- **Both backends:** db.py checks the same key in Python, `name.lower().replace('ς', 'σ')`, inside the write
  transaction, for the existing friendly `ValueError(DUPLICATE_CATEGORY)`. SQLite keeps its NOCASE index, and the
  Python check adds the Greek case. On Postgres the index is the race-proof backstop.
- `lower()` comes before `replace()` because ICU lowercases a word-final capital Σ to ς; ς is folded after lowering.
- Verified in the container: `'Ώρες λειτουργίας'` and `'ΏΡΕΣ ΛΕΙΤΟΥΡΓΊΑΣ'` clash (key `ώρεσ λειτουργίασ`), and
  `HOURS`/`hours` clash.
- The same key is the definition in both places. A test (prompt 4) asserts that the Python key equals the SQL key for
  a fixed list of Greek, Latin and German words. The Python side uses `lower()`, not `casefold()`, because only
  `casefold()` would turn `ß` into `ss`, which ICU `lower()` does not.
- Accents are **not** folded: `ΩΡΕΣ` and `Ώρες` stay distinct (appendix B, O2).

**Rejected:** a `citext` column (an extension, and libc-dependent folding). Also rejected: a nondeterministic ICU
collation on the column, which breaks `LIKE` and the C-collation ordering in 2.8.

### 2.8 Collation and the Greek sorting test
- The database is created with `LC_COLLATE 'C' LC_CTYPE 'C'` (schema.sql part 0). The baseline migration refuses any
  other collation; this was verified on a database with the default `en_US.utf8`.
- **Why:** SQLite compares text with BINARY (byte order). With `C`, every `ORDER BY` on text gives the same order as
  today, with no per-query `COLLATE` clauses (inventory 3b: `ui_translation_rows`, `accuracy_stats`,
  `usage_by_day`, `thinking_billing_stats`).
- `lower()` and `upper()` under `C` fold ASCII only, like SQLite. The single Unicode fold MatiX needs names its ICU
  collation explicitly (2.7).
- **Greek sorting test** (prompt 4, `tests/test_schema_parity.py::test_text_order`): the list `Ώρες, ώρες, Ωρες,
  apple, Apple, _x, Zeta, ζήτα, Ζήτα, a_b, aB, ά, α` is sorted by `ORDER BY` on both backends and by Python
  `sorted(key=str.encode)`; all three must be equal. Run in the container on 2026-12-11: **Postgres = SQLite = Python**
  (`Apple|Zeta|_x|aB|a_b|apple|Ώρες|Ζήτα|Ωρες|ά|α|ζήτα|ώρες`).
- No list shown to people is sorted by Greek text today: categories and items sort by position, and translation keys
  are ASCII.

**Rejected:** `el-GR-x-icu` as the database collation. It gives better Greek dictionary order, but it changes every
text ORDER BY against the golden files, is slower, and ties the indexes to ICU versions.

### 2.9 NULL ordering
- SQLite puts NULL first in ascending order and last in descending order. Postgres does the opposite.
- Rule: every `ORDER BY` on a nullable expression states SQLite's behaviour explicitly in the shared SQL (`ASC NULLS
  FIRST`, `DESC NULLS LAST`); SQLite 3.30+ accepts it.
- Known cases: `usage_by_model ORDER BY cost_usd DESC NULLS LAST` (a SUM can be NULL), and
  `expiry_queue ORDER BY COALESCE(expires_at, review_due) NULLS FIRST`. The WHERE clause makes that expression
  non-null, but it stays explicit for safety. Prompt 5 greps every `ORDER BY` and lists the columns found nullable.
- Ties (`list_ratings`, `tool_counts`, `reply_sources` with no ORDER BY) are not frozen by the contract. Prompt 5 adds
  `, id` as a tiebreak where an ORDER BY exists, which does not change SQLite's result.

---

## 3. Triggers

### 3.1 One function, 25 triggers
```sql
CREATE FUNCTION eva_refuse() RETURNS trigger LANGUAGE plpgsql
    AS $$ BEGIN RAISE EXCEPTION USING MESSAGE = TG_ARGV[0], ERRCODE = '23E01'; END $$;
CREATE TRIGGER lessons_retired_final BEFORE UPDATE OF status ON lessons
    FOR EACH ROW WHEN (OLD.status = 'retired') EXECUTE FUNCTION eva_refuse('a retired lesson stays retired');
```
- Every trigger has the **same name**, the same `BEFORE` timing, the same event, the same `UPDATE OF` column list,
  the same `WHEN` condition and the **byte-identical message** as SQLite (inventory 2 table; schema.sql part 4).
- `UPDATE OF` semantics match: both engines fire when the column is in the SET list, whether or not the value
  changes.
- **Rejected:** 25 separate functions (25 copies of one line) and a rules system (deprecated, and it can silently
  rewrite statements).

### 3.2 SQLSTATE `23E01`
- Class 23 (integrity constraint violation), so the error maps to `db.IntegrityError`, like SQLite's
  `RAISE(ABORT)` mapping to `sqlite3.IntegrityError`. It is a code of its own, so tests and logs can tell a trigger
  refusal from FK RESTRICT (`23001`) and from unique violations (`23505`).
- Verified: `UPDATE lessons SET status = 'active'` on a retired lesson gives `ERROR: 23E01: a retired lesson stays
  retired`.
- **Rejected:** the plpgsql default `P0001`, which psycopg maps to `InternalError`; and `23001`, which collides with
  RESTRICT.

### 3.3 Messages and their consumers
`db.IntegrityError`'s text is psycopg's `diag.message_primary` only: exactly the trigger message, without psycopg's
`CONTEXT: PL/pgSQL function ...` lines and without `DETAIL`.

| message | substring that code relies on | who |
|---|---|---|
| content is archived, never deleted (×3) | `never deleted` | staff.py:129, tests |
| lessons are archived, never deleted | `never deleted` | staff.py:129, test_lessons |
| languages are disabled, never deleted | `never deleted` | staff.py:129 |
| strings are never deleted | `never deleted` | staff.py:129 |
| publications are append-only (×4) | `append-only` | staff.py:129 |
| revisions are append-only | `append-only` | staff.py:129 |
| scores are append-only (×2) | `append-only` | staff.py:129, test_scoring |
| reviews are append-only (×2) | `append-only` | staff.py:129, test_reviews |
| settings history is append-only (×2) | `append-only` | staff.py:129, test_settings |
| takeover events are append-only (×2) | `append-only` | staff.py:129, test_takeover |
| translations are append-only | `append-only` | staff.py:129 |
| translations are append-only: save a new one | `append-only` | staff.py:129 |
| lesson text is append-only: propose a new lesson | `append-only` | staff.py:129, test_lessons |
| the regression case is fixed once approved | `fixed once approved` | test_lessons; staff.py generic branch |
| a retired lesson stays retired | `stays retired` | test_lessons; staff.py generic branch |
| an approved translation is final | (full text) | test_translations; staff.py generic branch |

staff.py's third substring, `"locked"`, comes from `OperationalError`, not from a trigger (section 9).

### 3.4 Differences that remain
- **Firing order.** Postgres fires several BEFORE triggers on one event in **name order**. SQLite's order is not
  documented. Only one statement in MatiX can match two triggers at once, an UPDATE that sets both a locked column and
  `status` on a retired lesson, and db.py issues no such statement. Each trigger is tested alone with a single-cause
  statement.
- **Privileges come first.** Verified: `DELETE FROM content_categories` as `eva_app` fails with `42501 permission
  denied` **before** the trigger runs. So for deletes and locked-column updates the app never issues, `eva_app` gets
  the privilege error, while the owner gets the trigger message. Trigger parity tests (prompt 4) therefore run as
  `eva_migrator` (`owner_conn`). Privilege tests run as `eva_app`. Every write db.py really issues touches only
  granted columns, so the paths staff can reach (relinking an approved lesson's case, changing an approved
  translation, retiring twice) still reach the trigger and its message.

### 3.5 Mapping to `db.IntegrityError`
`pg_backend` turns `psycopg.Error` into db classes by `exc.sqlstate`. `23E01`, and every other `23xxx`, becomes
`db.IntegrityError(message_primary, sqlstate=..., constraint=diag.constraint_name, table=diag.table_name)`. Section
9 has the whole table.

---

## 4. Roles and privileges

### 4.1 Roles
| role | login | owns | used by |
|---|---|---|---|
| `eva_migrator` | yes | schema `eva` and every object in it | `init_db` when `DATABASE_MIGRATOR_URL` is set; `python ops.py migrate`; the ETL; test fixtures |
| `eva_app` | yes | nothing | the app, `ops.py backup/health`, cron jobs: `DATABASE_URL` |
| `eva_ro` | yes | nothing | reporting and ad-hoc analysis; never configured in the app |

- Roles are created once per cluster by an administrator (schema.sql part 0). They are cluster-wide, so a migration
  must not create them; the baseline only checks that they exist.
- Passwords come from the secret store (Cloud SQL: Secret Manager, prompt 10). On Cloud SQL, IAM database
  authentication can replace passwords later without a design change.
- The app never runs DDL as `eva_app`. If `DATABASE_MIGRATOR_URL` is empty, `init_db` only compares versions
  (section 5).

**Rejected:** one role for everything, which is today's SQLite reality. It is the risk this migration is meant to
remove.

### 4.2 Grant matrix for `eva_app`
Read from db.py on 2026-12-11: every `INSERT`, `UPDATE ... SET` and `ON CONFLICT DO UPDATE SET` statement. UPDATE is
granted **per column**, only on the columns db.py writes. Everything else, PUBLIC included, gets nothing.

| table | SELECT | INSERT | UPDATE (columns) | DELETE | why DELETE |
|---|---|---|---|---|---|
| conversations | ✓ | ✓ | device_hash, language, handoff_reason, deleted_at, outcome, ended_at | **✓** | `purge_older_than`, `erase_conversations` |
| messages | ✓ | ✓ | grounding_reviewed_at | | (CASCADE) |
| feedback | ✓ | ✓ | value, comment, status, created_at | | (CASCADE) |
| ratings | ✓ | ✓ | value, comment, created_at | | (CASCADE) |
| handoff_tickets | ✓ | ✓ | | | (CASCADE) |
| lessons | ✓ | ✓ | linked_case_id, status, approved_by, approved_at, activated_at, expires_at, retired_by, retired_at, promoted_revision_id | | |
| content_categories | ✓ | ✓ | name, position, active | | |
| content_items | ✓ | ✓ | title, position, active, category_id, language, tags | | |
| content_revisions | ✓ | ✓ | status, verified_at, verified_by, review_due, expires_at, confidence, source_ref | | |
| ui_languages | ✓ | ✓ | enabled | | |
| ui_translations | ✓ | ✓ | status, reviewed_by, reviewed_at | | |
| eval_cache | ✓ | ✓ | result, created_at | | |
| health_check | ✓ | ✓ | checked_at | | |
| rate_buckets | ✓ | ✓ | tokens, updated_at | **✓** | `reset_bucket`, purge of idle buckets |
| settings_values | ✓ | ✓ | value, updated_at | **✓** | `set_setting(value=None)` |
| staff_activity | ✓ | ✓ | last_seen | **✓** | `staff_seen` expiry |
| content_publications, content_publication_items, settings_revisions, takeover_events, reviews, conversation_scores, ui_strings | ✓ | ✓ | | | append-only (trigger **and** privilege) |
| usage_log, tool_audit, erasure_log, eval_runs, budget_alerts | ✓ | ✓ | | | append-only **by privilege only** (they never had a trigger, inventory 2) |
| schema_migrations | ✓ | | | | version check |

Function grants: EXECUTE on `eva_now_s()` and `eva_now_ms()` to `eva_app` and `eva_ro`, because column defaults run
with the inserting role. `eva_refuse()` needs no grant: trigger functions are checked when the trigger is created.

Verified as `eva_app`: `DELETE FROM usage_log` and `UPDATE usage_log` give 42501; `UPDATE conversations SET title`
gives 42501; `SELECT ... FOR UPDATE` on conversations works (it needs UPDATE on at least one column).

Two points:
- `verified_customer_id` has no db.py writer (inventory 2), so `eva_app` cannot set it. When the C01 account lookup
  lands, its migration grants that column.
- New columns written by future code need a grant in the same migration that adds them. Prompt 4's privilege test
  enumerates db.py's write statements and fails on a column without a grant.

### 4.3 `eva_ro`
- SELECT on every table **except** `staff_activity` (staff emails and sessions) and `rate_buckets` (hashed IPs and
  session ids).
- On the five tables with customer text or contact data, a column-level SELECT without it:
  - conversations without title, client_ip, user_agent, verified_customer_id, resume_hash and device_hash;
  - messages without content_json;
  - handoff_tickets without reason, summary, payload, plate, contact_name, contact_phone and preferred_contact_time;
  - feedback without question, reply and comment;
  - ratings without comment.
- Verified: `eva_ro` can count ids but cannot read `conversations.title`, cannot write, and cannot read
  `staff_activity`.

**Why:** CLAUDE.md shows real contact details only to editors. A reporting role should not be a way around that.

### 4.4 How purge and erasure still work
- **Choice:** a narrow DELETE grant on `conversations` only. `ON DELETE CASCADE` and `SET NULL` remove or detach every
  derived row with the owner's rights, so `eva_app` holds no DELETE on messages, tickets, feedback or ratings, and no
  UPDATE on the append-only audit tables.
- **Rejected:** `SECURITY DEFINER` functions `eva_erase(ids, actor)` and `eva_purge(days)`. They give no extra
  protection, because the app chooses the ids either way. They put SQL in the database instead of db.py, where the
  golden tests and code review see it. And they need `SET search_path` hardening to be safe. The remaining risk, that
  a bug hard-deletes a conversation instead of soft-deleting it, is the same as today and is covered by tests.

---

## 5. Migration framework

### 5.1 Table
```sql
CREATE TABLE schema_migrations (version integer PRIMARY KEY CHECK (version >= 28), name text NOT NULL,
    checksum text NOT NULL, applied_at timestamptz(3) NOT NULL DEFAULT eva_now_ms(),
    applied_by text NOT NULL DEFAULT current_user);
```

### 5.2 Runner (`dbcore/pg_migrations.py`)
`PG_MIGRATIONS` is a list of `(version, name, sql_text)`. The first entry is `(28, "baseline = SQLite migrations
1-28", <schema.sql parts 1 to 5>)`. The runner:

1. Opens a dedicated autocommit connection with `DATABASE_MIGRATOR_URL` (statement_timeout 0, lock_timeout 10 s).
2. Calls `SELECT pg_advisory_lock(<EVA>, 1)`, a **session** lock held for the whole run, and released in `finally` and
   by disconnect. Advisory keys are in 7.3.
3. Reads `to_regclass('eva.schema_migrations')`. If the table is missing, the applied set is empty.
4. **Refuses** if the database has a version the code does not know ("database is newer than this code: deploy the
   newer code or restore"). There are no downgrades.
5. **Refuses** if an applied version's stored checksum differs from the checksum of the code's text ("migration N was
   edited after it shipped").
6. For each pending migration in order: `with conn.transaction():` run the text (no parameters, several statements),
   then `INSERT INTO schema_migrations (version, name, checksum)`. One transaction per migration, so a failure leaves
   the database at the previous version, whole.
7. Unlocks.

`init_db()` on Postgres:
- If `DATABASE_MIGRATOR_URL` is set, it runs the runner.
- It then always checks, as `eva_app`, that `MAX(version)` equals the code's version. If the database is behind, it
  raises `db.OperationalError("database schema is behind the code: run python ops.py migrate")`; if ahead, the same
  refusal as in step 4.
- The check result is cached per process and backend, so pages that call `init_db()` on every rerun cost one query
  once.
- `python ops.py migrate` is a new command (prompt 4) for deployments where the app has no migrator URL, which is the
  production setting.

**Why a session lock:** the per-migration transactions commit in between, and a transaction-scoped lock would be
released at the first commit. That is exactly the SQLite `executescript` bug in inventory 5.24.
**Rejected:** a lock row in a table (it would need a table to exist before the first migration). Also rejected:
running every migration in one transaction (a long lock, and one bad migration rolls back the good ones before it).

### 5.3 Checksum and "never edit shipped"
- `checksum = sha256(text.replace("\r\n", "\n").encode()).hexdigest()`. Line endings are normalised so that a
  Windows checkout does not "edit" a migration. Nothing else is normalised.
- The rule from CLAUDE.md for SQLite ("never edit an old migration") now applies to `PG_MIGRATIONS` too, and is
  enforced in three places: at runtime (5.2 step 5), by a unit test that freezes the checksums of shipped versions in
  `tests/test_pg_migrations.py`, and in review.

### 5.4 One logical version for both backends
- SQLite reports `PRAGMA user_version` (28 today). Postgres reports `MAX(version)` from `schema_migrations`. Its
  baseline **is** version 28, so a fresh database of either kind reports 28.
- `db.schema_version()` is a new public function that returns this number; it needs a golden case.
- Rule: every schema change after 28 appends **one migration to each list with the same number**, even when one side
  is a no-op (for example a Postgres-only index has a SQLite entry `"PRAGMA user_version = N;"`).
- `tests/test_pg_migrations.py::test_lists_aligned` asserts `len(db.MIGRATIONS) == PG_MIGRATIONS[-1][0]`.
  `test_schema_parity` (prompt 2) then compares the two schemas at that version.
- After D1's end decision (prompt 12), if SQLite is dropped, the alignment test goes with it.

The pre-existing SQLite race (`executescript` commits and releases `BEGIN IMMEDIATE`, inventory 5.24) is not fixed in
this migration. It is listed as R14.

---

## 6. Connections and transactions

### 6.1 Pool and sizing
- One `psycopg_pool.ConnectionPool` per process and URL, created lazily on first use, with `min_size=1`,
  `max_size=DB_POOL_MAX` (default 10), `timeout=5` s to obtain a connection, `max_idle=300` s, `max_lifetime=3600`
  s, and a `check` that runs `ConnectionPool.check_connection` on checkout, to survive failover.
- Thread model: Streamlit runs each browser session's script in its own thread, in one process. `db.*` holds a
  connection only for the length of one call, a few ms. No connection is held across a model call, because every db
  function opens and closes its own block.
- So the number of connections in use is the number of threads inside a db call at the same instant, not the number
  of sessions. With 50 customers and 5 staff (the prompt 9 load) and about 10 db calls of about 5 ms per turn,
  expected concurrency is well under 5. A max of 10 leaves headroom for the staff analytics pages (up to the 15 s
  statement timeout).
- The pool wait of 5 s equals today's `busy_timeout` of 5000 ms. On timeout: `db.OperationalError("database is locked:
  no free connection")`.
- **Connection budget:** `processes × DB_POOL_MAX + ops/cron (2) + migrator (1) + eva_ro sessions (3) + superuser
  reserve (3) ≤ max_connections`. Example: 2 app VMs × 10 + 2 + 1 + 3 + 3 = 29. Prompt 10 picks a tier whose default
  `max_connections` leaves at least 2× this.

**Rejected:** a connection per call with no pool (a TLS handshake per call, 20 to 50 ms on Cloud SQL, which breaks
the 50 ms p95 budget). Also rejected: PgBouncer now (another moving part; reconsider past 4 app processes).

### 6.2 Session settings
Set by the pool's `configure` callback, or by `options` in the connect string:

| setting | app (`eva_app`) | migrator | why |
|---|---|---|---|
| `TimeZone` | `UTC` | `UTC` | timestamps in and out are UTC strings (1.6) |
| `search_path` | `eva` | `eva` | 2.1 |
| `statement_timeout` | `DB_STATEMENT_TIMEOUT_MS` (15 s) | 0 | caps a runaway analytics query; migrations may run long |
| `lock_timeout` | `DB_LOCK_TIMEOUT_MS` (3 s) | 10 s | a writer never waits longer than today's 5 s busy timeout in total |
| `idle_in_transaction_session_timeout` | 30 s | 0 | a stuck thread cannot hold row locks |
| `application_name` | `eva-app` / `eva-ops` | `eva-migrate` | pg_stat_activity and logs |
| `client_encoding` | `UTF8` | `UTF8` | |
| TLS | `sslmode` from `DB_SSLMODE` or the URL; non-local connections require `verify-full` and a CA file. Production requires it even for loopback. | same | |

### 6.3 Isolation per class of function

| class | db.py form | Postgres transaction | why |
|---|---|---|---|
| read | `connect()` | `BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY` | one snapshot across the function's several statements (e.g. `published_snapshot` reads `MAX(id)`, then rows); a read-only RR transaction can never get a serialization failure, so it needs no retry; a write hidden in a "read" function fails with 25006 and the suite finds it |
| simple write | `connect(write=True)` | `BEGIN` (READ COMMITTED) | single-row inserts and upserts whose correctness does not depend on what they read |
| invariant-protected write | `connect(write=True)` + `conn.lock(...)` / `FOR UPDATE` | READ COMMITTED + the lock in section 7 | the lock gives these functions exactly the serialisation BEGIN IMMEDIATE gave, but only for the rows or key they protect |

SQLite is unchanged: reads use autocommit, writes use `BEGIN IMMEDIATE`.

**Rejected:** SERIALIZABLE for all writes. It is correct, but a serialization failure can surface at COMMIT, and
`with connect(write=True):` cannot re-run its own body, so every write function would need a retry wrapper anyway
and would fail more often under load. Explicit locks are cheaper and say what they protect.

### 6.4 Retries
- `@dbcore.retrying(attempts=3, backoff=(0.05, 0.2))` goes **only** on the functions in the section 7 matrix. It
  retries on `db.OperationalError` with `.retryable`, which is set for SQLSTATE `40001` (serialization failure) and
  `40P01` (deadlock detected), and only when raised before COMMIT. Those function bodies are re-runnable: database
  work only, plus pure Python (`_new_ref()` draws a new ref, which is fine).
- **Connection loss** (`08xxx`, `57P01 admin_shutdown`, Cloud SQL HA failover lasts about 60 s):
  - reads retry **once** after the pool replaces the connection;
  - writes are **not** retried. A lost COMMIT acknowledgement is ambiguous, so the write surfaces as
    `db.OperationalError("database is locked: connection lost")`, and staff see "busy, nothing was changed, try
    again".
  - Exception: writes that are idempotent by construction (`create_ticket` with an idempotency key, the upserts
    `save_rating`, `save_feedback`, `staff_seen`, `health_write`, `put_eval_result`, `record_budget_alert`) retry
    once.
  - The staff message "nothing was changed" can be wrong in the ambiguous case. This is R12.
- Lock timeout (`55P03`) and statement timeout (`57014`) are not retried; they surface as busy (section 9).

### 6.5 What replaces BEGIN IMMEDIATE and WAL
- **BEGIN IMMEDIATE** (one writer at a time, everywhere) becomes per-invariant locks (section 7). Unrelated writes no
  longer queue behind each other.
- **WAL and `wal_checkpoint(TRUNCATE)`:** Postgres's WAL is internal. `checkpoint()` returns `True` and does nothing
  on Postgres. Erasure no longer depends on it (section 8).
- **`secure_delete`** has no equivalent (section 8, D6).
- **`busy_timeout`** becomes `lock_timeout` plus the pool wait.

---

## 7. Concurrency matrix

Lock order rule (prevents deadlocks):
1. At most the advisory keys in 7.3, taken in **ascending key order**.
2. Then the **conversation** row (`FOR UPDATE`).
3. Then other parent rows (revision, lesson, item, bucket).
4. Then inserts into child tables.

Every function takes its locks as its first statements. Tests are in `tests/concurrency/` (prompt 6). Each releases
N threads on a barrier and runs 200 rounds with random jitter; the processes variant is marked.

### 7.1 The inventory's 24 rows

| # | write path | invariant | mechanism on Postgres | test |
|---|---|---|---|---|
| 1 | `create_ticket` with idempotency key | one ticket per (conversation, key) | lock the conversation row (row 2), re-read the key, insert; the unique partial index `idx_ticket_idempotency` is the backstop (a 23505 on it means re-select and return that id) | `test_ticket_idempotency_race`: N threads, one key, one row, all get the same id |
| 2 | ticket cap | ≤ `MAX_TICKETS_PER_CONVERSATION` per conversation | `SELECT id FROM conversations WHERE id = ? FOR UPDATE`, then `COUNT(*)` and `ValueError` when full, inside `create_ticket` (**O1, appendix B**) | `test_ticket_cap_race`: N threads with N distinct keys, count ≤ cap |
| 3 | ticket ref | refs unique | `idx_ticket_ref` + retry inside `conn.savepoint()` while `exc.constraint == "idx_ticket_ref"` (a failed INSERT aborts the Postgres transaction without the savepoint) | `test_ticket_ref_clash` with a forced repeat ref |
| 4 | `approve_revision` | two-person rule; only in_review/approved | `SELECT actor, status FROM content_revisions WHERE id = ? FOR UPDATE` (the author is trigger-immutable; the lock serialises status) | `test_two_approvers_one_revision`: one approval wins, the self-approver is refused under the race |
| 5 | `approve_lesson`, `link_lesson_case`, `retire_lesson`, `promote_lesson` | approver ≠ owner; case linked; status machine | `_lesson(conn, id, lock=True)` = `SELECT ... FOR UPDATE` | `test_lesson_approve_race` |
| 6 | `publish` / `_publish` | a publication is one consistent set; a later id never holds older content | `conn.lock(K_PUBLISH)` before the INSERT, so ids are assigned and committed in lock order; the INSERT...SELECT is one statement (one snapshot); readers use RR (6.3) | `test_two_publishes`: pointer moves once per call, never backwards, never mixed |
| 7 | `activate_lesson` | active count ≤ `LESSON_MAX_ACTIVE`, tokens ≤ `LESSON_MAX_TOKENS` | `conn.lock(K_LESSONS)`, then count and update (`FOR UPDATE` on counted rows cannot stop a new row joining); `retire` needs no lock (it can only lower the count) | `test_lesson_caps_race`: N approved lessons activated together, caps hold |
| 8 | lesson expiry | expired excluded from new chats; still counted in caps | read only; the expiry date is computed in Python (`now + LESSON_REVIEW_DAYS`) | `test_expiry_at_same_instant` |
| 9 | retired final, case fixed | triggers | plpgsql triggers (section 3) | trigger parity tests (prompt 4) |
| 10 | `pickup` | ≤ 1 holder per chat | lock the conversation row, then `_holder()`, then insert the event | `test_two_staff_pickup`: one True, the other False |
| 11 | `staff_reply`, `handback` | only the holder writes | same lock as 10 | `test_reply_handback_race` |
| 12 | idle release | derived at read time | none | `test_idle_release_vs_reply` |
| 13 | `take_token` | no lost update; ≤ one take below 1 token | `INSERT ... VALUES (key, capacity, now) ON CONFLICT (key) DO NOTHING`, then `SELECT tokens, updated_at ... FOR UPDATE`, then **today's Python arithmetic** and `UPDATE` (a new bucket starts full with elapsed 0, the same result as today's `row is None` branch; keeps float parity) | `test_rate_bucket_contention`: N takes on capacity C allow exactly C |
| 14 | usage_log `attempt_no` | unique (turn_id, attempt_no) | unchanged: assigned in memory per ChatBot turn. **No** UNIQUE constraint: a violation would drop a cost record, which is worse than a duplicate number | `test_attempt_no_unique` asserts it over a concurrent run |
| 15 | `set_setting` | override + history commit together; `settings_version()` changes for **every** change | one transaction + `conn.lock(K_SETTINGS)`: without it, id 7 can commit before id 6, `MAX(id)` stays 7 when 6 lands, and `app_settings.refresh()` never applies change 6 (**new finding**) | `test_settings_version_sees_every_change` |
| 16 | `staff_seen` | an expired session is removed and reported once | `DELETE FROM staff_activity WHERE email = ? AND last_seen < ? RETURNING 1`, then the upsert | `test_staff_seen_two_tabs` |
| 17 | content revisions | ids increase; no identical consecutive draft | identity ids; `add_revision` locks the `content_items` row before the "unchanged" check; `promote_lesson` uses the id returned by `insert_returning_id`, not `MAX(id)` | `test_add_revision_same_text_race` |
| 18 | positions `MAX(position)+1` | roughly increasing | none: duplicates are harmless (ordering also by id) | none (documented) |
| 19 | `add_review` supersede | corrected at most once | `UNIQUE (supersedes) WHERE supersedes IS NOT NULL`; a 23505 on `idx_reviews_supersedes` becomes the same `ValueError` add_review raises today | `test_double_correction` |
| 20 | `add_ui_language`, `ensure_ui_strings` | no duplicate code/key | `INSERT ... ON CONFLICT DO NOTHING` + `rowcount == 0` gives the existing `ValueError`; `ensure_ui_strings` runs under `conn.lock(K_SEED)` | `test_two_processes_seed_ui` (processes) |
| 21 | `save_feedback`, `save_rating` | one row per message / chat | UNIQUE + `ON CONFLICT DO UPDATE` (unchanged) | `test_rerate_race` |
| 22 | `record_budget_alert` | once per (period, level) | UNIQUE + `ON CONFLICT DO NOTHING` + rowcount (unchanged) | `test_budget_alert_once` |
| 23 | `erase_conversations`, `purge_older_than` | counts match what was deleted; erasure_log row with it | erase: `SELECT id FROM conversations WHERE id = ANY(?) ORDER BY id FOR UPDATE` first (an insert into a locked conversation's child tables waits: FK checks take `FOR KEY SHARE` on the parent), then counts, delete and log; purge: Python cutoff, `rowcount` of the conversations DELETE (cascades not counted, as today) | `test_erase_while_customer_writes` |
| 24 | migration start-up | each migration applied once | session advisory lock `K_MIGRATE` (5.2) | `test_parallel_migrate` (8 processes, empty database) |

### 7.2 New rows (found while designing)

| # | write path | invariant | mechanism | test |
|---|---|---|---|---|
| 25 | first-run seeding: `ensure_default_content` → `content_is_empty()` then `import_content` | defaults imported once | `import_content` takes `conn.lock(K_SEED)` and re-checks emptiness inside its transaction, returning without importing if another process won. Today a second process would hit the category unique index and fail at start-up, on SQLite too, because the check is outside the write transaction | `test_two_processes_first_start` (processes) |
| 26 | `ensure_default_content` adding missing default items | each default title once per category | **[CHECK] in prompt 6:** the title check and `create_item` are separate calls, so two processes starting together after an upgrade can add the same default twice. Proposed fix: one db function that checks and inserts under `K_SEED` (**O3, appendix B**) | `test_two_processes_upgrade_defaults` |
| 27 | `published_snapshot` | a new chat freezes one consistent publication | RR read transaction (6.3) + row 6 | covered by `test_two_publishes` |

### 7.3 Advisory lock keys
Postgres takes the two-int form `pg_advisory_xact_lock(classid, objid)` with `classid = 0x45564100` ("EVA\0"), so
other software in the same database cannot collide with these keys.

| objid | name | scope | used by |
|---|---|---|---|
| 1 | K_MIGRATE | session (`pg_advisory_lock`) | migration runner |
| 2 | K_SEED | transaction | `import_content`, `ensure_ui_strings`, O3 |
| 3 | K_PUBLISH | transaction | `publish`, `_publish` (`import_content` takes 2 then 3: ascending) |
| 4 | K_LESSONS | transaction | `activate_lesson` |
| 5 | K_SETTINGS | transaction | `set_setting` |

**Rejected:** SERIALIZABLE (6.3). Also rejected: `LOCK TABLE ... IN EXCLUSIVE MODE` (it blocks every reader's
`FOR KEY SHARE`, and inserts into child tables). Also rejected: widening transactions to whole requests (prompt 6
forbids it).

A deadlock check (prompt 6) runs all matrix tests at once and asserts no `40P01` and no `55P03`.

---

## 8. Erasure and retention

### 8.1 What erasure does on Postgres
1. `erase_conversations` locks the rows (7.1 row 23), counts, then `DELETE FROM conversations WHERE id = ANY(?)`.
   Cascades remove messages, tickets, ratings and feedback; SET NULL detaches usage_log, tool_audit, takeover_events,
   reviews, conversation_scores and lessons. It writes one `erasure_log` row and commits. All of this is unchanged
   in meaning.
2. The deleted rows become **dead tuples**. They are invisible to every new query at once, and autovacuum reclaims
   them. schema.sql sets `autovacuum_vacuum_scale_factor = 0.02`, threshold 50 on conversations, messages,
   handoff_tickets, feedback and ratings, so a purge or a batch of erasures is vacuumed within minutes, not after
   20% of the table has churned.
3. Vacuumed space is reused, not overwritten at once. Bytes can stay in data files until new rows overwrite them, and
   they also exist in WAL segments, which are archived for PITR.
4. **Disk encryption at rest** covers files, WAL and backups: Google-managed keys by default, or CMEK if chosen in
   prompt 10.
5. `checkpoint()` is a no-op. `secure_delete` has no equivalent. D6 accepted this without counsel review.

`eva_app` cannot run `VACUUM` (it needs ownership; `MAINTAIN` only arrives in PG 17).
**Rejected:** a `VACUUM` after each erasure run as the migrator. It cannot run inside the transaction anyway, adds a
privileged path, and autovacuum does the same within minutes.

### 8.2 Logs
These Cloud SQL flags are set in prompt 10 and checked by `ops.py health` in prompt 7. With them, no customer value
reaches server logs or Cloud Logging, where it would outlive erasure:
- `log_parameter_max_length = 0` and `log_parameter_max_length_on_error = 0`: bind parameters are never logged, also
  for slow statements and errors;
- `log_min_duration_statement` set (for example 500 ms): statement text only, and db.py never puts values into SQL
  text (parameterised only);
- `log_statement = 'none'`;
- `log_error_verbosity = default`, so no DETAIL lines. DETAIL carries row values: verified, a unique violation's
  DETAIL printed `Key (...)=(ώρεσ λειτουργίασ) already exists`.
- `pg_stat_statements` and Query Insights store normalised query text (`$1`), with no values.

### 8.3 Retention
| copy | retention | how |
|---|---|---|
| live database | `RETENTION_DAYS` (purge at app start, unchanged) | `purge_older_than` with a Python-computed UTC cutoff |
| Cloud SQL automated backups | `BACKUP_RETENTION_DAYS` daily backups | `--retained-backups-count = BACKUP_RETENTION_DAYS` (1 to 365) |
| Cloud SQL PITR (transaction logs) | `min(BACKUP_RETENTION_DAYS, 7)` days on Enterprise edition (Enterprise Plus allows up to 35) | `--retained-transaction-log-days` |
| `ops.py backup` (pg_dump, custom format, prompt 7) | `BACKUP_RETENTION_DAYS`, pruned as today | same pruning code, `eva-YYYY-MM-DD.dump` |
| off-host copy | same expiry (DATA_MAP decision 2026-12-06) | prompt 10 |

The README promise ("erased chats remain in backups until they age out") stays true. An erased row is gone from every
copy at most `BACKUP_RETENTION_DAYS` after erasure. PITR cannot reach further back than the oldest retained backup,
and its logs are shorter.

### 8.4 docs/DATA_MAP.md lines (prompt 7 adds them)
- **Backups** row: "On PostgreSQL: Cloud SQL automated daily backups kept `BACKUP_RETENTION_DAYS`; point-in-time
  recovery logs kept min(`BACKUP_RETENTION_DAYS`, 7) days; `ops.py backup` pg_dump files pruned at
  `BACKUP_RETENTION_DAYS`. All copies encrypted at rest."
- **Deletion versus erasure**, step 3: "On PostgreSQL rows are deleted at once, invisible to every query, and their
  space is reclaimed by autovacuum within minutes; there is no overwrite-on-delete (`secure_delete`). Copies in
  backups and recovery logs age out after `BACKUP_RETENTION_DAYS`. Server logs never contain query values."
- **Hosting** row: Cloud SQL region and edition, once prompt 10 decides them.

---

## 9. Error taxonomy

### 9.1 Classes (`dbcore/errors.py`, re-exported by db.py)
```python
class DBError(Exception):            # base; str(exc) never holds a DSN, parameters or DETAIL
    sqlstate: str | None
class IntegrityError(DBError):       # .constraint, .table (None on SQLite unless parsed)
class OperationalError(DBError):     # .retryable: bool
```
Neither class subclasses `sqlite3.*`.
**Rejected:** subclassing to ease the transition. It would tie Postgres errors to the sqlite3 module forever. Prompt 3
replaces every catch site in one commit instead.

### 9.2 Mapping
| source | condition | db class | `str(exc)` | staff sees (staff.friendly_error) |
|---|---|---|---|---|
| SQLite | `sqlite3.IntegrityError` | IntegrityError | engine text (trigger message, or `UNIQUE constraint failed: t.c`); `.constraint` parsed from the known table.column map (`handoff_tickets.ref` → `idx_ticket_ref`, `reviews.supersedes` → `idx_reviews_supersedes`) | history message, or "refused (...)" |
| SQLite | `sqlite3.OperationalError` | OperationalError | engine text ("database is locked", "no such table: ...") | busy message when it contains "locked" |
| SQLite | other `sqlite3.Error` | DBError | type name only | generic |
| PG | `23E01` (trigger) | IntegrityError | `message_primary` = the trigger message | history message / "refused (...)" exactly as today |
| PG | `23505` unique | IntegrityError | `message_primary` (`duplicate key value violates unique constraint "<name>"`: no values); `.constraint` | "refused (...)" |
| PG | `23502` not null, `23503` FK, `23514` check, `23001` restrict | IntegrityError | `message_primary` (names a column, table or constraint, never a value) | "refused (...)" |
| PG | `40001` serialization, `40P01` deadlock | OperationalError, retryable | `"database is locked: <sqlstate>"` | busy message |
| PG | `55P03` lock timeout, `57014` statement timeout, pool timeout, `08xxx`/`57P01` connection lost | OperationalError | `"database is locked: <sqlstate or reason>"` | busy message |
| PG | `42P01` undefined table (database not migrated) | OperationalError | `"no such table"` (same words as SQLite) | n/a (app_settings) |
| PG | `25006` write in a read-only transaction | DBError | `"write in a read-only transaction"` | generic: a bug, found by tests |
| PG | `42501` insufficient privilege | DBError | `"permission denied: <table>"` | generic: a grant bug (3.4), logged with sqlstate and table only |
| PG | class `22` (data exception: bad timestamp text, out of range) | DBError | type and sqlstate only: these messages **quote the value** | generic |
| PG | anything else (`42xxx` syntax, `XX000`) | DBError | type and sqlstate only | generic |

`"database is locked"` is a deliberate prefix: `staff.friendly_error` keeps checking `"locked" in text`, and the staff
message ("busy with another save, nothing was changed") stays true for every row it covers. The connection-lost case
is the exception (R12).

### 9.3 Exact replacements (prompt 3)
| where | today | becomes |
|---|---|---|
| staff.py:9 | `import sqlite3` | removed; `import db` already present |
| staff.py:124 | `isinstance(exc, (PermissionError, ValueError)) and not isinstance(exc, sqlite3.Error)` | `... and not isinstance(exc, db.DBError)` |
| staff.py:127 | `isinstance(exc, sqlite3.OperationalError) and "locked" in text` | `isinstance(exc, db.OperationalError) and "locked" in text` |
| staff.py:129 | `isinstance(exc, sqlite3.IntegrityError) and ("append-only" in text or "never deleted" in text)` | `isinstance(exc, db.IntegrityError) and (...)` unchanged substrings |
| staff.py:131 | `isinstance(exc, sqlite3.IntegrityError)` | `isinstance(exc, db.IntegrityError)` |
| app_settings.py:11, 456 | `import sqlite3`; `except sqlite3.OperationalError:` | removed; `except db.OperationalError:` |
| pages/admin.py:150, 369, 379 | `except (ValueError, sqlite3.Error)` | `except (ValueError, db.DBError)` |
| pages/feedback.py:67, pages/lessons.py:35, pages/review.py:102 | `except (ValueError, sqlite3.Error)` | `except (ValueError, db.DBError)` |
| pages/translations.py:35 | `except (PermissionError, ValueError, OSError, sqlite3.Error)` | `except (PermissionError, ValueError, OSError, db.DBError)` |
| db.py:1087 `create_ticket` | `except sqlite3.IntegrityError as exc: if "handoff_tickets.ref" not in str(exc) ...` | `except db.IntegrityError as exc: if exc.constraint != "idx_ticket_ref" ...` inside `conn.savepoint()` |
| db.py:1359 `create_category`, 1375 `update_category` | `except sqlite3.IntegrityError` → `ValueError(DUPLICATE_CATEGORY)` | `except db.IntegrityError` → same; plus the C1 Python pre-check |
| tests (13 files, inventory 4) | `pytest.raises(sqlite3.IntegrityError, match=...)` | `pytest.raises(db.IntegrityError, match=...)`, same `match` strings (not weaker: the message is the same) |

After prompt 3, `tests/test_no_sql_outside_db.py` has an empty known-debt list.

---

## 10. Risk register

Likelihood and impact are each L, M or H.

| # | risk | L | I | mitigation |
|---|---|---|---|---|
| R1 | A timestamp loses its format (an expression drops the typmod; a writer passes a new format) | H | M | row factory raises on a typmod-less timestamptz (1.6); 126 golden cases freeze the formats; prompt 5 runs every case on both backends |
| R2 | An int written into a boolean column, or `= 1` on a boolean | H | L | Postgres refuses it loudly; the suite runs on Postgres from prompt 5 |
| R3 | Float sums differ in the last bit (different addition order) | M | L | `double precision` (same IEEE arithmetic). The golden contract compares exact JSON, so a last-bit difference shows up; if one appears, add an `ORDER BY id` inside the aggregate or round in db.py, with the owner's approval. The differential harness (prompt 2) rounds floats |
| R4 | A placeholder or `%` inside a SQL literal is rewritten wrongly | M | H | tokenizer skips literals, identifiers and comments; unit tests with `'?'`, `'%'`, `::`, `:name` inside literals; the parity and contract suites cover every statement |
| R5 | ICU missing or upgraded on the server (the category index depends on `und-x-icu`) | L | M | the baseline refuses without ICU; on an ICU major upgrade Postgres warns about the collation version: `REINDEX INDEX content_categories_name_key` + `ALTER COLLATION ... REFRESH VERSION` in the runbook (prompt 12) |
| R6 | Cloud SQL caps PITR logs at 7 days (Enterprise) | H | L | the design states it (8.3); retention of backups, not logs, sets the erasure promise |
| R7 | The 5-minute cut-over (D5) is missed at real volume | M | H | prompt 8 measures catch-up and freeze at 1M messages; a missed rehearsal goes back to the owner, not into production |
| R8 | Evals write to the production database when `DATABASE_URL` is set | M | H | 1.5; test that `_workdb()` selects sqlite |
| R9 | Pool exhaustion under staff analytics + customer turns | L | M | 6.1 sizing; statement timeout 15 s; pool wait 5 s gives the busy message; prompt 9 load test measures pool wait |
| R10 | Raw database messages leak customer data to staff or logs | M | H | only `message_primary`, never DETAIL or parameters; class 22 never shown (9.2); server log flags (8.2); prompt 7 tests that no DSN or customer text reaches logs or exceptions |
| R11 | Trigger firing order differs when two triggers match one statement | L | L | no db.py statement does that; single-cause tests (3.4) |
| R12 | Connection lost at COMMIT: a write may have succeeded while staff read "nothing was changed" | L | M | only the idempotent writes retry; the staff action can be repeated safely for all others except `publish` and `add_review` (a second publication or review row). Prompt 7 words the connection-lost message "may not have been saved: check, then try again" |
| R13 | Identity gaps after failed inserts break an assumption of consecutive ids | L | L | nothing assumes it (inventory 5.17); the scaled generator's assumption (inventory 3b `append_messages`) is fixed in prompt 2 by reading returned ids |
| R14 | The pre-existing SQLite migration race (`executescript` releases the lock) | L | M | out of scope; one line in docs/OPEN_ITEMS.md; Postgres is not affected (5.2) |
| R15 | The SQLite library on a deployment machine is older than 3.39 (`IS DISTINCT FROM`) | L | M | the sqlite backend checks `sqlite3.sqlite_version_info >= (3, 39)` at first connect with a clear error; this machine has 3.50.4; Debian 12, which Python 3.11 images use, ships 3.40; the project Dockerfile uses python:3.14-slim |
| R16 | psycopg on Python 3.11 (the project floor) and 3.14 (this machine) | L | M | binary wheels exist for both (inventory 8); CI runs the Postgres suite on 3.11 and on the newest version |
| R17 | The per-test clone makes the Postgres suite slow (911 tests × `CREATE DATABASE`) | M | L | template clone is about 100 to 300 ms; measured in prompt 2; if over 15 min, use a small pool of pre-cloned databases reset with `TRUNCATE ... RESTART IDENTITY` (decision then, with numbers) |
| R18 | The ticket cap moved into the database changes behaviour (O1) | L | M | `max_tickets=None` keeps today's behaviour for every caller that does not pass it |
| R19 | Staff search by contact stays in Python (`find_conversations`), O(tickets) | L | L | unchanged from today; a SQL version is a prompt 9 candidate, not part of the port |

### Rollback story per prompt

| prompt | what changes | rollback |
|---|---|---|
| 2 test harness | tests only | revert the branch; production untouched |
| 3 adapter on SQLite | `dbcore/`, error classes, catch sites | revert the merge commit; the golden contract proves behaviour was identical, so reverting changes nothing for users |
| 4 Postgres schema | `pg_backend`, migrations, roles | nothing in production uses Postgres (`DATABASE_URL` empty); drop the test databases; roles are harmless |
| 5a to 5d query ports | db.py SQL per domain | each domain is one commit; revert it; SQLite stays the production path until prompt 11 |
| 6 concurrency | locks and constraints | revert the commit; on SQLite the locks are no-ops, so production is unchanged |
| 7 ops and security | ops.py Postgres branch, TLS checks | the SQLite branch of ops.py is unchanged when `DATABASE_URL` is empty; revert the commit |
| 8 ETL tool | `tools/sqlite_to_pg.py` | it reads SQLite read-only; a failed or bad load means drop and recreate the target database; the source is untouched |
| 9 performance | new indexes via new migrations | never edit or delete a shipped migration: roll forward with a new migration that drops the index |
| 10 Cloud SQL | infrastructure scripts | nothing billable without a yes per resource; deletion protection on; teardown script for anything created in a rehearsal |
| 11 cut-over | `DATABASE_URL` set in production | within the window: unset `DATABASE_URL` and restart; the SQLite file was frozen read-only before the switch and is used as it was. **Every write made on Postgres after the switch is lost** (chats, tickets, ratings, staff edits), which is why the window is short and watched. After the window, Postgres to SQLite is **not supported** unless the owner asks for it |
| 12 close-out | possibly remove SQLite (D1) | revert the removal commit; the ETL tool and the archived SQLite file are kept |

---

## Appendix A: contract changes approved by the owner (2026-12-11)

| id | change | golden files affected | both backends? |
|---|---|---|---|
| C1 | Category names are unique ignoring case in Unicode (Greek with final sigma included), not only A-Z. `create_category("ΏΡΕΣ ΛΕΙΤΟΥΡΓΊΑΣ")` next to "Ώρες λειτουργίας" now raises `ValueError(DUPLICATE_CATEGORY)` | `create_category.json` (`greek_case`) | yes: Python check on both, index on Postgres |
| C2 | `content_revisions.review_due` and `expires_at` are timestamps: a date-only input (`'2090-06-01'`) reads back as `'2090-06-01 00:00:00'`. The admin page already writes that form | the one golden case with `"review_due": "2090-06-01"` | Postgres by type. SQLite: prompt 5 normalises the same input in `approve_revision` (`'YYYY-MM-DD'` → `'YYYY-MM-DD 00:00:00'`) so both backends return the same |

Regenerate only those cases (`EVA_UPDATE_GOLDEN=1`), and review that the diff contains nothing else.

## Appendix B: items that needed the owner's yes

Answered 2026-12-11:
- **O1: yes.** `create_ticket` gains `max_tickets=None`. chatbot passes `config.MAX_TICKETS_PER_CONVERSATION`, and the
  cap is checked under the conversation row lock (prompt 6).
- **O2: later.** Not part of this migration. C1 folds case only.
- **O3: yes.** One new public db function seeds the missing default items under `K_SEED`, with a golden case
  (prompt 6).

| id | question | recommendation | blocks |
|---|---|---|---|
| O1 | Enforce the ticket cap in `create_ticket` with a new optional keyword `max_tickets=None` (chatbot passes `config.MAX_TICKETS_PER_CONVERSATION`)? It is a signature extension, which PROMPTS.md says needs a yes | yes: the cap is not race-proof today, even on SQLite | prompt 6 |
| O2 | Should names that differ only in Greek accents also clash ("ΩΡΕΣ" vs "Ώρες"; Greek capitals are often written without tonos)? | yes, as a separate later change after C1 ships: strip accents (Unicode NFD, drop combining marks) in the Python key, and add a matching immutable SQL function to the index. It would be a second contract change | nothing now |
| O3 | Add one public db function (for example `ensure_default_items(category_id, items)`) so default-item seeding checks and inserts under one lock (7.2 row 26)? It needs a golden case | yes, if prompt 6's test shows the race | prompt 6 |

## Appendix C: ALLOWED_DIFFERENCES seed list (prompt 2, `tests/test_schema_parity.py`)

| object | SQLite | PostgreSQL | reason |
|---|---|---|---|
| version tracking | `PRAGMA user_version` | `schema_migrations` table | 5.4 |
| internal tables | `sqlite_sequence` | none | AUTOINCREMENT bookkeeping |
| id columns | `INTEGER PRIMARY KEY AUTOINCREMENT` | `bigint GENERATED ALWAYS AS IDENTITY` | 2.2 |
| FK and id-like integer columns | `INTEGER` | `bigint` | 2.4 |
| timestamp columns | `TEXT` with `datetime('now')` / `strftime(...)` defaults | `timestamptz(0)` / `timestamptz(3)` with `eva_now_s()` / `eva_now_ms()` | 2.3 |
| flag columns (7) | `INTEGER` 0/1 | `boolean` | 2.4 |
| REAL columns | `REAL` | `double precision` | 2.4 |
| `content_categories.name` uniqueness | `UNIQUE COLLATE NOCASE` (auto index) | expression index `content_categories_name_key` | 2.7, C1 |
| `ui_languages.seq` | absent (rowid) | identity column, UNIQUE | 2.6 |
| `idx_reviews_supersedes` | plain index | UNIQUE partial (`WHERE supersedes IS NOT NULL`) | 7.1 row 19 |
| `idx_tickets_conversation`, `idx_feedback_conversation` | absent | present | 2.6 |
| trigger bodies | `RAISE(ABORT, msg)` | `eva_refuse(msg)`; compare name, timing, event, column list, condition and message | 3.1 |
| `health_check` CHECK text | written inside the column definition | table CHECK `id = 1` | equivalent |
| storage parameters | none | `autovacuum_*` on 5 tables | 8.1 |
| privileges | none | grant matrix (4.2, 4.3) | tested by the privilege tests, not by parity |
