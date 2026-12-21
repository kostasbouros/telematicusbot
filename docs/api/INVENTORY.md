# Eva data API: inventory (facts before design, API prompt 0)

Date: 2026-12-12. Scope: read-only facts about how MatiX uses `db.py` / `dbcore/` today, so the API design (`docs/api/DESIGN.md`,
next prompt) starts from the code and not from the brief's estimates. No code was changed; the only new file is this one.
The throw-away measuring test was created, run on both backends and deleted (it is not in the repository).
Method: an `ast` scan of every `*.py` outside `.venv` (so no call hidden in a string is missed, and `getattr(db, ...)` does
not occur), `db.py` read function by function, `tests/golden/` for real return shapes, and a counting wrapper
(section 5). Nothing from `data/eva.db`, `.env` or secrets was read; all measured data is synthetic (`tests/support/synth.py`).

## 0. Where the brief and the code differ

| brief says | code says | consequence |
|---|---|---|
| ~140 call sites in 24 modules | **177 `db.<function>` calls + 14 references to `db.DBError`, `db.IntegrityError`, `db.OperationalError`, `db.TICKETS_FULL` = 191 sites in 19 runtime modules**; 144 more in `ops.py`, `tools/`, `evals/` (335 in 28 modules in all; 56 test files import `db`/`dbcore`, not 90) | the `store` facade must also re-export the 3 exception classes and `TICKETS_FULL` |
| "131 public functions" | 131 confirmed (including `connect`, `init_db`, `schema_version`); `connect` returns a live connection object and cannot be an endpoint | 130 are API-able |
| `limits.py` holds the circuit breakers | `limits.py` has **no module state** (its caps live in `rate_buckets`/`budget_alerts` via `db`). Breakers are `providers.BREAKER` (`providers.Breaker`), model slots are `chatbot._SLOTS` | they never touch `db` and stay in the Streamlit process |
| `httpx` is installed via `anthropic` | `anthropic` 2.17 and `google-genai` require **`httpx2` 2.18**; plain `httpx` 0.29.0 is installed only through the optional `ollama` | D2 answer: declare `httpx` explicitly (section 7) |
| FastAPI etc. | **`fastapi` is not installed** in `.venv` (starlette 1.10.0, uvicorn 0.55.0, pydantic 2.14.4 are, through Streamlit) | needs the approved dependency step |
| ~30 db calls per chat turn | measured **24 to 42** (section 5); 18 of the 31 calls in a plain first turn are `ui_text` / `ui_languages` reads | a read cache pays more than a batched endpoint |
| `app_settings` cache is a client concern | **`db.py` itself reads `config.*` at call time** (section 3.3): an API process that does not refresh settings silently diverges | API must run `app_settings.refresh()` |

## 1. Baseline

- Python 3.14.3 (`.venv`). `bash tools/test_all.sh` at the start of this prompt and again at the end: see section 9.
- SQLite-only run before any change: **1173 passed, 141 skipped** in 6 min 3 s (`pytest -q`, `EVA_TEST_BACKEND=sqlite`). The skips
  are the PostgreSQL-only tests; none was added or changed by this prompt.
- Docker is running; containers `eva-pg16-test` (15432) and `eva-pg16-perf` exist. Postgres 16 is used for both-backend runs.

## 2. Who imports `db` / `dbcore`, and every call site

Importers outside `tests/`: 28 modules import `db` (19 runtime, `ops.py`, 3 in `evals/`, 5 in `tools/`); `dbcore` is imported by `db.py`,
`app_settings.py` (`dbcore.backend_id()`, line 482), `ops.py`, `tools/sqlite_to_pg.py`, `tools/perf/*` and by itself. No module uses
`from db import ...`; the only other forms are `import db`. `psycopg` is imported only inside `dbcore/` and the documented exceptions
(`tools/sqlite_to_pg.py`, `tools/perf/*`); `sqlite3` only in `dbcore/sqlite_backend.py`, `tools/sqlite_to_pg.py` and test builders.

Column legend: conv = conversations, msg = messages, tkt/fb = tickets & feedback, use/lim = usage & limits, anal = analytics, reviews and
evals, sett = settings, takeov = takeover. The `n` column also counts exception/constant names (`db.DBError` ...), so a row can exceed the
sum of its domain columns.

### 2.1 Call sites per module and domain

#### Runtime modules (the ones that must stop touching the database)

| module | n | conv | msg | tkt/fb | content | lesson | takeov | use/lim | anal | sett | i18n | staff | ops |
|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|
| analytics.py | 5 |  |  |  | 1 |  |  |  | 4 |  |  |  |  |
| app.py | 12 | 5 |  | 3 |  |  | 3 |  |  |  |  |  | 1 |
| app_settings.py | 10 |  |  |  |  |  |  |  |  | 9 |  |  |  |
| chatbot.py | 32 | 11 | 4 | 9 | 4 | 2 |  | 1 |  |  |  |  |  |
| escalation.py | 1 |  |  | 1 |  |  |  |  |  |  |  |  |  |
| i18n.py | 12 |  |  |  |  |  |  |  |  |  | 12 |  |  |
| kpi.py | 5 |  |  |  |  |  |  |  | 5 |  |  |  |  |
| lesson_policy.py | 4 |  |  | 1 | 1 | 2 |  |  |  |  |  |  |  |
| limits.py | 5 |  |  |  |  |  |  | 5 |  |  |  |  |  |
| pages/admin.py | 28 |  |  |  | 23 | 1 |  |  |  |  |  |  | 1 |
| pages/audit.py | 13 | 6 |  |  |  |  |  | 1 | 5 |  |  |  | 1 |
| pages/feedback.py | 13 |  | 2 | 6 |  | 1 |  |  | 2 |  |  |  | 1 |
| pages/inbox.py | 8 | 1 |  |  |  |  | 7 |  |  |  |  |  |  |
| pages/lessons.py | 11 |  |  |  | 1 | 8 |  |  |  |  |  |  | 1 |
| pages/review.py | 7 | 1 |  |  |  |  |  |  | 5 |  |  |  |  |
| pages/translations.py | 3 |  |  |  |  |  |  |  |  |  | 2 |  |  |
| prompts.py | 8 |  |  |  | 7 |  |  |  |  |  | 1 |  |  |
| staff.py | 11 |  | 1 |  |  |  |  | 2 |  |  |  | 2 | 1 |
| staff_settings.py | 3 |  |  |  |  |  |  |  |  | 3 |  |  |  |
| **total** | **177** | 24 | 7 | 20 | 37 | 14 | 10 | 9 | 21 | 12 | 15 | 2 | 6 |

#### Operator tools, evals, ops.py (stay direct, D9)

| module | n | conv | msg | tkt/fb | content | lesson | takeov | use/lim | anal | sett | i18n | staff | ops |
|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|
| evals/lesson_ab.py | 4 |  |  |  |  | 3 |  |  |  |  |  |  | 1 |
| evals/run_evals.py | 9 |  |  | 1 | 1 | 1 |  | 1 | 3 |  |  |  | 2 |
| evals/score_conversations.py | 9 |  | 1 |  |  |  |  |  | 7 |  |  |  | 1 |
| ops.py | 16 |  |  |  |  |  |  |  |  |  |  |  | 12 |
| tools/perf/capture.py | 1 |  |  |  |  |  |  |  |  |  |  |  |  |
| tools/perf/catalog.py | 80 | 13 | 5 | 10 | 10 | 5 | 5 | 6 | 18 |  | 1 | 2 | 5 |
| tools/perf/load.py | 1 | 1 |  |  |  |  |  |  |  |  |  |  |  |
| tools/perf/seed.py | 1 |  |  |  |  |  |  |  |  |  |  |  | 1 |
| tools/sqlite_to_pg.py | 23 | 2 |  | 4 | 4 | 2 | 1 | 2 | 5 |  | 2 |  | 1 |
| **total** | **139** | 16 | 6 | 15 | 15 | 11 | 6 | 9 | 33 | 0 | 3 | 2 | 23 |

### 2.2 Every call site (file:line, db function), by module and domain

**analytics.py**

- content: content_by_revision_ids:72
- analytics, reviews, evals: conversation_facts:82, usage_breakdown:87, reply_sources:88, tool_counts:88

**app.py**

- conversations: purge_older_than:108, end_conversation:176, set_conversation_language:221, list_conversations:382, delete_conversation:396
- tickets & feedback: save_feedback:119, save_rating:171, list_tickets:365
- takeover: takeover_holder:362, last_staff_message_id:467, takeover_holder:467
- ops: init_db:105

**app_settings.py**

- settings: settings_overrides:263, settings_overrides:402, settings_overrides:424, settings_overrides:437, set_setting:439, settings_overrides:447, set_setting:455, settings_version:479, settings_overrides:489
- (names): OperationalError:480

**chatbot.py**

- conversations: get_conversation:282, set_conversation_language:317, create_conversation:341, remember_device:352, resumable_conversation:359, get_conversation:364, remember_device:378, device_conversations:389, forget_device:397, set_handoff_reason:848, set_handoff_reason:1057
- messages: load_messages:285, append_messages:415, load_messages:451, load_messages:769
- tickets & feedback: list_tickets:318, list_tickets:428, record_tool_call:899, record_tool_call:1000, ticket_by_key:1038, request_number:1039, list_tickets:1040, request_number:1060, list_tickets:1063
- content: published_snapshot:262, current_content:289, content_by_revision_ids:290, content_by_revision_ids:422
- lessons: active_lessons:261, lessons_by_ids:293
- usage & limits: record_usage:536
- (names): TICKETS_FULL:1054

**escalation.py**

- tickets & feedback: create_ticket:13

**i18n.py**

- i18n: ensure_ui_strings:237, ui_text:244, ui_text:246, ui_languages:252, ui_languages:256, add_ui_translation:292, ui_translation:298, set_ui_translation_status:309, add_ui_language:321, set_ui_language_enabled:328, ui_translation_rows:338, add_ui_translation:350

**kpi.py**

- analytics, reviews, evals: conversation_facts:89, current_reviews:103, conversation_facts:132, repeat_contacts:153, repeat_contacts_by_device:154

**lesson_policy.py**

- tickets & feedback: get_feedback:55
- content: current_content:49
- lessons: propose_lesson:61, link_lesson_case:69

**limits.py**

- usage & limits: spend_between:40, record_budget_alert:42, conversation_spend:61, take_token:78, take_token:80

