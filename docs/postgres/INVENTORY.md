# MatiX on SQLite: inventory and frozen baseline (PostgreSQL prompt 0)

Status: 2026-12-11, branch `postgres/0-inventory`. Read-only: no production code changed. Inputs:
`postgres/DESIGN_BRIEF.md`, `postgres/PROMPTS.md`. New files: this document, `tests/support/synth.py`,
`tests/test_baseline_contract.py`, `tests/golden/*.json` (126 files).

Sections 2 and 3 were generated from the schema that `db.init_db()` builds on a fresh temp file, and from an
`ast` walk of `db.py`. I then read every function to add what a regex cannot see. data/eva.db was never opened.

## 0. Differences from the design brief

| Brief says | Measured | Consequence |
|---|---|---|
| db.py 2,205 lines | 2,271 lines (1,948 non-blank), 121,477 bytes | none |
| 30 `CREATE TABLE` | 30 in the migration text, 28 live: migration 3 drops `orders` and `customers` | Postgres baseline has 28 tables |
| 26 migrations | 28 (`PRAGMA user_version` = 28 = `len(db.MIGRATIONS)`) | none |
| 15 indexes | 17 named + 10 automatic (PK/UNIQUE) | section 2 |
| 911 tests, about 110 s | 911 passed in 288.4 s (Windows 11, Python 3.14.3) | budget about 5 min per full run here |
| Sandbox: PG 16 cluster, `pg_lsclusters`, `pg_ctlcluster` | This machine is Windows: none of those exist. Docker Desktop runs `postgres:16` (16.15) | section 8 |
| Timestamps are `YYYY-MM-DD HH:MM:SS` | Two formats: seconds, and milliseconds (`%Y-%m-%d %H:%M:%f`) in 5 places | D2 must keep both formats |
| sqlite3 leaks only in staff.py, app_settings.py, pages | db.py also sniffs an engine message (`create_ticket`) | section 4 |
| `BEGIN IMMEDIATE` serialises migration start-up | It does not: `executescript` commits first and releases the lock (shown below) | pre-existing race, section 5 |

## 1. Baseline