**pages/admin.py**

- content: current_content:43, create_item:57, update_item:61, add_revision:62, current_content:96, publish_preview:128, publish:138, list_publications:139, move_revision:179, move_revision:183, move_revision:185, approve_revision:203, update_item:222, list_revisions:268, list_items:334, update_category:363, update_category:366, create_category:377, expiry_queue:386, unverified_items:399, never_verified:411, list_categories:434, never_verified:436
- lessons: active_lessons:97
- ops: init_db:36
- (names): DBError:149, DBError:368, DBError:378

**pages/audit.py**

- conversations: find_conversations:230, find_conversations:233, verified_customer_ids:236, find_conversations:241, export_conversations:246, erase_conversations:251
- usage & limits: list_budget_alerts:101
- analytics, reviews, evals: usage_by_model:30, usage_by_day:51, admin_conversations:69, thinking_billing_stats:109, usage_rows:209
- ops: init_db:22

**pages/feedback.py**

- messages: list_grounding_flags:80, mark_grounding_reviewed:99
- tickets & feedback: list_feedback:34, count_feedback:37, dismiss_feedback:72, list_tickets:109, count_tickets:110, list_ratings:126
- lessons: lesson_usage:102
- analytics, reviews, evals: accuracy_stats:23, outcome_stats:29
- ops: init_db:20
- (names): DBError:66

**pages/inbox.py**

- conversations: get_conversation:46
- takeover: open_handoffs:33, open_handoffs:53, takeover_holder:58, handback:64, pickup:69, staff_reply:83, takeover_events:90

**pages/lessons.py**

- content: list_categories:104
- lessons: lesson_usage:24, approve_lesson:69, retire_lesson:71, activate_lesson:79, retire_lesson:81, retire_lesson:93, promote_lesson:99, list_lessons:105
- ops: init_db:21
- (names): DBError:34

**pages/review.py**

- conversations: get_conversation:143
- analytics, reviews, evals: add_review:96, review_history:108, current_reviews:132, latest_scores:192, score_spend_since:193
- (names): DBError:101

**pages/translations.py**

- i18n: ui_languages:39, ui_translation_rows:44
- (names): DBError:34

**prompts.py**

- content: content_is_empty:70, import_content:71, list_categories:74, ensure_default_items:78, current_content:83, current_content:96, current_content:100
- i18n: ui_languages:58

**staff.py**

- messages: message_timeline:300
- usage & limits: take_token:202, reset_bucket:206
- staff: staff_seen:74, staff_idle:101
- ops: init_db:55
- (names): DBError:123, OperationalError:126, OperationalError:128, IntegrityError:130, IntegrityError:132

**staff_settings.py**

- settings: settings_history:134, settings_overrides:169, settings_history:171

**evals/lesson_ab.py**

- lessons: approve_lesson:34, activate_lesson:35, list_lessons:73
- ops: init_db:72

**evals/run_evals.py**

- tickets & feedback: list_tickets:80
- content: current_content:61
- lessons: active_lessons:60
- usage & limits: conversation_spend:81
- analytics, reviews, evals: get_eval_result:122, put_eval_result:132, record_eval_run:151
- ops: init_db:53, init_db:114

**evals/score_conversations.py**

- messages: load_messages:49
- analytics, reviews, evals: score_spend_since:74, unscored_closed_conversations:75, add_score:90, latest_scores:100, current_reviews:102, unscored_closed_conversations:126, score_spend_since:127
- ops: init_db:119

**ops.py**

- ops: backup_to:55, verify_backup:56, verify_backup:86, restore_check:96, schema_version:115, health_report:117, health_write:143, last_success_by_provider:161, schema_version:200, init_db:207, schema_version:208, init_db:232
- (names): DBError:57, DBError:97, DBError:152, DBError:233

**tools/perf/capture.py**

- (names): __file__:125

**tools/perf/catalog.py**

- conversations: create_conversation:85, resumable_conversation:118, device_conversations:119, get_conversation:120, list_conversations:133, set_conversation_language:134, set_handoff_reason:135, remember_device:137, find_conversations:157, find_conversations:158, verified_customer_ids:159, export_conversations:160, get_conversation:167
- messages: append_messages:99, load_messages:108, load_messages:121, message_timeline:161, list_grounding_flags:164
- tickets & feedback: record_tool_call:111, list_tickets:125, ticket_by_key:126, request_number:127, save_rating:136, count_feedback:162, list_feedback:162, count_tickets:163, list_tickets:163, list_ratings:164
- content: published_snapshot:89, current_content:122, content_by_revision_ids:123, list_items:174, list_revisions:174, expiry_queue:175, never_verified:175, list_publications:176, unverified_items:176, current_content:177
- lessons: active_lessons:89, lessons_by_ids:124, lesson_usage:166, lesson_usage:173, list_lessons:173
- takeover: takeover_holder:107, last_staff_message_id:138, open_handoffs:167, takeover_events:168, takeover_holder:169
- usage & limits: take_token:103, take_token:104, spend_between:105, conversation_spend:106, record_usage:110, list_budget_alerts:156
- analytics, reviews, evals: conversation_facts:146, usage_breakdown:147, reply_sources:148, tool_counts:149, repeat_contacts:150, current_reviews:151, admin_conversations:152, usage_by_day:153, usage_by_model:153, usage_rows:154, thinking_billing_stats:155, accuracy_stats:165, outcome_stats:165, current_reviews:170, latest_scores:171, review_history:171, score_spend_since:172, repeat_contacts_by_device:186
- i18n: ui_translation_rows:178
- staff: staff_seen:179, staff_idle:180
- ops: connect:43, health_report:191, schema_version:191, health_write:192, last_success_by_provider:192

**tools/perf/load.py**

- conversations: get_conversation:117

**tools/perf/seed.py**

- ops: init_db:75

**tools/sqlite_to_pg.py**

- conversations: list_conversations:577, list_erasures:580
- tickets & feedback: list_ratings:578, list_tickets:578, list_feedback:579, list_tool_calls:580
- content: list_categories:577, list_publications:581, current_content:591, expiry_queue:592
- lessons: list_lessons:579, active_lessons:590
- takeover: open_handoffs:582
- usage & limits: list_budget_alerts:581, spend_between:585
- analytics, reviews, evals: outcome_stats:578, list_eval_runs:582, usage_by_model:583, usage_by_day:584, admin_conversations:586
- i18n: ui_languages:587, ui_translation_rows:587
- ops: schema_version:588


## 3. The 131 public `db` functions

Facts per function. `W` = writes (INSERT/UPDATE/DELETE in the function). Return shapes come from the code and `tests/golden/`.
Every function returns plain `dict`/`list`/`int`/`str`/`None`/`bool`/`float`: **no `sqlite3.Row` or psycopg row leaks** (all go through
`dict(r)`); `connect` is the only function that returns a live object. Types that are **not JSON-native** are in bold in the args column
or named in the returns column. Summary of them:

- **Return `tuple`**: `published_snapshot` (id, list), `lesson_usage`, `repeat_contacts`, `repeat_contacts_by_device`, `verify_backup`.
- **Return `set`**: `verified_customer_ids`.
- **Argument tuples**: `import_content` (list of `(name, [(title, body)])`), `ensure_default_items` (list of `(title, body)`),
  `create_conversation(lesson_ids=(), content_revision_ids=())` defaults.
- **Time arguments**: `now` on `active_lessons`, `activate_lesson`, `published_snapshot`, `current_content`, `expiry_queue` is a
  `"YYYY-MM-DD HH:MM:SS"` UTC **string** (never a `datetime`; no runtime caller passes it); `take_token(now=)` is a float epoch;
  date windows are `"YYYY-MM-DD"` (end day included) or `"YYYY-MM-DD HH:MM:SS"` strings. Timestamps come back as strings
  (`'YYYY-MM-DD HH:MM:SS'`, or with `.fff` milliseconds on `usage_log`, `eval_runs`, `budget_alerts`, `conversation_scores`, `health_check`). `rate_buckets.updated_at` is a float epoch.
- **No `bytes`, `Decimal`, `datetime` or `Row` in any result** (checked on both backends by walking the results of 22 list/aggregate functions on the synthetic world; only dict, list, int, str, float, bool, None, tuple). Images are base64 text inside message `content` blocks (up to `IMAGE_MAX_BYTES` = 2,000,000 raw
  bytes, about 2.7 MB as JSON per message), plus `thinking` blocks with signatures: **request bodies for `append_messages` can be several MB**.
- **Booleans**: `hidden`, `active`, `enabled`, `estimated`, `fallback` are 0/1 or true/false per column; the golden files pin the exact
  form and pass on both backends.
- **Numbers**: costs are `double precision`/REAL (floats); counts are `int`.
- **Filesystem arguments**: `backup_to`, `verify_backup`, `restore_check` take a path on the DB host: never an endpoint (D9).
- **Constants callers import**: `db.TICKETS_FULL`, `db.DUPLICATE_CATEGORY`, `db.SELF_APPROVAL`, `db.LESSON_NO_CASE`, `db.LESSON_SELF_APPROVAL`
  (exact English texts, also compared or shown by staff pages). Only `TICKETS_FULL` is compared in code (`chatbot.py:1054`); the others are shown to staff verbatim.

### 3.1 Exceptions callers depend on (the contract the `store` facade must reproduce)

| signal | raised by | who reads it | how |
|---|---|---|---|
| `ValueError(db.TICKETS_FULL)` | `create_ticket` (when `max_tickets` reached, under the conversation row lock) | `chatbot.py:1053-1054` | `str(exc) != db.TICKETS_FULL` then re-raise: the **exact text** is the contract |
| `ValueError(<business text>)` | lessons, content, categories, UI languages, reviews (the table below shows them) | `pages/admin.py:149,313,368,378`, `pages/lessons.py:34`, `pages/review.py:101`, `pages/feedback.py:66`, `pages/translations.py:34` | text shown to staff as is (`staff.friendly_error` returns `str(exc)` for `ValueError` that is not a `DBError`) |
| `IntegrityError` text | triggers (25), unique indexes | `staff.friendly_error` (`staff.py:130-133`) | substrings **"append-only"** and **"never deleted"**, otherwise shows the full text |
| `IntegrityError.constraint` | `create_ticket` (`idx_ticket_ref`, retried inside `db.py:1102`), `add_review` (`idx_reviews_supersedes`, `db.py:2115`) | inside `db.py` only | handled before it can leave `db`; API never sees it |
| `OperationalError` text | lock timeout / connection lost | `staff.py:126-129` | substrings **"may not have been saved"** and **"locked"** |
| `OperationalError` at start | missing schema | `app_settings.py:480` | `refresh()` returns False when `settings_version()` fails on an unmigrated database |
| `DBError` | everything else | `except (ValueError, db.DBError)` in 6 pages | message shown through `friendly_error` |
| `PermissionError` | not raised by `db` (staff-side) | `staff.friendly_error`, `pages/translations.py` | stays in the portal |

Other `ValueError` texts in `db.py` that staff see: `"Archive or move the category's items first."`, `"Submit the version for review first."`,
`"Approving needs a signed-in editor."`, `"Publishing needs a signed-in editor and a reason."`, `"Only a proposed lesson can be approved."`,
`"Only an approved lesson can be activated."`, `"The lesson is already retired."`, `"The language <code> already exists."`,
`"That review was already corrected."`, and the lesson caps with `LESSON_MAX_TOKENS` / `LESSON_MAX_ACTIVE` embedded in the text.
**Consequence for the API:** the error `code` must be stable but the human text must travel unchanged in `detail`, and the client must
re-raise `ValueError(detail)` for business refusals, `db.IntegrityError(detail)` for trigger refusals, `db.OperationalError(detail)` for
503s. The 25 trigger messages are listed in `docs/postgres/INVENTORY.md` section 2 and must pass through verbatim.

### 3.2 Function table

### conversations

| function (db.py line) | args (non-JSON in bold) | returns | raises | W | callers (runtime / tools,evals,ops) | loop |
|---|---|---|---|---|---|---|
| `create_conversation` (684) | title='', lesson_ids=(), content_revision_ids=(), language='el', client_ip=None, user_agent=None, disclosure_shown_at=None, publication_id=None, seed_renderer_version=1, knowledge_tokens=None, resume_hash=None <br>**lesson_ids, content_revision_ids: tuple default -> JSON list; client_ip/user_agent are staff-audit only** | int (id) | - | W | chatbot / tools/perf/catalog |  |
| `resumable_conversation` (698) | resume_hash, minutes | int | None | - |  | chatbot / tools/perf/catalog |  |
| `get_conversation` (710) | conversation_id | dict | None; lesson_ids and content_revision_ids decoded to lists; SELECT * so it carries client_ip, user_agent, resume_hash, device_hash, verified_customer_id | - |  | chatbotx2, p/inbox, p/review / tools/perf/catalog, tools/perf/load |  |
| `list_conversations` (719) | ids=None, limit=50 <br>**ids: any iterable of ints | None** | list[dict] (SELECT *, same PII columns as get_conversation); customer-deleted excluded | - |  | app / tools/perf/catalog, tools/sqlite_to_pg |  |
| `remember_device` (736) | conversation_ids, device_hash <br>**conversation_ids: iterable of ints** | None | - | W | chatbotx2 / tools/perf/catalog |  |
| `device_conversations` (749) | device_hash, limit=50 | list[int] | - |  | chatbot / tools/perf/catalog |  |
| `forget_device` (757) | device_hash | None | - | W | chatbot |  |
| `set_conversation_language` (763) | conversation_id, language | None | - | W | app, chatbot / tools/perf/catalog |  |
| `set_handoff_reason` (768) | conversation_id, reason | None (first reason wins, silently) | - | W | chatbotx2 / tools/perf/catalog |  |
| `delete_conversation` (775) | conversation_id | None (soft delete) | - | W | app | app.py:396 (per chat id) |
| `end_conversation` (840) | conversation_id, outcome | None | - | W | app |  |
| `purge_older_than` (856) | days | int (rows purged) | - | W | app |  |
| `find_conversations` (927) | conversation_id=None, contact=None, customer_id=None | list[int] newest first | - |  | p/auditx3 / tools/perf/catalog |  |
| `verified_customer_ids` (951) | conversation_ids <br>**conversation_ids: iterable of ints** | set[str]  (not JSON) | - |  | p/audit / tools/perf/catalog |  |
| `export_conversations` (987) | ids <br>**ids: iterable of ints** | list[dict] (everything stored: conversation, readable messages, tickets with real contact data, ratings, feedback) | - |  | p/audit / tools/perf/catalog |  |
| `erase_conversations` (1024) | ids, actor=None <br>**ids: iterable, de-duplicated and sorted server-side** | dict[str,int] (rows per table) | - | W | p/audit |  |
| `list_erasures` (1047) | limit=50 | list[dict] | - |  | - / tools/sqlite_to_pg |  |

### messages

| function (db.py line) | args (non-JSON in bold) | returns | raises | W | callers (runtime / tools,evals,ops) | loop |
|---|---|---|---|---|---|---|
| `append_messages` (782) | conversation_id, messages, hidden=False, model=None, safety_category=None, grounding_flags=None, output_flags=None, status=None, fallback=None, source_ids=None <br>messages: list of API-shaped dicts; content = str or list of blocks (thinking with signature, tool_use, tool_result, image base64 up to IMAGE_MAX_BYTES = 2 MB raw) | int (id of the last message; None for an empty list) | - | W | chatbot / tools/perf/catalog |  |
| `list_grounding_flags` (807) | limit=100 | list[dict] (message row + decoded content and flags) | - |  | p/feedback / tools/perf/catalog |  |
| `mark_grounding_reviewed` (820) | message_id | None | - | W | p/feedback |  |
| `load_messages` (827) | conversation_id | list[dict]: id, role, content (str or list of blocks, incl. thinking and base64 image blocks), hidden, model, safety_category, status, staff (bool), output_flags | - |  | chatbotx3 / evals/score_conversations, tools/perf/catalog |  |
| `message_timeline` (1806) | conversation_id | list[dict] (content, staff_actor, tokens, cost) | - |  | staff / tools/perf/catalog |  |

### tickets & feedback

| function (db.py line) | args (non-JSON in bold) | returns | raises | W | callers (runtime / tools,evals,ops) | loop |
|---|---|---|---|---|---|---|
| `request_number` (1063) | ticket_id | str "REQ-..." | None | - |  | chatbotx2 / tools/perf/catalog |  |
| `create_ticket` (1073) | conversation_id, kind, fields, idempotency_key=None, max_tickets=None <br>fields: dict limited to TICKET_FIELDS; max_tickets: int | None | int (id) | ValueError(TICKETS_FULL) matched by `str(exc) != db.TICKETS_FULL` (chatbot.py:1054); IntegrityError(constraint idx_ticket_ref) retried internally | W | escalation |  |
| `ticket_by_key` (1106) | conversation_id, idempotency_key | int | None | - |  | chatbot / tools/perf/catalog |  |
| `record_tool_call` (1114) | conversation_id, tool, args_hash, status, model | None | IntegrityError from triggers (text kept) | W | chatbotx2 / tools/perf/catalog | chatbot.py:899 (per repeated tool block) |
| `list_tool_calls` (1121) | conversation_id=None | list[dict] | - |  | - / tools/sqlite_to_pg |  |
| `list_tickets` (1131) | conversation_id=None, limit=-1 <br>limit=-1 means no limit on SQLite and Postgres | list[dict] (SELECT *: phone, plate, contact_name, payload) | - |  | app, chatbotx4, p/feedback / evals/run_evals, tools/perf/catalog, tools/sqlite_to_pg |  |
| `save_rating` (1144) | conversation_id, value, comment='' | None (upsert per conversation) | - | W | app / tools/perf/catalog |  |
| `list_ratings` (1154) | limit=50 | list[dict] | - |  | p/feedback / tools/perf/catalog, tools/sqlite_to_pg |  |
| `save_feedback` (1162) | message_id, conversation_id, question, reply, model, value, comment='' | None (upsert per reply, back to the review queue) | - | W | app |  |
| `list_feedback` (1173) | status='new', limit=100 <br>status: "new"|...; limit | list[dict] (joins IP, User-Agent, tokens, cost, route reason) | - |  | p/feedback / tools/perf/catalog, tools/sqlite_to_pg |  |
| `count_tickets` (1189) | - | int | - |  | p/feedback / tools/perf/catalog |  |
| `count_feedback` (1194) | status='new' | int | - |  | p/feedback / tools/perf/catalog |  |
| `get_feedback` (1199) | feedback_id | dict | None | - |  | lesson_policy |  |
| `dismiss_feedback` (1205) | feedback_id | None | - | W | p/feedback |  |

### content

| function (db.py line) | args (non-JSON in bold) | returns | raises | W | callers (runtime / tools,evals,ops) | loop |
|---|---|---|---|---|---|---|
| `list_categories` (1361) | include_archived=True | list[dict] | - |  | p/admin, p/lessons, prompts / tools/sqlite_to_pg |  |
| `create_category` (1387) | name, position=None | int (id) | ValueError(DUPLICATE_CATEGORY) | W | p/admin |  |
| `update_category` (1400) | category_id, name=None, position=None, active=None | None | ValueError "Archive or move the category's items first." / DUPLICATE_CATEGORY | W | p/adminx2 | pages/admin.py:363,366 (per category row) |
| `list_items` (1418) | category_id, include_archived=True | list[dict] (item + latest revision) | - |  | p/admin / tools/perf/catalog |  |
| `create_item` (1431) | category_id, title, body, position=None, actor=None, flags=None, status='draft' | int (id) | - | W | p/admin | pages/admin.py:57 (per uploaded item) |
| `update_item` (1463) | item_id, title=None, position=None, active=None, category_id=None, language=None, tags=None | None | IntegrityError from triggers (text kept) | W | p/adminx2 |  |
| `add_revision` (1475) | item_id, body, actor=None, flags=None | int | None (None = body unchanged) | IntegrityError from triggers (text kept) | W | p/admin |  |
| `move_revision` (1518) | revision_id, action | None | ValueError("Only a version that is ... can ...") | W | p/adminx3 |  |
| `approve_revision` (1532) | revision_id, actor, review_due=None, expires_at=None, confidence=None, source_ref=None | None | ValueError(SELF_APPROVAL \| "Submit the version for review first." \| "Approving needs a signed-in editor."); IntegrityError from triggers (text kept) | W | p/admin |  |
| `publish` (1552) | actor, reason | int (publication id) | ValueError("Publishing needs a signed-in editor and a reason.") | W | p/admin |  |
| `published_snapshot` (1571) | now=None <br>**now: same** | tuple (int publication_id, list[dict]) | - |  | chatbot / tools/perf/catalog |  |
| `publish_preview` (1586) | - | list[dict] | - |  | p/admin |  |
| `list_publications` (1601) | limit=20 | list[dict] | - |  | p/admin / tools/perf/catalog, tools/sqlite_to_pg |  |
| `expiry_queue` (1609) | now=None, warn_days=14 <br>**now: same** | list[dict] | - |  | p/admin / tools/perf/catalog, tools/sqlite_to_pg |  |
| `unverified_items` (1625) | - | list[dict] | - |  | p/admin / tools/perf/catalog |  |
| `never_verified` (1638) | - | list[dict] | - |  | p/adminx2 / tools/perf/catalog |  |
| `list_revisions` (1652) | item_id | list[dict] | - |  | p/admin / tools/perf/catalog |  |
| `current_content` (1660) | now=None <br>**now: same** | list[dict] (= published_snapshot()[1]) | - |  | chatbot, lesson_policy, p/adminx2, promptsx3 / evals/run_evals, tools/perf/catalog, tools/sqlite_to_pg |  |
| `content_by_revision_ids` (1665) | ids <br>ids: list[int], order kept | list[dict] (given order, unknown ids skipped) | - |  | analytics, chatbotx2 / tools/perf/catalog |  |
| `content_is_empty` (1682) | - | bool | - |  | prompts |  |
| `import_content` (1687) | categories <br>**categories: list of (name, list of (title, body)) TUPLES** | None | - | W | prompts |  |
| `ensure_default_items` (1703) | category_id, items <br>**items: list of (title, body) TUPLES** | list[int] (new item ids) | - | W | prompts | prompts.py:78 (per default category: 7 calls on every app start and admin rerun) |