| Fact | Value |
|---|---|
| `pytest -q` (before this branch's tests) | **911 passed in 288.40 s** (4 min 48 s; wall 291 s) |
| `pytest -q` (with this branch) | see "Verification" at the end |
| db.py | 2,271 lines, 1,948 non-blank, 121,477 bytes, 143 functions (127 public) |
| `PRAGMA user_version` after `init_db()` on a fresh temp file | 28 |
| SQLite library / Python | 3.50.4 / 3.14.3 (project `.venv`); `dbstat` is not compiled in |
| Live schema | 28 tables, 25 triggers, 17 named indexes, 10 automatic indexes, 0 views |

## 2. Tables (from the built schema)

Summary of what Postgres must reproduce:

- **Keys**: 19 tables use `INTEGER PRIMARY KEY AUTOINCREMENT` (ids never reused, even after delete). Text keys:
  `eval_cache.cache_key`, `rate_buckets.key`, `settings_values.name`, `staff_activity.email`, `ui_languages.code`,
  `ui_strings.key`; `health_check.id` (single row); `ratings.conversation_id`; composite
  `content_publication_items (publication_id, revision_id)`.
- **Types**: 163 TEXT, 78 INTEGER, 7 REAL columns. Booleans are INTEGER 0/1 (`active`, `enabled`, `hidden`,
  `estimated`, `fallback`). Timestamps are TEXT. JSON is TEXT (`lesson_ids`, `content_revision_ids`, `content_json`,
  `flags`, `tags`, `grounding_flags`, `output_flags`, `source_ids`, `payload`, `answer_models`, `blocked`,
  `row_counts`, `conversation_ids`, `result`).
- **Timestamp defaults**: `datetime('now')` (seconds) on most tables; `strftime('%Y-%m-%d %H:%M:%f','now')`
  (milliseconds) on `budget_alerts.created_at`, `conversation_scores.created_at`, `eval_runs.created_at`,
  `usage_log.created_at`, and `health_check` (via `health_write`). `rate_buckets.updated_at` is a REAL Unix epoch
  (Python `time.time()`).
- **Case-insensitive uniqueness**: only `content_categories.name COLLATE NOCASE`. SQLite NOCASE folds **ASCII
  only**: `create_category("ΏΡΕΣ ΛΕΙΤΟΥΡΓΊΑΣ")` next to "Ώρες λειτουργίας" is accepted today (golden file
  `create_category.json`, `greek_case`). A `lower(name)` index on Postgres would refuse it. Decide in prompt 1
  whether that is a fix or a contract change.
- **Partial indexes**: `idx_conversations_device` (WHERE device_hash IS NOT NULL), `idx_conversations_resume` UNIQUE
  (WHERE resume_hash IS NOT NULL), `idx_ticket_idempotency` UNIQUE (conversation_id, idempotency_key) WHERE
  idempotency_key IS NOT NULL. Postgres supports all three.
- **FK actions that matter for erasure and purge**: CASCADE from conversations to messages, handoff_tickets,
  ratings, feedback (and feedback from messages). SET NULL to usage_log, tool_audit, takeover_events, reviews,
  conversation_scores, lessons.source_conversation_id. RESTRICT inside content. `usage_log.message_id` has **no
  FK** (it keeps an erased message id). The append-only triggers on takeover_events, reviews and
  conversation_scores are `BEFORE UPDATE OF <columns>` that leave out conversation_id, so that SET NULL can run.
  Postgres column triggers behave the same, and referential actions run as the table owner, so a role without
  UPDATE privilege still gets SET NULL.
- **Append-only by convention only (no trigger)**: `usage_log`, `tool_audit`, `erasure_log`, `eval_runs`,
  `budget_alerts`. CLAUDE.md calls usage_log append-only; nothing in the schema enforces it. Postgres
  privileges can.
- **No public writer**: `conversations.verified_customer_id` is read (`find_conversations`,
  `verified_customer_ids`) but no db function sets it; only a test does. `tests/support/synth.py` uses one
  marked raw UPDATE for it.

### Triggers (25): name, event, condition, exact message

Every trigger is `BEFORE`, raises with `RAISE(ABORT, '<message>')` and surfaces as `sqlite3.IntegrityError`
with exactly the message as `str(exc)`.

| table | trigger | event | condition | message |
|---|---|---|---|---|
| `content_categories` | content_categories_no_delete | BEFORE DELETE |  | content is archived, never deleted |
| `content_items` | content_items_no_delete | BEFORE DELETE |  | content is archived, never deleted |
| `content_publication_items` | content_publication_items_no_delete | BEFORE DELETE |  | publications are append-only |
| `content_publication_items` | content_publication_items_no_update | BEFORE UPDATE |  | publications are append-only |
| `content_publications` | content_publications_no_delete | BEFORE DELETE |  | publications are append-only |
| `content_publications` | content_publications_no_update | BEFORE UPDATE |  | publications are append-only |
| `content_revisions` | content_revisions_no_delete | BEFORE DELETE |  | content is archived, never deleted |
| `content_revisions` | content_revisions_no_edit | BEFORE UPDATE OF id, item_id, body, created_at, actor, flags |  | revisions are append-only |
| `conversation_scores` | scores_no_delete | BEFORE DELETE |  | scores are append-only |
| `conversation_scores` | scores_no_update | BEFORE UPDATE OF id, created_at, verdict, judge_model, rubric_hash, cost_usd |  | scores are append-only |
| `lessons` | lessons_case_locked | BEFORE UPDATE OF linked_case_id | `OLD.status != 'proposed'` | the regression case is fixed once approved |
| `lessons` | lessons_no_delete | BEFORE DELETE |  | lessons are archived, never deleted |
| `lessons` | lessons_no_edit | BEFORE UPDATE OF id, text, owner, created_at, token_estimate |  | lesson text is append-only: propose a new lesson |
| `lessons` | lessons_retired_final | BEFORE UPDATE OF status | `OLD.status = 'retired'` | a retired lesson stays retired |
| `reviews` | reviews_no_delete | BEFORE DELETE |  | reviews are append-only |
| `reviews` | reviews_no_update | BEFORE UPDATE OF id, created_at, week, sample_reason, reviewer, tag, severity, disposition, intent, linked_case_id, linked_lesson_id, linked_revision_id, supersedes |  | reviews are append-only |
| `settings_revisions` | settings_revisions_no_delete | BEFORE DELETE |  | settings history is append-only |
| `settings_revisions` | settings_revisions_no_update | BEFORE UPDATE |  | settings history is append-only |
| `takeover_events` | takeover_no_delete | BEFORE DELETE |  | takeover events are append-only |
| `takeover_events` | takeover_no_update | BEFORE UPDATE OF id, created_at, actor, action |  | takeover events are append-only |
| `ui_languages` | ui_languages_no_delete | BEFORE DELETE |  | languages are disabled, never deleted |
| `ui_strings` | ui_strings_no_delete | BEFORE DELETE |  | strings are never deleted |
| `ui_translations` | ui_translations_approved_final | BEFORE UPDATE | `OLD.status = 'approved'` | an approved translation is final |
| `ui_translations` | ui_translations_no_delete | BEFORE DELETE |  | translations are append-only |
| `ui_translations` | ui_translations_no_edit | BEFORE UPDATE OF id, key, lang, text, source_id, created_at, actor |  | translations are append-only: save a new one |

Substrings other code depends on: `staff.friendly_error` maps `"append-only"` and `"never deleted"` (IntegrityError)
and `"locked"` (OperationalError, engine text "database is locked"). Tests match `"never deleted"`, `"append-only"`,
`"fixed once approved"`, `"stays retired"` (tests/test_lessons.py, test_settings.py, test_reviews.py). Three messages
contain neither staff.py substring ("an approved translation is final", "a retired lesson stays retired", "the
regression case is fixed once approved"): staff.py shows them through its generic branch, "The database refused
this change (<raw text>)". Postgres must keep the full messages, not only the two substrings.

### Per table

#### `budget_alerts`

AUTOINCREMENT on the integer primary key.

| column | type | null | default | pk | notes |
|---|---|---|---|---|---|
| id | INTEGER | null |  | 1 |  |
| created_at | TEXT | NOT NULL | `strftime('%Y-%m-%d %H:%M:%f', 'now')` |  |  |
| period | TEXT | NOT NULL |  |  |  |
| level | TEXT | NOT NULL |  |  |  |
| spend_usd | REAL | NOT NULL |  |  |  |
| cap_usd | REAL | NOT NULL |  |  |  |

CHECK: `CHECK (level IN ('alert', 'degraded'))`

Indexes: sqlite_autoindex_budget_alerts_1 (period, level) UNIQUE origin=u

#### `content_categories`

AUTOINCREMENT on the integer primary key.

| column | type | null | default | pk | notes |
|---|---|---|---|---|---|
| id | INTEGER | null |  | 1 |  |
| name | TEXT | NOT NULL |  |  | COLLATE NOCASE |
| position | INTEGER | NOT NULL | `0` |  |  |
| active | INTEGER | NOT NULL | `1` |  |  |
| created_at | TEXT | NOT NULL | `datetime('now')` |  |  |

Indexes: sqlite_autoindex_content_categories_1 (name) UNIQUE origin=u

Triggers:

| trigger | event | condition | message |
|---|---|---|---|
| content_categories_no_delete | BEFORE DELETE |  | ABORT: content is archived, never deleted |

#### `content_items`

AUTOINCREMENT on the integer primary key.

| column | type | null | default | pk | notes |
|---|---|---|---|---|---|
| id | INTEGER | null |  | 1 |  |
| category_id | INTEGER | NOT NULL |  |  |  |
| title | TEXT | NOT NULL |  |  |  |
| position | INTEGER | NOT NULL | `0` |  |  |
| active | INTEGER | NOT NULL | `1` |  |  |
| created_at | TEXT | NOT NULL | `datetime('now')` |  |  |
| language | TEXT | NOT NULL | `'both'` |  |  |
| tags | TEXT | NOT NULL | `'[]'` |  |  |

FKs: category_id -> content_categories(id) ON DELETE RESTRICT ON UPDATE NO ACTION

CHECK: `CHECK (language IN ('el', 'en', 'both'))`

Triggers:

| trigger | event | condition | message |
|---|---|---|---|
| content_items_no_delete | BEFORE DELETE |  | ABORT: content is archived, never deleted |

#### `content_publication_items`

| column | type | null | default | pk | notes |
|---|---|---|---|---|---|
| publication_id | INTEGER | NOT NULL |  | 1 |  |
| revision_id | INTEGER | NOT NULL |  | 2 |  |

FKs: revision_id -> content_revisions(id) ON DELETE RESTRICT ON UPDATE NO ACTION; publication_id -> content_publications(id) ON DELETE RESTRICT ON UPDATE NO ACTION

Indexes: sqlite_autoindex_content_publication_items_1 (publication_id, revision_id) UNIQUE origin=pk

Triggers:

| trigger | event | condition | message |
|---|---|---|---|
| content_publication_items_no_delete | BEFORE DELETE |  | ABORT: publications are append-only |
| content_publication_items_no_update | BEFORE UPDATE |  | ABORT: publications are append-only |

#### `content_publications`

AUTOINCREMENT on the integer primary key.

| column | type | null | default | pk | notes |
|---|---|---|---|---|---|
| id | INTEGER | null |  | 1 |  |
| created_at | TEXT | NOT NULL | `datetime('now')` |  |  |
| actor | TEXT | NOT NULL |  |  |  |
| reason | TEXT | NOT NULL |  |  |  |

Triggers:

| trigger | event | condition | message |
|---|---|---|---|
| content_publications_no_delete | BEFORE DELETE |  | ABORT: publications are append-only |
| content_publications_no_update | BEFORE UPDATE |  | ABORT: publications are append-only |

#### `content_revisions`

AUTOINCREMENT on the integer primary key.

| column | type | null | default | pk | notes |
|---|---|---|---|---|---|
| id | INTEGER | null |  | 1 |  |
| item_id | INTEGER | NOT NULL |  |  |  |
| body | TEXT | NOT NULL |  |  |  |
| created_at | TEXT | NOT NULL | `datetime('now')` |  |  |
| actor | TEXT | null |  |  |  |
| flags | TEXT | null |  |  |  |
| status | TEXT | NOT NULL | `'draft'` |  |  |
| verified_at | TEXT | null |  |  |  |
| verified_by | TEXT | null |  |  |  |
| review_due | TEXT | null |  |  |  |
| expires_at | TEXT | null |  |  |  |
| confidence | TEXT | NOT NULL | `'verified'` |  |  |
| source_ref | TEXT | null |  |  |  |

FKs: item_id -> content_items(id) ON DELETE RESTRICT ON UPDATE NO ACTION

CHECK: `CHECK (status IN ('draft', 'in_review', 'approved', 'retired'))`; `CHECK (confidence IN ('verified', 'unverified'))`

Indexes: idx_revisions_item (item_id, id) origin=c

Triggers:

| trigger | event | condition | message |
|---|---|---|---|
| content_revisions_no_delete | BEFORE DELETE |  | ABORT: content is archived, never deleted |
| content_revisions_no_edit | BEFORE UPDATE OF id, item_id, body, created_at, actor, flags |  | ABORT: revisions are append-only |

#### `conversation_scores`

AUTOINCREMENT on the integer primary key.

| column | type | null | default | pk | notes |
|---|---|---|---|---|---|
| id | INTEGER | null |  | 1 |  |
| created_at | TEXT | NOT NULL | `strftime('%Y-%m-%d %H:%M:%f', 'now')` |  |  |
| conversation_id | INTEGER | null |  |  |  |
| verdict | TEXT | NOT NULL |  |  |  |
| judge_model | TEXT | NOT NULL |  |  |  |
| rubric_hash | TEXT | NOT NULL |  |  |  |
| cost_usd | REAL | NOT NULL |  |  |  |

FKs: conversation_id -> conversations(id) ON DELETE SET NULL ON UPDATE NO ACTION

CHECK: `CHECK (verdict IN ('pass', 'fail', 'unknown'))`

Indexes: idx_scores_created (created_at) origin=c; idx_scores_conversation (conversation_id) origin=c

Triggers:

| trigger | event | condition | message |
|---|---|---|---|
| scores_no_delete | BEFORE DELETE |  | ABORT: scores are append-only |
| scores_no_update | BEFORE UPDATE OF id, created_at, verdict, judge_model, rubric_hash, cost_usd |  | ABORT: scores are append-only |

#### `conversations`

AUTOINCREMENT on the integer primary key.

| column | type | null | default | pk | notes |
|---|---|---|---|---|---|
| id | INTEGER | null |  | 1 |  |
| title | TEXT | NOT NULL | `''` |  |  |
| verified_customer_id | TEXT | null |  |  |  |
| outcome | TEXT | null |  |  |  |
| ended_at | TEXT | null |  |  |  |
| created_at | TEXT | NOT NULL | `datetime('now')` |  |  |
| lesson_ids | TEXT | NOT NULL | `'[]'` |  |  |
| content_revision_ids | TEXT | NOT NULL | `'[]'` |  |  |
| language | TEXT | NOT NULL | `'el'` |  |  |
| deleted_at | TEXT | null |  |  |  |
| client_ip | TEXT | null |  |  |  |
| user_agent | TEXT | null |  |  |  |
| disclosure_shown_at | TEXT | null |  |  |  |
| handoff_reason | TEXT | null |  |  |  |
| publication_id | INTEGER | null |  |  |  |
| seed_renderer_version | INTEGER | NOT NULL | `1` |  |  |
| knowledge_tokens | INTEGER | null |  |  |  |
| resume_hash | TEXT | null |  |  |  |
| device_hash | TEXT | null |  |  |  |

FKs: publication_id -> content_publications(id) ON DELETE NO ACTION ON UPDATE NO ACTION

Indexes: idx_conversations_device (device_hash) origin=c WHERE device_hash IS NOT NULL; idx_conversations_resume (resume_hash) UNIQUE origin=c WHERE resume_hash IS NOT NULL

#### `erasure_log`

AUTOINCREMENT on the integer primary key.

| column | type | null | default | pk | notes |
|---|---|---|---|---|---|
| id | INTEGER | null |  | 1 |  |
| created_at | TEXT | NOT NULL | `strftime('%Y-%m-%d %H:%M:%f', 'now')` |  |  |
| actor | TEXT | null |  |  |  |
| conversation_ids | TEXT | NOT NULL |  |  |  |
| row_counts | TEXT | NOT NULL |  |  |  |

#### `eval_cache`

| column | type | null | default | pk | notes |
|---|---|---|---|---|---|
| cache_key | TEXT | null |  | 1 |  |
| result | TEXT | NOT NULL |  |  |  |
| created_at | TEXT | NOT NULL | `datetime('now')` |  |  |

Indexes: sqlite_autoindex_eval_cache_1 (cache_key) UNIQUE origin=pk

#### `eval_runs`

AUTOINCREMENT on the integer primary key.

| column | type | null | default | pk | notes |
|---|---|---|---|---|---|
| id | INTEGER | null |  | 1 |  |
| created_at | TEXT | NOT NULL | `datetime('now')` |  |  |
| prompt_hash | TEXT | NOT NULL |  |  |  |
| code_hash | TEXT | NOT NULL |  |  |  |
| answer_models | TEXT | NOT NULL |  |  |  |
| judge_model | TEXT | NOT NULL |  |  |  |
| judge_hash | TEXT | NOT NULL |  |  |  |
| lesson_count | INTEGER | NOT NULL |  |  |  |
| renderer_version | INTEGER | NOT NULL |  |  |  |
| price_version | TEXT | NOT NULL |  |  |  |
| case_count | INTEGER | NOT NULL |  |  |  |
| passed | INTEGER | NOT NULL |  |  |  |
| failed | INTEGER | NOT NULL |  |  |  |
| unknown | INTEGER | NOT NULL |  |  |  |
| cached | INTEGER | NOT NULL |  |  |  |
| blocked | TEXT | NOT NULL |  |  |  |
| cost_usd | REAL | NOT NULL |  |  |  |
| lesson_ids | TEXT | null |  |  |  |

#### `feedback`

AUTOINCREMENT on the integer primary key.

| column | type | null | default | pk | notes |
|---|---|---|---|---|---|
| id | INTEGER | null |  | 1 |  |
| message_id | INTEGER | NOT NULL |  |  |  |
| conversation_id | INTEGER | NOT NULL |  |  |  |
| question | TEXT | NOT NULL |  |  |  |
| reply | TEXT | NOT NULL |  |  |  |
| model | TEXT | null |  |  |  |
| value | INTEGER | NOT NULL |  |  |  |
| comment | TEXT | NOT NULL | `''` |  |  |
| status | TEXT | NOT NULL | `'new'` |  |  |
| created_at | TEXT | NOT NULL | `datetime('now')` |  |  |

FKs: conversation_id -> conversations(id) ON DELETE CASCADE ON UPDATE NO ACTION; message_id -> messages(id) ON DELETE CASCADE ON UPDATE NO ACTION

CHECK: `CHECK (value IN (-1, 1))`; `CHECK (status IN ('new', 'approved', 'dismissed'))`

Indexes: sqlite_autoindex_feedback_1 (message_id) UNIQUE origin=u

#### `handoff_tickets`

AUTOINCREMENT on the integer primary key.

| column | type | null | default | pk | notes |
|---|---|---|---|---|---|
| id | INTEGER | null |  | 1 |  |
| conversation_id | INTEGER | NOT NULL |  |  |  |
| reason | TEXT | NOT NULL |  |  |  |
| summary | TEXT | NOT NULL |  |  |  |
| urgency | TEXT | NOT NULL |  |  |  |
| created_at | TEXT | NOT NULL | `datetime('now')` |  |  |
| kind | TEXT | NOT NULL | `'escalation'` |  |  |
| request_type | TEXT | null |  |  |  |
| plate | TEXT | null |  |  |  |
| contact_name | TEXT | null |  |  |  |
| contact_phone | TEXT | null |  |  |  |
| preferred_contact_time | TEXT | null |  |  |  |
| language | TEXT | null |  |  |  |
| payload | TEXT | null |  |  |  |
| idempotency_key | TEXT | null |  |  |  |
| ref | TEXT | null |  |  |  |

FKs: conversation_id -> conversations(id) ON DELETE CASCADE ON UPDATE NO ACTION

Indexes: idx_ticket_ref (ref) UNIQUE origin=c; idx_ticket_idempotency (conversation_id, idempotency_key) UNIQUE origin=c WHERE idempotency_key IS NOT NULL

#### `health_check`

| column | type | null | default | pk | notes |
|---|---|---|---|---|---|
| id | INTEGER | null |  | 1 |  |
| checked_at | TEXT | NOT NULL |  |  |  |

CHECK: `check ( id INTEGER PRIMARY KEY CHECK (id = 1), checked_at TEXT NOT NULL )`; `CHECK (id = 1)`

#### `lessons`

AUTOINCREMENT on the integer primary key.

| column | type | null | default | pk | notes |
|---|---|---|---|---|---|
| id | INTEGER | null |  | 1 |  |
| text | TEXT | NOT NULL |  |  |  |
| active | INTEGER | NOT NULL | `1` |  |  |
| created_at | TEXT | NOT NULL | `datetime('now')` |  |  |
| status | TEXT | NOT NULL | `'proposed'` |  |  |
| owner | TEXT | null |  |  |  |
| approved_by | TEXT | null |  |  |  |
| approved_at | TEXT | null |  |  |  |
| activated_at | TEXT | null |  |  |  |
| retired_by | TEXT | null |  |  |  |
| retired_at | TEXT | null |  |  |  |
| source_conversation_id | INTEGER | null |  |  |  |
| linked_case_id | TEXT | null |  |  |  |
| expires_at | TEXT | null |  |  |  |
| token_estimate | INTEGER | null |  |  |  |
| promoted_revision_id | INTEGER | null |  |  |  |

FKs: promoted_revision_id -> content_revisions(id) ON DELETE NO ACTION ON UPDATE NO ACTION; source_conversation_id -> conversations(id) ON DELETE SET NULL ON UPDATE NO ACTION

CHECK: `CHECK (status IN ('proposed', 'approved', 'active', 'retired'))`

Indexes: idx_lessons_status (status) origin=c

Triggers:

| trigger | event | condition | message |
|---|---|---|---|
| lessons_case_locked | BEFORE UPDATE OF linked_case_id | `OLD.status != 'proposed'` | ABORT: the regression case is fixed once approved |
| lessons_no_delete | BEFORE DELETE |  | ABORT: lessons are archived, never deleted |
| lessons_no_edit | BEFORE UPDATE OF id, text, owner, created_at, token_estimate |  | ABORT: lesson text is append-only: propose a new lesson |
| lessons_retired_final | BEFORE UPDATE OF status | `OLD.status = 'retired'` | ABORT: a retired lesson stays retired |

#### `messages`

AUTOINCREMENT on the integer primary key.

| column | type | null | default | pk | notes |
|---|---|---|---|---|---|
| id | INTEGER | null |  | 1 |  |
| conversation_id | INTEGER | NOT NULL |  |  |  |
| role | TEXT | NOT NULL |  |  |  |
| content_json | TEXT | NOT NULL |  |  |  |
| hidden | INTEGER | NOT NULL | `0` |  |  |
| created_at | TEXT | NOT NULL | `datetime('now')` |  |  |
| model | TEXT | null |  |  |  |
| safety_category | TEXT | null |  |  |  |
| grounding_flags | TEXT | null |  |  |  |
| grounding_reviewed_at | TEXT | null |  |  |  |
| output_flags | TEXT | null |  |  |  |
| status | TEXT | null |  |  |  |
| fallback | INTEGER | null |  |  |  |
| source_ids | TEXT | null |  |  |  |
| staff_actor | TEXT | null |  |  |  |

FKs: conversation_id -> conversations(id) ON DELETE CASCADE ON UPDATE NO ACTION

CHECK: `CHECK (role IN ('user', 'assistant'))`; `CHECK (status IN ('partial'))`

Indexes: idx_messages_conversation (conversation_id, id) origin=c

#### `rate_buckets`

| column | type | null | default | pk | notes |
|---|---|---|---|---|---|
| key | TEXT | null |  | 1 |  |
| tokens | REAL | NOT NULL |  |  |  |
| updated_at | REAL | NOT NULL |  |  |  |

Indexes: sqlite_autoindex_rate_buckets_1 (key) UNIQUE origin=pk

#### `ratings`

| column | type | null | default | pk | notes |
|---|---|---|---|---|---|
| conversation_id | INTEGER | null |  | 1 |  |
| value | INTEGER | NOT NULL |  |  |  |
| created_at | TEXT | NOT NULL | `datetime('now')` |  |  |
| comment | TEXT | NOT NULL | `''` |  |  |

FKs: conversation_id -> conversations(id) ON DELETE CASCADE ON UPDATE NO ACTION

CHECK: `CHECK (value IN (-1, 1))`

#### `reviews`

AUTOINCREMENT on the integer primary key.

| column | type | null | default | pk | notes |
|---|---|---|---|---|---|
| id | INTEGER | null |  | 1 |  |
| created_at | TEXT | NOT NULL | `strftime('%Y-%m-%d %H:%M:%f', 'now')` |  |  |
| conversation_id | INTEGER | null |  |  |  |
| week | TEXT | NOT NULL |  |  |  |
| sample_reason | TEXT | NOT NULL |  |  |  |
| reviewer | TEXT | NOT NULL |  |  |  |
| tag | TEXT | NOT NULL |  |  |  |
| severity | TEXT | null |  |  |  |
| disposition | TEXT | null |  |  |  |
| intent | TEXT | null |  |  |  |
| linked_case_id | TEXT | null |  |  |  |
| linked_lesson_id | INTEGER | null |  |  |  |
| linked_revision_id | INTEGER | null |  |  |  |
| supersedes | INTEGER | null |  |  |  |

FKs: supersedes -> reviews(id) ON DELETE NO ACTION ON UPDATE NO ACTION; linked_revision_id -> content_revisions(id) ON DELETE NO ACTION ON UPDATE NO ACTION; linked_lesson_id -> lessons(id) ON DELETE NO ACTION ON UPDATE NO ACTION; conversation_id -> conversations(id) ON DELETE SET NULL ON UPDATE NO ACTION

CHECK: `CHECK (sample_reason IN ('thumbs_down', 'handoff', 'not_solved', 'abandoned', 'random'))`; `CHECK (tag IN ('wrong_answer', 'hallucination', 'missed_handoff', 'unnecessary_handoff', 'wrong_language', 'tone', 'stale_knowledge', 'missing_knowledge', 'retrieval_miss', 'tool_error', 'rating_noise', 'good'))`; `CHECK (severity IN ('low', 'medium', 'high'))`; `CHECK (disposition IN ('regression_case', 'knowledge_edit', 'lesson', 'routing_change', 'none'))`; `CHECK (tag IN ('good', 'rating_noise') OR (disposition IS NOT NULL AND severity IS NOT NULL))`

Indexes: idx_reviews_supersedes (supersedes) origin=c; idx_reviews_conversation (conversation_id) origin=c

Triggers:

| trigger | event | condition | message |
|---|---|---|---|
| reviews_no_delete | BEFORE DELETE |  | ABORT: reviews are append-only |
| reviews_no_update | BEFORE UPDATE OF id, created_at, week, sample_reason, reviewer, tag, severity, disposition, intent, linked_case_id, linked_lesson_id, linked_revision_id, supersedes |  | ABORT: reviews are append-only |

#### `settings_revisions`

AUTOINCREMENT on the integer primary key.

| column | type | null | default | pk | notes |
|---|---|---|---|---|---|
| id | INTEGER | null |  | 1 |  |
| created_at | TEXT | NOT NULL | `strftime('%Y-%m-%d %H:%M:%S', 'now')` |  |  |
| name | TEXT | NOT NULL |  |  |  |
| old_display | TEXT | null |  |  |  |
| new_display | TEXT | null |  |  |  |
| actor | TEXT | NOT NULL |  |  |  |
| reason | TEXT | NOT NULL |  |  |  |

Triggers:

| trigger | event | condition | message |
|---|---|---|---|
| settings_revisions_no_delete | BEFORE DELETE |  | ABORT: settings history is append-only |
| settings_revisions_no_update | BEFORE UPDATE |  | ABORT: settings history is append-only |

#### `settings_values`

| column | type | null | default | pk | notes |
|---|---|---|---|---|---|
| name | TEXT | null |  | 1 |  |
| value | TEXT | NOT NULL |  |  |  |
| updated_at | TEXT | NOT NULL | `strftime('%Y-%m-%d %H:%M:%S', 'now')` |  |  |

Indexes: sqlite_autoindex_settings_values_1 (name) UNIQUE origin=pk

#### `staff_activity`

| column | type | null | default | pk | notes |
|---|---|---|---|---|---|
| email | TEXT | null |  | 1 |  |
| last_seen | TEXT | NOT NULL |  |  |  |

Indexes: sqlite_autoindex_staff_activity_1 (email) UNIQUE origin=pk

#### `takeover_events`

AUTOINCREMENT on the integer primary key.

| column | type | null | default | pk | notes |
|---|---|---|---|---|---|
| id | INTEGER | null |  | 1 |  |
| created_at | TEXT | NOT NULL | `datetime('now')` |  |  |
| conversation_id | INTEGER | null |  |  |  |
| actor | TEXT | NOT NULL |  |  |  |
| action | TEXT | NOT NULL |  |  |  |

FKs: conversation_id -> conversations(id) ON DELETE SET NULL ON UPDATE NO ACTION

CHECK: `CHECK (action IN ('pickup', 'reply', 'handback'))`

Indexes: idx_takeover_conversation (conversation_id) origin=c

Triggers:

| trigger | event | condition | message |
|---|---|---|---|
| takeover_no_delete | BEFORE DELETE |  | ABORT: takeover events are append-only |
| takeover_no_update | BEFORE UPDATE OF id, created_at, actor, action |  | ABORT: takeover events are append-only |

#### `tool_audit`

AUTOINCREMENT on the integer primary key.

| column | type | null | default | pk | notes |
|---|---|---|---|---|---|
| id | INTEGER | null |  | 1 |  |
| created_at | TEXT | NOT NULL | `strftime('%Y-%m-%d %H:%M:%f', 'now')` |  |  |
| conversation_id | INTEGER | null |  |  |  |
| tool | TEXT | NOT NULL |  |  |  |
| args_hash | TEXT | NOT NULL |  |  |  |
| status | TEXT | NOT NULL |  |  |  |
| model | TEXT | null |  |  |  |

FKs: conversation_id -> conversations(id) ON DELETE SET NULL ON UPDATE NO ACTION

Indexes: idx_tool_audit_conversation (conversation_id) origin=c

#### `ui_languages`

| column | type | null | default | pk | notes |
|---|---|---|---|---|---|
| code | TEXT | null |  | 1 |  |
| label | TEXT | NOT NULL |  |  |  |
| name_en | TEXT | NOT NULL |  |  |  |
| enabled | INTEGER | NOT NULL | `0` |  |  |
| created_at | TEXT | NOT NULL | `datetime('now')` |  |  |
| created_by | TEXT | NOT NULL |  |  |  |

Indexes: sqlite_autoindex_ui_languages_1 (code) UNIQUE origin=pk

Triggers:

| trigger | event | condition | message |
|---|---|---|---|
| ui_languages_no_delete | BEFORE DELETE |  | ABORT: languages are disabled, never deleted |

#### `ui_strings`

| column | type | null | default | pk | notes |
|---|---|---|---|---|---|
| key | TEXT | null |  | 1 |  |
| note | TEXT | NOT NULL | `''` |  |  |
| created_at | TEXT | NOT NULL | `datetime('now')` |  |  |

Indexes: sqlite_autoindex_ui_strings_1 (key) UNIQUE origin=pk

Triggers:

| trigger | event | condition | message |
|---|---|---|---|
| ui_strings_no_delete | BEFORE DELETE |  | ABORT: strings are never deleted |

#### `ui_translations`

AUTOINCREMENT on the integer primary key.

| column | type | null | default | pk | notes |
|---|---|---|---|---|---|
| id | INTEGER | null |  | 1 |  |
| key | TEXT | NOT NULL |  |  |  |
| lang | TEXT | NOT NULL |  |  |  |
| text | TEXT | NOT NULL |  |  |  |
| status | TEXT | NOT NULL | `'pending'` |  |  |
| source_id | INTEGER | null |  |  |  |
| created_at | TEXT | NOT NULL | `datetime('now')` |  |  |
| actor | TEXT | NOT NULL |  |  |  |
| reviewed_by | TEXT | null |  |  |  |
| reviewed_at | TEXT | null |  |  |  |

FKs: source_id -> ui_translations(id) ON DELETE NO ACTION ON UPDATE NO ACTION; lang -> ui_languages(code) ON DELETE NO ACTION ON UPDATE NO ACTION; key -> ui_strings(key) ON DELETE NO ACTION ON UPDATE NO ACTION

CHECK: `CHECK (status IN ('pending', 'under_review', 'approved'))`

Indexes: idx_ui_translations (lang, key, status) origin=c

Triggers:

| trigger | event | condition | message |
|---|---|---|---|
| ui_translations_approved_final | BEFORE UPDATE | `OLD.status = 'approved'` | ABORT: an approved translation is final |
| ui_translations_no_delete | BEFORE DELETE |  | ABORT: translations are append-only |
| ui_translations_no_edit | BEFORE UPDATE OF id, key, lang, text, source_id, created_at, actor |  | ABORT: translations are append-only: save a new one |

#### `usage_log`

AUTOINCREMENT on the integer primary key.

| column | type | null | default | pk | notes |
|---|---|---|---|---|---|
| id | INTEGER | null |  | 1 |  |
| created_at | TEXT | NOT NULL | `strftime('%Y-%m-%d %H:%M:%f', 'now')` |  |  |
| conversation_id | INTEGER | null |  |  |  |
| message_id | INTEGER | null |  |  |  |
| provider | TEXT | NOT NULL |  |  |  |
| model | TEXT | NOT NULL |  |  |  |
| purpose | TEXT | NOT NULL |  |  |  |
| input_tokens | INTEGER | NOT NULL | `0` |  |  |
| output_tokens | INTEGER | NOT NULL | `0` |  |  |
| cache_read_tokens | INTEGER | NOT NULL | `0` |  |  |
| cache_write_tokens | INTEGER | NOT NULL | `0` |  |  |
| cost_usd | REAL | NOT NULL | `0` |  |  |
| estimated | INTEGER | NOT NULL | `0` |  |  |
| reason | TEXT | null |  |  |  |
| turn_id | TEXT | null |  |  |  |
| attempt_no | INTEGER | null |  |  |  |
| provider_request_id | TEXT | null |  |  |  |
| escalated_from | TEXT | null |  |  |  |
| status | TEXT | null |  |  |  |
| error_class | TEXT | null |  |  |  |
| http_status | INTEGER | null |  |  |  |
| ttft_ms | INTEGER | null |  |  |  |
| total_ms | INTEGER | null |  |  |  |
| cache_write_5m_tokens | INTEGER | null |  |  |  |
| cache_write_1h_tokens | INTEGER | null |  |  |  |
| stop_reason | TEXT | null |  |  |  |
| tool_calls_count | INTEGER | null |  |  |  |
| price_version | TEXT | null |  |  |  |
| variant_id | TEXT | null |  |  |  |
| response_model | TEXT | null |  |  |  |
| error_kind | TEXT | null |  |  |  |
| retry_after_ms | INTEGER | null |  |  |  |
| thinking_blocks | INTEGER | null |  |  |  |
| visible_output_est | INTEGER | null |  |  |  |
| thinking_tokens | INTEGER | null |  |  |  |

FKs: conversation_id -> conversations(id) ON DELETE SET NULL ON UPDATE NO ACTION

CHECK: `CHECK (purpose IN ('screen', 'reply'))`; `CHECK (status IN ('ok', 'error', 'partial', 'cancelled', 'loop_guard'))`; `CHECK (error_kind IN ('retryable', 'non_retryable', 'provider_disabled'))`

Indexes: idx_usage_turn (turn_id) origin=c; idx_usage_conversation (conversation_id) origin=c; idx_usage_created (created_at) origin=c

## 3. SQL statements and SQLite-isms

All production SQL is in db.py. A grep of every non-test .py file for SELECT/INSERT INTO/UPDATE ... SET/DELETE
FROM finds nothing outside db.py. `sqlite3` is imported outside db.py only to catch errors (section 4). Test
code holds about 71 lines of raw SQL (PRAGMA checks, backdating, trigger probes), listed as debt for prompt 2.

Whole-file counts (db.py, migrations included): AUTOINCREMENT 19, `datetime(` 30, `strftime(` 14, `date(` 7,
`json_each` 13, `json_type` 1, `instr` 1 (migration only), COLLATE NOCASE 1, INSERT OR IGNORE 1 (migration only),
INSERT OR REPLACE 1, ON CONFLICT 8, `excluded.` 9, group_concat 2, PRAGMA 36, rowid 1, RAISE 25,
`LIMIT ?` 12, BEGIN IMMEDIATE 3, lastrowid 15, rowcount 3, executescript 1, executemany 1, backup() 1,
`except sqlite3.*` 3.

### 3a. Mechanical tags per function (generated)

| line | function | execute calls | mechanical tags |
|---|---|---|---|
| 658 | `connect` | 7 | PRAGMA, BEGIN IMMEDIATE, in_transaction, sqlite3.Row |
| 686 | `init_db` | 3 | PRAGMA, BEGIN IMMEDIATE, executescript |
| 698 | `create_conversation` | 1 | lastrowid |
| 712 | `resumable_conversation` | 1 | datetime() |
| 724 | `get_conversation` | 1 |  |
| 733 | `list_conversations` | 2 | json_each, LIMIT ? (may be -1) |
| 748 | `remember_device` | 1 | json_each |
| 756 | `device_conversations` | 1 | LIMIT ? (may be -1) |
| 764 | `forget_device` | 1 |  |
| 770 | `set_conversation_language` | 1 |  |
| 775 | `set_handoff_reason` | 1 |  |
| 782 | `delete_conversation` | 1 | datetime() |
| 789 | `append_messages` | 1 | lastrowid |
| 814 | `list_grounding_flags` | 1 | LIMIT ? (may be -1) |
| 827 | `mark_grounding_reviewed` | 1 | datetime() |
| 834 | `load_messages` | 1 |  |
| 847 | `end_conversation` | 1 | datetime() |
| 855 | `outcome_stats` | 1 |  |
| 863 | `purge_older_than` | 2 | datetime(), rowcount |
| 878 | `checkpoint` | 1 | PRAGMA |
| 890 | `backup_to` | 0 | backup() |
| 901 | `verify_backup` | 4 | PRAGMA |
| 914 | `health_write` | 1 | strftime(), ON CONFLICT, excluded. |
| 921 | `last_success_by_provider` | 1 |  |
| 937 | `find_conversations` | 3 |  |
| 961 | `verified_customer_ids` | 1 |  |
| 997 | `export_conversations` | 5 | json_each |
| 1027 | `erase_conversations` | 3 | json_each |
| 1042 | `list_erasures` | 1 | LIMIT ? (may be -1) |
| 1058 | `request_number` | 1 |  |
| 1065 | `create_ticket` | 2 | lastrowid, sqlite3.* except, error text sniff |
| 1092 | `ticket_by_key` | 1 |  |
| 1100 | `record_tool_call` | 1 |  |
| 1107 | `list_tool_calls` | 2 |  |
| 1117 | `list_tickets` | 2 | LIMIT ? (may be -1) |
| 1129 | `save_rating` | 1 | datetime(), ON CONFLICT, excluded. |
| 1139 | `list_ratings` | 1 | LIMIT ? (may be -1) |
| 1147 | `save_feedback` | 1 | datetime(), ON CONFLICT, excluded. |
| 1158 | `list_feedback` | 1 | LIMIT ? (may be -1) |
| 1173 | `count_tickets` | 1 |  |
| 1178 | `count_feedback` | 1 |  |
| 1183 | `get_feedback` | 1 |  |
| 1189 | `dismiss_feedback` | 1 |  |
| 1200 | `propose_lesson` | 2 | lastrowid |
| 1214 | `_lesson` | 1 |  |
| 1221 | `link_lesson_case` | 1 |  |
| 1229 | `approve_lesson` | 1 |  |
| 1246 | `lesson_usage` | 1 |  |
| 1254 | `activate_lesson` | 2 | datetime() |
| 1275 | `active_lessons` | 1 |  |
| 1283 | `list_lessons` | 1 |  |
| 1289 | `lessons_by_ids` | 1 | json_each |
| 1299 | `retire_lesson` | 1 |  |
| 1311 | `promote_lesson` | 2 |  |
| 1326 | `accuracy_stats` | 1 | bool arithmetic SUM(x = y) |
| 1338 | `list_categories` | 1 |  |
| 1351 | `create_category` | 2 | lastrowid, sqlite3.* except |
| 1363 | `update_category` | 2 | sqlite3.* except |
| 1379 | `list_items` | 1 |  |
| 1406 | `_insert_revision` | 1 | lastrowid |
| 1412 | `_insert_item` | 2 | lastrowid |
| 1424 | `update_item` | 1 |  |
| 1436 | `add_revision` | 1 |  |
| 1460 | `move_revision` | 1 | json_each, rowcount |
| 1472 | `approve_revision` | 2 |  |
| 1498 | `_publish` | 2 | lastrowid |
| 1507 | `published_snapshot` | 2 |  |
| 1522 | `publish_preview` | 1 | IS NOT (null-safe) |
| 1537 | `list_publications` | 1 | LIMIT ? (may be -1) |
| 1545 | `expiry_queue` | 1 | datetime() |
| 1560 | `unverified_items` | 1 |  |
| 1573 | `never_verified` | 1 |  |
| 1587 | `list_revisions` | 1 |  |
| 1600 | `content_by_revision_ids` | 1 | json_each |
| 1612 | `content_is_empty` | 1 |  |
| 1617 | `import_content` | 1 | lastrowid |
| 1650 | `record_usage` | 1 | executemany |
| 1660 | `usage_by_model` | 1 | date() |
| 1674 | `usage_by_day` | 1 | date() |
| 1685 | `usage_rows` | 1 | date() |
| 1692 | `admin_conversations` | 1 | date(), group_concat, LIMIT ? (may be -1) |
| 1709 | `message_timeline` | 1 |  |
| 1730 | `_holder` | 2 | datetime() |
| 1744 | `last_staff_message_id` | 1 |  |
| 1756 | `_event` | 1 |  |
| 1772 | `staff_reply` | 1 | lastrowid |
| 1796 | `takeover_events` | 1 |  |
| 1803 | `open_handoffs` | 1 | group_concat |
| 1825 | `staff_seen` | 3 | datetime(), ON CONFLICT, excluded. |
| 1842 | `staff_idle` | 1 |  |
| 1853 | `spend_between` | 1 |  |
| 1860 | `conversation_spend` | 1 |  |
| 1869 | `record_eval_run` | 1 | lastrowid |
| 1881 | `list_eval_runs` | 1 |  |
| 1889 | `get_eval_result` | 1 |  |
| 1895 | `put_eval_result` | 1 | INSERT OR REPLACE |
| 1901 | `record_budget_alert` | 1 | ON CONFLICT, rowcount |
| 1909 | `list_budget_alerts` | 1 | LIMIT ? (may be -1) |
| 1914 | `take_token` | 2 | ON CONFLICT, excluded. |
| 1928 | `reset_bucket` | 1 |  |
| 1934 | `thinking_billing_stats` | 1 | date() |
| 1970 | `add_review` | 3 | lastrowid |
| 1990 | `current_reviews` | 2 | json_each |
| 2004 | `review_history` | 1 |  |
| 2016 | `unscored_closed_conversations` | 1 |  |
| 2026 | `add_score` | 1 | lastrowid |
| 2033 | `score_spend_since` | 1 |  |
| 2040 | `latest_scores` | 1 |  |
| 2050 | `conversation_facts` | 1 | json_type |
| 2089 | `repeat_contacts` | 1 |  |
| 2104 | `repeat_contacts_by_device` | 1 |  |
| 2118 | `settings_overrides` | 1 |  |
| 2124 | `settings_version` | 1 |  |
| 2130 | `set_setting` | 3 | strftime(), ON CONFLICT, excluded. |
| 2142 | `settings_history` | 1 | LIMIT ? (may be -1) |
| 2150 | `usage_breakdown` | 1 | date() |
| 2161 | `reply_sources` | 1 |  |
| 2169 | `tool_counts` | 1 |  |
| 2178 | `ui_languages` | 1 | rowid |
| 2186 | `add_ui_language` | 2 |  |
| 2195 | `set_ui_language_enabled` | 1 |  |
| 2200 | `ensure_ui_strings` | 5 | datetime(), lastrowid |
| 2220 | `ui_text` | 1 |  |
| 2228 | `ui_translation_rows` | 2 |  |
| 2252 | `add_ui_translation` | 2 | lastrowid |
| 2261 | `ui_translation` | 1 |  |
| 2267 | `set_ui_translation_status` | 1 | datetime() |

### 3b. What the regex cannot see: per function, read by hand

Legend: **PG-error** = fails on Postgres as written; **PG-diff** = runs but returns something different;
**port** = needs a mechanical rewrite only.

| function | finding | class |
|---|---|---|
| `connect` | `isolation_level=None` autocommit + explicit `BEGIN IMMEDIATE`; PRAGMAs foreign_keys, busy_timeout 5000, journal_mode WAL, secure_delete per connection; `sqlite3.Row` | port (backend hook) |
| `init_db` | `PRAGMA user_version` + `executescript`: **the IMMEDIATE lock is released by executescript before the migration runs** (see section 5) | port + latent bug |
| `create_conversation`, `append_messages`, `propose_lesson`, `create_category`, `_insert_item`, `_insert_revision`, `_publish`, `import_content`, `create_ticket`, `staff_reply`, `record_eval_run`, `add_review`, `add_score`, `ensure_ui_strings`, `add_ui_translation` | `lastrowid` (15 uses) | port: `RETURNING id` |
| `append_messages` | relies on the last inserted id only; the scaled generator assumes ids within one call are consecutive (true under SQLite's single writer, **not** guaranteed with Postgres identity under concurrency) | note |
| `list_tickets` | default `limit=-1` means "no limit" in SQLite. **PG-error**: `LIMIT -1` is refused. Callers: chatbot.py:318/428/1040, app.py:365, evals | PG-error |
| `list_conversations`, `remember_device`, `export_conversations`, `erase_conversations` (+ `_ERASE_COUNTS`), `lessons_by_ids`, `move_revision`, `content_by_revision_ids`, `current_reviews` | `IN (SELECT value FROM json_each(?))` with a JSON text parameter | port: `= ANY(%s)` |
| `verified_customer_ids` | builds `IN (?,?,...)` placeholder text (placeholders only, values bound) | port |
| `resumable_conversation`, `_holder` | `datetime('now', '-<float> minutes')`, e.g. `'-30.0 minutes'`; compared as TEXT with stored seconds-format strings | port: computed UTC parameter |
| `delete_conversation`, `mark_grounding_reviewed`, `end_conversation`, `save_rating`, `save_feedback`, `staff_seen`, `ensure_ui_strings`, `set_ui_translation_status` | `datetime('now')` written into TEXT columns (seconds format) | port, keep format (D2) |
| `health_write`, `set_setting` | `strftime('%Y-%m-%d %H:%M:%f','now')` (ms) and `strftime('%Y-%m-%d %H:%M:%S','now')` | port, keep format |
| `purge_older_than` | `datetime('now', '-N days')`; `rowcount` of the conversations DELETE (cascades not counted); `rate_buckets.updated_at < time.time() - 86400` (REAL); then `checkpoint()` | port |
| `activate_lesson` | `expires_at = datetime(?, '+90 days')` computed in SQL from a Python string | port: compute in Python |
| `expiry_queue` | `datetime(?, '+N days')`; `review_due` (date-only text, e.g. '2090-06-01') compared with a datetime string; `ORDER BY COALESCE(expires_at, review_due)` mixes the two formats | PG-diff unless both are one type |
| `usage_by_model`, `usage_by_day`, `usage_rows`, `admin_conversations`, `thinking_billing_stats`, `usage_breakdown` | `date(?, '+1 day')` and `date(created_at)`; `created_at` (ms format) compared with 'YYYY-MM-DD' strings | port |
| `usage_by_model` | `ORDER BY cost_usd DESC` on a SUM that can be NULL: SQLite puts NULL last in DESC, **Postgres first** | PG-diff: add NULLS LAST |
| `list_feedback` | `SELECT f.*, c.client_ip, c.user_agent ... GROUP BY f.id`: bare columns of the joined table | **PG-error** (`c.*` not functionally dependent on f.id) |
| `admin_conversations`, `message_timeline`, `open_handoffs` | `GROUP BY <pk>` with other columns of the same table: allowed by Postgres (functional dependency) | ok |
| `admin_conversations`, `open_handoffs` | `GROUP_CONCAT(DISTINCT u.model)`, `GROUP_CONCAT(t.urgency)`: order undefined (the contract sorts models; urgency is reduced by min() in Python) | port: `string_agg` |
| `accuracy_stats` | `SUM(value = 1)` sums a boolean | **PG-error** (`sum(boolean)` does not exist) |
| `list_categories`, `list_items` | `WHERE c.active = 1 OR ?` with an INTEGER parameter in boolean context | **PG-error** |
| `ui_languages` | `WHERE enabled >= ?` (int as boolean) and **`ORDER BY rowid`**: Postgres has no rowid, and the PK is TEXT `code` | **PG-error**; needs an explicit order column |
| `conversation_facts` | `json_type(content_json) = 'text'` means "the user turn is a plain string" (JSON1 returns 'text'; Postgres `jsonb_typeof` returns 'string') | port, careful |
| `conversation_facts`, `review_history`, `thinking_billing_stats`, `usage_breakdown` | `EXISTS(...)`, `(x > 0)`, `x IS NOT NULL` as columns return **INTEGER 0/1** (golden: `has_ticket: 1`, `with_thinking: 1`, `fallback: 0`) | PG-diff: Postgres returns true/false |
| `spend_between`, `conversation_spend`, `score_spend_since`, `admin_conversations`, `message_timeline` | `COALESCE(SUM(real), 0)` is **int 0** when empty (golden `spend_between.json`), a float otherwise | PG-diff: Postgres gives 0.0 or numeric |
| `thinking_billing_stats` | `AVG()` of INTEGER columns: float in both, but Postgres `avg(integer)` is `numeric` (Decimal in psycopg) | PG-diff |
| `publish_preview` | `a.id IS NOT p.revision_id` (null-safe compare) | port: `IS DISTINCT FROM` |
| `_publish` | `INSERT ... SELECT ?, MAX(id) ... GROUP BY item_id`: an untyped parameter in a SELECT list | port: cast the parameter |
| `put_eval_result` | `INSERT OR REPLACE` (delete then insert: `created_at` resets) | port: `ON CONFLICT DO UPDATE` setting the same columns |
| `health_write`, `save_rating`, `save_feedback`, `staff_seen`, `take_token`, `set_setting` | `ON CONFLICT(col) DO UPDATE SET x = excluded.x`: same syntax in Postgres (`EXCLUDED`) | ok |
| `record_budget_alert` | `ON CONFLICT DO NOTHING` + `rowcount == 1` | ok in psycopg |
| `move_revision` | `rowcount != 1` decides the error | ok |
| `create_ticket` | catches `sqlite3.IntegrityError` and checks `"handoff_tickets.ref" in str(exc)`: **engine text** | PG-diff: Postgres says `duplicate key value violates unique constraint "idx_ticket_ref"`; match on the constraint name |
| `create_category`, `update_category` | any `sqlite3.IntegrityError` becomes `ValueError(DUPLICATE_CATEGORY)` (also a NOT NULL or FK failure would) | port to db.IntegrityError |
| `list_ratings` | `ORDER BY created_at DESC` with second resolution: ties order by rowid scan, not by a rule | PG-diff on ties; the contract sorts this one |
| `reply_sources` | **no ORDER BY**: result order is SQLite's rowid scan | PG-diff; the contract sorts it |
| `tool_counts` | `ORDER BY 3 DESC` (count): ties unordered | PG-diff on ties |
| `ui_translation_rows`, `accuracy_stats`, `usage_by_day`, `thinking_billing_stats` | `ORDER BY` on TEXT uses SQLite BINARY (byte order). Postgres here is `en_US.utf8`: case, `_` and Greek sort differently | PG-diff: `COLLATE "C"` or accept |
| `find_conversations`, `repeat_contacts*` | matching is in Python (`_contact_key`, `plate_key`), because SQLite `lower()` is ASCII-only | ok, keep in Python |
| `checkpoint`, `backup_to`, `verify_backup` | `PRAGMA wal_checkpoint(TRUNCATE)`, `conn.backup()`, `PRAGMA integrity_check` on a `mode=ro` URI | backend hooks (prompt 3) |
| implicit coercion | `link_lesson_case` stores `str(case_id)`; `erase_conversations` and `verified_customer_ids` int() their ids; `find_conversations(conversation_id='5')` relies on INTEGER affinity (psycopg sends str as untyped, to verify in prompt 5) | verify |

## 4. Code that catches sqlite3 errors or reads exception text

| where | catches | what it does | depends on |
|---|---|---|---|
| staff.py:122-134 `friendly_error` | `PermissionError`/`ValueError` (not sqlite3.Error), `sqlite3.OperationalError`, `sqlite3.IntegrityError` | maps to a staff message; the generic IntegrityError branch **shows the raw engine text** to staff | substrings "locked", "append-only", "never deleted" |
| app_settings.py:454-457 `refresh` | `sqlite3.OperationalError` from `db.settings_version()` | treats "no such table" (database not migrated) as "nothing to apply" | the class only |
| pages/admin.py:150, 369, 379 | `(ValueError, sqlite3.Error)` | `friendly_error(exc)` | via staff.py |
| pages/feedback.py:67 | `(ValueError, sqlite3.Error)` | `friendly_error(exc)` | via staff.py |
| pages/lessons.py:35 | `(ValueError, sqlite3.Error)` | `friendly_error(exc)` | via staff.py |
| pages/review.py:102 | `(ValueError, sqlite3.Error)` | `friendly_error(exc)` | via staff.py |
| pages/translations.py:35 | `(PermissionError, ValueError, OSError, sqlite3.Error)` | `friendly_error(exc)` | via staff.py |
| db.py:1087 `create_ticket` | `sqlite3.IntegrityError` | retries a ref clash | `"handoff_tickets.ref" in str(exc)` (engine text) |
| db.py:1359 `create_category`, db.py:1375 `update_category` | `sqlite3.IntegrityError` | `ValueError(DUPLICATE_CATEGORY)` | the class only |
| tests (13 files) | `pytest.raises(sqlite3.IntegrityError[, match=...])` | trigger probes | messages in section 2 |

Nothing else reads `str(exc)` of a database error. chatbot.py and ops.py never catch sqlite3.

## 5. Concurrency map: what BEGIN IMMEDIATE (and unique indexes) guarantee today

Today every write opens `BEGIN IMMEDIATE`: one writer at a time across threads and processes, and a read inside
the write transaction sees a state no one else can change until commit. Plain reads run in autocommit (WAL
snapshot per statement). Postgres READ COMMITTED gives neither: two transactions can read the same state and
both write.

| # | write path | invariant | how SQLite enforces it today | what Postgres needs |
|---|---|---|---|---|
| 1 | Ticket idempotency: chatbot.py:1038 `ticket_by_key` → `create_ticket(..., idempotency_key)` | one ticket per (conversation, idempotency key) | `create_ticket` re-reads the key inside its IMMEDIATE tx; **plus** UNIQUE partial index `idx_ticket_idempotency` | the unique index already suffices: `INSERT ... ON CONFLICT (conversation_id, idempotency_key) WHERE idempotency_key IS NOT NULL DO NOTHING RETURNING id`, else select |
| 2 | Ticket cap: chatbot.py:1040-1043 `len(list_tickets(cid)) >= MAX_TICKETS_PER_CONVERSATION`, then `create_ticket` | at most N tickets per conversation | **not enforced across processes even today**: the count is a separate read before `create_ticket`'s transaction. In practice one Streamlit session handles one conversation at a time | count inside `create_ticket` with `SELECT ... FROM conversations WHERE id = ? FOR UPDATE` (lock the parent row), or a per-conversation advisory lock |
| 3 | Ticket ref: `create_ticket` retry on `idx_ticket_ref` clash | refs unique | UNIQUE index + retry by message sniff | same index; retry on the constraint name (SQLSTATE 23505); a failed INSERT aborts the Postgres tx, so retry in a SAVEPOINT |
| 4 | Two-person approval: `approve_revision` | approver != author when CONTENT_TWO_PERSON; only in_review/approved can be approved | read row + UPDATE in one IMMEDIATE tx; author is immutable (trigger `content_revisions_no_edit`) | author cannot change, so the check is race-free; guard the status in the UPDATE (`WHERE id = ? AND status IN (...)`) and check rowcount, or `FOR UPDATE` |
| 5 | Lesson approval: `approve_lesson` | approver != owner, case linked, status proposed | read + UPDATE in one IMMEDIATE tx; owner/case immutable after proposed (triggers) | `SELECT ... FOR UPDATE` on the lesson, or conditional UPDATE + rowcount |
| 6 | Publish pointer: `publish`/`_publish` | each publication is a consistent set: latest approved revision per item at one instant; ids strictly increasing | IMMEDIATE tx around INSERT publication + INSERT...SELECT | the INSERT...SELECT is one statement (one snapshot); identity ids are increasing but can have gaps. `published_snapshot` reads `MAX(id)` then the rows (two statements, safe since a publication's rows are written with it). Add a transaction-scoped advisory lock to serialise publishers if "never mixes" must hold against a concurrent approve |
| 7 | Lesson caps: `activate_lesson` | active count <= LESSON_MAX_ACTIVE and tokens <= LESSON_MAX_TOKENS | count + UPDATE in one IMMEDIATE tx (the docstring says so) | **needs serialisation**: advisory lock (one key for "lesson activation") or SERIALIZABLE with retry; `FOR UPDATE` on the counted rows does not stop a new row joining |
| 8 | Lesson expiry | `active_lessons(now)` excludes expired rows; expired stay counted in caps until retired | pure read; expiry is a timestamp compare | none (read) |
| 9 | Lesson retire final / case fixed | retired stays retired | triggers | plpgsql triggers |
| 10 | Takeover pickup: `pickup` | at most one holder per conversation | `_holder()` read + INSERT pickup in one IMMEDIATE tx | lock the conversation row `FOR UPDATE` (or advisory lock on the conversation id) before `_holder` |
| 11 | Takeover reply/handback: `staff_reply`, `handback` | only the holder writes | same pattern | same lock |
| 12 | Takeover idle release | holder idle > STAFF_IDLE_MINUTES releases | derived at read time, no write | none |
| 13 | Rate buckets: `take_token` | no lost update; tokens never < 0 beyond one take | read + upsert in one IMMEDIATE tx (docstring) | `SELECT ... FOR UPDATE` (row may not exist: insert-if-missing first with ON CONFLICT DO NOTHING, then lock), or one atomic `INSERT ... ON CONFLICT DO UPDATE SET tokens = LEAST(...)` computing in SQL |
| 14 | usage_log attempt_no: chatbot.py:529 `len(self._usage) + 1` | unique (turn_id, attempt_no) | **in-memory per ChatBot turn**, no DB constraint (`idx_usage_turn` is not unique) | nothing changes; optional UNIQUE (turn_id, attempt_no) as a guard (prompt 6) |
| 15 | Settings revisions: `set_setting` | override and its history row commit together; `settings_version()` = MAX(id) changes on every change | one IMMEDIATE tx | one transaction suffices; version = MAX(id) still increases (gaps allowed) |
| 16 | Staff activity: `staff_seen` | expired session is deleted and reported once | SELECT + DELETE/UPSERT in one IMMEDIATE tx | `DELETE ... WHERE email = ? AND last_seen < ? RETURNING 1`, then upsert; or FOR UPDATE |
| 17 | Content revision numbering: `_insert_revision`, `add_revision` "unchanged" check, `promote_lesson` `MAX(id)` read-back | revision ids increase per item; no duplicate identical consecutive revision | AUTOINCREMENT + read-then-insert in IMMEDIATE tx | ids from identity (gaps fine; nothing assumes gapless). The "unchanged" check is a soft rule: two editors saving the same text concurrently could add two equal drafts (harmless); `promote_lesson` should use RETURNING instead of `MAX(id)` |
| 18 | Category / item positions: `create_category`, `_insert_item` `MAX(position) + 1` | positions roughly increasing | read-then-insert in IMMEDIATE tx; no unique on position | duplicates are harmless (ordering also by id) |
| 19 | Review supersede: `add_review` | a finding is corrected at most once | read "already corrected" + INSERT in IMMEDIATE tx; **no unique index on reviews.supersedes** | add a partial UNIQUE index on supersedes (NOT NULL) or lock the superseded row |
| 20 | UI language/string creation: `add_ui_language`, `ensure_ui_strings` | no duplicate code/key | check + insert in IMMEDIATE tx; PK backstop | PK backstop gives IntegrityError instead of the ValueError on a race; `ON CONFLICT DO NOTHING` + rowcount |
| 21 | Feedback re-rating, ratings: `save_feedback`, `save_rating` | one row per message / conversation | UNIQUE + ON CONFLICT | same |
| 22 | Budget alert once: `record_budget_alert` | an alert is recorded once per (period, level) | UNIQUE + ON CONFLICT DO NOTHING | same |
| 23 | Erasure and purge: `erase_conversations`, `purge_older_than` | counts and deletion consistent; erasure_log row with the deletion | one IMMEDIATE tx | one transaction; counts may differ from rows deleted if concurrent inserts land between the COUNT and the DELETE (use `DELETE ... RETURNING` or REPEATABLE READ) |
| 24 | Migration start-up: `init_db` | each migration applied exactly once | `_INIT_LOCK` (threads) + `BEGIN IMMEDIATE` (processes). **Measured: `conn.executescript()` commits the open transaction first, releasing the IMMEDIATE lock before the migration runs** (Python 3.14.3: `in_transaction` goes False, a second connection then gets BEGIN IMMEDIATE). Two processes starting on an old database can both run migration N; the second fails (e.g. duplicate column) and that process errors at start-up | `pg_advisory_lock` around read-version + apply, one transaction per migration (prompt 4). The SQLite race is pre-existing and not fixed here |

## 6. Data profile (synthetic)

Generator: `tests/support/synth.py` `build_scaled()`, via `python -m tests.support.synth --scale ... --out <scratch>`.
It writes through the public db.* API only, on the real first-run knowledge (`ensure_default_content`) and UI
text. Proportions (assumptions, not measurements of production): 10 messages per conversation (5 turns);
30% of assistant rows carry a replayed thinking block (about 150 words); 20% a tool call (one tool_audit row);
one screening plus 1.15 reply usage rows per turn; tickets 5%, ratings 10%, reply feedback 3%, takeover 2%
(pickup, reply, handback), reviews 1%, scores 20%, device link 10%, soft-deleted 3%; 20 lessons, 50 setting
changes. Sizes: this SQLite has no `dbstat`, so "payload" is the summed byte length of every stored value (8 bytes
per number); the file size includes indexes and page overhead.

Measured build time and file size per scale (Windows 11 laptop SSD, one write transaction per db call, so the build time reflects the API, not bulk loading):

| scale | messages | build seconds | SQLite file MB | bytes of file per message |
|---|---|---|---|---|
| small | 1,004 | 3 | 3.2 | 3,182 |
| 100k | 100,206 | 335 | 270.3 | 2,698 |
| 1m | 1,002,017 | 2,850 | 2,711.9 | 2,706 |

| table | small rows | small payload MB | 100k rows | 100k payload MB | 1m rows | 1m payload MB |
|---|---|---|---|---|---|---|
| budget_alerts | 0 | 0.0 | 0 | 0.0 | 0 | 0.0 |
| content_categories | 7 | 0.0 | 7 | 0.0 | 7 | 0.0 |
| content_items | 23 | 0.0 | 23 | 0.0 | 23 | 0.0 |
| content_publication_items | 23 | 0.0 | 23 | 0.0 | 23 | 0.0 |
| content_publications | 1 | 0.0 | 1 | 0.0 | 1 | 0.0 |
| content_revisions | 23 | 0.2 | 23 | 0.2 | 23 | 0.2 |
| conversation_scores | 19 | 0.0 | 1,998 | 0.1 | 20,313 | 1.5 |
| conversations | 100 | 0.0 | 10,000 | 3.1 | 100,000 | 30.7 |
| erasure_log | 0 | 0.0 | 0 | 0.0 | 0 | 0.0 |
| eval_cache | 0 | 0.0 | 0 | 0.0 | 0 | 0.0 |
| eval_runs | 0 | 0.0 | 0 | 0.0 | 0 | 0.0 |
| feedback | 3 | 0.0 | 318 | 0.0 | 3,038 | 0.2 |
| handoff_tickets | 7 | 0.0 | 509 | 0.1 | 5,038 | 1.0 |
| health_check | 0 | 0.0 | 0 | 0.0 | 0 | 0.0 |
| lessons | 20 | 0.0 | 20 | 0.0 | 20 | 0.0 |
| messages | 1,004 | 2.0 | 100,206 | 198.5 | 1,002,017 | 1,984.2 |
| rate_buckets | 0 | 0.0 | 0 | 0.0 | 0 | 0.0 |
| ratings | 16 | 0.0 | 1,047 | 0.1 | 9,937 | 0.9 |
| reviews | 2 | 0.0 | 111 | 0.0 | 981 | 0.1 |
| settings_revisions | 50 | 0.0 | 50 | 0.0 | 50 | 0.0 |
| settings_values | 10 | 0.0 | 10 | 0.0 | 10 | 0.0 |
| staff_activity | 0 | 0.0 | 0 | 0.0 | 0 | 0.0 |
| takeover_events | 12 | 0.0 | 618 | 0.0 | 6,051 | 0.4 |
| tool_audit | 104 | 0.0 | 9,924 | 0.8 | 99,862 | 7.8 |
| ui_languages | 2 | 0.0 | 2 | 0.0 | 2 | 0.0 |
| ui_strings | 73 | 0.0 | 73 | 0.0 | 73 | 0.0 |
| ui_translations | 146 | 0.0 | 146 | 0.0 | 146 | 0.0 |
| usage_log | 1,074 | 0.2 | 107,656 | 18.7 | 1,075,105 | 188.4 |

Takeaway: about 2.7 KB of SQLite file per message, linear from 100k to 1M. `messages` is 92% of the payload (content_json, thinking blocks included) and `usage_log` 9%; everything else is small. At 1M messages a Postgres database is a few GB, well within one Cloud SQL instance. The 1M build took 47.5 min through the public API (one transaction per call); prompt 8's ETL must use batched loads to meet D5.

## 7. Characterisation tests (the contract)

`tests/test_baseline_contract.py`: 126 cases, one per public db function (127 public, of which `connect` is
excused: every case uses it; `init_db` is a case). A coverage guard fails if a public db function is added
without a case. Each case runs on a copy of one synthetic world (`synth.small_world()`, built once per run
through the public API) in an empty migrated database, so first-run knowledge and UI text do not enter golden
files. Results are compared as JSON text (1 and true differ).

What is frozen, so Postgres must match it or the difference must be approved:

- return shapes and key order-insensitive dicts, list order, int vs float vs bool;
- timestamp **formats** (tokens `<now:ts>`, `<now:ts.ms>`, `<now:date>`; fixed 2001/2090 values verbatim);
- ids in a fresh database (Postgres identity gives the same ids unless a failed insert burns a value; the
  differential harness of prompt 2 maps ids, the contract does not);
- our own error messages (ValueError text and trigger RAISE text); engine messages are recorded as class only.

Deliberately not frozen: order among ties (`list_ratings`, `reply_sources` sorted by the test), GROUP_CONCAT order
(`admin_conversations.models` sorted). Known contract points Postgres will fail as the code stands (section 3b):
`list_tickets` LIMIT -1, `list_feedback`, `accuracy_stats`, `list_categories`/`list_items`, `ui_languages`, int 0/1
booleans, int 0 for empty sums, Greek category names. Prompt 1 decides for each: adapt the Postgres side, or
change the contract with the owner's approval.

Regenerate after a deliberate change: `EVA_UPDATE_GOLDEN=1 pytest tests/test_baseline_contract.py`, then review the
diff of tests/golden/. A normal run never writes.

## 8. Environment check (this machine)

| check | result |
|---|---|
| `pg_lsclusters`, `pg_ctlcluster`, `initdb`, `pg_ctl`, `psql` on PATH | not present (Windows 11; no PostgreSQL install, no service) |
| Docker | Docker Desktop, server 29.9.3; image `postgres:16` present (also `postgres:latest`) |
| PostgreSQL 16 startable | **yes**, 16.15 (Debian build) in a throw-away container |
| Server defaults | encoding UTF8; database collation `en_US.utf8` (libc provider); ICU collations available incl. `el-GR-x-icu`, `und-x-icu`; also `C.utf8` |
| Host access | TCP `127.0.0.1:15432` reachable from Windows |
| Port note | Windows reserves ranges 50000-50059 and 54632-56284 (Hyper-V): `55432` failed with "access permissions"; use `15432` |
| psycopg in `.venv` | not installed (`import psycopg` fails) |
| psycopg availability | `pip index versions psycopg`: 3.3.10 latest; `psycopg-pool` 3.3.4; a `psycopg_binary-3.3.10-cp314-cp314-win_amd64.whl` exists, so the binary build works on Python 3.14 (downloaded to scratch to check, **not installed**) |

Commands that worked (from Git Bash; the password is generated, never printed):

```bash
PW=$(python -c "import secrets;print(secrets.token_urlsafe(24))")
docker run -d --rm --name eva-pg16-check -e POSTGRES_PASSWORD="$PW" -p 127.0.0.1:15432:5432 postgres:16
docker exec eva-pg16-check pg_isready -U postgres            # /var/run/postgresql:5432 - accepting connections
docker exec eva-pg16-check psql -U postgres -Atc "select version()"
docker stop eva-pg16-check                                    # --rm deletes the container and its data
```

For prompt 2: a named container with a fixed test password from an env var (`DATABASE_URL_TEST`), started once per
test session, is the simplest server; `CREATE DATABASE ... TEMPLATE` clones work inside it. Python 3.14 is newer
than the project's stated 3.11+ floor: CI should test the floor too.

## 9. Owner decisions (prompt 0 ASK)

Asked and answered on 2026-12-11 (prompt 0). The brief's recommendation is shown next to each answer.

| # | Question | Owner's answer | Brief's recommendation | Consequence for later prompts |
|---|---|---|---|---|
| (a) = D4 | New dependency `psycopg[binary,pool]` 3.x, and nothing else | **Approved** (2026-12-11) | same | Add `psycopg[binary,pool]>=3.2` to requirements.txt with this date when first needed (prompt 2 or 4). No ORM, no SQLAlchemy. Not installed yet. |
| (b) = D7 | Documented CLAUDE.md exception for `dbcore/` (backend package) and a one-off ETL tool | **Approved, both** (2026-12-11) | same | `dbcore/` may hold SQL and import sqlite3/psycopg; `tools/sqlite_to_pg.py` may read SQLite and write Postgres directly. Parameterised SQL only, no data printed. CLAUDE.md is amended in the prompt that creates `dbcore/` (prompt 3). |
| D1 | SQLite as a second backend, or Postgres only after cut-over | **Both during the migration, decide at the end** | same | Differential and parity tests run on both; the keep-or-drop decision is in prompt 12. |
| D2 | Timestamp type | **`timestamptz` in UTC, db.py returns today's exact strings** | same | The adapter must return both formats: `YYYY-MM-DD HH:MM:SS` and `YYYY-MM-DD HH:MM:SS.fff` (the ms columns in section 2), and keep date-only values such as `review_due` as dates. The golden files already freeze the formats. |
| D3 | Hosting | **Configurable: local Docker `postgres:16` for development and tests; Cloud SQL for PostgreSQL 16 when published** | Cloud SQL PG 16, private IP, HA, PITR, same EU region | Selection by configuration only (`DATABASE_URL`, plus TLS settings): no code path may depend on which host it is. Prompt 2 uses the Docker container (section 8); prompt 10 writes the Cloud SQL scripts; prompt 7 checks for Cloud SQL (PITR, backups) only when configured. |
| D5 | Cut-over downtime | **Under 5 minutes** | 15 to 60 minutes read-only | **Changes prompts 8 and 11.** SQLite has no logical replication, so a short window needs: bulk ETL while the app runs, then incremental catch-up before the switch. Append-only tables catch up by id high-water mark (ids only increase). Mutable rows (conversations, lessons, content_revisions status, feedback status, settings_values, staff_activity, rate_buckets, ratings, ui_languages, ui_translations status, health_check) are re-copied or diffed during a short read-only freeze. Prompt 8 must measure catch-up and freeze time at 1M messages and show it under 5 minutes. A rehearsal that misses the target goes back to the owner. |
| D6 | Erasure semantics without `secure_delete` | **Accept as is (no counsel review)** | Counsel must accept the replacement | DELETE plus autovacuum, disk encryption, and backup/PITR retention equal to `BACKUP_RETENTION_DAYS`, documented in docs/DATA_MAP.md (prompt 7). No `[COUNSEL]` item is opened. The README promise ("erased chats remain in backups until they age out") stays true. |

## Verification

| check | result |
|---|---|
| `pytest -q` before this branch | 911 passed in 288.4 s |
| `pytest -q` on this branch | **1038 passed in 281.4 s** (911 + 126 contract cases + 1 coverage guard); nothing skipped or weakened |
| `pytest -q tests/test_baseline_contract.py` without `EVA_UPDATE_GOLDEN` | 127 passed in about 15 s; three repeated runs identical |
| Mutation check | changed `count_tickets.json` 3 to 4: the case failed; restored: passes |
| Existing files changed | none (`git diff --stat` empty); new files only: this document, `tests/support/synth.py`, `tests/test_baseline_contract.py`, `tests/golden/*.json` |
| Schema counts in this document vs `sqlite_master` | 28 tables, 25 triggers, 17 named + 10 automatic indexes: match |
| Real database | data/eva.db never opened; all data synthetic |

Note: `docs/` is in .gitignore (other docs there are force-added), so this file needs `git add -f`.