### lessons

| function (db.py line) | args (non-JSON in bold) | returns | raises | W | callers (runtime / tools,evals,ops) | loop |
|---|---|---|---|---|---|---|
| `propose_lesson` (1216) | text, owner, token_estimate, source_conversation_id=None, feedback_id=None | int (id) | ValueError("... needs a signed-in editor.") | W | lesson_policy |  |
| `link_lesson_case` (1241) | lesson_id, case_id | None | ValueError("The regression case can only change while the lesson is proposed.") + trigger IntegrityError | W | lesson_policy |  |
| `approve_lesson` (1249) | lesson_id, actor | None | ValueError(LESSON_NO_CASE \| LESSON_SELF_APPROVAL \| "Only a proposed lesson ...") | W | p/lessons / evals/lesson_ab |  |
| `lesson_usage` (1266) | - | tuple (int active lessons, int tokens) | - |  | p/feedback, p/lessons / tools/perf/catalog |  |
| `activate_lesson` (1274) | lesson_id, actor, now=None <br>**now: same** | None | ValueError (cap messages embed config.LESSON_MAX_TOKENS / LESSON_MAX_ACTIVE) | W | p/lessons / evals/lesson_ab |  |
| `active_lessons` (1296) | now=None <br>**now: str "YYYY-MM-DD HH:MM:SS" UTC (tests only; no runtime caller passes it)** | list[dict] | - |  | chatbot, p/admin / evals/run_evals, tools/perf/catalog, tools/sqlite_to_pg |  |
| `list_lessons` (1304) | - | list[dict] | - |  | p/lessons / evals/lesson_ab, tools/perf/catalog, tools/sqlite_to_pg | pages/lessons.py:105 (once per status = 4 per load) |
| `lessons_by_ids` (1310) | ids <br>ids: list[int], order kept | list[str] (texts, in the given order, unknown ids skipped) | - |  | chatbot / tools/perf/catalog |  |
| `retire_lesson` (1322) | lesson_id, actor | None | ValueError("The lesson is already retired.") + trigger IntegrityError; IntegrityError from triggers (text kept) | W | p/lessonsx3 |  |
| `promote_lesson` (1334) | lesson_id, category_id, actor | int (revision id) | ValueError (not retired, not already promoted, signed-in editor) | W | p/lessons |  |

### takeover

| function (db.py line) | args (non-JSON in bold) | returns | raises | W | callers (runtime / tools,evals,ops) | loop |
|---|---|---|---|---|---|---|
| `last_staff_message_id` (1843) | conversation_id | int (0 = none) | - |  | app / tools/perf/catalog |  |
| `takeover_holder` (1850) | conversation_id | str (email) | None | - |  | appx2, p/inbox / tools/perf/catalog |  |
| `pickup` (1867) | conversation_id, actor | bool | - | W | p/inbox |  |
| `staff_reply` (1879) | conversation_id, actor, text | int (message id) | None | returns None (not an exception) when the actor is not the holder | W | p/inbox |  |
| `handback` (1894) | conversation_id, actor | bool | - | W | p/inbox |  |
| `takeover_events` (1905) | conversation_id | list[dict] | - |  | p/inbox / tools/perf/catalog |  |
| `open_handoffs` (1912) | - | list[dict] sorted by urgency, since | - |  | p/inboxx2 / tools/perf/catalog, tools/sqlite_to_pg |  |

### usage & limits

| function (db.py line) | args (non-JSON in bold) | returns | raises | W | callers (runtime / tools,evals,ops) | loop |
|---|---|---|---|---|---|---|
| `record_usage` (1734) | rows <br>rows: list of dicts with USAGE_FIELDS (33 columns; booleans coerced) | None | - | W | chatbot / tools/perf/catalog |  |
| `spend_between` (1971) | start, end <br>start, end: date strings, UTC, end day included | float | - |  | limits / tools/perf/catalog, tools/sqlite_to_pg | limits.py:40 (per budget period, 2-3) |
| `conversation_spend` (1978) | conversation_id | float | - |  | limits / evals/run_evals, tools/perf/catalog |  |
| `record_budget_alert` (2020) | period, level, spend_usd, cap_usd | bool (True the first time) | - | W | limits | limits.py:42 |
| `list_budget_alerts` (2028) | limit=20 | list[dict] | - |  | p/audit / tools/perf/catalog, tools/sqlite_to_pg |  |
| `take_token` (2033) | key, capacity, per_second, now=None <br>**now: float epoch seconds (limits.admit passes it through; None = time.time())** | bool | - | W | limitsx2, staff / tools/perf/catalog | limits.admit (2 per turn) + staff login |
| `reset_bucket` (2052) | key | None | - | W | staff |  |

### analytics, reviews, evals

| function (db.py line) | args (non-JSON in bold) | returns | raises | W | callers (runtime / tools,evals,ops) | loop |
|---|---|---|---|---|---|---|
| `outcome_stats` (848) | - | dict[str,int] (outcome -> count) | - |  | p/feedback / tools/perf/catalog, tools/sqlite_to_pg |  |
| `accuracy_stats` (1349) | - | list[dict] | - |  | p/feedback / tools/perf/catalog |  |
| `usage_by_model` (1744) | start, end <br>start, end: "YYYY-MM-DD" or "YYYY-MM-DD HH:MM:SS" UTC strings (end day included) | list[dict] | - |  | p/audit / tools/perf/catalog, tools/sqlite_to_pg |  |
| `usage_by_day` (1758) | start, end <br>start, end: date strings, UTC, end day included | list[dict] | - |  | p/audit / tools/perf/catalog, tools/sqlite_to_pg |  |
| `usage_rows` (1773) | start, end <br>start, end: date strings, UTC, end day included | list[dict] (SELECT *) | - |  | p/audit / tools/perf/catalog |  |
| `admin_conversations` (1780) | start, end, limit=500 <br>start, end: date strings, UTC, end day included | list[dict] (client_ip, user_agent, usage totals) | - |  | p/audit / tools/perf/catalog, tools/sqlite_to_pg |  |
| `record_eval_run` (1987) | run <br>run: dict with EVAL_RUN_FIELDS; answer_models and blocked are lists | int (id) | - | W | - / evals/run_evals |  |
| `list_eval_runs` (1999) | - | list[dict] (JSON columns decoded) | - |  | - / tools/sqlite_to_pg |  |
| `get_eval_result` (2007) | cache_key | dict | None (decoded JSON) | - |  | - / evals/run_evals |  |
| `put_eval_result` (2013) | cache_key, result <br>result: any JSON value | None | - | W | - / evals/run_evals |  |
| `thinking_billing_stats` (2058) | start, end <br>start, end: date strings, UTC, end day included | list[dict] | - |  | p/audit / tools/perf/catalog |  |
| `add_review` (2094) | row <br>row: dict (REVIEW fields; `supersedes` optional) | int (id) | ValueError("That review was already corrected." / "The superseded review is not on this conversation."); IntegrityError.constraint == idx_reviews_supersedes (db.py:2115, caught inside); IntegrityError from triggers (text kept) | W | p/review |  |
| `current_reviews` (2120) | conversation_ids=None | list[dict] | - |  | kpi, p/review / evals/score_conversations, tools/perf/catalog |  |
| `review_history` (2137) | conversation_id | list[dict] | - |  | p/review / tools/perf/catalog |  |
| `unscored_closed_conversations` (2149) | rubric_hash | list[dict] | - |  | - / evals/score_conversations |  |
| `add_score` (2159) | conversation_id, verdict, judge_model, rubric_hash, cost_usd | int (id) | IntegrityError from triggers (text kept) | W | - / evals/score_conversations |  |
| `score_spend_since` (2166) | start | float | - |  | p/review / evals/score_conversations, tools/perf/catalog |  |
| `latest_scores` (2173) | - | list[dict] | - |  | p/review / evals/score_conversations, tools/perf/catalog |  |
| `conversation_facts` (2183) | start, end <br>start, end: date strings, UTC, end day included | list[dict] (one per chat with a customer turn; deleted_at included) | - |  | analytics, kpix2 / tools/perf/catalog | kpi.py (5 per review page load) |
| `repeat_contacts` (2241) | start, end, days <br>start, end: date strings, UTC, end day included | tuple (int repeats, int base) | - |  | kpi / tools/perf/catalog |  |
| `repeat_contacts_by_device` (2256) | start, end, days <br>start, end: date strings, UTC, end day included | tuple (int repeats, int base) | - |  | kpi / tools/perf/catalog |  |
| `usage_breakdown` (2304) | start, end <br>start, end: date strings, UTC, end day included | list[dict] | - |  | analytics / tools/perf/catalog |  |
| `reply_sources` (2321) | start, end <br>start, end: date strings, UTC, end day included | list[list[int] | None] | - |  | analytics / tools/perf/catalog |  |
| `tool_counts` (2329) | start, end <br>start, end: date strings, UTC, end day included | list[dict] | - |  | analytics / tools/perf/catalog |  |

### settings

| function (db.py line) | args (non-JSON in bold) | returns | raises | W | callers (runtime / tools,evals,ops) | loop |
|---|---|---|---|---|---|---|
| `settings_overrides` (2270) | - | dict[str,str] | - |  | app_settingsx6, staff_settings |  |
| `settings_version` (2276) | - | int (0 = never) | - |  | app_settings | every rerun of every page |
| `set_setting` (2282) | name, value, old_display, new_display, actor, reason <br>value: str | None (None removes the override) | None | IntegrityError from triggers (text kept) | W | app_settingsx2 |  |
| `settings_history` (2296) | limit=200 | list[dict] | - |  | staff_settingsx2 |  |

### i18n

| function (db.py line) | args (non-JSON in bold) | returns | raises | W | callers (runtime / tools,evals,ops) | loop |
|---|---|---|---|---|---|---|
| `ui_languages` (2338) | enabled_only=False | list[dict] code,label,name_en,enabled | - |  | i18nx2, p/translations, prompts / tools/sqlite_to_pg | i18n.py:252,256 (called inside every texts()/codes()/labels()) |
| `add_ui_language` (2349) | code, label, name_en, actor | None | ValueError("The language <code> already exists.") | W | i18n |  |
| `set_ui_language_enabled` (2358) | code, enabled | None | - | W | i18n |  |
| `ensure_ui_strings` (2363) | defaults, actor='seed' <br>defaults: dict {key: {lang: text}} | None | - | W | i18n |  |
| `ui_text` (2384) | lang | dict[str,str] | - |  | i18nx2 | i18n.texts: 2-12 per rerun |
| `ui_translation_rows` (2392) | lang | list[dict] | - |  | i18n, p/translations / tools/perf/catalog, tools/sqlite_to_pg |  |
| `add_ui_translation` (2416) | key, lang, text, actor, status='pending' | int (id) | IntegrityError from triggers (text kept) | W | i18nx2 | i18n.py:350 (per untranslated key, machine translation) |
| `ui_translation` (2425) | revision_id | dict | None | - |  | i18n |  |
| `set_ui_translation_status` (2431) | revision_id, status, actor | None | IntegrityError from triggers (text kept) | W | i18n |  |

### staff

| function (db.py line) | args (non-JSON in bold) | returns | raises | W | callers (runtime / tools,evals,ops) | loop |
|---|---|---|---|---|---|---|
| `staff_seen` (1945) | email, idle_minutes | bool | - | W | staff / tools/perf/catalog |  |
| `staff_idle` (1960) | email, idle_minutes | bool | - |  | staff / tools/perf/catalog |  |

### ops

| function (db.py line) | args (non-JSON in bold) | returns | raises | W | callers (runtime / tools,evals,ops) | loop |
|---|---|---|---|---|---|---|
| `connect` (662) | write=False | context manager (a Conn object): not API-able | - |  | - / tools/perf/catalog |  |
| `init_db` (670) | - | None | - |  | app, p/admin, p/audit, p/feedback, p/lessons, staff / evals/lesson_ab, evals/run_evals, evals/score_conversations, ops, tools/perf/seed |  |
| `schema_version` (676) | - | int | - |  | - / ops, tools/perf/catalog, tools/sqlite_to_pg |  |
| `checkpoint` (871) | - | bool/None (WAL truncate) | - | (file) | - |  |
| `backup_to` (882) | path <br>**path: filesystem path on the DB host** | None (writes a file on the DB host) | - | (file) | - / ops |  |
| `verify_backup` (887) | path <br>**path: same** | tuple (integrity result, dict of row counts) | - |  | - / ops |  |
| `restore_check` (892) | path <br>**path: same** | dict (Postgres only) | - |  | - / ops |  |
| `health_report` (897) | - | dict (Postgres only) | - |  | - / ops, tools/perf/catalog |  |
| `health_write` (902) | - | True | - | W | - / ops, tools/perf/catalog |  |
| `last_success_by_provider` (909) | - | dict[str,str] | - |  | - / ops, tools/perf/catalog |  |

`checkpoint` is the only function with no caller outside `db.py` and tests (`erase_conversations` calls it after its transaction).
Functions with **no runtime caller** (only `ops.py`, `tools/`, `evals/`; candidates for the `INTERNAL` list, D9):
`add_score`, `backup_to`, `checkpoint`, `connect`, `get_eval_result`, `health_report`, `health_write`, `last_success_by_provider`,
`list_erasures`, `list_eval_runs`, `list_tool_calls`, `put_eval_result`, `record_eval_run`, `restore_check`, `schema_version`,
`unscored_closed_conversations`, `verify_backup` (17). The brief's `GET /v1/erasures`, `/v1/eval-runs`, `/v1/eval-results/{key}` have **no portal
page that calls them today**; `evals/` and `ops.py` stay direct under D9, so they can wait.

### 3.3 `db.py` reads `config.*` at call time

`LESSON_MAX_TOKENS`, `LESSON_MAX_ACTIVE`, `LESSON_REVIEW_DAYS`, `STAFF_IDLE_MINUTES` (editable in Admin > Settings),
`CONTENT_TWO_PERSON`, `REPEAT_CONTACT_USE_IP` (locked, env-only), and the review vocabularies `REVIEW_TAGS`, `SEVERITIES`, `SAMPLE_REASONS`,
`REVIEW_INTENTS`, `FAILURE_TAGS`, `DISPOSITIONS`. `db.py` also imports `guardrails` (`plate_key`) and `dbcore` reads `DB_PATH`,
`DATABASE_URL`, `DB_SSL*`, `DB_POOL_MAX`, timeouts. So the API process must have **the same locked env values as today's app** and must run
`app_settings.refresh()` itself, otherwise an admin's change of `LESSON_MAX_ACTIVE` would apply in Streamlit and not where it is enforced.

## 4. Consistency, in-process state, direct database use

### 4.1 Callers that rely on two or more db calls being consistent

Today every `db.*` call is its own transaction on a fresh connection, so none of these is transactional now; the list says which ones
**depend on the server closing the gap inside one call** (these must stay one endpoint with the same arguments) and which merely tolerate a gap.

| # | where | calls | what it relies on | verdict |
|---|---|---|---|---|
| 1 | `chatbot.py:1038-1060` | `ticket_by_key` -> `list_tickets` (cap) -> `create_ticket(idempotency_key, max_tickets)` -> `set_handoff_reason` -> `request_number` | the first two are advisory; the real guard is **inside** `create_ticket` (conversation row lock, key re-check, cap re-check) | `create_ticket` must keep `idempotency_key` and `max_tickets` as arguments of **one** request; the rest tolerates a gap (a ticket without a reason is harmless) |
| 2 | `chatbot.py:261-262` | `active_lessons()` then `published_snapshot()` | the two are frozen together on the new conversation (ids). A publish between them mixes states, today too | keep two endpoints or offer one `context` read later; no new guarantee needed |
| 3 | `chatbot.py:282-293` | `get_conversation`, `load_messages`, `current_content`/`content_by_revision_ids`, `lessons_by_ids` | byte-identical resume seed: needs the **frozen ids**, and revisions/lessons are append-only, so order does not matter | safe over HTTP |
| 4 | `chatbot.py:341-352` | `create_conversation` then `remember_device` | a crash between leaves the chat unlinked from the device | tolerated |
| 5 | `chatbot.py:415,536` | `append_messages` (returns last id) then `record_usage(message_id=...)` | `usage_log.message_id` has no FK; ordering only | caller must wait for the id; keep sequential |
| 6 | `limits.py:78-80` | `take_token(session)` then `take_token(ip)` | session charged first; a refused session does not spend the IP token | two calls, tolerated |
| 7 | `limits.py:40-42` | `spend_between` then `record_budget_alert` | alert recorded once (`True` only the first time) | server-side idempotent already |
| 8 | `staff.py:202-206` | `take_token("login:..")` then `reset_bucket` on success | none beyond order | tolerated |
| 9 | `staff.py:74`, `101` | `staff_seen` (write + decision) / `staff_idle` (read-only twin) | `staff_seen` returns False **and forgets the user** in one transaction | one endpoint each; do not split |
| 10 | `app_settings.py:424-455` | `settings_overrides()` -> cross-check -> `set_setting` -> `refresh()` | last writer wins (no compare-and-swap); each change writes one history row | add `If-Match`-style check only if wanted; not today's behaviour |
| 11 | `app_settings.py:479-489` | `settings_version()` then `settings_overrides()` | version read **first**, so a change in between is picked up at the next poll (safe direction) | keep the read order |
| 12 | `pages/admin.py` | `publish_preview()` shown, then `publish(actor, reason)` | `publish` always takes the latest approved version at that instant; preview can be stale, today too | same |
| 13 | `pages/audit.py` | `find_conversations` -> `verified_customer_ids` -> `export_conversations` -> `erase_conversations` | S2: an erasure found by contact must not span two customers (client-side check over two calls); `erase_conversations` locks the chats then counts then deletes, then **calls `checkpoint()` after commit** | erasure stays one endpoint; the check stays in the portal (or moves server-side) |
| 14 | `app.py:362,467` | `takeover_holder`, `last_staff_message_id` | refresh when the holder or the last staff message id changed | independent reads |
| 15 | `app.py:102-108`, `staff.py:55` | `init_db`, `purge_older_than`, `ensure_default_content` (7 x `ensure_default_items`), run per process start (app) and **per rerun** (staff pages, measured 7 + 2 calls) | `init_db` serialised by `db._INIT_LOCK`; `import_content` / `ensure_default_items` by advisory lock `K_SEED`; migrations by `K_MIGRATE` | move to API start-up |

### 4.2 In-process state that must move, be shared, or stay

| state | where | touches db? | decision input |
|---|---|---|---|
| circuit breakers, disabled providers | `providers.BREAKER` | no | stays in Streamlit (per process, as today) |
| model-call semaphore | `chatbot._SLOTS`, `_default_client` cache | no | stays; `app_settings._clear_clients()` clears it on secret change |
| settings cache | `app_settings._STATE`, `_ORIGINAL`, `_LOCK`, **`os.environ` + `importlib.reload(config)`** | yes (`settings_version`, `settings_overrides`) | per process. The API needs its own `refresh()` (3.3). `_clear_clients()` imports `chatbot` and `providers`: the API must not import them (needs a hook). `refresh()` also keys on `dbcore.backend_id()`, which the facade cannot answer |
| **UI-managed secrets** | `settings_overrides()` returns `ANTHROPIC_API_KEY` / `GEMINI_API_KEY` (editable `secret` settings) and `refresh()` writes them to `os.environ` of the process that calls it | yes | **Design question for DESIGN.md:** today the chat process receives secret values from the database. Over HTTP either the chat token may read secret overrides (a private-network secret transfer) or model keys stay env-only for the chat. Not covered by D1-D9 |
| `db._INIT_LOCK`, `dbcore._PG` pool + `_LOCK` | `db.py`, `dbcore/__init__.py` | yes | owned by the API process only after cutover; Streamlit loses the pool |
| i18n caches | none: `i18n.texts()` calls `ui_text` and `ui_languages` on **every rerun** (2-12 + 3-6 per script run) | yes | no cache to move; a read cache is a new feature (ETag) |
| `st.session_state` / `ChatBot.ss` (149 references in `chatbot.py`, 13 in `app.py`, 13 in `staff.py`, 10 in `pages/admin.py`) | `conversation_id`, `lesson_ids`, `content_revision_ids`, `publication_id`, `session_conversation_ids`, `resume_tokens`, `device_token`, PII token map (never stored) | no | stays in Streamlit; the API receives the **conversation id from the session**, so chat scope can ask for any id (see 6.3) |
| `@st.cache_resource` | `app.py:102` runs `init_db` + `purge_older_than` once per process | yes | moves to API start-up; retention purge needs a scheduler there |
| `guardrails.plate_key`, `lru_cache` of protected texts | `db.find_conversations` imports `guardrails` | no | API process imports `guardrails`; no state |

### 4.3 Direct `dbcore` / `connect` / engine use outside `db.py`

| file | use | note |
|---|---|---|
| `app_settings.py:482` | `dbcore.backend_id()` | **runtime module**: part of the settings cache key |
| `ops.py:32, 201` | `dbcore.backend_id()`, `from dbcore import pg_migrations`, 12 `db.*` calls (`backup_to`, `verify_backup`, `restore_check`, `health_report`, `health_write`, `schema_version` x3, `last_success_by_provider`, `init_db` x2, `DBError` x4) | operator CLI on the API host (D9) |
| `tools/perf/catalog.py:43` | `db.connect()` (80 call sites sampling all functions) | throw-away perf database only |
| `tools/perf/load.py:130` | `dbcore.backend()._get_pool()` | reads pool counters |
| `tools/perf/capture.py`, `seed.py`, `common.py` | `psycopg` directly, `dbcore.sql.to_pyformat`, `pg_backend.Conn.execute` patched | perf tools (approved 2026-12-12) |
| `tools/sqlite_to_pg.py` | `sqlite3`, `psycopg`, `dbcore.pg_backend`, `pg_migrations`, `dbcore.close_all()` + 23 `db.*` reads | one-off ETL (D7 exception) |
| `evals/*.py` | only `db.*` (no `connect`, no `dbcore`): `lesson_ab` activates/approves lessons, `run_evals` records runs/results, `score_conversations` reads/writes scores | operator tools |
| `tests/` | 56 files import `db`/`dbcore`; `tests/support/raw.py` runs owner-role SQL | enforcement test must allow `tests/` |

## 5. Calls per scenario, and time per call

Method: a throw-away test (deleted) wrapped every public `db` function (all but `connect`) with a counter; **only the outermost call is
counted** (`published_snapshot` -> `current_content` is one, as it would be one request). Customer scenarios drive `app.py` with
`streamlit.testing.v1.AppTest` and a scripted fake model client (same as `tests/test_app.py`); staff scenarios open each `pages/*.py`
signed in as an editor on `tests/support/synth.small_world()`. Each number is the whole script run (Streamlit reruns the full script
on every interaction), so it includes the i18n and settings reads on every rerun. The counts are **identical on SQLite and
PostgreSQL** (all 25 scenarios compared).

| scenario | db calls | most frequent |
|---|--:|---|
| customer: page load (new visitor, once per process the 7 `ensure_default_items` run too) | 21 | `ensure_default_items` x7, `ui_languages` x3, `ui_text` x2 |
| customer: first turn (new chat, plain reply) | **31** | `ui_text` x12, `ui_languages` x6, `append_messages` x2, `current_content` x2, `list_conversations` x2, `settings_version` x2 |
| customer: second turn (same chat) | 24 | `ui_text` x4, `ui_languages` x6, `takeover_holder` x2, `conversation_spend` x2 |
| customer: click New chat | 10 | `ui_languages` x4 |
| customer: resume a chat from the sidebar | 22 | `ui_text` x6, `ui_languages` x6, `list_conversations` x2 |
| customer: plain rerun of a resumed chat | 8 | `ui_languages` x3, `ui_text` x2 |
| customer: tool turn (`create_support_request`, new chat) | **42** | `ui_text` x12, `ui_languages` x6, `list_tickets` x4, `append_messages` x3 |
| customer: rerun after a ticket exists | 11 | |
| takeover refresh: customer rerun while a person holds the chat | 11 | `takeover_holder` x2, `last_staff_message_id`, `load_messages` |
| takeover refresh: staff inbox page load / rerun | 6 / 6 | `open_handoffs` x2, `staff_seen`, `staff_idle` |
| staff page load: admin / rerun | 28 / 27 | `ensure_default_items` x7, `init_db` x2, `never_verified` x2, `list_revisions` x2 |
| staff page load: audit | 13 / 12 | `spend_between` x2, `init_db` x2 |
| staff page load: feedback | 14 / 13 | |
| staff page load: inbox | 12 / 11 | `open_handoffs` x2, `staff_idle` x2 |
| staff page load: lessons | 11 / 10 | `list_lessons` x4 |
| staff page load: review | 15 / 14 | `conversation_facts` x5 |
| staff page load: translations | 6 / 5 | |

Findings that matter for the design:

1. **18 of the 31 calls of a plain first turn (58%) are `ui_text` / `ui_languages`**, read-only and identical between reruns. With the brief's ETag/304 plan or a short TTL they cost nothing. A turn also calls `settings_version` twice and `list_conversations` twice.
2. The tool turn is the maximum seen (42): 4x `list_tickets` in one turn is the same list read again (`chatbot.py:318,428,1040,1063`).
3. Staff pages repeat start-up work on every rerun: `init_db` 1-2 times, and the admin page runs 7 `ensure_default_items`. These belong to API start-up.
4. Loops over a db function (candidate N+1 over HTTP): `delete_conversation` (`app.py:396`, per chat), `record_tool_call` (`chatbot.py:899`, per repeated tool block), `add_ui_translation` (`i18n.py:350`, per key), `create_item` (`pages/admin.py:57`, per uploaded item), `update_category` (`pages/admin.py:363,366`), `spend_between` + `record_budget_alert` (`limits.py:40,42`, per budget period), `ensure_default_items` (`prompts.py:78`, per default category), `list_lessons` (4 per page), `conversation_facts` (5 per page).

Time per outermost call, in process, p50 / p95 over all 383 calls: **SQLite 2.16 ms / 4.73 ms** (a temp file, WAL), **PostgreSQL 3.86 ms / 6.48 ms**
(the local Docker `postgres:16`, loopback, pooled). Writes (`append_messages`, `create_conversation`, `record_usage`, `record_tool_call`,
`set_handoff_reason`) are 4.6 to 5.3 ms on both. On Postgres `init_db` is 0.02 ms because migrations only run when
`DATABASE_MIGRATOR_URL` is set. Per-function numbers have 1 to 44 samples, so read them as indicative; they do **not** include HTTP, JSON or
serialisation (that is prompt 4).

| scenario | db calls | notes |
|---|--:|---|
| customer: page load (new visitor) | 21 | ensure_default_items x7, ui_languages x3, ui_text x2, active_lessons x1 |
| customer: first turn (new chat, plain reply) | 31 | ui_text x12, ui_languages x6, append_messages x2, current_content x2 |
| customer: second turn (same chat) | 24 | ui_languages x6, ui_text x4, conversation_spend x2, list_conversations x2 |
| customer: click New chat | 10 | ui_languages x4, ui_text x2, active_lessons x1, list_conversations x1 |
| customer: resume a chat from the sidebar | 22 | ui_languages x6, ui_text x6, list_conversations x2, settings_version x2 |
| customer: plain rerun of a resumed chat | 8 | ui_languages x3, ui_text x2, list_conversations x1, settings_version x1 |
| customer: tool turn (create_support_request, new chat) | 42 | ui_text x12, ui_languages x6, list_tickets x4, append_messages x3 |
| customer: rerun after a ticket exists | 11 | ui_languages x3, ui_text x2, current_content x1, list_conversations x1 |
| takeover refresh: customer page rerun while a person holds the chat | 11 | ui_languages x3, takeover_holder x2, ui_text x2, last_staff_message_id x1 |
| takeover refresh: staff inbox page load (held chat selected) | 6 | open_handoffs x2, init_db x1, settings_version x1, staff_idle x1 |
| takeover refresh: staff inbox rerun | 6 | open_handoffs x2, init_db x1, settings_version x1, staff_idle x1 |
| staff page load: admin (editor, synthetic world) | 28 | ensure_default_items x7, init_db x2, list_categories x2, list_revisions x2 |
| staff page rerun: admin | 27 | ensure_default_items x7, init_db x2, list_categories x2, list_revisions x2 |
| staff page load: audit (editor, synthetic world) | 13 | init_db x2, spend_between x2, admin_conversations x1, list_budget_alerts x1 |
| staff page rerun: audit | 12 | init_db x2, spend_between x2, admin_conversations x1, list_budget_alerts x1 |
| staff page load: feedback (editor, synthetic world) | 14 | init_db x2, accuracy_stats x1, count_feedback x1, count_tickets x1 |
| staff page rerun: feedback | 13 | init_db x2, accuracy_stats x1, count_feedback x1, count_tickets x1 |
| staff page load: inbox (editor, synthetic world) | 12 | open_handoffs x2, staff_idle x2, get_conversation x1, init_db x1 |
| staff page rerun: inbox | 11 | open_handoffs x2, staff_idle x2, get_conversation x1, init_db x1 |
| staff page load: lessons (editor, synthetic world) | 11 | list_lessons x4, init_db x2, lesson_usage x1, list_categories x1 |
| staff page rerun: lessons | 10 | list_lessons x4, init_db x2, lesson_usage x1, list_categories x1 |
| staff page load: review (editor, synthetic world) | 15 | conversation_facts x5, current_reviews x2, repeat_contacts x2, init_db x1 |
| staff page rerun: review | 14 | conversation_facts x5, current_reviews x2, repeat_contacts x2, init_db x1 |
| staff page load: translations (editor, synthetic world) | 6 | init_db x1, settings_overrides x1, settings_version x1, staff_seen x1 |
| staff page rerun: translations | 5 | init_db x1, settings_version x1, staff_seen x1, ui_languages x1 |

| function | n | SQLite p50 ms | SQLite p95 ms | Postgres p50 ms | Postgres p95 ms |
|---|--:|--:|--:|--:|--:|
| accuracy_stats | 2 | 1.99 | 2.05 | 3.82 | 3.84 |
| active_lessons | 4 | 1.97 | 2.10 | 3.57 | 4.08 |
| admin_conversations | 2 | 2.80 | 3.06 | 5.06 | 5.88 |
| append_messages | 6 | 4.89 | 5.88 | 4.95 | 5.31 |
| content_by_revision_ids | 4 | 2.37 | 2.54 | 6.08 | 6.61 |
| content_is_empty | 3 | 1.92 | 2.12 | 3.58 | 4.58 |
| conversation_facts | 10 | 2.28 | 3.02 | 4.27 | 5.51 |
| conversation_spend | 2 | 2.32 | 2.32 | 3.62 | 3.74 |
| count_feedback | 2 | 2.09 | 2.22 | 3.59 | 3.62 |
| count_tickets | 2 | 2.15 | 2.28 | 4.12 | 4.96 |
| create_conversation | 2 | 5.03 | 5.32 | 4.99 | 5.34 |
| create_ticket | 1 | 4.95 | 4.95 | 9.95 | 9.95 |
| current_content | 8 | 2.65 | 3.28 | 7.60 | 8.85 |
| current_reviews | 4 | 2.14 | 2.54 | 3.89 | 4.19 |
| ensure_default_items | 21 | 2.01 | 2.70 | 4.37 | 5.48 |
| ensure_ui_strings | 1 | 2.07 | 2.07 | 4.71 | 4.71 |
| expiry_queue | 2 | 2.46 | 2.52 | 4.87 | 4.99 |
| get_conversation | 3 | 1.98 | 2.04 | 3.75 | 3.93 |
| init_db | 25 | 2.28 | 3.28 | 0.02 | 0.03 |
| last_staff_message_id | 1 | 2.56 | 2.56 | 3.64 | 3.64 |
| latest_scores | 2 | 2.07 | 2.09 | 3.70 | 3.79 |
| lesson_usage | 4 | 2.16 | 2.18 | 3.44 | 3.61 |
| lessons_by_ids | 1 | 2.02 | 2.02 | 3.30 | 3.30 |
| list_budget_alerts | 2 | 1.98 | 1.99 | 3.77 | 4.08 |
| list_categories | 7 | 2.05 | 2.13 | 3.87 | 5.98 |
| list_conversations | 13 | 2.18 | 2.51 | 3.72 | 4.82 |
| list_feedback | 2 | 2.03 | 2.05 | 5.15 | 5.35 |
| list_grounding_flags | 2 | 2.14 | 2.21 | 4.01 | 4.22 |
| list_items | 2 | 2.14 | 2.23 | 4.10 | 4.12 |
| list_lessons | 8 | 1.97 | 2.16 | 3.34 | 3.99 |
| list_publications | 2 | 1.98 | 2.03 | 3.54 | 3.65 |
| list_ratings | 2 | 2.14 | 2.25 | 4.23 | 4.77 |
| list_revisions | 4 | 2.14 | 2.32 | 3.74 | 3.85 |
| list_tickets | 8 | 2.01 | 2.28 | 3.56 | 3.80 |
| load_messages | 5 | 2.04 | 2.48 | 3.62 | 3.74 |
| message_timeline | 2 | 2.02 | 2.11 | 4.02 | 4.32 |
| never_verified | 4 | 2.32 | 2.40 | 4.15 | 4.55 |
| open_handoffs | 8 | 2.09 | 2.63 | 5.77 | 7.32 |
| outcome_stats | 2 | 2.04 | 2.16 | 3.65 | 3.80 |
| publish_preview | 2 | 2.38 | 2.50 | 4.36 | 4.60 |
| published_snapshot | 2 | 2.55 | 2.62 | 9.05 | 9.15 |
| purge_older_than | 1 | 1.98 | 1.98 | 6.49 | 6.49 |
| record_tool_call | 1 | 4.57 | 4.57 | 5.19 | 5.19 |
| record_usage | 3 | 5.08 | 7.45 | 4.82 | 6.78 |
| repeat_contacts | 4 | 2.16 | 2.28 | 3.58 | 3.70 |
| request_number | 1 | 2.26 | 2.26 | 3.40 | 3.40 |
| score_spend_since | 2 | 2.02 | 2.10 | 3.38 | 3.56 |
| set_handoff_reason | 1 | 5.13 | 5.13 | 4.66 | 4.66 |
| settings_overrides | 7 | 2.04 | 2.37 | 3.52 | 3.92 |
| settings_version | 29 | 2.14 | 3.01 | 4.29 | 4.95 |
| spend_between | 8 | 1.96 | 2.38 | 3.73 | 4.02 |
| staff_idle | 6 | 2.02 | 2.31 | 3.86 | 4.87 |
| staff_seen | 16 | 3.89 | 5.72 | 5.89 | 6.95 |
| take_token | 3 | 4.78 | 5.14 | 6.06 | 7.71 |
| takeover_events | 2 | 1.98 | 1.99 | 3.96 | 4.28 |
| takeover_holder | 11 | 2.26 | 2.38 | 3.88 | 4.50 |
| thinking_billing_stats | 2 | 2.55 | 2.63 | 4.83 | 5.40 |
| ticket_by_key | 1 | 1.97 | 1.97 | 3.73 | 3.73 |
| ui_languages | 42 | 2.16 | 2.92 | 3.40 | 4.52 |
| ui_text | 44 | 2.17 | 2.66 | 3.72 | 4.43 |
| ui_translation_rows | 2 | 3.57 | 4.03 | 5.57 | 5.64 |
| unverified_items | 2 | 2.34 | 2.34 | 4.05 | 4.09 |
| usage_by_day | 2 | 2.08 | 2.12 | 4.32 | 4.43 |
| usage_by_model | 2 | 2.45 | 2.47 | 4.20 | 4.32 |
| usage_rows | 2 | 2.12 | 2.15 | 4.09 | 4.11 |

Rough budget (not measured): 31 calls x (3.9 ms db + an HTTP round trip) on a plain first turn if nothing is cached; removing the 18 i18n reads leaves 13.

## 6. Security inventory

### 6.1 Which functions return what

| sensitive data | returned by | notes |
|---|---|---|
| **`client_ip`, `user_agent`** (staff audit only, never to a model, never shown to viewers) | `get_conversation`, `list_conversations` (`SELECT *`, **called from the customer chat**: `app.py:382`, `chatbot.py:282,364`), `list_feedback`, `admin_conversations`, `export_conversations`; `create_conversation` writes them; `repeat_contacts_by_device` hashes them internally | **chat-scope projections must drop both** (today the chat process receives them) |
| `resume_hash`, `device_hash` (pseudonymous capability tokens: a hash of the browser's resume or device token) | `get_conversation`, `list_conversations`, `export_conversations`; accepted by `resumable_conversation`, `remember_device`, `device_conversations`, `forget_device` | `resume_hash` is what lets a browser reopen a chat: treat as a secret in logs |
| `verified_customer_id` | `get_conversation`, `list_conversations`, `find_conversations`, `verified_customer_ids`, `export_conversations` | no db function writes it (test-only raw UPDATE) |
| **real contact data**: `contact_phone`, `plate`, `contact_name`, `preferred_contact_time`, ticket `payload` | `list_tickets` (`SELECT *`; **chat path**: `app.py:365` shows the customer their own ticket, `chatbot.py:318,428,1040,1063` read `ref`/count), `export_conversations`; `create_ticket` writes them; `find_conversations(contact=)` and `repeat_contacts` search/compare them | the only real PII stored; editors only on staff pages (`staff.contact` / `sees_contact`); chat scope needs a reduced projection (id, ref, kind, created_at) |
| **customer message text** (redacted before storage, may still hold names, addresses) | `append_messages`, `load_messages`, `list_grounding_flags`, `message_timeline`, `export_conversations`, `staff_reply` | request/response bodies are never logged |
| **`staff_actor`** (who replied) | `message_timeline` (admin), `takeover_events`, `open_handoffs`, `takeover_holder` (email); `load_messages` returns only the boolean `staff`, `last_staff_message_id` only an id | **never to the customer or a model**: chat-scope `load_messages` already complies; the facade must not add `staff_actor` |
| staff emails / actors | `list_items`, `list_revisions`, `list_lessons`, `list_publications`, `settings_history`, `list_erasures`, `current_reviews`, `ui_translation_rows`, ... | admin scope |
| **secret values** | `settings_overrides()` (raw override values, including `ANTHROPIC_API_KEY`, `GEMINI_API_KEY` set by an admin); `settings_history` stores only the `display` text | the most sensitive read in the API: admin or a named internal consumer, never logged (4.2) |
| rate-limit keys | `take_token` keys are `session:<key>`, `ip:<sha256[:32]>`, `login:<email>`; `rate_buckets` is not returned by any function | the email is in the key; do not log the key |

### 6.2 Destructive or irreversible functions

| function | effect | guard today |
|---|---|---|
| `erase_conversations(ids, actor)` | hard delete of chats and derived rows (messages, tickets, ratings, feedback), WAL checkpoint; one `erasure_log` row | `pages/audit.py`, editor; **irreversible**. `usage_log`/`tool_audit` keep rows with `conversation_id` cleared |
| `purge_older_than(days)` | hard delete by age (retention); runs from `app.py:108` at start | not a user action; scheduler |
| `delete_conversation` | soft delete (`deleted_at`) by the customer; staff still see it | `app.py:396` only for ids in this session |
| `publish(actor, reason)` | advances the content pointer used by **all new chats** | editor + reason; two-person rule is at `approve_revision` |
| `approve_revision`, `approve_lesson`, `activate_lesson`, `retire_lesson`, `promote_lesson`, `move_revision` | change what customers get; two-person / author != approver rule inside `db` | editor |
| `set_setting(name, value, ..., actor, reason)` | changes live config of the process (and a secret) | `STAFF_ADMINS` only; locked settings are not changeable |
| `staff_reply`, `pickup`, `handback` | speak to a customer as a person / stop the AI | holder rules inside `db` |
| `create_ticket` | creates a human work item with real PII | cap + idempotency |
| `import_content`, `ensure_default_items`, `ensure_ui_strings`, `add_ui_language` | seed/extend content and language lists | start-up |
| `backup_to`, `checkpoint`, `restore_check`, `verify_backup`, `health_write` | files/ops on the DB host | operator only (D9) |
| `record_usage` | append-only cost ledger (no text) | chat scope |

### 6.3 Authorisation facts the design must respect

- **Chat scope is not per-conversation today.** The chat process has the whole database, and ownership ("this browser's chats") is only
  enforced by Streamlit showing `ss.session_conversation_ids`. Over HTTP the chat token could read or write **any** conversation id and
  any `GET /v1/conversations?...`. A guess-resistant capability per chat (e.g. `resume_hash` or an id the API checks against a session
  claim) is a design topic for `DESIGN.md`; it is not in D1-D9.
- Identity for customer data tools comes from session state, not from model input (`tools.py`): unchanged, since `tools.py` does not import `db`.
- Role gate: `staff.require_staff()` decides editor/viewer/translator in the portal; `db` functions take an `actor` string and check only that it
  is non-empty (and the author != approver rules). **The API is the only place that can enforce roles server-side** (D4).

### 6.4 Append-only tables

Source: `docs/postgres/INVENTORY.md` section 2 and `db.py`.

- **Enforced by triggers** (update and/or delete refused, 25 triggers): `content_revisions`, `content_publications`,
  `content_publication_items`, `content_categories` and `content_items` (never deleted), `lessons` (text; delete refused),
  `reviews`, `conversation_scores`, `settings_revisions`, `takeover_events`, `ui_translations` (approved is final), `ui_languages` and
  `ui_strings` (never deleted).
- **Append-only by convention** (no trigger): `messages` (rows are inserted; `mark_grounding_reviewed` and `end_conversation` update metadata
  columns only; deletion only through the conversation cascade of `erase_conversations` / `purge_older_than`), `usage_log`, `tool_audit`,
  `erasure_log`, `eval_runs`, `budget_alerts`. On Postgres, privileges can enforce what SQLite cannot.
- **Mutable by design**: `conversations`, `handoff_tickets` (create only through `db`; no update function exists), `ratings` and `feedback`
  (upsert), `lessons.status`, `rate_buckets`, `staff_activity`, `settings_values` (current value), `health_check`, `eval_cache`, `ui_languages.enabled`.
- Consequence for routes: no `PUT`/`PATCH`/`DELETE` on the first two groups.

## 7. Environment

| item | state |
|---|---|
| interpreter | `.venv`: Python 3.14.3 (Dockerfile: `python:3.14-slim`) |
| `fastapi` | **not installed**. `pip install --dry-run fastapi` resolves **fastapi 0.168.0 + annotated-doc 0.0.7** (fastapi needs `starlette>=1.6.0`, `pydantic>=2.9.0`, `anyio>=4.1.0`, `typing-extensions>=4.13.0`, `typing-inspection>=0.4.2`, `annotated-doc>=0.0.2`; its metadata also lists `opentelemetry-api>=1.44.0` without extra, which the resolver did not add: re-check on the real install) |
| `starlette` | 1.10.0 (required by `streamlit` 1.68.0) |
| `uvicorn` | 0.55.0 (required by `streamlit`) |
| `pydantic` / `pydantic_core` | 2.14.4 / 2.50.5 (not in `requirements.txt`; installed through `anthropic` and others) |
| `httpx` | 0.29.0, installed only through `ollama` (optional package, but listed in `requirements.txt`) |
| `httpx2` / `httpcore2` | 2.18.0, required by `anthropic` 2.17.0 and `google-genai`; both have `Client` and `Limits` |
| `anyio` 4.16.0, `h11` 0.16.0, `websockets` 17.4, `psycopg` 3.3.10 (+pool 3.3.4), `pytest` 9.2.0, `anthropic` 2.17.0, `streamlit` 1.68.0 | present |
| `requirements.txt` today | streamlit, anthropic, python-dotenv, pytest, google-genai, ollama, pypdf, python-docx, pillow, Authlib, psycopg: **no fastapi, httpx, uvicorn or pydantic line** |
| databases | SQLite file (`DB_PATH`, default `data/eva.db`) or Postgres via `DATABASE_URL`; tests use `tmp_path` or throw-away clones |
| today's process model | one container, `streamlit run app.py` on 8501 (Dockerfile: "One instance only": SQLite and in-process breakers/slots). No compose file in the repo |
| local start (no API exists yet; planned commands) | terminal 1: `.venv/Scripts/python.exe -m uvicorn eva_api.app:create_app --factory --host 127.0.0.1 --port 8000`; terminal 2: `.venv/Scripts/python.exe -m streamlit run app.py --server.port 8501` with only `EVA_API_URL=http://127.0.0.1:8000` and a token in its environment. Today only terminal 2 exists |
| two-backend tests | `bash tools/test_all.sh` (SQLite, then Postgres through `eva-pg16-test` on 127.0.0.1:15432) |

## 8. Decisions (asked 2026-12-12; the answers are the recommendations of `api/DESIGN_BRIEF.md`)

| # | decision | answer |
|---|---|---|
| D1 | framework | **FastAPI + Pydantic v2 + uvicorn** |
| D2 | HTTP client in `store/` | **httpx**, declared explicitly (`httpx>=0.28`); the brief's premise was corrected in section 0 (it comes from `ollama`, not `anthropic`; `anthropic` uses `httpx2`) |
| D3 | service auth | **two service tokens (`chat`, `admin`)**, scopes `chat`, `admin:read`, `admin:write`, constant-time compare, never logged |
| D4 | staff actor | **portal sends `X-Eva-Actor` + `X-Eva-Role` with the admin token; the API redacts contact fields for `viewer`**; the chat token may never send an actor |
| D5 | error format | **RFC 9457 `application/problem+json`**, stable `code`, `request_id`, `errors[]`; business text carried unchanged in `detail` (3.1) |
| D6 | pagination | **cursor on row id for unbounded lists** (`limit` max 200), ISO `start`/`end` for windows, offset only for small admin lists |
| D7 | versioning | **`/v1`**, committed `docs/api/openapi.json`, contract test that fails on an unreviewed diff, additive changes only inside v1 |
| D8 | topology | **same image, second process**; docker compose for dev, second container in prod, API on a private interface |
| D9 | direct use | **`ops.py`, `tools/`, `evals/` stay direct** on the API host; backup/restore never over HTTP |
| deps | requirements | **approved for a later prompt:** `fastapi>=0.168` (new) and `httpx>=0.28` (declared), and also `uvicorn>=0.30` and `pydantic>=2.9` declared. Nothing was installed or edited in this prompt |

Exact lines the later prompt may add to `requirements.txt` (not added now):
`fastapi>=0.168`, `httpx>=0.28`, `uvicorn>=0.30`, `pydantic>=2.9`. New packages on disk: `fastapi`, `annotated-doc`.

## 9. Open points for DESIGN.md (not decisions yet)

1. **Secrets in settings** (4.2): how the chat process gets `ANTHROPIC_API_KEY`/`GEMINI_API_KEY` set in the admin UI.
2. **Chat scope authorisation** per conversation (6.3).
3. **API-side `app_settings.refresh()`** and the locked env that must match the app's (3.3); `_clear_clients()` imports `chatbot`/`providers`.
4. **Projections for chat scope**: `get_conversation`, `list_conversations`, `list_tickets` carry IP, User-Agent, hashes and contact data today.
5. **Cache plan**: `ui_text`, `ui_languages`, `settings_version`, content reads (5.1) instead of a batched context endpoint.
6. **Batch endpoints**: `record_tool_call` per block, `create_item`, `update_category`, `add_ui_translation`, `delete_conversation` loops (5.4).
7. **Routes for functions no portal page calls** (`list_erasures`, `list_eval_runs`, `get_eval_result`, `list_tool_calls`): leave out of v1 unless wanted.
8. **Start-up work to move**: `init_db`, `ensure_default_content`, `purge_older_than`, `ensure_ui_strings`.
9. **Idempotency**: `create_ticket` already has `idempotency_key` per (conversation, summary hash) in `db`; HTTP `Idempotency-Key` for it should map to that argument, not to a second mechanism. `append_messages`, `record_usage` have none in `db` (a retry duplicates rows), which is why the brief's migration 30 is needed.
10. Brief counts to correct: 191 runtime sites in 19 modules (not ~140 in 24); `limits.py` has no breakers.

## 10. Verification of this prompt

- No code changed. `git status` shows only the new `docs/api/INVENTORY.md` (plus the untracked `api/` and `.vscode/` that existed before).
- Two throw-away tests (call counting, result types) were created under `tests/`, run on both backends, and deleted.
- SQLite: **1173 passed, 141 skipped** (same as the baseline). The skips are PostgreSQL-only tests and the opt-in 1M ETL rehearsal.
- PostgreSQL (`EVA_TEST_BACKEND=postgres`, `eva-pg16-test`): **1307 passed, 7 skipped** (SQLite-file backups and the opt-in ETL rehearsal), 14 min 18 s.
- The first `bash tools/test_all.sh` run passed on SQLite but its Postgres half failed at fixture setup (`password authentication failed for user "eva_migrator"`, 34 failed, 1229 errors), after I had run two small throw-away Postgres sessions against the same container during the SQLite half. A clean standalone Postgres run right afterwards passed. The root cause was not isolated; treat concurrent runs against `eva-pg16-test` as unsafe.

