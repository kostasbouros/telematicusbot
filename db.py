"""The only module that touches SQLite. Parameterized queries only."""
import hashlib
import hmac
import json
import logging
import re
import secrets
import threading
import time
import unicodedata
from datetime import datetime, timedelta, timezone

import config
import dbcore
import guardrails
import products
from dbcore import DBError, IntegrityError, OperationalError  # noqa: F401  (db.DBError, ... for callers)

# Append new migrations; never edit an old one. Each ends by setting its own user_version.
MIGRATIONS = [
    """
    BEGIN;
    CREATE TABLE IF NOT EXISTS customers (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        email TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS orders (
        id TEXT PRIMARY KEY,
        customer_id TEXT NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
        kind TEXT NOT NULL,
        status TEXT NOT NULL,
        updated TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS conversations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL DEFAULT '',
        verified_customer_id TEXT,
        outcome TEXT,
        ended_at TEXT,
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE TABLE IF NOT EXISTS messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
        content_json TEXT NOT NULL,
        hidden INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id, id);
    CREATE TABLE IF NOT EXISTS handoff_tickets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        reason TEXT NOT NULL,
        summary TEXT NOT NULL,
        urgency TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE TABLE IF NOT EXISTS ratings (
        conversation_id INTEGER PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
        value INTEGER NOT NULL CHECK (value IN (-1, 1)),
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    PRAGMA user_version = 1;
    COMMIT;
    """,
    """
    BEGIN;
    ALTER TABLE messages ADD COLUMN model TEXT;
    ALTER TABLE conversations ADD COLUMN lesson_ids TEXT NOT NULL DEFAULT '[]';
    ALTER TABLE ratings ADD COLUMN comment TEXT NOT NULL DEFAULT '';
    CREATE TABLE IF NOT EXISTS feedback (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        message_id INTEGER NOT NULL UNIQUE REFERENCES messages(id) ON DELETE CASCADE,
        conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        question TEXT NOT NULL,
        reply TEXT NOT NULL,
        model TEXT,
        value INTEGER NOT NULL CHECK (value IN (-1, 1)),
        comment TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'approved', 'dismissed')),
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    -- Lessons outlive the conversations they came from (retention purge, deletes).
    CREATE TABLE IF NOT EXISTS lessons (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        text TEXT NOT NULL,
        active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    PRAGMA user_version = 2;
    COMMIT;
    """,
    """
    BEGIN;
    DROP TABLE IF EXISTS orders;
    DROP TABLE IF EXISTS customers;
    ALTER TABLE handoff_tickets ADD COLUMN kind TEXT NOT NULL DEFAULT 'escalation';
    ALTER TABLE handoff_tickets ADD COLUMN request_type TEXT;
    ALTER TABLE handoff_tickets ADD COLUMN plate TEXT;
    ALTER TABLE handoff_tickets ADD COLUMN contact_name TEXT;
    ALTER TABLE handoff_tickets ADD COLUMN contact_phone TEXT;
    ALTER TABLE handoff_tickets ADD COLUMN preferred_contact_time TEXT;
    ALTER TABLE handoff_tickets ADD COLUMN language TEXT;
    PRAGMA user_version = 3;
    COMMIT;
    """,
    """
    BEGIN;
    -- Staff-managed knowledge. Nothing is hard-deleted: conversations freeze revision ids and
    -- must be able to rebuild their exact seed.
    CREATE TABLE IF NOT EXISTS content_categories (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL UNIQUE COLLATE NOCASE,
        position INTEGER NOT NULL DEFAULT 0,
        active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE TABLE IF NOT EXISTS content_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        category_id INTEGER NOT NULL REFERENCES content_categories(id) ON DELETE RESTRICT,
        title TEXT NOT NULL,
        position INTEGER NOT NULL DEFAULT 0,
        active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE TABLE IF NOT EXISTS content_revisions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        item_id INTEGER NOT NULL REFERENCES content_items(id) ON DELETE RESTRICT,
        body TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE INDEX IF NOT EXISTS idx_revisions_item ON content_revisions(item_id, id);
    ALTER TABLE conversations ADD COLUMN content_revision_ids TEXT NOT NULL DEFAULT '[]';
    ALTER TABLE conversations ADD COLUMN language TEXT NOT NULL DEFAULT 'el';
    PRAGMA user_version = 4;
    COMMIT;
    """,
    """
    BEGIN;
    -- Audit trail: one row per model API call. Append-only. SET NULL keeps cost history after a purge.
    CREATE TABLE IF NOT EXISTS usage_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f', 'now')),
        conversation_id INTEGER REFERENCES conversations(id) ON DELETE SET NULL,
        message_id INTEGER,
        provider TEXT NOT NULL,
        model TEXT NOT NULL,
        purpose TEXT NOT NULL CHECK (purpose IN ('screen', 'reply')),
        input_tokens INTEGER NOT NULL DEFAULT 0,
        output_tokens INTEGER NOT NULL DEFAULT 0,
        cache_read_tokens INTEGER NOT NULL DEFAULT 0,
        cache_write_tokens INTEGER NOT NULL DEFAULT 0,
        cost_usd REAL NOT NULL DEFAULT 0,
        estimated INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX IF NOT EXISTS idx_usage_created ON usage_log(created_at);
    CREATE INDEX IF NOT EXISTS idx_usage_conversation ON usage_log(conversation_id);
    -- A customer's delete hides the chat from them; staff keep it until RETENTION_DAYS purges it.
    ALTER TABLE conversations ADD COLUMN deleted_at TEXT;
    PRAGMA user_version = 5;
    COMMIT;
    """,
    """
    BEGIN;
    -- Staff audit only, never sent to the model; deleted with the conversation by the retention purge.
    ALTER TABLE conversations ADD COLUMN client_ip TEXT;
    ALTER TABLE conversations ADD COLUMN user_agent TEXT;
    -- Why the router picked the model (routing.explain), on reply rows.
    ALTER TABLE usage_log ADD COLUMN reason TEXT;
    PRAGMA user_version = 6;
    COMMIT;
    """,
    """
    BEGIN;
    -- When the AI disclosure was first shown in this browser session (S1, Art. 50 evidence). NULL = older chat.
    ALTER TABLE conversations ADD COLUMN disclosure_shown_at TEXT;
    -- The first handoff's trigger (customer_button, human_request, unresolved, model_escalation, ...), for KPIs.
    ALTER TABLE conversations ADD COLUMN handoff_reason TEXT;
    -- JSON: category, the customer's words, what the bot said and tried, trigger, session conversation ids.
    ALTER TABLE handoff_tickets ADD COLUMN payload TEXT;
    PRAGMA user_version = 7;
    COMMIT;
    """,
    """
    BEGIN;
    -- C1: the safety category of a canned pre-check reply (no model call). NULL = model output or a user row.
    ALTER TABLE messages ADD COLUMN safety_category TEXT;
    PRAGMA user_version = 8;
    COMMIT;
    """,
    """
    BEGIN;
    -- C3: JSON list of amounts and durations in a reply that are in neither the seed nor the turn's tool results.
    -- '[]' = checked, nothing found; NULL = user row, canned reply or older message. content_json is never changed.
    ALTER TABLE messages ADD COLUMN grounding_flags TEXT;
    -- When staff marked the flagged reply as reviewed (the review queue in pages/feedback.py).
    ALTER TABLE messages ADD COLUMN grounding_reviewed_at TEXT;
    PRAGMA user_version = 9;
    COMMIT;
    """,
    """
    BEGIN;
    -- S4: one row per tool call the model made, whatever the outcome. Append-only; SET NULL survives a purge.
    -- args_hash is a SHA-256 of the (already redacted) arguments: no argument text is kept here.
    CREATE TABLE IF NOT EXISTS tool_audit (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f', 'now')),
        conversation_id INTEGER REFERENCES conversations(id) ON DELETE SET NULL,
        tool TEXT NOT NULL,
        args_hash TEXT NOT NULL,
        status TEXT NOT NULL,
        model TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_tool_audit_conversation ON tool_audit(conversation_id);
    -- C4: one ticket per (conversation, normalised summary); NULL for code-triggered tickets.
    ALTER TABLE handoff_tickets ADD COLUMN idempotency_key TEXT;
    CREATE UNIQUE INDEX IF NOT EXISTS idx_ticket_idempotency ON handoff_tickets(conversation_id, idempotency_key)
        WHERE idempotency_key IS NOT NULL;
    -- S3: who saved a revision (staff email; NULL = default import or before sign-in existed) and which
    -- instruction-like patterns they acknowledged (JSON list; NULL = none flagged).
    ALTER TABLE content_revisions ADD COLUMN actor TEXT;
    ALTER TABLE content_revisions ADD COLUMN flags TEXT;
    -- S3 output check: JSON list of reasons the reply was withheld from display. content_json is never changed.
    ALTER TABLE messages ADD COLUMN output_flags TEXT;
    -- S4 idle timeout, server-side so a new tab with Streamlit's 30-day login cookie is still checked.
    CREATE TABLE IF NOT EXISTS staff_activity (
        email TEXT PRIMARY KEY,
        last_seen TEXT NOT NULL
    );
    PRAGMA user_version = 10;
    COMMIT;
    """,
    """
    BEGIN;
    -- S2 erasure (DSAR): who erased which conversation ids and how many rows per table. Ids and counts, never text.
    CREATE TABLE IF NOT EXISTS erasure_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f', 'now')),
        actor TEXT,
        conversation_ids TEXT NOT NULL,
        row_counts TEXT NOT NULL
    );
    PRAGMA user_version = 11;
    COMMIT;
    """,
    """
    BEGIN;
    -- O1: one usage_log row per API attempt. Nullable, no defaults: NULL on older rows means "before O1".
    -- Ids, enums, numbers and exception type names only: never customer or model text.
    ALTER TABLE usage_log ADD COLUMN turn_id TEXT;
    ALTER TABLE usage_log ADD COLUMN attempt_no INTEGER;
    ALTER TABLE usage_log ADD COLUMN provider_request_id TEXT;
    ALTER TABLE usage_log ADD COLUMN escalated_from TEXT;
    ALTER TABLE usage_log ADD COLUMN status TEXT
        CHECK (status IN ('ok', 'error', 'partial', 'cancelled', 'loop_guard'));
    ALTER TABLE usage_log ADD COLUMN error_class TEXT;
    ALTER TABLE usage_log ADD COLUMN http_status INTEGER;
    ALTER TABLE usage_log ADD COLUMN ttft_ms INTEGER;
    ALTER TABLE usage_log ADD COLUMN total_ms INTEGER;
    -- cache_write_tokens (migration 5) stays the sum of these two.
    ALTER TABLE usage_log ADD COLUMN cache_write_5m_tokens INTEGER;
    ALTER TABLE usage_log ADD COLUMN cache_write_1h_tokens INTEGER;
    ALTER TABLE usage_log ADD COLUMN stop_reason TEXT;
    ALTER TABLE usage_log ADD COLUMN tool_calls_count INTEGER;
    ALTER TABLE usage_log ADD COLUMN price_version TEXT;
    ALTER TABLE usage_log ADD COLUMN variant_id TEXT;
    -- The model id the provider says answered (may differ from the requested `model`).
    ALTER TABLE usage_log ADD COLUMN response_model TEXT;
    CREATE INDEX IF NOT EXISTS idx_usage_turn ON usage_log(turn_id);
    PRAGMA user_version = 12;
    COMMIT;
    """,
    """
    BEGIN;
    -- O2: a reply that broke off after its first words. Set once at insert; NULL = complete (and every older row).
    -- A partial row is shown to the customer but never replayed to a model (no request ever contained it).
    ALTER TABLE messages ADD COLUMN status TEXT CHECK (status IN ('partial'));
    -- O2: how a failed attempt was classified (providers.classify), and the provider's retry-after if it sent one.
    ALTER TABLE usage_log ADD COLUMN error_kind TEXT
        CHECK (error_kind IN ('retryable', 'non_retryable', 'provider_disabled'));
    ALTER TABLE usage_log ADD COLUMN retry_after_ms INTEGER;
    PRAGMA user_version = 13;
    COMMIT;
    """,
    """
    BEGIN;
    -- O3 rate limits: one token bucket per key ("session:<uuid>" or "ip:<sha256 of the IP>", never a raw IP).
    -- updated_at is epoch seconds. Rows idle for a day are pruned by purge_older_than.
    CREATE TABLE IF NOT EXISTS rate_buckets (
        key TEXT PRIMARY KEY,
        tokens REAL NOT NULL,
        updated_at REAL NOT NULL
    );
    -- O3: the 80% (alert) and 100% (degraded) budget crossings, once per period ('day:YYYY-MM-DD', 'month:YYYY-MM').
    CREATE TABLE IF NOT EXISTS budget_alerts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f', 'now')),
        period TEXT NOT NULL,
        level TEXT NOT NULL CHECK (level IN ('alert', 'degraded')),
        spend_usd REAL NOT NULL,
        cap_usd REAL NOT NULL,
        UNIQUE (period, level)
    );
    -- O3 (e): to measure whether thinking bills as output. Thinking blocks in the response, an estimate of the
    -- visible output (text + tool calls) in tokens, and thinking tokens when the provider reports them (Gemini).
    ALTER TABLE usage_log ADD COLUMN thinking_blocks INTEGER;
    ALTER TABLE usage_log ADD COLUMN visible_output_est INTEGER;
    ALTER TABLE usage_log ADD COLUMN thinking_tokens INTEGER;
    PRAGMA user_version = 14;
    COMMIT;
    """,
    """
    BEGIN;
    -- O5: one row the health check (ops.py health) writes, to prove the database accepts writes.
    CREATE TABLE IF NOT EXISTS health_check (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        checked_at TEXT NOT NULL
    );
    PRAGMA user_version = 15;
    COMMIT;
    """,
    """
    BEGIN;
    -- V1: one row per eval run (evals/run_evals.py), and the cache of per-case results it reuses.
    CREATE TABLE IF NOT EXISTS eval_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL DEFAULT (datetime('now')),
        prompt_hash TEXT NOT NULL,
        code_hash TEXT NOT NULL,
        answer_models TEXT NOT NULL,
        judge_model TEXT NOT NULL,
        judge_hash TEXT NOT NULL,
        lesson_count INTEGER NOT NULL,
        renderer_version INTEGER NOT NULL,
        price_version TEXT NOT NULL,
        case_count INTEGER NOT NULL,
        passed INTEGER NOT NULL,
        failed INTEGER NOT NULL,
        unknown INTEGER NOT NULL,
        cached INTEGER NOT NULL,
        blocked TEXT NOT NULL,
        cost_usd REAL NOT NULL
    );
    CREATE TABLE IF NOT EXISTS eval_cache (
        cache_key TEXT PRIMARY KEY,
        result TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    PRAGMA user_version = 16;
    COMMIT;
    """,
    """
    BEGIN;
    -- V2: one row per finding a staff reviewer records on a sampled conversation. Append-only: a correction is a
    -- new row whose `supersedes` names the old one. No free text, so no customer words are copied here.
    -- SET NULL keeps the tag counts after a purge or erasure ([COUNSEL] docs/OPEN_ITEMS.md).
    CREATE TABLE IF NOT EXISTS reviews (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f', 'now')),
        conversation_id INTEGER REFERENCES conversations(id) ON DELETE SET NULL,
        week TEXT NOT NULL,
        sample_reason TEXT NOT NULL
            CHECK (sample_reason IN ('thumbs_down', 'handoff', 'not_solved', 'abandoned', 'random')),
        reviewer TEXT NOT NULL,
        tag TEXT NOT NULL CHECK (tag IN ('wrong_answer', 'hallucination', 'missed_handoff', 'unnecessary_handoff',
            'wrong_language', 'tone', 'stale_knowledge', 'missing_knowledge', 'retrieval_miss', 'tool_error',
            'rating_noise', 'good')),
        severity TEXT CHECK (severity IN ('low', 'medium', 'high')),
        disposition TEXT
            CHECK (disposition IN ('regression_case', 'knowledge_edit', 'lesson', 'routing_change', 'none')),
        intent TEXT,
        linked_case_id TEXT,
        linked_lesson_id INTEGER REFERENCES lessons(id),
        linked_revision_id INTEGER REFERENCES content_revisions(id),
        supersedes INTEGER REFERENCES reviews(id),
        CHECK (tag IN ('good', 'rating_noise') OR (disposition IS NOT NULL AND severity IS NOT NULL))
    );
    CREATE INDEX IF NOT EXISTS idx_reviews_conversation ON reviews(conversation_id);
    CREATE INDEX IF NOT EXISTS idx_reviews_supersedes ON reviews(supersedes);
    -- conversation_id is left out on purpose: the SET NULL of a purge or erasure must still work.
    CREATE TRIGGER IF NOT EXISTS reviews_no_update BEFORE UPDATE OF id, created_at, week, sample_reason, reviewer,
        tag, severity, disposition, intent, linked_case_id, linked_lesson_id, linked_revision_id, supersedes
        ON reviews BEGIN SELECT RAISE(ABORT, 'reviews are append-only'); END;
    CREATE TRIGGER IF NOT EXISTS reviews_no_delete BEFORE DELETE ON reviews
        BEGIN SELECT RAISE(ABORT, 'reviews are append-only'); END;
    -- V2: 1 when the turn's reply was a fallback (MatiX did not know, or the fixed fallback text); 0 otherwise.
    -- Set on the turn's last assistant row; NULL = user row, canned reply or older message. content_json unchanged.
    ALTER TABLE messages ADD COLUMN fallback INTEGER;
    PRAGMA user_version = 17;
    COMMIT;
    """,
    """
    BEGIN;
    -- K1: each revision is reviewed before it can be published. Times are UTC 'YYYY-MM-DD HH:MM:SS'.
    ALTER TABLE content_revisions ADD COLUMN status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'in_review', 'approved', 'retired'));
    ALTER TABLE content_revisions ADD COLUMN verified_at TEXT;
    ALTER TABLE content_revisions ADD COLUMN verified_by TEXT;
    ALTER TABLE content_revisions ADD COLUMN review_due TEXT;
    ALTER TABLE content_revisions ADD COLUMN expires_at TEXT;
    -- 'unverified' maps the [CONFIRM] marker. Metadata only: rendering still follows the C3 setting.
    ALTER TABLE content_revisions ADD COLUMN confidence TEXT NOT NULL DEFAULT 'verified'
        CHECK (confidence IN ('verified', 'unverified'));
    ALTER TABLE content_revisions ADD COLUMN source_ref TEXT;
    -- Metadata only: the seed is not filtered by language ([CONFIRM] docs/OPEN_ITEMS.md).
    ALTER TABLE content_items ADD COLUMN language TEXT NOT NULL DEFAULT 'both' CHECK (language IN ('el', 'en', 'both'));
    ALTER TABLE content_items ADD COLUMN tags TEXT NOT NULL DEFAULT '[]';
    -- Grandfathering ([CONFIRM] docs/OPEN_ITEMS.md): what is live today stays live. Approved, but verified_by and
    -- verified_at stay NULL: nobody has verified it. Older revisions are history.
    UPDATE content_revisions SET status = CASE WHEN id = (SELECT MAX(id) FROM content_revisions r2
        WHERE r2.item_id = content_revisions.item_id) THEN 'approved' ELSE 'retired' END;
    UPDATE content_revisions SET confidence = 'unverified' WHERE instr(body, '[CONFIRM') > 0;
    -- The published pointer is the newest publication. New conversations freeze its eligible revisions.
    CREATE TABLE IF NOT EXISTS content_publications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL DEFAULT (datetime('now')),
        actor TEXT NOT NULL,
        reason TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS content_publication_items (
        publication_id INTEGER NOT NULL REFERENCES content_publications(id) ON DELETE RESTRICT,
        revision_id INTEGER NOT NULL REFERENCES content_revisions(id) ON DELETE RESTRICT,
        PRIMARY KEY (publication_id, revision_id)
    );
    INSERT INTO content_publications (actor, reason)
        SELECT 'migration', 'Initial publication of existing content' WHERE EXISTS (SELECT 1 FROM content_revisions);
    INSERT INTO content_publication_items (publication_id, revision_id)
        SELECT (SELECT MAX(id) FROM content_publications), id FROM content_revisions WHERE status = 'approved';
    -- K2: every conversation so far was rendered by seed renderer 1.
    ALTER TABLE conversations ADD COLUMN publication_id INTEGER REFERENCES content_publications(id);
    ALTER TABLE conversations ADD COLUMN seed_renderer_version INTEGER NOT NULL DEFAULT 1;
    -- No code path deletes content, and revision text, author and time never change.
    CREATE TRIGGER IF NOT EXISTS content_categories_no_delete BEFORE DELETE ON content_categories
        BEGIN SELECT RAISE(ABORT, 'content is archived, never deleted'); END;
    CREATE TRIGGER IF NOT EXISTS content_items_no_delete BEFORE DELETE ON content_items
        BEGIN SELECT RAISE(ABORT, 'content is archived, never deleted'); END;
    CREATE TRIGGER IF NOT EXISTS content_revisions_no_delete BEFORE DELETE ON content_revisions
        BEGIN SELECT RAISE(ABORT, 'content is archived, never deleted'); END;
    CREATE TRIGGER IF NOT EXISTS content_revisions_no_edit BEFORE UPDATE OF id, item_id, body, created_at, actor, flags
        ON content_revisions BEGIN SELECT RAISE(ABORT, 'revisions are append-only'); END;
    CREATE TRIGGER IF NOT EXISTS content_publications_no_update BEFORE UPDATE ON content_publications
        BEGIN SELECT RAISE(ABORT, 'publications are append-only'); END;
    CREATE TRIGGER IF NOT EXISTS content_publications_no_delete BEFORE DELETE ON content_publications
        BEGIN SELECT RAISE(ABORT, 'publications are append-only'); END;
    CREATE TRIGGER IF NOT EXISTS content_publication_items_no_update BEFORE UPDATE ON content_publication_items
        BEGIN SELECT RAISE(ABORT, 'publications are append-only'); END;
    CREATE TRIGGER IF NOT EXISTS content_publication_items_no_delete BEFORE DELETE ON content_publication_items
        BEGIN SELECT RAISE(ABORT, 'publications are append-only'); END;
    PRAGMA user_version = 18;
    COMMIT;
    """,
    """
    BEGIN;
    -- K4 first step: the knowledge revision ids a reply named ([sources: r12]), JSON list, on the reply row.
    ALTER TABLE messages ADD COLUMN source_ids TEXT;
    PRAGMA user_version = 19;
    COMMIT;
    """,
    """
    BEGIN;
    -- V3: a lesson is a reviewed prompt change. proposed -> approved -> active -> retired (retired is final).
    -- Times are UTC 'YYYY-MM-DD HH:MM:SS'. The legacy `active` column (migration 2) is no longer read.
    ALTER TABLE lessons ADD COLUMN status TEXT NOT NULL DEFAULT 'proposed'
        CHECK (status IN ('proposed', 'approved', 'active', 'retired'));
    ALTER TABLE lessons ADD COLUMN owner TEXT;
    ALTER TABLE lessons ADD COLUMN approved_by TEXT;
    ALTER TABLE lessons ADD COLUMN approved_at TEXT;
    ALTER TABLE lessons ADD COLUMN activated_at TEXT;
    ALTER TABLE lessons ADD COLUMN retired_by TEXT;
    ALTER TABLE lessons ADD COLUMN retired_at TEXT;
    -- SET NULL: a purge or erasure of the source chat keeps the lesson (old chats rebuild their seed from it).
    ALTER TABLE lessons ADD COLUMN source_conversation_id INTEGER REFERENCES conversations(id) ON DELETE SET NULL;
    ALTER TABLE lessons ADD COLUMN linked_case_id TEXT;
    ALTER TABLE lessons ADD COLUMN expires_at TEXT;
    ALTER TABLE lessons ADD COLUMN token_estimate INTEGER;
    ALTER TABLE lessons ADD COLUMN promoted_revision_id INTEGER REFERENCES content_revisions(id);
    -- No lesson was reviewed before V3: retired ones stay retired, every other one is demoted to proposed
    -- (decided 2026-12-06). Old conversations keep their frozen lesson ids and rebuild byte-identical.
    UPDATE lessons SET status = CASE WHEN active = 0 THEN 'retired' ELSE 'proposed' END,
        token_estimate = (length(text) + 2) / 4;
    CREATE TRIGGER IF NOT EXISTS lessons_no_delete BEFORE DELETE ON lessons
        BEGIN SELECT RAISE(ABORT, 'lessons are archived, never deleted'); END;
    CREATE TRIGGER IF NOT EXISTS lessons_no_edit BEFORE UPDATE OF id, text, owner, created_at, token_estimate
        ON lessons BEGIN SELECT RAISE(ABORT, 'lesson text is append-only: propose a new lesson'); END;
    CREATE TRIGGER IF NOT EXISTS lessons_retired_final BEFORE UPDATE OF status ON lessons
        WHEN OLD.status = 'retired' BEGIN SELECT RAISE(ABORT, 'a retired lesson stays retired'); END;
    CREATE TRIGGER IF NOT EXISTS lessons_case_locked BEFORE UPDATE OF linked_case_id ON lessons
        WHEN OLD.status != 'proposed' BEGIN SELECT RAISE(ABORT, 'the regression case is fixed once approved'); END;
    CREATE INDEX IF NOT EXISTS idx_lessons_status ON lessons(status);
    -- V3: which lesson ids the run's seed held (JSON list). NULL = before V3.
    ALTER TABLE eval_runs ADD COLUMN lesson_ids TEXT;
    PRAGMA user_version = 20;
    COMMIT;
    """,
    """
    BEGIN;
    -- K3: estimated tokens of the knowledge block this conversation's seed was rendered with. NULL = before K3.
    ALTER TABLE conversations ADD COLUMN knowledge_tokens INTEGER;
    PRAGMA user_version = 21;
    COMMIT;
    """,
    """
    BEGIN;
    -- Admin settings (app_settings.py): the current override per env name. Overwritten in place, so an old API key
    -- does not linger (secure_delete is on). Deleting a row = back to the .env value.
    CREATE TABLE IF NOT EXISTS settings_values (
        name TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now'))
    );
    -- Append-only history. Secrets appear only masked (app_settings.display); NULL new_display = override removed.
    CREATE TABLE IF NOT EXISTS settings_revisions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now')),
        name TEXT NOT NULL,
        old_display TEXT,
        new_display TEXT,
        actor TEXT NOT NULL,
        reason TEXT NOT NULL
    );
    CREATE TRIGGER IF NOT EXISTS settings_revisions_no_update BEFORE UPDATE ON settings_revisions
        BEGIN SELECT RAISE(ABORT, 'settings history is append-only'); END;
    CREATE TRIGGER IF NOT EXISTS settings_revisions_no_delete BEFORE DELETE ON settings_revisions
        BEGIN SELECT RAISE(ABORT, 'settings history is append-only'); END;
    PRAGMA user_version = 22;
    COMMIT;
    """,
    """
    BEGIN;
    -- A07: the judge model's verdict on a closed conversation (evals/score_conversations.py). Kept apart from the
    -- human `reviews`, which it never touches. Append-only; verdict only, no free text, so no customer words are
    -- copied here. SET NULL keeps the counts after a purge or erasure, as for reviews.
    CREATE TABLE IF NOT EXISTS conversation_scores (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f', 'now')),
        conversation_id INTEGER REFERENCES conversations(id) ON DELETE SET NULL,
        verdict TEXT NOT NULL CHECK (verdict IN ('pass', 'fail', 'unknown')),
        judge_model TEXT NOT NULL,
        rubric_hash TEXT NOT NULL,
        cost_usd REAL NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_scores_conversation ON conversation_scores(conversation_id);
    CREATE INDEX IF NOT EXISTS idx_scores_created ON conversation_scores(created_at);
    -- conversation_id is left out on purpose: the SET NULL of a purge or erasure must still work.
    CREATE TRIGGER IF NOT EXISTS scores_no_update BEFORE UPDATE OF id, created_at, verdict, judge_model, rubric_hash,
        cost_usd ON conversation_scores BEGIN SELECT RAISE(ABORT, 'scores are append-only'); END;
    CREATE TRIGGER IF NOT EXISTS scores_no_delete BEFORE DELETE ON conversation_scores
        BEGIN SELECT RAISE(ABORT, 'scores are append-only'); END;
    PRAGMA user_version = 23;
    COMMIT;
    """,
    """
    BEGIN;
    -- C06: SHA-256 of the random token in the customer's address bar (?chat=), so a refresh reopens the chat.
    -- The raw token is never stored; the integer id is never in the URL.
    ALTER TABLE conversations ADD COLUMN resume_hash TEXT;
    CREATE UNIQUE INDEX IF NOT EXISTS idx_conversations_resume ON conversations(resume_hash)
        WHERE resume_hash IS NOT NULL;
    PRAGMA user_version = 24;
    COMMIT;
    """,
    """
    BEGIN;
    -- C02/A05: a staff reply is an assistant row with the staff email here (shown to staff only, never to a model).
    ALTER TABLE messages ADD COLUMN staff_actor TEXT;
    -- Live takeover audit trail, and the takeover state itself (db.takeover_holder derives it).
    CREATE TABLE IF NOT EXISTS takeover_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL DEFAULT (datetime('now')),
        conversation_id INTEGER REFERENCES conversations(id) ON DELETE SET NULL,
        actor TEXT NOT NULL,
        action TEXT NOT NULL CHECK (action IN ('pickup', 'reply', 'handback'))
    );
    CREATE INDEX IF NOT EXISTS idx_takeover_conversation ON takeover_events(conversation_id);
    -- conversation_id is left out on purpose: the SET NULL of a purge or erasure must still work.
    CREATE TRIGGER IF NOT EXISTS takeover_no_update BEFORE UPDATE OF id, created_at, actor, action
        ON takeover_events BEGIN SELECT RAISE(ABORT, 'takeover events are append-only'); END;
    CREATE TRIGGER IF NOT EXISTS takeover_no_delete BEFORE DELETE ON takeover_events
        BEGIN SELECT RAISE(ABORT, 'takeover events are append-only'); END;
    PRAGMA user_version = 25;
    COMMIT;
    """,
    """
    BEGIN;
    -- UI translations (i18n.py, pages/translations.py). English is the base text; a line shows only when approved.
    CREATE TABLE IF NOT EXISTS ui_languages (
        code TEXT PRIMARY KEY,
        label TEXT NOT NULL,      -- the language's own name, shown in the customer's picker
        name_en TEXT NOT NULL,    -- English name, used in the system prompt ("Always reply in German only")
        enabled INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL DEFAULT (datetime('now')),
        created_by TEXT NOT NULL
    );
    INSERT OR IGNORE INTO ui_languages (code, label, name_en, enabled, created_by) VALUES
        ('el', 'Ελληνικά', 'Greek', 1, 'migration'), ('en', 'English', 'English', 1, 'migration');
    CREATE TABLE IF NOT EXISTS ui_strings (
        key TEXT PRIMARY KEY,
        note TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    -- Append-only revisions. Live text of (key, lang) = the newest approved revision.
    CREATE TABLE IF NOT EXISTS ui_translations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        key TEXT NOT NULL REFERENCES ui_strings(key),
        lang TEXT NOT NULL REFERENCES ui_languages(code),
        text TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'under_review', 'approved')),
        source_id INTEGER REFERENCES ui_translations(id),  -- the live English revision it translates ("outdated")
        created_at TEXT NOT NULL DEFAULT (datetime('now')),
        actor TEXT NOT NULL,
        reviewed_by TEXT,
        reviewed_at TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_ui_translations ON ui_translations(lang, key, status);
    CREATE TRIGGER IF NOT EXISTS ui_languages_no_delete BEFORE DELETE ON ui_languages
        BEGIN SELECT RAISE(ABORT, 'languages are disabled, never deleted'); END;
    CREATE TRIGGER IF NOT EXISTS ui_strings_no_delete BEFORE DELETE ON ui_strings
        BEGIN SELECT RAISE(ABORT, 'strings are never deleted'); END;
    CREATE TRIGGER IF NOT EXISTS ui_translations_no_delete BEFORE DELETE ON ui_translations
        BEGIN SELECT RAISE(ABORT, 'translations are append-only'); END;
    CREATE TRIGGER IF NOT EXISTS ui_translations_no_edit BEFORE UPDATE OF id, key, lang, text, source_id, created_at,
        actor ON ui_translations BEGIN SELECT RAISE(ABORT, 'translations are append-only: save a new one'); END;
    CREATE TRIGGER IF NOT EXISTS ui_translations_approved_final BEFORE UPDATE ON ui_translations
        WHEN OLD.status = 'approved' BEGIN SELECT RAISE(ABORT, 'an approved translation is final'); END;
    PRAGMA user_version = 26;
    COMMIT;
    """,
    """
    BEGIN;
    -- Audit F12: opt-in "remember my chats on this device". SHA-256 of a random token kept in the customer's
    -- browser cookie; the raw token is never stored. NULL = not remembered (the default).
    ALTER TABLE conversations ADD COLUMN device_hash TEXT;
    CREATE INDEX IF NOT EXISTS idx_conversations_device ON conversations(device_hash) WHERE device_hash IS NOT NULL;
    PRAGMA user_version = 27;
    COMMIT;
    """,
    """
    BEGIN;
    -- Audit F13: the customer-facing request number. New tickets get a random reference (db.REF_ALPHABET); tickets
    -- from before keep their id, the number their customer was already given.
    ALTER TABLE handoff_tickets ADD COLUMN ref TEXT;
    UPDATE handoff_tickets SET ref = CAST(id AS TEXT);
    CREATE UNIQUE INDEX IF NOT EXISTS idx_ticket_ref ON handoff_tickets(ref);
    PRAGMA user_version = 28;
    COMMIT;
    """,
    """
    BEGIN;
    -- Prompt 9: the indexes of PostgreSQL migration 29 are Postgres-only (SQLite keeps its plans); same number on both lists.
    PRAGMA user_version = 29;
    COMMIT;
    """,
    """
    BEGIN;
    -- API prompt 4 (docs/api/DESIGN.md 5): Idempotency-Key records of the data API. Ids and counts only, never a body.
    CREATE TABLE IF NOT EXISTS api_idempotency (
        scope         TEXT NOT NULL,
        idem_key      TEXT NOT NULL,
        request_hash  TEXT NOT NULL,
        status_code   INTEGER,
        response_json TEXT,
        created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now')),
        PRIMARY KEY (scope, idem_key)
    );
    CREATE INDEX IF NOT EXISTS idx_api_idempotency_created ON api_idempotency(created_at);
    PRAGMA user_version = 30;
    COMMIT;
    """,
    """
    BEGIN;
    -- Product-scoped chat (MVP): a product id from config.PRODUCTS; NULL = shared by every product. Starter questions
    -- live in categories of purpose 'starters', which never reach a seed. A moved chat points at the one it came from.
    ALTER TABLE content_items ADD COLUMN product TEXT;
    ALTER TABLE content_categories ADD COLUMN purpose TEXT NOT NULL DEFAULT 'knowledge'
        CHECK (purpose IN ('knowledge', 'starters'));
    ALTER TABLE conversations ADD COLUMN product TEXT;
    ALTER TABLE conversations ADD COLUMN continued_from INTEGER REFERENCES conversations(id) ON DELETE SET NULL;
    CREATE INDEX IF NOT EXISTS idx_conversations_continued_from ON conversations(continued_from)
        WHERE continued_from IS NOT NULL;
    ALTER TABLE lessons ADD COLUMN product TEXT;
    CREATE TRIGGER IF NOT EXISTS lessons_product_locked BEFORE UPDATE OF product ON lessons
        WHEN OLD.status != 'proposed' BEGIN SELECT RAISE(ABORT, 'the product is fixed once approved'); END;
    PRAGMA user_version = 31;
    COMMIT;
    """,
    """
    BEGIN;
    -- Error log (Admin > Errors): critical and functional failures only, never informational events. Class names and
    -- fixed codes, no message text, no str(exc), no traceback. conversation_id has no FK: it survives an erasure.
    CREATE TABLE IF NOT EXISTS error_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f', 'now')),
        severity TEXT NOT NULL CHECK (severity IN ('critical', 'functional')),
        source TEXT NOT NULL CHECK (source IN ('chat', 'api', 'model', 'tool', 'mail', 'data')),
        code TEXT NOT NULL,
        error_class TEXT,
        conversation_id INTEGER,
        request_id TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_error_events_created ON error_events(created_at);
    -- An acknowledgement is its own row (one per error, final). Only the retention purge deletes either table.
    CREATE TABLE IF NOT EXISTS error_acks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        error_id INTEGER NOT NULL UNIQUE REFERENCES error_events(id),
        actor TEXT NOT NULL,
        note TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f', 'now'))
    );
    CREATE TRIGGER IF NOT EXISTS error_events_no_update BEFORE UPDATE ON error_events
        BEGIN SELECT RAISE(ABORT, 'error events are append-only'); END;
    CREATE TRIGGER IF NOT EXISTS error_acks_no_update BEFORE UPDATE ON error_acks
        BEGIN SELECT RAISE(ABORT, 'error acknowledgements are append-only'); END;
    PRAGMA user_version = 32;
    COMMIT;
    """,
    """
    BEGIN;
    -- The support form asks for an email too (optional). Real customer detail like contact_phone: staff only.
    ALTER TABLE handoff_tickets ADD COLUMN contact_email TEXT;
    PRAGMA user_version = 33;
    COMMIT;
    """,
    """
    BEGIN;
    -- Inbox reply suggestions: a library of reply templates per topic. Staff words only (never sent by themselves);
    -- archived, never deleted or edited (a change is a new template).
    CREATE TABLE IF NOT EXISTS reply_templates (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        topic TEXT NOT NULL,
        language TEXT NOT NULL,
        title TEXT NOT NULL,
        body TEXT NOT NULL,
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now')),
        archived_at TEXT,
        archived_by TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_reply_templates_topic ON reply_templates(topic, language) WHERE archived_at IS NULL;
    CREATE TRIGGER IF NOT EXISTS reply_templates_no_delete BEFORE DELETE ON reply_templates
        BEGIN SELECT RAISE(ABORT, 'reply templates are archived, never deleted'); END;
    CREATE TRIGGER IF NOT EXISTS reply_templates_fixed BEFORE UPDATE ON reply_templates
        WHEN OLD.archived_at IS NOT NULL OR NEW.topic IS NOT OLD.topic OR NEW.language IS NOT OLD.language
            OR NEW.title IS NOT OLD.title OR NEW.body IS NOT OLD.body OR NEW.created_by IS NOT OLD.created_by
        BEGIN SELECT RAISE(ABORT, 'a reply template is not edited: archive it and add a new one'); END;
    PRAGMA user_version = 34;
    COMMIT;
    """,
    """
    BEGIN;
    -- Saved grid layouts: each staff person's column widths, order and sort for each staff table. A UI preference
    -- (columns ids and numbers only, no text from the data), so the current value is replaced in place.
    CREATE TABLE IF NOT EXISTS grid_layouts (
        staff_email TEXT NOT NULL,
        grid_id TEXT NOT NULL,
        layout TEXT NOT NULL,
        updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now')),
        PRIMARY KEY (staff_email, grid_id)
    );
    PRAGMA user_version = 35;
    COMMIT;
    """,
    """
    BEGIN;
    -- Staff sessions that survive a browser refresh (password sign-in): the SHA-256 of a random token kept in the
    -- person's cookie, never the token. Idle and age limits are checked on resume; sign-out deletes the row.
    CREATE TABLE IF NOT EXISTS staff_sessions (
        token_hash TEXT PRIMARY KEY,
        staff_email TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now')),
        last_seen TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now'))
    );
    PRAGMA user_version = 36;
    COMMIT;
    """,
    """
    BEGIN;
    -- RBAC (docs/decisions/0001-db-driven-rbac.md): staff users, roles, ACL templates (named sets of permissions),
    -- groups and the links between them. Users are disabled, roles/templates/groups archived, never deleted; the link
    -- tables hold the current assignments (replaced in place) and rbac_events is the append-only history.
    -- A role's tier is the legacy staff role it counts as for every existing page and API route.
    CREATE TABLE IF NOT EXISTS staff_users (
        email TEXT PRIMARY KEY,
        display_name TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'disabled')),
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now'))
    );
    CREATE TABLE IF NOT EXISTS rbac_roles (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL UNIQUE,
        tier TEXT NOT NULL CHECK (tier IN ('admin', 'editor', 'viewer', 'translator')),
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now')),
        archived_at TEXT
    );
    CREATE TABLE IF NOT EXISTS rbac_templates (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL UNIQUE,
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now')),
        archived_at TEXT
    );
    CREATE TABLE IF NOT EXISTS rbac_template_perms (
        template_id INTEGER NOT NULL REFERENCES rbac_templates(id),
        permission TEXT NOT NULL,
        PRIMARY KEY (template_id, permission)
    );
    CREATE TABLE IF NOT EXISTS rbac_groups (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL UNIQUE,
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now')),
        archived_at TEXT
    );
    CREATE TABLE IF NOT EXISTS rbac_role_templates (
        role_id INTEGER NOT NULL REFERENCES rbac_roles(id),
        template_id INTEGER NOT NULL REFERENCES rbac_templates(id),
        PRIMARY KEY (role_id, template_id)
    );
    CREATE TABLE IF NOT EXISTS rbac_user_roles (
        email TEXT NOT NULL REFERENCES staff_users(email),
        role_id INTEGER NOT NULL REFERENCES rbac_roles(id),
        PRIMARY KEY (email, role_id)
    );
    CREATE TABLE IF NOT EXISTS rbac_group_roles (
        group_id INTEGER NOT NULL REFERENCES rbac_groups(id),
        role_id INTEGER NOT NULL REFERENCES rbac_roles(id),
        PRIMARY KEY (group_id, role_id)
    );
    CREATE TABLE IF NOT EXISTS rbac_group_members (
        group_id INTEGER NOT NULL REFERENCES rbac_groups(id),
        email TEXT NOT NULL REFERENCES staff_users(email),
        PRIMARY KEY (group_id, email)
    );
    CREATE TABLE IF NOT EXISTS rbac_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        actor TEXT NOT NULL,
        action TEXT NOT NULL,
        target_type TEXT NOT NULL,
        target_id TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now'))
    );
    CREATE TRIGGER IF NOT EXISTS staff_users_no_delete BEFORE DELETE ON staff_users
        BEGIN SELECT RAISE(ABORT, 'staff users are disabled, never deleted'); END;
    CREATE TRIGGER IF NOT EXISTS rbac_roles_no_delete BEFORE DELETE ON rbac_roles
        BEGIN SELECT RAISE(ABORT, 'roles are archived, never deleted'); END;
    CREATE TRIGGER IF NOT EXISTS rbac_templates_no_delete BEFORE DELETE ON rbac_templates
        BEGIN SELECT RAISE(ABORT, 'ACL templates are archived, never deleted'); END;
    CREATE TRIGGER IF NOT EXISTS rbac_groups_no_delete BEFORE DELETE ON rbac_groups
        BEGIN SELECT RAISE(ABORT, 'groups are archived, never deleted'); END;
    CREATE TRIGGER IF NOT EXISTS rbac_events_no_update BEFORE UPDATE ON rbac_events
        BEGIN SELECT RAISE(ABORT, 'rbac events are append-only'); END;
    CREATE TRIGGER IF NOT EXISTS rbac_events_no_delete BEFORE DELETE ON rbac_events
        BEGIN SELECT RAISE(ABORT, 'rbac events are append-only'); END;
    PRAGMA user_version = 37;
    COMMIT;
    """,
    """
    BEGIN;
    -- A ticket's summary/reason/payload stay redacted; this JSON maps the tokens they use to the customer's real values
    -- (only those tokens), so editors can read the text. Real customer detail like contact_phone: editors only.
    ALTER TABLE handoff_tickets ADD COLUMN token_map TEXT;
    PRAGMA user_version = 38;
    COMMIT;
    """,
    """
    BEGIN;
    -- Admin > Export: one row per data export (who, which datasets, which window, how many rows per table).
    -- Never the rows themselves. Append-only: only a restore changes it.
    CREATE TABLE IF NOT EXISTS export_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now')),
        actor TEXT NOT NULL,
        datasets TEXT NOT NULL,
        format TEXT NOT NULL,
        window_start TEXT NOT NULL,
        window_end TEXT NOT NULL,
        row_counts TEXT NOT NULL
    );
    CREATE TRIGGER IF NOT EXISTS export_events_no_update BEFORE UPDATE ON export_events
        BEGIN SELECT RAISE(ABORT, 'export events are append-only'); END;
    CREATE TRIGGER IF NOT EXISTS export_events_no_delete BEFORE DELETE ON export_events
        BEGIN SELECT RAISE(ABORT, 'export events are append-only'); END;
    PRAGMA user_version = 39;
    COMMIT;
    """,
]
# lesson_ids (V3) is optional: record_eval_run stores NULL when a caller leaves it out.
EVAL_RUN_FIELDS = ("prompt_hash", "code_hash", "answer_models", "judge_model", "judge_hash", "lesson_count",
                   "renderer_version", "price_version", "case_count", "passed", "failed", "unknown", "cached",
                   "blocked", "cost_usd")
TICKET_FIELDS = ("reason", "summary", "urgency", "request_type", "plate", "contact_name", "contact_phone",
                 "contact_email", "preferred_contact_time", "language", "payload", "token_map")


def connect(write=False):
    """A new short-lived connection per call (Streamlit runs scripts in threads). write=True: one transaction."""
    return dbcore.backend().connect(write)


_INIT_LOCK = threading.Lock()


def init_db():
    # Pages call this on every rerun; on a new database two Streamlit threads would both run a migration.
    with _INIT_LOCK:
        dbcore.backend().migrate(MIGRATIONS)


def schema_version():
    """The logical schema version, the same number on both backends: SQLite PRAGMA user_version, Postgres the
    highest schema_migrations row (docs/postgres/DESIGN.md 5.4). 0 before the first migration."""
    return dbcore.backend().schema_version()


# --- conversations -----------------------------------------------------------------------

def create_conversation(title="", lesson_ids=(), content_revision_ids=(), language="el", client_ip=None,
                        user_agent=None, disclosure_shown_at=None, publication_id=None, seed_renderer_version=1,
                        knowledge_tokens=None, resume_hash=None, product=None, continued_from=None):
    """ChatBot always passes seed_renderer_version (prompts.SEED_RENDERER_VERSION); db cannot import prompts.
    product: the id the customer picked, PRODUCT_UNSURE, or None (product scoping off); continued_from: the chat this
    one was moved from (a product switch starts a new chat: history is append-only)."""
    values = (title, json.dumps(list(lesson_ids)), json.dumps(list(content_revision_ids)), language, client_ip,
              user_agent, disclosure_shown_at, publication_id, seed_renderer_version, knowledge_tokens, resume_hash)
    with connect(write=True) as conn:
        if product is None and continued_from is None:  # an unscoped chat: the same INSERT as before migration 31
            return conn.insert_returning_id(
                "INSERT INTO conversations (title, lesson_ids, content_revision_ids, language, client_ip, user_agent, "
                "disclosure_shown_at, publication_id, seed_renderer_version, knowledge_tokens, resume_hash) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", values)
        return conn.insert_returning_id(
            "INSERT INTO conversations (title, lesson_ids, content_revision_ids, language, client_ip, user_agent, "
            "disclosure_shown_at, publication_id, seed_renderer_version, knowledge_tokens, resume_hash, product, "
            "continued_from) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", values + (product, continued_from))


def resumable_conversation(resume_hash, minutes):
    """C06: the open, not deleted chat with this token hash, active within `minutes`; else None."""
    with connect() as conn:
        row = conn.execute(
            "SELECT c.id FROM conversations c WHERE c.resume_hash = ? AND c.deleted_at IS NULL "
            "AND c.ended_at IS NULL AND COALESCE((SELECT MAX(m.created_at) FROM messages m "
            "WHERE m.conversation_id = c.id), c.created_at) >= ?",
            (resume_hash, _utcnow(minus=timedelta(minutes=float(minutes)))),
        ).fetchone()
    return row["id"] if row else None


def get_conversation(conversation_id):
    with connect() as conn:
        row = conn.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
    if not row:
        return None
    return dict(row) | {"lesson_ids": json.loads(row["lesson_ids"]),
                        "content_revision_ids": json.loads(row["content_revision_ids"])}


def list_conversations(ids=None, limit=50):
    """Newest first, without customer-deleted chats. With `ids`, only those (the customer's own, this session)."""
    with connect() as conn:
        if ids is None:
            rows = conn.execute("SELECT * FROM conversations WHERE deleted_at IS NULL ORDER BY id DESC LIMIT ?",
                                (limit,)).fetchall()
        else:
            rows = conn.execute(dbcore.pick(
                conn,
                sqlite="SELECT * FROM conversations WHERE deleted_at IS NULL AND id IN (SELECT value FROM json_each(?)) "
                       "ORDER BY id DESC LIMIT ?",
                postgres="SELECT * FROM conversations WHERE deleted_at IS NULL AND id = ANY(?) ORDER BY id DESC LIMIT ?"),
                (dbcore.in_list(conn, ids), limit),
            ).fetchall()
    return [dict(r) for r in rows]


def remember_device(conversation_ids, device_hash):
    """F12: link the customer's own chats (this session's) to their device; deleted chats are skipped, and so is a
    chat already linked to a device (it never moves off its owner's device)."""
    with connect(write=True) as conn:
        conn.execute(dbcore.pick(
            conn,
            sqlite="UPDATE conversations SET device_hash = ? WHERE deleted_at IS NULL AND device_hash IS NULL AND id IN "
                   "(SELECT value FROM json_each(?))",
            postgres="UPDATE conversations SET device_hash = ? WHERE deleted_at IS NULL AND device_hash IS NULL "
                     "AND id = ANY(?)"),
            (device_hash, dbcore.in_list(conn, conversation_ids)))


def device_conversations(device_hash, limit=50):
    """F12: ids of the chats linked to this device, newest first, without customer-deleted ones."""
    with connect() as conn:
        rows = conn.execute("SELECT id FROM conversations WHERE device_hash = ? AND deleted_at IS NULL "
                            "ORDER BY id DESC LIMIT ?", (device_hash, limit)).fetchall()
    return [r["id"] for r in rows]


def forget_device(device_hash):
    """F12: unlink every chat of this device ("Forget this device" or unticking the box)."""
    with connect(write=True) as conn:
        conn.execute("UPDATE conversations SET device_hash = NULL WHERE device_hash = ?", (device_hash,))


def set_conversation_language(conversation_id, language):
    with connect(write=True) as conn:
        conn.execute("UPDATE conversations SET language = ? WHERE id = ?", (language, conversation_id))


def set_handoff_reason(conversation_id, reason):
    """The first handoff's trigger wins; a later handoff in the same chat does not overwrite it."""
    with connect(write=True) as conn:
        conn.execute("UPDATE conversations SET handoff_reason = ? WHERE id = ? AND handoff_reason IS NULL",
                     (reason, conversation_id))


def delete_conversation(conversation_id):
    """Soft delete: hidden from the customer, kept for the staff audit until purge_older_than removes it."""
    with connect(write=True) as conn:
        conn.execute("UPDATE conversations SET deleted_at = ? WHERE id = ? AND deleted_at IS NULL",
                     (_utcnow(), conversation_id))


def append_messages(conversation_id, messages, hidden=False, model=None, safety_category=None,
                    grounding_flags=None, output_flags=None, status=None, fallback=None, source_ids=None):
    """Store messages atomically; returns the id of the last message. `messages` are API-shaped dicts.
    `model`, `safety_category` (a canned C1 reply), `grounding_flags` (C3) and `output_flags` (S3) are recorded on
    assistant rows; the flag lists, `status` ('partial', O2), `fallback` (V2) and `source_ids` (K4) go on the last assistant row."""
    last_id = None
    last_assistant = max((i for i, m in enumerate(messages) if m["role"] == "assistant"), default=None)
    flags = None if grounding_flags is None else json.dumps(grounding_flags, ensure_ascii=False)
    withheld = json.dumps(output_flags, ensure_ascii=False) if output_flags else None
    sources = None if source_ids is None else json.dumps(source_ids)
    with connect(write=True) as conn:
        for i, m in enumerate(messages):
            assistant = m["role"] == "assistant"
            last = i == last_assistant
            last_id = conn.insert_returning_id(
                "INSERT INTO messages (conversation_id, role, content_json, hidden, model, safety_category, "
                "grounding_flags, output_flags, status, fallback, source_ids) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (conversation_id, m["role"], json.dumps(m["content"]), bool(hidden),
                 model if assistant else None, safety_category if assistant else None,
                 flags if last else None, withheld if last else None, status if last else None,
                 (None if fallback is None else bool(fallback)) if last else None, sources if last else None),
            )
    return last_id


def list_grounding_flags(limit=100):
    """C3 review queue: unreviewed replies with amounts or durations not found in the seed or tool results."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT m.id, m.conversation_id, m.content_json, m.model, m.grounding_flags, m.created_at, "
            "c.language FROM messages m JOIN conversations c ON c.id = m.conversation_id "
            "WHERE m.grounding_flags IS NOT NULL AND m.grounding_flags != '[]' AND m.grounding_reviewed_at IS NULL "
            "ORDER BY m.id DESC LIMIT ?", (limit,),
        ).fetchall()
    return [dict(r) | {"content": json.loads(r["content_json"]), "grounding_flags": json.loads(r["grounding_flags"])}
            for r in rows]


def mark_grounding_reviewed(message_id):
    """Takes a flagged reply out of the review queue. Touches review metadata only, never content_json."""
    with connect(write=True) as conn:
        conn.execute("UPDATE messages SET grounding_reviewed_at = ? WHERE id = ? "
                     "AND grounding_reviewed_at IS NULL", (_utcnow(), message_id))


def load_messages(conversation_id):
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, role, content_json, hidden, model, safety_category, output_flags, status, staff_actor "
            "FROM messages WHERE conversation_id = ? ORDER BY id", (conversation_id,),
        ).fetchall()
    return [{"id": r["id"], "role": r["role"], "content": json.loads(r["content_json"]),
             "hidden": bool(r["hidden"]), "model": r["model"], "safety_category": r["safety_category"],
             "status": r["status"], "staff": r["staff_actor"] is not None,
             "output_flags": json.loads(r["output_flags"]) if r["output_flags"] else None}
            for r in rows]


def end_conversation(conversation_id, outcome):
    with connect(write=True) as conn:
        conn.execute(
            "UPDATE conversations SET outcome = ?, ended_at = ? WHERE id = ?",
            (outcome, _utcnow(), conversation_id),
        )


def outcome_stats():
    with connect() as conn:
        rows = conn.execute(
            "SELECT COALESCE(outcome, 'open') AS outcome, COUNT(*) AS n FROM conversations GROUP BY 1"
        ).fetchall()
    return {r["outcome"]: r["n"] for r in rows}


def purge_older_than(days):
    with connect(write=True) as conn:
        purged = conn.execute(
            "DELETE FROM conversations WHERE created_at < ?", (_utcnow(minus=timedelta(days=int(days))),)
        ).rowcount
        # O3: rate-limit buckets idle for a day are full again anyway; dropping them keeps no hashed IP longer.
        conn.execute("DELETE FROM rate_buckets WHERE updated_at < ?", (time.time() - RATE_BUCKET_IDLE_S,))
        # Error log: kept as long as conversations are (RETENTION_DAYS); acknowledgements go first (they point at events).
        cutoff = _utcnow_ms_minus(days)
        conn.execute("DELETE FROM error_acks WHERE error_id IN (SELECT id FROM error_events WHERE created_at < ?)", (cutoff,))
        conn.execute("DELETE FROM error_events WHERE created_at < ?", (cutoff,))
    if purged:
        checkpoint()
    return purged


RATE_BUCKET_IDLE_S = 24 * 3600  # [COUNSEL] docs/OPEN_ITEMS.md: retention of hashed IPs in rate_buckets


def checkpoint():
    """S2: copy the WAL into the database and truncate it, so deleted rows do not linger in the -wal file.
    Returns False when another connection was reading (the WAL is then truncated at a later checkpoint)."""
    done = dbcore.backend().checkpoint()
    if not done:
        logging.getLogger(__name__).warning("WAL checkpoint was busy; the -wal file will be truncated later.")
    return done


# --- O5 backups and health check: ops.py ------------------------------------------------------

def backup_to(path):
    """A consistent copy of the live database."""
    dbcore.backend().backup_to(path)


def verify_backup(path):
    """(integrity check result, row counts of the main tables) of a backup file, opened read-only."""
    return dbcore.backend().verify_backup(path)


def restore_check(path):
    """PostgreSQL restore drill (ops.py restore-test): a report dict. SQLite has no equivalent here."""
    return dbcore.backend().restore_check(path)


def health_report():
    """PostgreSQL numbers for ops.py health: connections, replicas, size, log flags."""
    return dbcore.backend().health_report()


def health_write():
    with connect(write=True) as conn:
        conn.execute("INSERT INTO health_check (id, checked_at) VALUES (1, ?) "
                     "ON CONFLICT(id) DO UPDATE SET checked_at = excluded.checked_at", (_utcnow_ms(),))
    return True


def last_success_by_provider():
    """{provider: created_at of its latest successful API attempt}, from usage_log (no model call)."""
    with connect() as conn:
        rows = conn.execute(dbcore.pick(  # MAX() of a timestamp loses its precision on Postgres: cast it back
            conn, sqlite="SELECT provider, MAX(created_at) AS last FROM usage_log WHERE status = 'ok' GROUP BY provider",
            postgres="SELECT provider, MAX(created_at)::timestamptz(3) AS last FROM usage_log WHERE status = 'ok' "
                     "GROUP BY provider")).fetchall()
    return {r["provider"]: r["last"] for r in rows}


# --- S2 erasure (DSAR): pages/audit.py ------------------------------------------------------

def _contact_key(value):
    """Case, accents, spaces and punctuation ignored: '+30 691-234 5678' -> '306912345678'."""
    decomposed = unicodedata.normalize("NFD", (value or "").casefold())
    return re.sub(r"[\W_]", "", "".join(c for c in decomposed if not unicodedata.combining(c)))


def find_conversations(conversation_id=None, contact=None, customer_id=None):
    """Conversation ids (newest first), customer-deleted ones included: one id, or every conversation with a ticket
    whose phone, plate or name matches `contact` (a phone matches with or without its country prefix).
    If customer_id is given, only conversations belonging to that customer are returned (prevents cross-customer leak)."""
    with connect() as conn:
        if conversation_id is not None:
            return [r["id"] for r in conn.execute("SELECT id FROM conversations WHERE id = ?", (conversation_id,))]
        # shortcut: compared in Python (SQLite's lower() is ASCII-only); move to SQL if tickets reach many thousands.
        if customer_id:
            rows = conn.execute(
                "SELECT t.conversation_id, t.contact_phone, t.plate, t.contact_name FROM handoff_tickets t "
                "JOIN conversations c ON c.id = t.conversation_id WHERE c.verified_customer_id = ?",
                (customer_id,)).fetchall()
        else:
            rows = conn.execute("SELECT conversation_id, contact_phone, plate, contact_name FROM handoff_tickets").fetchall()
    key = _contact_key(contact)
    if not key:
        return []
    plate = guardrails.plate_key(contact)  # C5: a plate typed in Greek or Latin letters is the same plate
    ids = {r[0] for r in rows for value in map(_contact_key, r[1:]) if value and _same_contact(key, value)}
    ids |= {r["conversation_id"] for r in rows if r["plate"] and guardrails.plate_key(r["plate"]) == plate}
    return sorted(ids, reverse=True)


def verified_customer_ids(conversation_ids):
    """The distinct verified customer ids behind these conversations (unverified ones left out). S2: an erasure
    found by contact must not span two customers."""
    ids = [int(i) for i in conversation_ids]
    if not ids:
        return set()
    marks = ",".join("?" * len(ids))  # placeholders only; the values are bound
    with connect() as conn:
        rows = conn.execute("SELECT DISTINCT verified_customer_id FROM conversations WHERE id IN (" + marks + ") "
                            "AND verified_customer_id IS NOT NULL", ids).fetchall()
    return {r["verified_customer_id"] for r in rows}


def _same_contact(a, b):
    """Two _contact_key values name the same contact. A phone of 8+ digits also matches with or without a prefix."""
    short, long_ = sorted((a, b), key=len)
    return a == b or (len(short) >= 8 and long_.endswith(short))


def _readable(content):
    """A stored message as plain text: text, tool calls and tool results; thinking blocks left out."""
    if isinstance(content, str):
        return content
    parts = []
    for b in content:
        if b.get("type") == "text":
            parts.append(b["text"])
        elif b.get("type") == "tool_use":
            parts.append(f"[tool call {b['name']}] {json.dumps(b['input'], ensure_ascii=False)}")
        elif b.get("type") == "tool_result":
            parts.append(f"[tool result] {b.get('content', '')}")
        elif b.get("type") == "image":  # C08: exports never carry the image itself
            parts.append("[image]")
    return "\n\n".join(parts)


def export_conversations(ids):
    """DSAR export: everything stored for these conversations, readable. Stored text is as the model saw it
    (redacted); the real phone, plate and name are on the tickets."""
    out = []
    with connect() as conn:
        for c in conn.execute(dbcore.pick(
                conn, sqlite="SELECT * FROM conversations WHERE id IN (SELECT value FROM json_each(?)) ORDER BY id",
                postgres="SELECT * FROM conversations WHERE id = ANY(?) ORDER BY id"),
                (dbcore.in_list(conn, ids),)).fetchall():
            cid = c["id"]
            messages = conn.execute("SELECT role, content_json, hidden, created_at FROM messages "
                                    "WHERE conversation_id = ? ORDER BY id", (cid,)).fetchall()
            tickets = conn.execute("SELECT * FROM handoff_tickets WHERE conversation_id = ? ORDER BY id", (cid,))
            ratings = conn.execute("SELECT * FROM ratings WHERE conversation_id = ?", (cid,))
            feedback = conn.execute("SELECT * FROM feedback WHERE conversation_id = ? ORDER BY id", (cid,))
            out.append({"conversation": dict(c),
                        "messages": [{"role": m["role"], "created_at": m["created_at"], "hidden": bool(m["hidden"]),
                                      "text": _readable(json.loads(m["content_json"]))} for m in messages],
                        "tickets": [dict(r) for r in tickets], "ratings": [dict(r) for r in ratings],
                        "feedback": [dict(r) for r in feedback]})
    return out


_ERASE_COUNTS = [  # rows that go with the conversations (CASCADE), counted for the erasure_log: (table, sqlite, pg)
    ("conversations", "SELECT COUNT(*) FROM conversations WHERE id IN (SELECT value FROM json_each(?))",
     "SELECT COUNT(*) FROM conversations WHERE id = ANY(?)"),
    ("messages", "SELECT COUNT(*) FROM messages WHERE conversation_id IN (SELECT value FROM json_each(?))",
     "SELECT COUNT(*) FROM messages WHERE conversation_id = ANY(?)"),
    ("handoff_tickets", "SELECT COUNT(*) FROM handoff_tickets WHERE conversation_id IN (SELECT value FROM json_each(?))",
     "SELECT COUNT(*) FROM handoff_tickets WHERE conversation_id = ANY(?)"),
    ("ratings", "SELECT COUNT(*) FROM ratings WHERE conversation_id IN (SELECT value FROM json_each(?))",
     "SELECT COUNT(*) FROM ratings WHERE conversation_id = ANY(?)"),
    ("feedback", "SELECT COUNT(*) FROM feedback WHERE conversation_id IN (SELECT value FROM json_each(?))",
     "SELECT COUNT(*) FROM feedback WHERE conversation_id = ANY(?)"),
]


def erase_conversations(ids, actor=None):
    """S2 hard erasure: delete the conversations and every row derived from them (messages, tickets, ratings,
    feedback), overwrite the freed pages (secure_delete) and truncate the WAL. usage_log and tool_audit rows stay
    with conversation_id cleared: they hold counts, cost and hashes, no text. One erasure_log row records it.
    Returns the row counts. Lessons written from feedback are staff text and stay (docs/OPEN_ITEMS.md)."""
    ids = sorted({int(i) for i in ids})
    ids_json = json.dumps(ids)
    with connect(write=True) as conn:
        param = dbcore.in_list(conn, ids)
        # DESIGN 7 row 23: lock the chats first, so a customer's write cannot land between the counts and the delete.
        conn.execute(dbcore.pick(conn, sqlite="SELECT id FROM conversations WHERE id IN (SELECT value FROM json_each(?))",
                                 postgres="SELECT id FROM conversations WHERE id = ANY(?) ORDER BY id FOR UPDATE"),
                     (param,))
        counts = {table: conn.execute(dbcore.pick(conn, sqlite=lite, postgres=pg), (param,)).fetchone()[0]
                  for table, lite, pg in _ERASE_COUNTS}
        conn.execute(dbcore.pick(conn, sqlite="DELETE FROM conversations WHERE id IN (SELECT value FROM json_each(?))",
                                 postgres="DELETE FROM conversations WHERE id = ANY(?)"), (param,))
        conn.execute("INSERT INTO erasure_log (actor, conversation_ids, row_counts) VALUES (?, ?, ?)",
                     (actor, ids_json, json.dumps(counts)))
    checkpoint()
    return counts


def list_erasures(limit=50):
    with connect() as conn:
        rows = conn.execute("SELECT * FROM erasure_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


# --- tickets and ratings -----------------------------------------------------------------

REF_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"  # F13: no 0/O, 1/I/L, so a reference read aloud is not misheard
REF_LENGTH = 6  # 31**6, about 887 million


def _new_ref():
    return "".join(secrets.choice(REF_ALPHABET) for _ in range(REF_LENGTH))


def request_number(ticket_id):
    """F13: what customers and staff see, "REQ-" + the ticket's reference (never the row id)."""
    with connect() as conn:
        row = conn.execute("SELECT ref FROM handoff_tickets WHERE id = ?", (ticket_id,)).fetchone()
    return f"REQ-{row['ref']}" if row else None


def ticket_conversation_id(ticket_id):
    """The conversation a ticket belongs to, or None. Used by the data API to authorise request_number from the ticket alone."""
    with connect() as conn:
        row = conn.execute("SELECT conversation_id FROM handoff_tickets WHERE id = ?", (ticket_id,)).fetchone()
    return row["conversation_id"] if row else None


def message_in_conversation(message_id, conversation_id):
    """True when this message belongs to this conversation. Used by the data API so feedback can only name a reply of a chat
    the session holds (the ids come from the browser)."""
    with connect() as conn:
        return conn.execute("SELECT 1 FROM messages WHERE id = ? AND conversation_id = ?",
                            (message_id, conversation_id)).fetchone() is not None


TICKETS_FULL = "This chat already has the most requests allowed."


def create_ticket(conversation_id, kind, fields, idempotency_key=None, max_tickets=None):
    """fields: any of TICKET_FIELDS (reason and summary default to ''). Returns the ticket id. With an
    idempotency_key already used in this conversation, returns that ticket's id and creates nothing. With
    max_tickets, raises ValueError(TICKETS_FULL) when the chat already has that many (O1, under the row lock)."""
    values = {k: None for k in TICKET_FIELDS} | {"reason": "", "summary": "", "urgency": "medium"}
    values |= {k: fields[k] for k in TICKET_FIELDS if k in fields}
    with connect(write=True) as conn:
        _lock_conversation(conn, conversation_id)  # DESIGN 7 rows 1-2: the key re-check below sees committed tickets
        if idempotency_key is not None:
            row = conn.execute("SELECT id FROM handoff_tickets WHERE conversation_id = ? AND idempotency_key = ?",
                               (conversation_id, idempotency_key)).fetchone()
            if row:
                return row["id"]
        if max_tickets is not None and conn.execute("SELECT COUNT(*) FROM handoff_tickets WHERE conversation_id = ?",
                                                    (conversation_id,)).fetchone()[0] >= max_tickets:
            raise ValueError(TICKETS_FULL)
        for attempt in range(5):  # a clash on the unique ref index is astronomically rare; draw again
            try:
                with conn.savepoint():  # row 3: a failed INSERT aborts a Postgres transaction without one
                    return conn.insert_returning_id(
                        "INSERT INTO handoff_tickets (conversation_id, kind, reason, summary, urgency, request_type, "
                        "plate, contact_name, contact_phone, contact_email, preferred_contact_time, language, "
                        "payload, token_map, idempotency_key, ref) VALUES (:conversation_id, :kind, :reason, :summary, "
                        ":urgency, :request_type, :plate, :contact_name, :contact_phone, :contact_email, "
                        ":preferred_contact_time, :language, "
                        ":payload, :token_map, :idempotency_key, :ref)",
                        values | {"conversation_id": conversation_id, "kind": kind,
                                  "idempotency_key": idempotency_key, "ref": _new_ref()},
                    )
            except IntegrityError as exc:
                if exc.constraint != "idx_ticket_ref" or attempt == 4:
                    raise


URGENCY_ORDER = ("low", "medium", "high", "urgent")


def update_ticket(conversation_id, ticket_id, note, plate=None, urgency=None, token_map=None):
    """Evaluation 2026-12-18 #6 #12: a follow-up on an open request is a dated note on that ticket, not a new one.
    The note goes at the end of the summary; a plate fills an empty one only; urgency can only go up; token_map
    (JSON) is merged into the ticket's own. A ticket of another chat raises ValueError. Returns the ticket id."""
    with connect(write=True) as conn:
        _lock_conversation(conn, conversation_id)
        row = conn.execute("SELECT summary, plate, urgency, token_map FROM handoff_tickets "
                           "WHERE id = ? AND conversation_id = ?", (ticket_id, conversation_id)).fetchone()
        if row is None:
            raise ValueError("ticket_not_in_conversation")
        stamp = _utcnow()
        summary = f"{row['summary']}\n\n[Update {stamp}] {note}".strip()
        kept = row["plate"] or plate  # shortcut: the first plate wins; a different plate is a new request
        old, new = row["urgency"], urgency or row["urgency"]
        raised = new if new in URGENCY_ORDER and (old not in URGENCY_ORDER or URGENCY_ORDER.index(new) > URGENCY_ORDER.index(old)) else old
        merged = {**json.loads(row["token_map"] or "{}"), **json.loads(token_map or "{}")}
        conn.execute("UPDATE handoff_tickets SET summary = ?, plate = ?, urgency = ?, token_map = ? WHERE id = ?",
                     (summary, kept, raised, json.dumps(merged, ensure_ascii=False) if merged else None, ticket_id))
    return ticket_id


def ticket_by_key(conversation_id, idempotency_key):
    """The id of the ticket this conversation already has for this idempotency key, or None."""
    with connect() as conn:
        row = conn.execute("SELECT id FROM handoff_tickets WHERE conversation_id = ? AND idempotency_key = ?",
                           (conversation_id, idempotency_key)).fetchone()
    return row["id"] if row else None


def record_tool_call(conversation_id, tool, args_hash, status, model):
    """S4 audit: one row per tool call; never updated or deleted (a purge only clears conversation_id)."""
    with connect(write=True) as conn:
        conn.execute("INSERT INTO tool_audit (conversation_id, tool, args_hash, status, model) VALUES (?, ?, ?, ?, ?)",
                     (conversation_id, tool, args_hash, status, model))


def list_tool_calls(conversation_id=None):
    with connect() as conn:
        if conversation_id is None:
            rows = conn.execute("SELECT * FROM tool_audit ORDER BY id").fetchall()
        else:
            rows = conn.execute("SELECT * FROM tool_audit WHERE conversation_id = ? ORDER BY id",
                                (conversation_id,)).fetchall()
    return [dict(r) for r in rows]


def list_tickets(conversation_id=None, limit=-1):
    """Newest first. limit=-1 (SQLite: no limit) returns every ticket; staff pages pass a number."""
    with connect() as conn:
        if conversation_id is None:
            rows = conn.execute("SELECT * FROM handoff_tickets ORDER BY id DESC LIMIT ?",
                                (dbcore.limit(conn, limit),)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM handoff_tickets WHERE conversation_id = ? ORDER BY id DESC", (conversation_id,)
            ).fetchall()
    return [dict(r) for r in rows]


def save_rating(conversation_id, value, comment=""):
    with connect(write=True) as conn:
        conn.execute(
            "INSERT INTO ratings (conversation_id, value, comment, created_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(conversation_id) DO UPDATE SET value = excluded.value, comment = excluded.comment, "
            "created_at = excluded.created_at",
            (conversation_id, value, comment, _utcnow()),
        )


def list_ratings(limit=50):
    with connect() as conn:
        rows = conn.execute("SELECT * FROM ratings ORDER BY created_at DESC, conversation_id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


# --- reply feedback and lessons ------------------------------------------------------------

def save_feedback(message_id, conversation_id, question, reply, model, value, comment=""):
    """One rating per reply; rating again updates it and puts it back in the review queue."""
    with connect(write=True) as conn:
        conn.execute(
            "INSERT INTO feedback (message_id, conversation_id, question, reply, model, value, comment, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(message_id) DO UPDATE SET value = excluded.value, "
            "comment = excluded.comment, status = 'new', created_at = excluded.created_at",
            (message_id, conversation_id, question, reply, model, value, comment, _utcnow()),
        )


def list_feedback(status="new", limit=100):
    """Rated replies, with the visitor's IP and browser and the reply's logged tokens, cost and route reason."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT f.*, c.client_ip, c.user_agent, "
            "SUM(u.input_tokens + u.output_tokens + u.cache_read_tokens + u.cache_write_tokens) AS tokens, "
            "SUM(u.cost_usd) AS cost_usd, MAX(CASE WHEN u.estimated THEN 1 WHEN NOT u.estimated THEN 0 END) "
            "AS estimated, MAX(u.reason) AS reason "
            "FROM feedback f LEFT JOIN conversations c ON c.id = f.conversation_id "
            "LEFT JOIN usage_log u ON u.message_id = f.message_id "
            "WHERE f.status = ? GROUP BY f.id, c.id ORDER BY f.id DESC LIMIT ?",
            (status, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def count_tickets():
    with connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM handoff_tickets").fetchone()[0]


def count_feedback(status="new"):
    with connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM feedback WHERE status = ?", (status,)).fetchone()[0]


def get_feedback(feedback_id):
    with connect() as conn:
        row = conn.execute("SELECT * FROM feedback WHERE id = ?", (feedback_id,)).fetchone()
    return dict(row) if row else None


def dismiss_feedback(feedback_id):
    with connect(write=True) as conn:
        conn.execute("UPDATE feedback SET status = 'dismissed' WHERE id = ?", (feedback_id,))


# V3 lifecycle: proposed -> approved -> active -> retired. Policy checks on the text (staff words only, no PII) are in
# lesson_policy.py; the rules that must hold whatever page calls them are enforced here and by migration 20's triggers.
LESSON_SELF_APPROVAL = "Someone other than the lesson's author must approve it."
LESSON_NO_CASE = "Link a regression case from the golden set before approving."


def propose_lesson(text, owner, token_estimate, source_conversation_id=None, feedback_id=None, product=None):
    """A new lesson in 'proposed': it reaches no conversation until approved and activated. Marks the source
    feedback item as handled. Returns the lesson id. product: a product id when the lesson applies to that
    product's chats only; None = every product. Fixed once approved (a trigger enforces it)."""
    if not owner:
        raise ValueError("Proposing a lesson needs a signed-in editor.")
    if product is not None and not PRODUCT_ID.fullmatch(product):
        raise ValueError(PRODUCT_ID_RULE)
    with connect(write=True) as conn:
        if feedback_id is not None:
            conn.execute("UPDATE feedback SET status = 'approved' WHERE id = ?", (feedback_id,))
        if product is None:  # the same statement as before migration 31
            return conn.insert_returning_id(
                "INSERT INTO lessons (text, status, owner, token_estimate, source_conversation_id) "
                "VALUES (?, 'proposed', ?, ?, ?)",
                (text, owner.lower(), int(token_estimate), source_conversation_id))
        return conn.insert_returning_id(
            "INSERT INTO lessons (text, status, owner, token_estimate, source_conversation_id, product) "
            "VALUES (?, 'proposed', ?, ?, ?, ?)",
            (text, owner.lower(), int(token_estimate), source_conversation_id, product))


def _lesson(conn, lesson_id, lock=False):
    """lock=True: the row stays locked until COMMIT on Postgres (DESIGN 7 row 5); SQLite's BEGIN IMMEDIATE already is."""
    sql = (dbcore.pick(conn, sqlite="SELECT * FROM lessons WHERE id = ?",
                       postgres="SELECT * FROM lessons WHERE id = ? FOR UPDATE")
           if lock else "SELECT * FROM lessons WHERE id = ?")
    row = conn.execute(sql, (lesson_id,)).fetchone()
    if row is None:
        raise ValueError(f"No lesson {lesson_id}.")
    return row


def link_lesson_case(lesson_id, case_id):
    """The golden-set case that tests this lesson. Only while proposed (a trigger also enforces it)."""
    with connect(write=True) as conn:
        if _lesson(conn, lesson_id, lock=True)["status"] != "proposed":
            raise ValueError("The regression case can only change while the lesson is proposed.")
        conn.execute("UPDATE lessons SET linked_case_id = ? WHERE id = ?", (str(case_id), lesson_id))


def approve_lesson(lesson_id, actor):
    """proposed -> approved. Needs a linked case and an approver other than the author (always, not only when
    CONTENT_TWO_PERSON is on). Approval does not inject the lesson: activation does."""
    if not actor:
        raise ValueError("Approving needs a signed-in editor.")
    with connect(write=True) as conn:
        row = _lesson(conn, lesson_id, lock=True)
        if row["status"] != "proposed":
            raise ValueError("Only a proposed lesson can be approved.")
        if not row["linked_case_id"]:
            raise ValueError(LESSON_NO_CASE)
        if (row["owner"] or "").lower() == actor.lower():
            raise ValueError(LESSON_SELF_APPROVAL)
        conn.execute("UPDATE lessons SET status = 'approved', approved_by = ?, approved_at = ? WHERE id = ?",
                     (actor.lower(), _utcnow(), lesson_id))


def lesson_usage():
    """(active lessons, their estimated tokens). Expired-but-active lessons count until someone retires them."""
    with connect() as conn:
        row = conn.execute("SELECT COUNT(*), COALESCE(SUM(token_estimate), 0) FROM lessons "
                           "WHERE status = 'active'").fetchone()
    return row[0], row[1]


def activate_lesson(lesson_id, actor, now=None):
    """approved -> active, with a review-by date LESSON_REVIEW_DAYS ahead. Fails over either hard cap: retire one
    to add one. The count and the insert share one IMMEDIATE transaction, so two editors cannot both squeeze in."""
    if not actor:
        raise ValueError("Activating needs a signed-in editor.")
    now = now or _utcnow()
    with connect(write=True) as conn:
        conn.lock(dbcore.K_LESSONS)  # DESIGN 7 row 7: a FOR UPDATE on the counted rows cannot stop a new one joining
        row = _lesson(conn, lesson_id, lock=True)
        if row["status"] != "approved":
            raise ValueError("Only an approved lesson can be activated.")
        active = conn.execute("SELECT product, token_estimate FROM lessons WHERE status = 'active'").fetchall()
        count, tokens = _worst_lesson_view(active, row["product"], row["token_estimate"] or 0)
        if count > config.LESSON_MAX_ACTIVE:
            raise ValueError(f"At most {config.LESSON_MAX_ACTIVE} active lessons: retire one to add one.")
        if tokens > config.LESSON_MAX_TOKENS:
            raise ValueError(f"Active lessons would exceed {config.LESSON_MAX_TOKENS} tokens: retire one first.")
        conn.execute(
            "UPDATE lessons SET status = 'active', activated_at = ?, expires_at = ? WHERE id = ?",
            (now, _shift(now, -int(config.LESSON_REVIEW_DAYS)), lesson_id))


def _worst_lesson_view(active, product, tokens):
    """(count, tokens) of the largest set of lessons one chat would receive once this lesson is added. A chat gets the
    shared lessons (product NULL) plus its own product's, so a product-tagged lesson is counted against its product's
    view, and a shared one against every view that exists. With no product tags this is the plain total, as before."""
    rows = [(r["product"], r["token_estimate"] or 0) for r in active] + [(product, tokens)]
    shared = [t for p, t in rows if p is None]
    views = {p for p, _ in rows if p is not None} or {None}
    worst = max(((len(shared) + sum(1 for p, _ in rows if p == v and v is not None),
                  sum(shared) + sum(t for p, t in rows if p == v and v is not None)) for v in views))
    return worst


def product_lessons(product, now=None):
    """What a new product-scoped chat freezes: active, unexpired lessons that are shared or tagged with this product,
    oldest first. products.UNSURE (or None) = the shared lessons only."""
    scoped = product not in (None, PRODUCT_UNSURE)
    if scoped and not PRODUCT_ID.fullmatch(product):
        raise ValueError(PRODUCT_ID_RULE)
    sql = ("SELECT id, text FROM lessons WHERE status = 'active' AND expires_at > ? "
           "AND (product IS NULL OR product = ?) ORDER BY id") if scoped else (
          "SELECT id, text FROM lessons WHERE status = 'active' AND expires_at > ? AND product IS NULL ORDER BY id")
    params = (now or _utcnow(), product) if scoped else (now or _utcnow(),)
    with connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def active_lessons(now=None):
    """What a new conversation freezes: active lessons whose review-by date has not passed, oldest first."""
    with connect() as conn:
        rows = conn.execute("SELECT id, text FROM lessons WHERE status = 'active' AND expires_at > ? ORDER BY id",
                            (now or _utcnow(),)).fetchall()
    return [dict(r) for r in rows]


def list_lessons():
    with connect() as conn:
        rows = conn.execute("SELECT * FROM lessons ORDER BY id DESC").fetchall()
    return [dict(r) for r in rows]


def lessons_by_ids(ids):
    """Lesson texts frozen into a conversation, in the given order, whether still active or not."""
    with connect() as conn:
        rows = conn.execute(dbcore.pick(
            conn,
            sqlite="SELECT id, text FROM lessons WHERE id IN (SELECT value FROM json_each(?))",
            postgres="SELECT id, text FROM lessons WHERE id = ANY(?)"), (dbcore.in_list(conn, ids),)
        ).fetchall()
    texts = {r["id"]: r["text"] for r in rows}
    return [texts[i] for i in ids if i in texts]


def retire_lesson(lesson_id, actor):
    """Any status -> retired (also how a proposal is rejected). New conversations stop receiving it; conversations
    that froze it keep it. Retired is final: a lesson is archived, never deleted or revived."""
    if not actor:
        raise ValueError("Retiring needs a signed-in editor.")
    with connect(write=True) as conn:
        if _lesson(conn, lesson_id, lock=True)["status"] == "retired":
            raise ValueError("The lesson is already retired.")
        conn.execute("UPDATE lessons SET status = 'retired', retired_by = ?, retired_at = ? WHERE id = ?",
                     (actor.lower(), _utcnow(), lesson_id))


def promote_lesson(lesson_id, category_id, actor):
    """Copy a lesson into a new knowledge item as a draft (K1 review and publish follow; knowledge wins over lessons).
    The lesson stays as it is until staff retire it after the publish. Returns the draft revision id."""
    if not actor:
        raise ValueError("Promoting needs a signed-in editor.")
    with connect(write=True) as conn:
        row = _lesson(conn, lesson_id, lock=True)
        if row["status"] == "retired" or row["promoted_revision_id"]:
            raise ValueError("Only a lesson that is not retired or already promoted can be promoted.")
        item_id = _insert_item(conn, category_id, f"Lesson L{lesson_id}", row["text"], actor=actor.lower())
        revision_id = conn.execute("SELECT MAX(id) FROM content_revisions WHERE item_id = ?", (item_id,)).fetchone()[0]
        conn.execute("UPDATE lessons SET promoted_revision_id = ? WHERE id = ?", (revision_id, lesson_id))
    return revision_id


def accuracy_stats():
    """Thumbs-up rate per model, from reply feedback."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT COALESCE(model, 'unknown') AS model, COUNT(*) AS ratings, "
            "SUM(CASE WHEN value = 1 THEN 1 ELSE 0 END) AS up FROM feedback GROUP BY 1 ORDER BY 1"
        ).fetchall()
    return [dict(r) | {"accuracy": r["up"] / r["ratings"]} for r in rows]


# --- staff-managed content (knowledge) -----------------------------------------------------

def list_categories(include_archived=True):
    with connect() as conn:
        rows = conn.execute(
            "SELECT c.*, (SELECT COUNT(*) FROM content_items i WHERE i.category_id = c.id AND i.active = TRUE) "
            "AS active_items FROM content_categories c WHERE c.active = TRUE OR ? ORDER BY c.position, c.id",
            (bool(include_archived),),
        ).fetchall()
    return [dict(r) for r in rows]


DUPLICATE_CATEGORY = "A category with that name already exists."
# Product-scoped chat: ids come from config.PRODUCTS. PRODUCT_UNSURE ("I'm not sure") gets the shared content only.
PRODUCT_UNSURE, PRODUCT_ID, PRODUCT_ID_RULE = products.UNSURE, products.ID, products.ID_RULE
STARTER_LIMIT = 4


def _category_key(name):
    """C1: the case-insensitive name key, the same fold as Postgres's content_categories_name_key (DESIGN 2.7)."""
    return name.lower().replace("ς", "σ")


def _check_category_name(conn, name, category_id=None):
    """C1 on both backends: refuse a name that equals another category's ignoring case, Greek included."""
    key = _category_key(name)
    for row in conn.execute("SELECT id, name FROM content_categories"):
        if row["id"] != category_id and _category_key(row["name"]) == key:
            raise ValueError(DUPLICATE_CATEGORY)


CATEGORY_PURPOSES = ("knowledge", "starters")


def create_category(name, position=None, purpose="knowledge"):
    """purpose 'starters': its items are a product's starter questions, never part of a seed. Fixed at creation."""
    if purpose not in CATEGORY_PURPOSES:
        raise ValueError("A category is for knowledge or starter questions.")
    try:
        with connect(write=True) as conn:
            _check_category_name(conn, name)
            if position is None:
                position = conn.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM content_categories").fetchone()[0]
            return conn.insert_returning_id(
                "INSERT INTO content_categories (name, position, purpose) VALUES (?, ?, ?)", (name, position, purpose)
            )
    except IntegrityError as exc:
        raise ValueError(DUPLICATE_CATEGORY) from exc


def update_category(category_id, name=None, position=None, active=None):
    """Archiving (active=False) is refused while the category still has active items."""
    with connect(write=True) as conn:
        if active is False and conn.execute(
                "SELECT 1 FROM content_items WHERE category_id = ? AND active = TRUE", (category_id,)).fetchone():
            raise ValueError("Archive or move the category's items first.")
        if name is not None:
            _check_category_name(conn, name, category_id)
        try:
            conn.execute(
                "UPDATE content_categories SET name = COALESCE(?, name), position = COALESCE(?, position), "
                "active = COALESCE(?, active) WHERE id = ?",
                (name, position, None if active is None else bool(active), category_id),
            )
        except IntegrityError as exc:
            raise ValueError(DUPLICATE_CATEGORY) from exc


def list_items(category_id, include_archived=True):
    """Each item with its latest revision, whatever its status (the one an editor works on)."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT i.*, r.id AS revision_id, r.body, r.created_at AS updated_at, r.status, r.actor AS author, "
            "r.confidence, r.verified_by, r.verified_at, r.review_due, r.expires_at, r.source_ref FROM content_items i "
            "JOIN content_revisions r ON r.id = (SELECT MAX(id) FROM content_revisions WHERE item_id = i.id) "
            "WHERE i.category_id = ? AND (i.active = TRUE OR ?) ORDER BY i.position, i.id",
            (category_id, bool(include_archived)),
        ).fetchall()
    return [dict(r) for r in rows]


def create_item(category_id, title, body, position=None, actor=None, flags=None, status="draft"):
    """A new item and its first revision (a draft unless the caller is the defaults import). Returns the item id."""
    with connect(write=True) as conn:
        return _insert_item(conn, category_id, title, body, position, actor, flags, status)


def _flags(flags):
    return json.dumps(flags, ensure_ascii=False) if flags else None


def _confidence(body):
    return "unverified" if "[CONFIRM" in body else "verified"  # same marker test as prompts._rendered_body (v1-v3)


def _insert_revision(conn, item_id, body, actor, flags, status="draft"):
    return conn.insert_returning_id(
        "INSERT INTO content_revisions (item_id, body, actor, flags, status, confidence) VALUES (?, ?, ?, ?, ?, ?)",
        (item_id, body, actor, _flags(flags), status, _confidence(body)))


def _insert_item(conn, category_id, title, body, position=None, actor=None, flags=None, status="draft"):
    if position is None:
        position = conn.execute(
            "SELECT COALESCE(MAX(position), 0) + 1 FROM content_items WHERE category_id = ?", (category_id,)
        ).fetchone()[0]
    item_id = conn.insert_returning_id(
        "INSERT INTO content_items (category_id, title, position) VALUES (?, ?, ?)", (category_id, title, position)
    )
    _insert_revision(conn, item_id, body, actor, flags, status)
    return item_id


def update_item(item_id, title=None, position=None, active=None, category_id=None, language=None, tags=None,
                product=None):
    """Archiving (active=False) and restoring apply at once, without a publish: staff can pull a wrong item fast.
    product: one product id, several ("a,b" or a list), "" = shared by every product (NULL), None = unchanged."""
    if product is not None:
        product = products.join(product)  # ValueError for a bad id
    with connect(write=True) as conn:
        conn.execute(
            "UPDATE content_items SET title = COALESCE(?, title), position = COALESCE(?, position), "
            "active = COALESCE(?, active), category_id = COALESCE(?, category_id), language = COALESCE(?, language), "
            "tags = COALESCE(?, tags), product = CASE WHEN ? THEN product ELSE ? END WHERE id = ?",
            (title, position, None if active is None else bool(active), category_id, language,
             None if tags is None else json.dumps(list(tags), ensure_ascii=False), product is None, product or None,
             item_id),
        )


def add_revision(item_id, body, actor=None, flags=None):
    """Append a draft revision; returns its id, or None when the body is unchanged. `actor` is the staff email
    (the author), `flags` the instruction-like patterns they acknowledged (S3). Restoring an old version is this
    too: a new draft with the old text, reviewed and published like any edit."""
    with connect(write=True) as conn:
        # DESIGN 7 row 17: two identical saves cannot both pass the "unchanged" check.
        conn.execute(dbcore.pick(conn, sqlite="SELECT id FROM content_items WHERE id = ?",
                                 postgres="SELECT id FROM content_items WHERE id = ? FOR UPDATE"), (item_id,))
        latest = conn.execute(
            "SELECT body FROM content_revisions WHERE item_id = ? ORDER BY id DESC LIMIT 1", (item_id,)
        ).fetchone()
        if latest and latest["body"] == body:
            return None
        return _insert_revision(conn, item_id, body, actor, flags)


# --- K1 review and publish -------------------------------------------------------------------
SELF_APPROVAL = "The two-person rule is on: someone other than the author must approve this version."
# action -> (statuses it may start from, status it ends in)
_MOVES = {"submit": (("draft",), "in_review"), "send_back": (("in_review",), "draft"),
          "retire": (("draft", "in_review", "approved"), "retired")}


def _utcnow(minus=timedelta()):
    """Now (or `minus` before now) in UTC, as SQLite's datetime('now') writes it: computed here on both backends."""
    return (datetime.now(timezone.utc) - minus).strftime("%Y-%m-%d %H:%M:%S")


def _utcnow_ms():
    """Now in UTC with milliseconds, as SQLite's strftime('%Y-%m-%d %H:%M:%f', 'now') writes it."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def _utcnow_ms_minus(days):
    """The cutoff `days` ago, in the millisecond format error_events.created_at is written in."""
    return (datetime.now(timezone.utc) - timedelta(days=int(days))).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def _midnight(value):
    """C2: a date-only 'YYYY-MM-DD' becomes 'YYYY-MM-DD 00:00:00' (what a Postgres timestamp reads back as)."""
    return f"{value} 00:00:00" if isinstance(value, str) and len(value) == 10 else value


def _next_day(day):
    """'YYYY-MM-DD' of the day after `day`: SQLite's date(?, '+1 day'), computed here on both backends."""
    return (datetime.fromisoformat(day).date() + timedelta(days=1)).isoformat()


def move_revision(revision_id, action):
    """submit (draft -> in_review), send_back (in_review -> draft) or retire. Retiring the live version takes it out
    of new conversations at once; conversations that froze it keep it."""
    sources, target = _MOVES[action]
    with connect(write=True) as conn:
        changed = conn.execute(dbcore.pick(
            conn,
            sqlite="UPDATE content_revisions SET status = ? WHERE id = ? AND status IN (SELECT value FROM json_each(?))",
            postgres="UPDATE content_revisions SET status = ? WHERE id = ? AND status = ANY(?)"),
            (target, revision_id, dbcore.in_list(conn, sources))).rowcount
    if changed != 1:
        raise ValueError(f"Only a version that is {' or '.join(s.replace('_', ' ') for s in sources)} can do that.")


def approve_revision(revision_id, actor, review_due=None, expires_at=None, confidence=None, source_ref=None):
    """in_review -> approved, or re-verify an approved version (new dates). The two-person rule is enforced here, so
    no page can bypass it. Approval does not publish: the version reaches customers with the next publish."""
    if not actor:
        raise ValueError("Approving needs a signed-in editor.")
    review_due, expires_at = _midnight(review_due), _midnight(expires_at)  # C2: both backends read back a timestamp
    with connect(write=True) as conn:
        row = conn.execute(dbcore.pick(  # DESIGN 7 row 4: the lock serialises two approvers
            conn, sqlite="SELECT actor, status FROM content_revisions WHERE id = ?",
            postgres="SELECT actor, status FROM content_revisions WHERE id = ? FOR UPDATE"), (revision_id,)).fetchone()
        if row is None or row["status"] not in ("in_review", "approved"):
            raise ValueError("Submit the version for review first.")
        if config.CONTENT_TWO_PERSON and (row["actor"] or "").lower() == actor.lower():
            raise ValueError(SELF_APPROVAL)
        conn.execute(
            "UPDATE content_revisions SET status = 'approved', verified_at = ?, verified_by = ?, review_due = ?, "
            "expires_at = ?, confidence = COALESCE(?, confidence), source_ref = ? WHERE id = ?",
            (_utcnow(), actor.lower(), review_due, expires_at, confidence, source_ref, revision_id))


def publish(actor, reason):
    """Advance the published pointer: a new publication of each item's latest approved version. Old revisions and
    old publications are never touched; conversations already started keep the ids they froze."""
    if not actor or not (reason or "").strip():
        raise ValueError("Publishing needs a signed-in editor and a reason.")
    with connect(write=True) as conn:
        return _publish(conn, actor.lower(), reason.strip())


def _publish(conn, actor, reason):
    conn.lock(dbcore.K_PUBLISH)  # DESIGN 7 row 6: ids are assigned and committed in lock order
    publication_id = conn.insert_returning_id("INSERT INTO content_publications (actor, reason) VALUES (?, ?)",
                                  (actor, reason))
    conn.execute("INSERT INTO content_publication_items (publication_id, revision_id) "
                 "SELECT CAST(? AS INTEGER), MAX(id) FROM content_revisions WHERE status = 'approved' GROUP BY item_id",
                 (publication_id,))
    return publication_id


_PUBLISHED = ("FROM content_publication_items p JOIN content_revisions r ON r.id = p.revision_id "
              "JOIN content_items i ON i.id = r.item_id JOIN content_categories c ON c.id = i.category_id "
              "WHERE p.publication_id = ? AND r.status = 'approved' AND (r.expires_at IS NULL OR r.expires_at > ?) "
              "AND i.active = TRUE AND c.active = TRUE AND c.purpose = ? ")
# An item's tag is "a,b" (one or several ids, sorted; NULL = shared). Ids never hold a comma, % or _, so the wrapped LIKE
# is exact. PRODUCT_UNSURE / None match no tag: shared only.
_FOR_PRODUCT = "AND (i.product IS NULL OR ',' || i.product || ',' LIKE ?) "


def _product_like(product):
    product = product or PRODUCT_UNSURE
    if product != PRODUCT_UNSURE and not PRODUCT_ID.fullmatch(product):  # a % or _ would act as a wildcard
        raise ValueError(PRODUCT_ID_RULE)
    return "%," + product + ",%"


def _snapshot(now, product, scoped):
    with connect() as conn:
        publication_id = conn.execute("SELECT MAX(id) FROM content_publications").fetchone()[0]
        rows = conn.execute(
            "SELECT r.id AS revision_id, i.id AS item_id, c.name AS category, i.title, r.body " + _PUBLISHED
            + (_FOR_PRODUCT if scoped else "") + "ORDER BY c.position, c.id, i.position, i.id",
            (publication_id, now or _utcnow(), "knowledge") + ((_product_like(product),) if scoped else ())
        ).fetchall()
    return publication_id, [dict(r) for r in rows]


def published_snapshot(now=None):
    """(publication id, content) for a new conversation: the published pointer's revisions that are still approved
    and unexpired, of active items in active knowledge categories, in display order. (None, []) before any publish.
    Every product's items: what a chat gets while product scoping is off (config.PRODUCTS empty)."""
    return _snapshot(now, None, scoped=False)


def product_snapshot(product, now=None):
    """published_snapshot for one product: the shared items (product NULL) plus that product's. PRODUCT_UNSURE or
    None = the shared items only."""
    return _snapshot(now, product, scoped=True)


def starter_questions(product, language, now=None):
    """A product's starter questions for the chat screen: published, approved, unexpired items of active 'starters'
    categories, shared (product NULL) or that product's, in `language` or 'both'; display order, at most
    STARTER_LIMIT. [{"revision_id", "text"}]; [] when none (the chat falls back to its general suggestions)."""
    with connect() as conn:
        publication_id = conn.execute("SELECT MAX(id) FROM content_publications").fetchone()[0]
        rows = conn.execute(
            "SELECT r.id AS revision_id, r.body AS text " + _PUBLISHED + _FOR_PRODUCT
            + "AND i.language IN (?, 'both') ORDER BY c.position, c.id, i.position, i.id LIMIT ?",
            (publication_id, now or _utcnow(), "starters", _product_like(product), language, STARTER_LIMIT)
        ).fetchall()
    return [dict(r) for r in rows]


def publish_preview():
    """Items whose latest approved version is not the one currently published (what a publish would change)."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT c.name AS category, i.title, a.id AS approved_id, p.revision_id AS published_id "
            "FROM content_items i JOIN content_categories c ON c.id = i.category_id "
            "LEFT JOIN (SELECT item_id, MAX(id) AS id FROM content_revisions WHERE status = 'approved' "
            "GROUP BY item_id) a ON a.item_id = i.id "
            "LEFT JOIN (SELECT r.item_id, r.id AS revision_id FROM content_publication_items x "
            "JOIN content_revisions r ON r.id = x.revision_id "
            "WHERE x.publication_id = (SELECT MAX(id) FROM content_publications)) p ON p.item_id = i.id "
            "WHERE a.id IS DISTINCT FROM p.revision_id ORDER BY c.position, c.id, i.position, i.id").fetchall()
    return [dict(r) for r in rows]


def list_publications(limit=20):
    with connect() as conn:
        rows = conn.execute(
            "SELECT p.*, (SELECT COUNT(*) FROM content_publication_items x WHERE x.publication_id = p.id) AS items "
            "FROM content_publications p ORDER BY p.id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def expiry_queue(now=None, warn_days=14):
    """Each active item's latest approved version that has expired, expires within warn_days, or is past review."""
    now = now or _utcnow()
    with connect() as conn:
        rows = conn.execute(
            "SELECT r.id AS revision_id, r.item_id, c.name AS category, i.title, r.expires_at, r.review_due, "
            "r.verified_by, r.verified_at FROM content_revisions r "
            "JOIN content_items i ON i.id = r.item_id JOIN content_categories c ON c.id = i.category_id "
            "WHERE r.id = (SELECT MAX(id) FROM content_revisions WHERE item_id = r.item_id AND status = 'approved') "
            "AND i.active = TRUE AND c.active = TRUE AND ((r.expires_at IS NOT NULL AND r.expires_at <= ?) "
            "OR (r.review_due IS NOT NULL AND r.review_due <= ?)) "
            "ORDER BY COALESCE(r.expires_at, r.review_due) NULLS FIRST, r.id",
            (_shift(now, -int(warn_days)), now)).fetchall()
    return [dict(r) for r in rows]


def unverified_items():
    """Each active item's latest non-retired version marked unverified (it holds [CONFIRM] or an approver said so)."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT r.id AS revision_id, r.item_id, c.name AS category, i.title, r.status, r.verified_by "
            "FROM content_revisions r "
            "JOIN content_items i ON i.id = r.item_id JOIN content_categories c ON c.id = i.category_id "
            "WHERE r.id = (SELECT MAX(id) FROM content_revisions WHERE item_id = r.item_id AND status != 'retired') "
            "AND r.confidence = 'unverified' AND i.active = TRUE AND c.active = TRUE "
            "ORDER BY c.position, c.id, i.position, i.id").fetchall()
    return [dict(r) for r in rows]


def never_verified():
    """Go-live pass: published versions customers get today that no editor has verified (grandfathered by migration
    18 or the first-run import). Re-verifying one in the admin page sets verified_by and drops it from this list."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT r.id AS revision_id, r.item_id, c.name AS category, i.title, r.confidence "
            "FROM content_publication_items p JOIN content_revisions r ON r.id = p.revision_id "
            "JOIN content_items i ON i.id = r.item_id JOIN content_categories c ON c.id = i.category_id "
            "WHERE p.publication_id = (SELECT MAX(id) FROM content_publications) AND r.status = 'approved' "
            "AND r.verified_by IS NULL AND i.active = TRUE AND c.active = TRUE "
            "ORDER BY c.position, c.id, i.position, i.id").fetchall()
    return [dict(r) for r in rows]


def list_revisions(item_id):
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM content_revisions WHERE item_id = ? ORDER BY id DESC", (item_id,)
        ).fetchall()
    return [dict(r) for r in rows]


def current_content(now=None):
    """What a new conversation gets (K1): the published, approved, unexpired content. Drafts never appear."""
    return published_snapshot(now)[1]


def content_by_revision_ids(ids):
    """The content frozen into a conversation, in the given order, whether still current or not."""
    with connect() as conn:
        rows = conn.execute(dbcore.pick(
            conn,
            sqlite="SELECT r.id AS revision_id, i.id AS item_id, c.name AS category, i.title, r.body "
                   "FROM content_revisions r JOIN content_items i ON i.id = r.item_id "
                   "JOIN content_categories c ON c.id = i.category_id WHERE r.id IN (SELECT value FROM json_each(?))",
            postgres="SELECT r.id AS revision_id, i.id AS item_id, c.name AS category, i.title, r.body "
                     "FROM content_revisions r JOIN content_items i ON i.id = r.item_id "
                     "JOIN content_categories c ON c.id = i.category_id WHERE r.id = ANY(?)"),
            (dbcore.in_list(conn, ids),)
        ).fetchall()
    by_id = {r["revision_id"]: dict(r) for r in rows}
    return [by_id[i] for i in ids if i in by_id]


def content_is_empty():
    with connect() as conn:
        return conn.execute("SELECT 1 FROM content_categories LIMIT 1").fetchone() is None


def import_content(categories):
    """categories: [(name, [(title, body), ...]), ...]. One transaction; used for the first-run defaults, which are
    approved and published so a fresh install has knowledge ([CONFIRM] docs/OPEN_ITEMS.md: nobody verified them)."""
    with connect(write=True) as conn:
        conn.lock(dbcore.K_SEED)  # DESIGN 7 row 25: two first starts import once (owner decision 2026-12-12)
        if conn.execute("SELECT 1 FROM content_categories LIMIT 1").fetchone():
            return  # another process imported first
        for position, (name, items) in enumerate(categories, start=1):
            category_id = conn.insert_returning_id(
                "INSERT INTO content_categories (name, position) VALUES (?, ?)", (name, position)
            )
            for item_position, (title, body) in enumerate(items, start=1):
                _insert_item(conn, category_id, title, body, item_position, status="approved")
        _publish(conn, "system", "First-run defaults")


def ensure_default_items(category_id, items):
    """items: [(title, body), ...]. Adds, approved, each one whose title is missing from the category (archived items
    count as present). The check and the inserts share one transaction under K_SEED, so two app instances starting
    together after an upgrade add each item once (DESIGN 7 row 26, O3). Returns the new item ids."""
    with connect(write=True) as conn:
        conn.lock(dbcore.K_SEED)
        titles = {r[0] for r in conn.execute("SELECT title FROM content_items WHERE category_id = ?", (category_id,))}
        return [_insert_item(conn, category_id, title, body, status="approved")
                for title, body in items if title not in titles]


# --- usage audit (pages/audit.py) ---------------------------------------------------------
# Date filters take 'YYYY-MM-DD' strings (UTC) and include the whole end day.
USAGE_FIELDS = ("conversation_id", "message_id", "provider", "model", "purpose", "input_tokens", "output_tokens",
                "cache_read_tokens", "cache_write_tokens", "cost_usd", "estimated", "reason",
                # O1 trace fields (migration 12); all optional
                "turn_id", "attempt_no", "provider_request_id", "escalated_from", "status", "error_class",
                "http_status", "ttft_ms", "total_ms", "cache_write_5m_tokens", "cache_write_1h_tokens", "stop_reason",
                "tool_calls_count", "price_version", "variant_id", "response_model",
                # O2 (migration 13); optional
                "error_kind", "retry_after_ms",
                # O3 (migration 14); optional
                "thinking_blocks", "visible_output_est", "thinking_tokens")
_USAGE_INSERT = (  # same order as USAGE_FIELDS
    "INSERT INTO usage_log (conversation_id, message_id, provider, model, purpose, input_tokens, output_tokens, "
    "cache_read_tokens, cache_write_tokens, cost_usd, estimated, reason, turn_id, attempt_no, provider_request_id, "
    "escalated_from, status, error_class, http_status, ttft_ms, total_ms, cache_write_5m_tokens, "
    "cache_write_1h_tokens, stop_reason, tool_calls_count, price_version, variant_id, response_model, error_kind, "
    "retry_after_ms, thinking_blocks, visible_output_est, thinking_tokens) VALUES (" + ", ".join("?" * 33) + ")")


def record_usage(rows):
    """rows: dicts with USAGE_FIELDS (reason and trace fields optional). One row per model API attempt;
    never updated or deleted."""
    with connect(write=True) as conn:
        conn.executemany(
            _USAGE_INSERT,
            [tuple(bool(r.get(k, 0)) if k == "estimated" else r.get(k) for k in USAGE_FIELDS) for r in rows],
        )


def usage_by_model(start, end):
    with connect() as conn:
        rows = conn.execute(
            "SELECT provider, model, COUNT(*) AS calls, SUM(input_tokens) AS input_tokens, "
            "SUM(output_tokens) AS output_tokens, SUM(cache_read_tokens) AS cache_read_tokens, "
            "SUM(cache_write_tokens) AS cache_write_tokens, SUM(cost_usd) AS cost_usd, "
            "SUM(CASE WHEN estimated THEN 1 ELSE 0 END) AS estimated_calls FROM usage_log "
            "WHERE created_at >= ? AND created_at < ? "
            "GROUP BY provider, model ORDER BY cost_usd DESC NULLS LAST, provider, model",
            (start, _next_day(end)),
        ).fetchall()
    return [dict(r) for r in rows]


def usage_by_day(start, end):
    with connect() as conn:
        rows = conn.execute(dbcore.pick(
            conn,
            sqlite="SELECT date(created_at) AS day, model, SUM(cost_usd) AS cost_usd, "
                   "SUM(input_tokens + output_tokens + cache_read_tokens + cache_write_tokens) AS tokens "
                   "FROM usage_log WHERE created_at >= ? AND created_at < ? GROUP BY 1, 2 ORDER BY 1, 2",
            postgres="SELECT created_at::date AS day, model, SUM(cost_usd) AS cost_usd, "
                     "SUM(input_tokens + output_tokens + cache_read_tokens + cache_write_tokens) AS tokens "
                     "FROM usage_log WHERE created_at >= ? AND created_at < ? GROUP BY 1, 2 ORDER BY 1, 2"),
            (start, _next_day(end)),
        ).fetchall()
    return [dict(r) for r in rows]


def usage_rows(start, end):
    with connect() as conn:
        rows = conn.execute("SELECT * FROM usage_log WHERE created_at >= ? AND created_at < ? "
                            "ORDER BY id", (start, _next_day(end))).fetchall()
    return [dict(r) for r in rows]


# --- admin data export (Admin > Export) ----------------------------------------------------

EXPORT_ROW_CAP = 100_000
EXPORT_FORMATS = ("csv", "xlsx")
EXPORT_DATASETS = {
    "content": ("Revisions", "Published now"),
    "statistics": ("Usage",),
    "feedback": ("Reply feedback", "Chat ratings", "Privacy requests"),
    "conversations": ("Conversations", "Messages", "Tickets", "Tool calls", "Errors"),
}
# One fixed statement per table, filtered on its own created_at: from inclusive, to exclusive (UTC 'YYYY-MM-DD HH:MM:SS').
# Columns are listed on purpose: resume/device hashes, verified_customer_id, args_hash and the raw message JSON never leave.
_TICKET_COLUMNS = ("SELECT id, conversation_id, kind, request_type, urgency, reason, summary, plate, contact_name, "
                   "contact_phone, contact_email, preferred_contact_time, language, ref, created_at, token_map "
                   "FROM handoff_tickets WHERE created_at >= ? AND created_at < ? ")
_EXPORT_SQL = {
    "Revisions": (
        "SELECT r.id, r.item_id, c.name AS category, i.title, r.status, r.actor, r.created_at, r.verified_by, "
        "r.verified_at, r.confidence, r.review_due, r.expires_at, r.source_ref, r.flags, r.body, "
        "CASE WHEN r.id IN (SELECT revision_id FROM content_publication_items WHERE publication_id = "
        "(SELECT MAX(id) FROM content_publications)) THEN 1 ELSE 0 END AS published "
        "FROM content_revisions r JOIN content_items i ON i.id = r.item_id "
        "JOIN content_categories c ON c.id = i.category_id "
        "WHERE r.created_at >= ? AND r.created_at < ? ORDER BY r.id LIMIT ?"),
    "Usage": "SELECT * FROM usage_log WHERE created_at >= ? AND created_at < ? ORDER BY id LIMIT ?",
    "Reply feedback": (
        "SELECT id, message_id, conversation_id, question, reply, model, value, comment, status, created_at "
        "FROM feedback WHERE created_at >= ? AND created_at < ? ORDER BY id LIMIT ?"),
    "Chat ratings": (
        "SELECT conversation_id, value, comment, created_at FROM ratings "
        "WHERE created_at >= ? AND created_at < ? ORDER BY conversation_id LIMIT ?"),
    "Privacy requests": _TICKET_COLUMNS + "AND request_type = 'privacy_request' ORDER BY id LIMIT ?",
    "Conversations": (
        "SELECT id, title, language, created_at, ended_at, outcome, deleted_at, client_ip, user_agent, "
        "disclosure_shown_at, handoff_reason, publication_id, seed_renderer_version, knowledge_tokens, product, "
        "continued_from FROM conversations WHERE created_at >= ? AND created_at < ? ORDER BY id LIMIT ?"),
    "Messages": (
        "SELECT id, conversation_id, role, content_json, hidden, created_at, model, status, safety_category, "
        "output_flags, source_ids, staff_actor FROM messages WHERE created_at >= ? AND created_at < ? "
        "ORDER BY id LIMIT ?"),
    "Tickets": _TICKET_COLUMNS + "AND (request_type IS NULL OR request_type <> 'privacy_request') ORDER BY id LIMIT ?",
    "Tool calls": (
        "SELECT id, created_at, conversation_id, tool, status, model FROM tool_audit "
        "WHERE created_at >= ? AND created_at < ? ORDER BY id LIMIT ?"),
    "Errors": (
        "SELECT id, created_at, severity, source, code, error_class, conversation_id, request_id FROM error_events "
        "WHERE created_at >= ? AND created_at < ? ORDER BY id LIMIT ?"),
}


def export_datasets(datasets, start, end, actor, fmt, limit=None):
    """The rows of the chosen datasets created in [start, end) (UTC 'YYYY-MM-DD HH:MM:SS'), as {table: [row]}.
    A table with more than `limit` rows refuses the whole export (ValueError: narrow the dates), so nothing is audited.
    Editors only: ticket details are real values (the caller decides who may ask). One export_events row records
    who, what, when and how many rows per table, never the rows."""
    limit = EXPORT_ROW_CAP if limit is None else limit  # read at call time, not bound at import
    names = list(dict.fromkeys(datasets or ()))
    if not names or any(n not in EXPORT_DATASETS for n in names):
        raise ValueError("Choose at least one dataset.")
    if fmt not in EXPORT_FORMATS:
        raise ValueError("The format must be csv or xlsx.")
    if not actor:
        raise ValueError("An export needs a signed-in person.")
    if not start < end:
        raise ValueError("The start must be before the end.")
    out = {}
    with connect() as conn:
        for dataset in names:
            for table in EXPORT_DATASETS[dataset]:
                if table == "Published now":
                    out[table] = published_snapshot()[1]
                    continue
                params = (start, end, limit + 1)
                rows = [dict(r) for r in conn.execute(_EXPORT_SQL[table], params).fetchall()]
                if len(rows) > limit:
                    raise ValueError(f"{table} has more than {limit} rows in this window: narrow the dates.")
                out[table] = _export_rows(table, rows)
    with connect(write=True) as conn:
        conn.execute("INSERT INTO export_events (actor, datasets, format, window_start, window_end, row_counts) "
                     "VALUES (?, ?, ?, ?, ?, ?)",
                     (actor, ",".join(names), fmt, start, end,
                      json.dumps({t: len(r) for t, r in out.items()}, ensure_ascii=False)))
    return out


def _export_rows(table, rows):
    if table != "Messages":
        return rows
    for row in rows:  # readable text, as in the DSAR export: thinking and images are left out
        row["text"] = _readable(json.loads(row.pop("content_json")))
        row["hidden"] = int(bool(row["hidden"]))
    return rows


def list_export_events(limit=50):
    """Newest first: who exported what, for which window, with how many rows per table."""
    with connect() as conn:
        rows = conn.execute("SELECT * FROM export_events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) | {"row_counts": json.loads(r["row_counts"])} for r in rows]


def admin_conversations(start, end, limit=500):
    """Every conversation started in the range, customer-deleted ones included, with its usage totals."""
    with connect() as conn:
        rows = conn.execute(dbcore.pick(
            conn,
            sqlite="SELECT c.id, c.title, c.language, c.created_at, c.ended_at, c.outcome, c.deleted_at, c.client_ip, "
                   "c.user_agent, c.knowledge_tokens, c.product, c.continued_from, "
                   "(SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS messages, "
                   "COALESCE(SUM(u.input_tokens + u.output_tokens + u.cache_read_tokens + u.cache_write_tokens), 0) "
                   "AS tokens, COALESCE(SUM(u.cost_usd), 0) AS cost_usd, GROUP_CONCAT(DISTINCT u.model) AS models "
                   "FROM conversations c LEFT JOIN usage_log u ON u.conversation_id = c.id "
                   "WHERE c.created_at >= ? AND c.created_at < ? "
                   "GROUP BY c.id ORDER BY c.id DESC LIMIT ?",
            postgres="SELECT c.id, c.title, c.language, c.created_at, c.ended_at, c.outcome, c.deleted_at, "
                     "c.client_ip, c.user_agent, c.knowledge_tokens, c.product, c.continued_from, "
                     "(SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS messages, "
                     "COALESCE(SUM(u.input_tokens + u.output_tokens + u.cache_read_tokens + u.cache_write_tokens), 0) "
                     "AS tokens, COALESCE(SUM(u.cost_usd), 0) AS cost_usd, string_agg(DISTINCT u.model, ',') AS models "
                     "FROM conversations c LEFT JOIN usage_log u ON u.conversation_id = c.id "
                     "WHERE c.created_at >= ? AND c.created_at < ? "
                     "GROUP BY c.id ORDER BY c.id DESC LIMIT ?"),
            (start, _next_day(end), limit),
        ).fetchall()
    return [dict(r) | {"cost_usd": r["cost_usd"] or 0} for r in rows]


def message_timeline(conversation_id):
    """Every stored message, hidden ones included, with its timestamp and the usage logged against it
    (a turn's API calls are logged against the turn's last message)."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT m.id, m.role, m.content_json, m.hidden, m.model, m.created_at, m.staff_actor, "
            "COALESCE(SUM(u.input_tokens + u.output_tokens + u.cache_read_tokens + u.cache_write_tokens), 0) AS tokens, "
            "COALESCE(SUM(u.cost_usd), 0) AS cost_usd, "
            "MAX(CASE WHEN u.estimated THEN 1 WHEN NOT u.estimated THEN 0 END) AS estimated, MAX(u.reason) AS reason "
            "FROM messages m "
            "LEFT JOIN usage_log u ON u.message_id = m.id "
            "WHERE m.conversation_id = ? GROUP BY m.id ORDER BY m.id",
            (conversation_id,),
        ).fetchall()
    return [dict(r) | {"content": json.loads(r["content_json"]), "hidden": bool(r["hidden"]),
                       "cost_usd": r["cost_usd"] or 0} for r in rows]


# --- live takeover (C02/A05) ---------------------------------------------------------------

URGENCY_RANK = {"urgent": 0, "high": 1, "medium": 2, "low": 3}


def _holder(conn, conversation_id):
    """The staff email holding the chat: its last pickup, not handed back, with holder activity within the idle
    timeout (an idle holder releases the chat by itself, so the AI resumes)."""
    last = conn.execute("SELECT id, actor, action FROM takeover_events WHERE conversation_id = ? "
                        "AND action IN ('pickup', 'handback') ORDER BY id DESC LIMIT 1", (conversation_id,)).fetchone()
    if not last or last["action"] != "pickup":
        return None
    active = conn.execute("SELECT 1 FROM takeover_events WHERE conversation_id = ? AND actor = ? AND id >= ? "
                          "AND created_at >= ?",
                          (conversation_id, last["actor"], last["id"],
                           _utcnow(minus=timedelta(minutes=float(config.STAFF_IDLE_MINUTES))))).fetchone()
    return last["actor"] if active else None


def last_staff_message_id(conversation_id):
    """0 when the chat has no staff reply."""
    with connect() as conn:
        return conn.execute("SELECT COALESCE(MAX(id), 0) FROM messages WHERE conversation_id = ? "
                            "AND staff_actor IS NOT NULL", (conversation_id,)).fetchone()[0]


def takeover_holder(conversation_id):
    with connect() as conn:
        return _holder(conn, conversation_id)


def _lock_conversation(conn, conversation_id):
    """DESIGN 7 rows 1, 2, 10, 11: writes that depend on a chat's tickets or holder serialise on its row (Postgres;
    SQLite's BEGIN IMMEDIATE already serialises every writer)."""
    conn.execute(dbcore.pick(conn, sqlite="SELECT id FROM conversations WHERE id = ?",
                             postgres="SELECT id FROM conversations WHERE id = ? FOR UPDATE"), (conversation_id,))


def _event(conn, conversation_id, actor, action):
    conn.execute("INSERT INTO takeover_events (conversation_id, actor, action) VALUES (?, ?, ?)",
                 (conversation_id, actor, action))


def pickup(conversation_id, actor):
    """True if `actor` now holds the chat; False if another staff member holds it."""
    actor = actor.lower()
    with connect(write=True) as conn:
        _lock_conversation(conn, conversation_id)
        holder = _holder(conn, conversation_id)
        if holder not in (None, actor):
            return False
        _event(conn, conversation_id, actor, "pickup")
    return True


def staff_reply(conversation_id, actor, text):
    """Appends a staff reply (an assistant row) and its audit event; only the current holder may reply.
    Returns the message id, or None when `actor` does not hold the chat."""
    actor = actor.lower()
    with connect(write=True) as conn:
        _lock_conversation(conn, conversation_id)
        if _holder(conn, conversation_id) != actor:
            return None
        message_id = conn.insert_returning_id(
            "INSERT INTO messages (conversation_id, role, content_json, staff_actor) VALUES (?, 'assistant', ?, ?)",
            (conversation_id, json.dumps([{"type": "text", "text": text}]), actor))
        _event(conn, conversation_id, actor, "reply")
    return message_id


# --- Inbox reply suggestions (2026-12-17) -----------------------------------------------------------------------------

REPLY_TOPICS = ("general", *config.REQUEST_TYPES)
TEMPLATE_TITLE_MAX = 80
PAST_REPLY_SCAN = 500  # the newest staff replies read to build "how colleagues replied"


def reply_templates(topic, language):
    """Active templates for a chat's topic and language, the topic's own first and the general ones after.
    [{"id", "topic", "language", "title", "body"}]."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, topic, language, title, body FROM reply_templates WHERE archived_at IS NULL "
            "AND topic IN (?, 'general') AND language IN (?, 'both') "
            "ORDER BY CASE WHEN topic = ? THEN 0 ELSE 1 END, id", (topic, language, topic)).fetchall()
    return [dict(r) for r in rows]


def add_reply_template(actor, topic, language, title, body):
    """A new template (never an edit). The text is redacted like any staff reply. Raises ValueError with a message the
    page shows. Returns the new id."""
    title, body = (title or "").strip(), (body or "").strip()
    if topic not in REPLY_TOPICS:
        raise ValueError("Pick a topic from the list.")
    if language != "both" and not re.fullmatch(r"[a-z]{2,3}(-[A-Za-z0-9]{2,8})?", language or ""):
        raise ValueError("The language must be a code such as el or en, or both.")
    if not title or len(title) > TEMPLATE_TITLE_MAX:
        raise ValueError(f"Give the template a title of 1 to {TEMPLATE_TITLE_MAX} characters.")
    if not body or len(body) > config.MAX_INPUT_CHARS:
        raise ValueError(f"The template text must be 1 to {config.MAX_INPUT_CHARS} characters.")
    with connect(write=True) as conn:
        return conn.insert_returning_id(
            "INSERT INTO reply_templates (topic, language, title, body, created_by) VALUES (?, ?, ?, ?, ?)",
            (topic, language, title, guardrails.redact_pii(body), actor.lower()))


def archive_reply_template(template_id, actor):
    """True when this call archived it; False when it does not exist or was archived already."""
    with connect(write=True) as conn:
        row = conn.execute("SELECT archived_at FROM reply_templates WHERE id = ?", (template_id,)).fetchone()
        if row is None or row["archived_at"] is not None:
            return False
        conn.execute("UPDATE reply_templates SET archived_at = ?, archived_by = ? WHERE id = ?",
                     (_utcnow(), actor.lower(), template_id))
    return True


# --- Saved grid layouts (2026-12-17) ----------------------------------------------------------------------------------

GRID_ID_RE = re.compile(r"[A-Za-z0-9_.\-]{1,80}")
GRID_MAX_COLUMNS = 200
GRID_COLUMN_KEYS = {"colId": str, "width": (int, float), "hide": bool, "sort": str, "sortIndex": int}


def _checked_layout(layout):
    """The layout as a list of column states, or ValueError: a list of {colId, width?, hide?, sort?, sortIndex?}."""
    if not isinstance(layout, list) or len(layout) > GRID_MAX_COLUMNS:
        raise ValueError("A grid layout is a list of at most %d columns." % GRID_MAX_COLUMNS)
    for col in layout:
        if not isinstance(col, dict) or not isinstance(col.get("colId"), str) or not 1 <= len(col["colId"]) <= 80:
            raise ValueError("Every column needs a colId.")
        for key, value in col.items():
            kind = GRID_COLUMN_KEYS.get(key)
            if kind is None or isinstance(value, bool) != (kind is bool) or not isinstance(value, kind):
                raise ValueError("Unsupported column setting.")
        if col.get("sort") not in (None, "asc", "desc"):
            raise ValueError("A column sorts asc or desc.")
    return layout


def grid_layout(actor, grid_id):
    """The person's saved layout for this grid, or None."""
    with connect() as conn:
        row = conn.execute("SELECT layout FROM grid_layouts WHERE staff_email = ? AND grid_id = ?",
                           (actor.lower(), grid_id)).fetchone()
    return json.loads(row["layout"]) if row else None


def save_grid_layout(actor, grid_id, layout):
    """Replace the person's layout for this grid. ValueError (a message the page can show) on a bad id or layout."""
    if not GRID_ID_RE.fullmatch(grid_id or ""):
        raise ValueError("A grid id is 1 to 80 letters, digits, dots, dashes or underscores.")
    text = json.dumps(_checked_layout(layout), separators=(",", ":"))
    with connect(write=True) as conn:
        conn.execute("INSERT INTO grid_layouts (staff_email, grid_id, layout, updated_at) VALUES (?, ?, ?, ?) "
                     "ON CONFLICT(staff_email, grid_id) DO UPDATE SET layout = excluded.layout, "
                     "updated_at = excluded.updated_at", (actor.lower(), grid_id, text, _utcnow()))


def reset_grid_layout(actor, grid_id):
    """Back to the default layout. Nothing saved is not an error."""
    with connect(write=True) as conn:
        conn.execute("DELETE FROM grid_layouts WHERE staff_email = ? AND grid_id = ?", (actor.lower(), grid_id))


# --- Staff sessions that survive a refresh (2026-12-17) ---------------------------------------------------------------

STAFF_SESSION_MAX_DAYS = 30  # however active, a sign-in older than this ends
_TOKEN_HASH_RE = re.compile(r"[0-9a-f]{64}")


def create_staff_session(actor, token_hash):
    """Remember a signed-in person under the SHA-256 (hex) of the random token their browser keeps. ValueError when the
    hash is not a SHA-256 digest. Also drops sessions past the hard age cap."""
    if not _TOKEN_HASH_RE.fullmatch(token_hash or ""):
        raise ValueError("A staff session token is a SHA-256 hex digest.")
    with connect(write=True) as conn:
        conn.execute("DELETE FROM staff_sessions WHERE created_at < ?", (_utcnow(timedelta(days=STAFF_SESSION_MAX_DAYS)),))
        conn.execute("INSERT INTO staff_sessions (token_hash, staff_email, created_at, last_seen) VALUES (?, ?, ?, ?)",
                     (token_hash, actor.lower(), _utcnow(), _utcnow()))


def resume_staff_session(token_hash, idle_minutes):
    """The email behind this token when it is known, younger than the hard cap and not idle for idle_minutes (this
    counts as activity); otherwise None, and an idle or too old session is deleted. A malformed token is nobody."""
    if not _TOKEN_HASH_RE.fullmatch(token_hash or ""):
        return None
    with connect(write=True) as conn:
        row = conn.execute("SELECT staff_email, created_at, last_seen FROM staff_sessions WHERE token_hash = ?",
                           (token_hash,)).fetchone()
        if row is None:
            return None
        if (row["last_seen"] < _utcnow(timedelta(minutes=idle_minutes))
                or row["created_at"] < _utcnow(timedelta(days=STAFF_SESSION_MAX_DAYS))):
            conn.execute("DELETE FROM staff_sessions WHERE token_hash = ?", (token_hash,))
            return None
        conn.execute("UPDATE staff_sessions SET last_seen = ? WHERE token_hash = ?", (_utcnow(), token_hash))
        return row["staff_email"]


def end_staff_session(actor, token_hash):
    """Sign-out: delete the person's own session. Someone else's token, or none, is not an error."""
    with connect(write=True) as conn:
        conn.execute("DELETE FROM staff_sessions WHERE token_hash = ? AND staff_email = ?", (token_hash, actor.lower()))


def ensure_default_reply_templates():
    """First run only: the defaults of reply_defaults.py, when the library has never had a template. Once any row
    exists (even archived) nothing is added, so an editor's archive is never undone."""
    from reply_defaults import DEFAULT_REPLY_TEMPLATES
    with connect(write=True) as conn:
        if conn.execute("SELECT COUNT(*) FROM reply_templates").fetchone()[0]:
            return
        for topic, language, title, body in DEFAULT_REPLY_TEMPLATES:
            conn.execute("INSERT INTO reply_templates (topic, language, title, body, created_by) VALUES (?, ?, ?, ?, 'system')",
                         (topic, language, title, body))


def past_staff_replies(topic, language, exclude_conversation=None, limit=8):
    """How colleagues replied to earlier chats on this topic and language: [{"text", "uses"}], the most used first, then
    the newest. Identical texts merge into one row. Never the author, this chat, or a chat the customer deleted. The
    text is already redacted (a staff reply is redacted before it is stored)."""
    sql = ("SELECT m.id, m.content_json FROM messages m JOIN conversations c ON c.id = m.conversation_id "
           "WHERE m.staff_actor IS NOT NULL AND m.role = 'assistant' AND c.deleted_at IS NULL AND c.language = ? "
           "AND EXISTS (SELECT 1 FROM handoff_tickets t WHERE t.conversation_id = c.id AND t.request_type = ?) ")
    params = [language, topic]
    if exclude_conversation is not None:
        sql += "AND c.id != ? "
        params.append(exclude_conversation)
    with connect() as conn:
        rows = conn.execute(sql + "ORDER BY m.id DESC LIMIT ?", (*params, PAST_REPLY_SCAN)).fetchall()
    merged = {}
    for row in rows:  # newest first, so the first sighting of a text is its newest
        text = " ".join("".join(b.get("text", "") for b in json.loads(row["content_json"]) if b.get("type") == "text").split())
        if text:
            entry = merged.setdefault(text, {"text": text, "uses": 0, "newest": row["id"]})
            entry["uses"] += 1
    ranked = sorted(merged.values(), key=lambda e: (-e["uses"], -e["newest"]))
    return [{"text": e["text"], "uses": e["uses"]} for e in ranked[:limit]]


def handback(conversation_id, actor):
    """Returns the chat to the AI; only the current holder may. True on success."""
    actor = actor.lower()
    with connect(write=True) as conn:
        _lock_conversation(conn, conversation_id)
        if _holder(conn, conversation_id) != actor:
            return False
        _event(conn, conversation_id, actor, "handback")
    return True


def conversation_continuations(conversation_id):
    """The chats started from this one by "Continue with <product>", oldest first: [{"id", "created_at", "product"}].
    Staff links the old chat to the new one with it; the new chat's own row holds continued_from."""
    with connect() as conn:
        rows = conn.execute("SELECT id, created_at, product FROM conversations WHERE continued_from = ? ORDER BY id",
                            (conversation_id,)).fetchall()
    return [dict(r) for r in rows]


def takeover_events(conversation_id):
    with connect() as conn:
        rows = conn.execute("SELECT created_at, actor, action FROM takeover_events WHERE conversation_id = ? "
                            "ORDER BY id", (conversation_id,)).fetchall()
    return [dict(r) for r in rows]


def open_handoffs():
    """A05 inbox: handed-off chats, not deleted or ended, not handed back since their newest ticket.
    Most urgent first, then oldest first."""
    with connect() as conn:
        rows = conn.execute(dbcore.pick(
            conn,
            sqlite="SELECT c.id AS conversation_id, c.handoff_reason AS reason, c.language, "
                   "MIN(t.id) AS ticket, (SELECT f.ref FROM handoff_tickets f WHERE f.conversation_id = c.id "
                   "ORDER BY f.id LIMIT 1) AS ref, "
                   "MIN(t.created_at) AS since, GROUP_CONCAT(t.urgency) AS urgencies "
                   "FROM conversations c JOIN handoff_tickets t ON t.conversation_id = c.id "
                   "WHERE c.handoff_reason IS NOT NULL AND c.deleted_at IS NULL AND c.ended_at IS NULL "
                   "AND NOT EXISTS (SELECT 1 FROM takeover_events e WHERE e.conversation_id = c.id "
                   "AND e.action = 'handback' AND e.created_at >= (SELECT MAX(t2.created_at) FROM handoff_tickets t2 "
                   "WHERE t2.conversation_id = c.id)) GROUP BY c.id",
            # MIN() of a timestamp loses its precision on Postgres: the cast keeps the row factory's string format.
            postgres="SELECT c.id AS conversation_id, c.handoff_reason AS reason, c.language, "
                     "MIN(t.id) AS ticket, (SELECT f.ref FROM handoff_tickets f WHERE f.conversation_id = c.id "
                     "ORDER BY f.id LIMIT 1) AS ref, "
                     "MIN(t.created_at)::timestamptz(0) AS since, string_agg(t.urgency, ',') AS urgencies "
                     "FROM conversations c JOIN handoff_tickets t ON t.conversation_id = c.id "
                     "WHERE c.handoff_reason IS NOT NULL AND c.deleted_at IS NULL AND c.ended_at IS NULL "
                     "AND NOT EXISTS (SELECT 1 FROM takeover_events e WHERE e.conversation_id = c.id "
                     "AND e.action = 'handback' AND e.created_at >= (SELECT MAX(t2.created_at) "
                     "FROM handoff_tickets t2 WHERE t2.conversation_id = c.id)) GROUP BY c.id")).fetchall()
        result = [{k: r[k] for k in ("conversation_id", "reason", "language", "ticket", "ref", "since")}
                  | {"urgency": min(r["urgencies"].split(","), key=lambda u: URGENCY_RANK.get(u, 9)),
                     "holder": _holder(conn, r["conversation_id"])} for r in rows]
    return sorted(result, key=lambda h: (URGENCY_RANK.get(h["urgency"], 9), h["since"]))


# --- staff sessions (staff.py) -------------------------------------------------------------

def staff_seen(email, idle_minutes):
    """S4 idle timeout. Records activity and returns True, or returns False (and forgets the user) when their last
    activity is older than idle_minutes, so the caller signs them out and the next sign-in starts fresh."""
    email = email.lower()
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=idle_minutes)).strftime("%Y-%m-%d %H:%M:%S")
    with connect(write=True) as conn:
        # DESIGN 7 row 16: one statement finds and removes an expired session, so two tabs report it once.
        if conn.execute("DELETE FROM staff_activity WHERE email = ? AND last_seen < ? RETURNING 1",
                        (email, cutoff)).fetchone():
            return False
        conn.execute("INSERT INTO staff_activity (email, last_seen) VALUES (?, ?) "
                     "ON CONFLICT(email) DO UPDATE SET last_seen = excluded.last_seen", (email, _utcnow()))
    return True


def staff_idle(email, idle_minutes):
    """Read-only twin of staff_seen for background refreshes: True when the last recorded activity is older than
    idle_minutes. Records nothing, so an auto-refreshing page never counts as activity."""
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=idle_minutes)).strftime("%Y-%m-%d %H:%M:%S")
    with connect() as conn:
        return conn.execute("SELECT 1 FROM staff_activity WHERE email = ? AND last_seen < ?",
                            ((email or "").lower(), cutoff)).fetchone() is not None


# --- RBAC (docs/decisions/0001-db-driven-rbac.md) ---------------------------------------------

# The one list of permissions a template may grant: 'resource:action', one resource per staff page or area.
RBAC_RESOURCES = ("inbox", "content", "lessons", "feedback", "review", "audit", "errors", "translations", "settings",
                  "rbac")
RBAC_PERMISSIONS = frozenset(f"{resource}:{action}" for resource in RBAC_RESOURCES for action in ("read", "write"))
# Highest first: a person with several roles counts as the highest tier among them.
RBAC_TIER_ORDER = ("admin", "editor", "viewer", "translator")
_RBAC_SETTINGS_ONLY = frozenset({"settings:write", "rbac:read", "rbac:write"})
# What each legacy tier may do, used while no staff users exist (the env allowlists decide) and for break-glass admins.
RBAC_TIER_PERMISSIONS = {
    "admin": RBAC_PERMISSIONS,
    "editor": RBAC_PERMISSIONS - _RBAC_SETTINGS_ONLY,
    # No translations:read: the translation routes have always refused viewers (translator < viewer in ACCEPTS), kept as is.
    "viewer": frozenset(p for p in RBAC_PERMISSIONS if p.endswith(":read")) - _RBAC_SETTINGS_ONLY - {"translations:read"},
    "translator": frozenset({"translations:read", "translations:write"}),
}


def _env_tier(email):
    """The tier the STAFF_* allowlists give this email (the same rules staff._role used), or None."""
    if email in config.STAFF_ADMINS:
        return "admin"
    if email in config.STAFF_EDITORS:
        return "editor"
    if email in config.STAFF_VIEWERS:
        return "viewer"
    return "translator" if email in config.STAFF_TRANSLATORS | config.STAFF_TRANSLATION_ADMINS else None


def resolve_access(email):
    """(tier, permissions) for a staff email: the legacy role every existing page and route still checks, and the
    frozenset of 'resource:action' permissions. (None, frozenset()) for anyone who may not sign in: fail closed."""
    email = (email or "").strip().lower()
    if email in config.STAFF_ADMINS:  # break-glass: the env admins are admins whatever the tables say
        return "admin", RBAC_TIER_PERMISSIONS["admin"]
    with connect() as conn:
        if conn.execute("SELECT 1 FROM staff_users LIMIT 1").fetchone() is not None:
            roles = conn.execute(
                "SELECT r.id, r.tier FROM rbac_roles r JOIN staff_users u ON u.email = ? AND u.status = 'active' "
                "WHERE r.archived_at IS NULL AND (r.id IN (SELECT role_id FROM rbac_user_roles WHERE email = u.email) "
                "OR r.id IN (SELECT gr.role_id FROM rbac_group_roles gr "
                "JOIN rbac_groups g ON g.id = gr.group_id AND g.archived_at IS NULL "
                "JOIN rbac_group_members m ON m.group_id = g.id WHERE m.email = u.email))", (email,)).fetchall()
            if not roles:
                return None, frozenset()
            marks = ", ".join("?" for _ in roles)
            permissions = conn.execute(
                "SELECT DISTINCT p.permission FROM rbac_template_perms p "
                "JOIN rbac_templates t ON t.id = p.template_id AND t.archived_at IS NULL "
                "JOIN rbac_role_templates rt ON rt.template_id = t.id "
                f"WHERE rt.role_id IN ({marks})", [r["id"] for r in roles]).fetchall()  # marks are '?' only
            tier = min((r["tier"] for r in roles), key=RBAC_TIER_ORDER.index)
            # A role with no template at all grants its tier's defaults (what the tier gave before permissions existed);
            # once any template is attached, even an archived one, it grants exactly the templates' permissions.
            templated = {row[0] for row in conn.execute("SELECT DISTINCT role_id FROM rbac_role_templates "
                                                        f"WHERE role_id IN ({marks})", [r["id"] for r in roles]).fetchall()}
            granted = {p[0] for p in permissions}
            for r in roles:
                if r["id"] not in templated:
                    granted |= RBAC_TIER_PERMISSIONS[r["tier"]]
            return tier, frozenset(granted)
    tier = _env_tier(email)
    return (tier, RBAC_TIER_PERMISSIONS[tier]) if tier else (None, frozenset())


RBAC_EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
RBAC_NAME_MAX = 100


def _rbac_email(value):
    email = (value or "").strip().lower()
    if not RBAC_EMAIL_RE.fullmatch(email):
        raise ValueError("Enter a valid email address, such as ana@example.com.")
    return email


def _rbac_event(conn, actor, action, target_type, target_id):
    """One audit row in the caller's transaction: ids and emails only, never free text."""
    conn.execute("INSERT INTO rbac_events (actor, action, target_type, target_id) VALUES (?, ?, ?, ?)",
                 (actor, action, target_type, str(target_id)))


def rbac_events(limit=200):
    """The newest audit rows first: [{"id", "actor", "action", "target_type", "target_id", "created_at"}]."""
    with connect() as conn:
        rows = conn.execute("SELECT id, actor, action, target_type, target_id, created_at FROM rbac_events "
                            "ORDER BY id DESC LIMIT ?", (max(1, min(int(limit), 1000)),)).fetchall()
    return [dict(r) for r in rows]


def rbac_users():
    """Every staff user, by email: [{"email", "display_name", "status", "created_by", "created_at", "role_ids"}]."""
    with connect() as conn:
        users = [dict(r) for r in conn.execute(
            "SELECT email, display_name, status, created_by, created_at FROM staff_users ORDER BY email").fetchall()]
        granted = conn.execute("SELECT email, role_id FROM rbac_user_roles ORDER BY role_id").fetchall()
    for user in users:
        user["role_ids"] = [g["role_id"] for g in granted if g["email"] == user["email"]]
    return users


def rbac_create_user(actor, email, display_name=""):
    """Add a staff user (no roles yet, so they cannot sign in until given one). Returns the lowercased email. ValueError
    with a message the page shows (also for a STAFF_ADMINS email, which is managed in the environment)."""
    actor, email = _rbac_email(actor), _rbac_email(email)
    display_name = (display_name or "").strip()
    if len(display_name) > RBAC_NAME_MAX:
        raise ValueError(f"A name is at most {RBAC_NAME_MAX} characters.")
    _rbac_not_env_admin(email)
    try:
        with connect(write=True) as conn:
            conn.execute("INSERT INTO staff_users (email, display_name, created_by) VALUES (?, ?, ?)",
                         (email, display_name, actor))
            _rbac_event(conn, actor, "create", "user", email)
    except IntegrityError as exc:
        raise ValueError(f"{email} is already a staff user.") from exc
    return email


def _rbac_not_env_admin(email):
    if email in config.STAFF_ADMINS:
        raise ValueError(f"{email} is an administrator set in the environment (STAFF_ADMINS): it is managed there.")


def _rbac_admin_count(conn):
    """Active staff users who are administrators through an active admin-tier role, direct or through an active group."""
    return conn.execute(
        "SELECT COUNT(*) FROM staff_users u WHERE u.status = 'active' AND EXISTS (SELECT 1 FROM rbac_roles r "
        "WHERE r.tier = 'admin' AND r.archived_at IS NULL AND (r.id IN (SELECT role_id FROM rbac_user_roles "
        "WHERE email = u.email) OR r.id IN (SELECT gr.role_id FROM rbac_group_roles gr "
        "JOIN rbac_groups g ON g.id = gr.group_id AND g.archived_at IS NULL "
        "JOIN rbac_group_members m ON m.group_id = g.id WHERE m.email = u.email)))").fetchone()[0]


def _rbac_keep_an_admin(conn, before):
    """Call after a change inside its transaction: refuse (rolling it back) when it removed the last administrator."""
    if before and not _rbac_admin_count(conn):
        raise ValueError("Keep at least one administrator: this change would remove the last one.")


# Names must be unique ignoring case (and Greek final sigma), on both backends: checked here, not by LOWER() in SQL.
_RBAC_NAMES = {"role": "SELECT id, name FROM rbac_roles", "template": "SELECT id, name FROM rbac_templates",
               "group": "SELECT id, name FROM rbac_groups"}


def _rbac_name(conn, kind, value, own_id=None):
    """The trimmed name, or ValueError when it is empty, too long or another {kind}'s name ignoring case."""
    name = (value or "").strip()
    if not 1 <= len(name) <= RBAC_NAME_MAX:
        raise ValueError(f"Give the {kind} a name of 1 to {RBAC_NAME_MAX} characters.")
    key = _category_key(name)
    if any(row["id"] != own_id and _category_key(row["name"]) == key for row in conn.execute(_RBAC_NAMES[kind])):
        raise ValueError(f"A {kind} named {name} already exists.")
    return name


def _rbac_tier(value):
    if value not in RBAC_TIER_ORDER:
        raise ValueError("Pick a tier: admin, editor, viewer or translator.")
    return value


def rbac_roles(include_archived=True):
    """Roles by name: [{"id", "name", "tier", "created_by", "created_at", "archived_at", "template_ids"}]."""
    with connect() as conn:
        roles = [dict(r) for r in conn.execute(
            "SELECT id, name, tier, created_by, created_at, archived_at FROM rbac_roles "
            "WHERE archived_at IS NULL OR ? ORDER BY name, id", (bool(include_archived),)).fetchall()]
        linked = conn.execute("SELECT role_id, template_id FROM rbac_role_templates ORDER BY template_id").fetchall()
    for role in roles:
        role["template_ids"] = [link["template_id"] for link in linked if link["role_id"] == role["id"]]
    return roles


def rbac_create_role(actor, name, tier):
    """A role: a tier (the legacy staff role it counts as for every existing page) plus, later, ACL templates. Returns
    the id. ValueError with a message the page shows."""
    actor, tier = _rbac_email(actor), _rbac_tier(tier)
    with connect(write=True) as conn:
        name = _rbac_name(conn, "role", name)
        role_id = conn.insert_returning_id("INSERT INTO rbac_roles (name, tier, created_by) VALUES (?, ?, ?)",
                                           (name, tier, actor))
        _rbac_event(conn, actor, "create", "role", role_id)
    return role_id


def rbac_update_role(actor, role_id, name=None, tier=None, archived=None):
    """Rename, change the tier, archive (archived=True) or restore (False). Roles are never deleted. One audit row per
    kind of change: update (name or tier), then archive or restore."""
    actor = _rbac_email(actor)
    if tier is not None:
        _rbac_tier(tier)
    with connect(write=True) as conn:
        row = conn.execute("SELECT name, tier, archived_at FROM rbac_roles WHERE id = ?", (role_id,)).fetchone()
        if row is None:
            raise ValueError("No such role.")
        before = _rbac_admin_count(conn)
        new_name = _rbac_name(conn, "role", name, own_id=role_id) if name is not None else row["name"]
        new_tier = tier or row["tier"]
        if (new_name, new_tier) != (row["name"], row["tier"]):
            conn.execute("UPDATE rbac_roles SET name = ?, tier = ? WHERE id = ?", (new_name, new_tier, role_id))
            _rbac_event(conn, actor, "update", "role", role_id)
        if archived is not None and bool(archived) != (row["archived_at"] is not None):
            conn.execute("UPDATE rbac_roles SET archived_at = ? WHERE id = ?", (_utcnow() if archived else None, role_id))
            _rbac_event(conn, actor, "archive" if archived else "restore", "role", role_id)
        _rbac_keep_an_admin(conn, before)


def _rbac_permissions(values):
    unknown = sorted(set(values or ()) - RBAC_PERMISSIONS)
    if unknown:
        raise ValueError(f"Unknown permission: {', '.join(unknown)}. Use resource:action, for example inbox:read.")
    return sorted(set(values or ()))


def rbac_templates(include_archived=True):
    """ACL templates by name: [{"id", "name", "created_by", "created_at", "archived_at", "permissions"}]."""
    with connect() as conn:
        templates = [dict(r) for r in conn.execute(
            "SELECT id, name, created_by, created_at, archived_at FROM rbac_templates "
            "WHERE archived_at IS NULL OR ? ORDER BY name, id", (bool(include_archived),)).fetchall()]
        granted = conn.execute("SELECT template_id, permission FROM rbac_template_perms ORDER BY permission").fetchall()
    for template in templates:
        template["permissions"] = [g["permission"] for g in granted if g["template_id"] == template["id"]]
    return templates


def rbac_create_template(actor, name, permissions):
    """An ACL template: a named, reusable set of 'resource:action' permissions from RBAC_PERMISSIONS. Returns the id."""
    actor, permissions = _rbac_email(actor), _rbac_permissions(permissions)
    with connect(write=True) as conn:
        name = _rbac_name(conn, "template", name)
        template_id = conn.insert_returning_id("INSERT INTO rbac_templates (name, created_by) VALUES (?, ?)", (name, actor))
        for permission in permissions:
            conn.execute("INSERT INTO rbac_template_perms (template_id, permission) VALUES (?, ?)",
                         (template_id, permission))
        _rbac_event(conn, actor, "create", "template", template_id)
    return template_id


def rbac_set_template_permissions(actor, template_id, permissions):
    """Replace the template's permissions (every role using it changes with it)."""
    actor, permissions = _rbac_email(actor), _rbac_permissions(permissions)
    with connect(write=True) as conn:
        if conn.execute("SELECT 1 FROM rbac_templates WHERE id = ?", (template_id,)).fetchone() is None:
            raise ValueError("No such template.")
        conn.execute("DELETE FROM rbac_template_perms WHERE template_id = ?", (template_id,))
        for permission in permissions:
            conn.execute("INSERT INTO rbac_template_perms (template_id, permission) VALUES (?, ?)",
                         (template_id, permission))
        _rbac_event(conn, actor, "set_permissions", "template", template_id)


def rbac_update_template(actor, template_id, name=None, archived=None):
    """Rename, archive (archived=True) or restore (False) a template; never deleted. Audit rows: update, archive/restore."""
    actor = _rbac_email(actor)
    with connect(write=True) as conn:
        row = conn.execute("SELECT name, archived_at FROM rbac_templates WHERE id = ?", (template_id,)).fetchone()
        if row is None:
            raise ValueError("No such template.")
        new_name = _rbac_name(conn, "template", name, own_id=template_id) if name is not None else row["name"]
        if new_name != row["name"]:
            conn.execute("UPDATE rbac_templates SET name = ? WHERE id = ?", (new_name, template_id))
            _rbac_event(conn, actor, "update", "template", template_id)
        if archived is not None and bool(archived) != (row["archived_at"] is not None):
            conn.execute("UPDATE rbac_templates SET archived_at = ? WHERE id = ?",
                         (_utcnow() if archived else None, template_id))
            _rbac_event(conn, actor, "archive" if archived else "restore", "template", template_id)


def rbac_update_user(actor, email, display_name=None, status=None):
    """Rename a user and/or disable or re-enable them (users are never deleted). One audit row per change, the name
    first. ValueError for an unknown user or status, or a STAFF_ADMINS email."""
    actor, email = _rbac_email(actor), _rbac_email(email)
    if status not in (None, "active", "disabled"):
        raise ValueError("A user's status is active or disabled.")
    if display_name is not None and len(display_name.strip()) > RBAC_NAME_MAX:
        raise ValueError(f"A name is at most {RBAC_NAME_MAX} characters.")
    _rbac_not_env_admin(email)
    with connect(write=True) as conn:
        row = conn.execute("SELECT display_name, status FROM staff_users WHERE email = ?", (email,)).fetchone()
        if row is None:
            raise ValueError(f"No such user: {email}.")
        before = _rbac_admin_count(conn)
        if display_name is not None and display_name.strip() != row["display_name"]:
            conn.execute("UPDATE staff_users SET display_name = ? WHERE email = ?", (display_name.strip(), email))
            _rbac_event(conn, actor, "update", "user", email)
        if status is not None and status != row["status"]:
            conn.execute("UPDATE staff_users SET status = ? WHERE email = ?", (status, email))
            _rbac_event(conn, actor, "disable" if status == "disabled" else "enable", "user", email)
        _rbac_keep_an_admin(conn, before)


def rbac_groups(include_archived=True):
    """Groups by name: [{"id", "name", "created_by", "created_at", "archived_at", "member_emails", "role_ids"}]."""
    with connect() as conn:
        groups = [dict(r) for r in conn.execute(
            "SELECT id, name, created_by, created_at, archived_at FROM rbac_groups "
            "WHERE archived_at IS NULL OR ? ORDER BY name, id", (bool(include_archived),)).fetchall()]
        members = conn.execute("SELECT group_id, email FROM rbac_group_members ORDER BY email").fetchall()
        roles = conn.execute("SELECT group_id, role_id FROM rbac_group_roles ORDER BY role_id").fetchall()
    for group in groups:
        group["member_emails"] = [m["email"] for m in members if m["group_id"] == group["id"]]
        group["role_ids"] = [r["role_id"] for r in roles if r["group_id"] == group["id"]]
    return groups


def rbac_create_group(actor, name):
    """A group of staff users; roles given to the group reach every member. Returns the id."""
    actor = _rbac_email(actor)
    with connect(write=True) as conn:
        name = _rbac_name(conn, "group", name)
        group_id = conn.insert_returning_id("INSERT INTO rbac_groups (name, created_by) VALUES (?, ?)", (name, actor))
        _rbac_event(conn, actor, "create", "group", group_id)
    return group_id


def rbac_update_group(actor, group_id, name=None, archived=None):
    """Rename, archive (archived=True) or restore (False) a group; never deleted. An archived group grants nothing."""
    actor = _rbac_email(actor)
    with connect(write=True) as conn:
        row = conn.execute("SELECT name, archived_at FROM rbac_groups WHERE id = ?", (group_id,)).fetchone()
        if row is None:
            raise ValueError("No such group.")
        before = _rbac_admin_count(conn)
        new_name = _rbac_name(conn, "group", name, own_id=group_id) if name is not None else row["name"]
        if new_name != row["name"]:
            conn.execute("UPDATE rbac_groups SET name = ? WHERE id = ?", (new_name, group_id))
            _rbac_event(conn, actor, "update", "group", group_id)
        if archived is not None and bool(archived) != (row["archived_at"] is not None):
            conn.execute("UPDATE rbac_groups SET archived_at = ? WHERE id = ?", (_utcnow() if archived else None, group_id))
            _rbac_event(conn, actor, "archive" if archived else "restore", "group", group_id)
        _rbac_keep_an_admin(conn, before)


def _rbac_ids(conn, query, values, what):
    """The distinct ids, each of which must be a row of `query` (an id list of live rows); else ValueError."""
    ids = sorted({int(v) for v in values or ()})
    live = {r[0] for r in conn.execute(query).fetchall()}
    if not set(ids) <= live:
        raise ValueError(f"Pick {what} that exist and are not archived.")
    return ids


def _rbac_replace(conn, delete, insert, key, values):
    conn.execute(delete, (key,))
    for value in values:
        conn.execute(insert, (key, value))


def rbac_set_user_roles(actor, email, role_ids):
    """Replace a user's roles. ValueError for your own roles, a STAFF_ADMINS email, an
    unknown user or an unknown or archived role, or when it would remove the last administrator."""
    actor, email = _rbac_email(actor), _rbac_email(email)
    if actor == email:
        raise ValueError("You cannot change your own roles: ask another administrator.")
    _rbac_not_env_admin(email)
    with connect(write=True) as conn:
        if conn.execute("SELECT 1 FROM staff_users WHERE email = ?", (email,)).fetchone() is None:
            raise ValueError(f"No such user: {email}.")
        before = _rbac_admin_count(conn)
        ids = _rbac_ids(conn, "SELECT id FROM rbac_roles WHERE archived_at IS NULL", role_ids, "roles")
        _rbac_replace(conn, "DELETE FROM rbac_user_roles WHERE email = ?",
                      "INSERT INTO rbac_user_roles (email, role_id) VALUES (?, ?)", email, ids)
        _rbac_event(conn, actor, "set_roles", "user", email)
        _rbac_keep_an_admin(conn, before)


def rbac_set_group_members(actor, group_id, emails):
    """Replace a group's members (all must be staff users). ValueError when it adds or removes you."""
    actor = _rbac_email(actor)
    wanted = sorted({_rbac_email(e) for e in emails or ()})
    with connect(write=True) as conn:
        if conn.execute("SELECT 1 FROM rbac_groups WHERE id = ?", (group_id,)).fetchone() is None:
            raise ValueError("No such group.")
        known = {r[0] for r in conn.execute("SELECT email FROM staff_users").fetchall()}
        if not set(wanted) <= known:
            raise ValueError("Every member must be a staff user: add the user first.")
        current = {r[0] for r in conn.execute("SELECT email FROM rbac_group_members WHERE group_id = ?",
                                              (group_id,)).fetchall()}
        if actor in current ^ set(wanted):
            raise ValueError("You cannot change your own group membership: ask another administrator.")
        before = _rbac_admin_count(conn)
        _rbac_replace(conn, "DELETE FROM rbac_group_members WHERE group_id = ?",
                      "INSERT INTO rbac_group_members (group_id, email) VALUES (?, ?)", group_id, wanted)
        _rbac_event(conn, actor, "set_members", "group", group_id)
        _rbac_keep_an_admin(conn, before)


def rbac_set_group_roles(actor, group_id, role_ids):
    """Replace the roles a group grants its members. ValueError when you are a member (it changes your own access)."""
    actor = _rbac_email(actor)
    with connect(write=True) as conn:
        if conn.execute("SELECT 1 FROM rbac_groups WHERE id = ?", (group_id,)).fetchone() is None:
            raise ValueError("No such group.")
        if conn.execute("SELECT 1 FROM rbac_group_members WHERE group_id = ? AND email = ?", (group_id, actor)).fetchone():
            raise ValueError("You cannot change your own access: you are a member of this group.")
        before = _rbac_admin_count(conn)
        ids = _rbac_ids(conn, "SELECT id FROM rbac_roles WHERE archived_at IS NULL", role_ids, "roles")
        _rbac_replace(conn, "DELETE FROM rbac_group_roles WHERE group_id = ?",
                      "INSERT INTO rbac_group_roles (group_id, role_id) VALUES (?, ?)", group_id, ids)
        _rbac_event(conn, actor, "set_roles", "group", group_id)
        _rbac_keep_an_admin(conn, before)


RBAC_TIER_NAMES = {"admin": "Administrator", "editor": "Editor", "viewer": "Viewer", "translator": "Translator"}


def rbac_seed_from_env(actor):
    """One-time cutover: turn the STAFF_EDITORS / VIEWERS / TRANSLATORS lists into staff users with one built-in role and
    ACL template per tier, so nobody loses access when the first user row switches sign-in to the database. STAFF_ADMINS
    are skipped (managed in the environment, always administrators). Returns the counts. ValueError when staff users
    already exist or the lists hold nobody to import."""
    actor = _rbac_email(actor)
    emails = sorted((config.STAFF_EDITORS | config.STAFF_VIEWERS | config.STAFF_TRANSLATORS
                     | config.STAFF_TRANSLATION_ADMINS) - config.STAFF_ADMINS)
    with connect(write=True) as conn:
        if conn.execute("SELECT 1 FROM staff_users LIMIT 1").fetchone() is not None:
            raise ValueError("Staff users already exist: the import only runs on an empty list.")
        if not emails:
            raise ValueError("Nothing to import: STAFF_EDITORS, STAFF_VIEWERS and STAFF_TRANSLATORS are empty.")
        role_ids = {}
        for tier in RBAC_TIER_ORDER:
            name = RBAC_TIER_NAMES[tier]
            _rbac_name(conn, "role", name)
            _rbac_name(conn, "template", name)
            template_id = conn.insert_returning_id("INSERT INTO rbac_templates (name, created_by) VALUES (?, ?)", (name, actor))
            for permission in sorted(RBAC_TIER_PERMISSIONS[tier]):
                conn.execute("INSERT INTO rbac_template_perms (template_id, permission) VALUES (?, ?)",
                             (template_id, permission))
            role_ids[tier] = conn.insert_returning_id("INSERT INTO rbac_roles (name, tier, created_by) VALUES (?, ?, ?)",
                                                      (name, tier, actor))
            conn.execute("INSERT INTO rbac_role_templates (role_id, template_id) VALUES (?, ?)", (role_ids[tier], template_id))
        for email in emails:
            conn.execute("INSERT INTO staff_users (email, created_by) VALUES (?, ?)", (email, actor))
            conn.execute("INSERT INTO rbac_user_roles (email, role_id) VALUES (?, ?)", (email, role_ids[_env_tier(email)]))
        _rbac_event(conn, actor, "seed", "env", "staff")
    return {"users": len(emails), "roles": len(role_ids), "templates": len(role_ids)}


def rbac_set_role_templates(actor, role_id, template_ids):
    """Replace the ACL templates a role grants (archived templates cannot be added)."""
    actor = _rbac_email(actor)
    with connect(write=True) as conn:
        if conn.execute("SELECT 1 FROM rbac_roles WHERE id = ?", (role_id,)).fetchone() is None:
            raise ValueError("No such role.")
        ids = _rbac_ids(conn, "SELECT id FROM rbac_templates WHERE archived_at IS NULL", template_ids, "templates")
        _rbac_replace(conn, "DELETE FROM rbac_role_templates WHERE role_id = ?",
                      "INSERT INTO rbac_role_templates (role_id, template_id) VALUES (?, ?)", role_id, ids)
        _rbac_event(conn, actor, "set_templates", "role", role_id)


# --- O3 budgets and rate limits (limits.py) -------------------------------------------------

def spend_between(start, end):
    """USD logged in usage_log with start <= created_at < end ('YYYY-MM-DD' or 'YYYY-MM-DD HH:MM:SS', UTC)."""
    with connect() as conn:
        return conn.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM usage_log WHERE created_at >= ? AND created_at < ?",
                            (start, end)).fetchone()[0] or 0  # Postgres sums to 0.0; the contract says 0


def conversation_spend(conversation_id):
    """USD logged against one conversation (every attempt: screen, replies, retries, failed attempts)."""
    with connect() as conn:
        return conn.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM usage_log WHERE conversation_id = ?",
                            (conversation_id,)).fetchone()[0] or 0


# --- V1 evals ------------------------------------------------------------------------------

def record_eval_run(run):
    """run: a dict with EVAL_RUN_FIELDS; answer_models and blocked are lists (stored as JSON)."""
    values = [json.dumps(run[f]) if f in ("answer_models", "blocked") else run[f] for f in EVAL_RUN_FIELDS]
    lesson_ids = run.get("lesson_ids")  # V3: the seed's lesson ids; None for callers from before V3
    values.append(None if lesson_ids is None else json.dumps(list(lesson_ids)))
    with connect(write=True) as conn:
        return conn.insert_returning_id(
            "INSERT INTO eval_runs (prompt_hash, code_hash, answer_models, judge_model, judge_hash, lesson_count, "
            "renderer_version, price_version, case_count, passed, failed, unknown, cached, blocked, cost_usd, "
            "lesson_ids) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", values)


def list_eval_runs():
    with connect() as conn:
        rows = conn.execute("SELECT * FROM eval_runs ORDER BY id DESC").fetchall()
    return [dict(r) | {"answer_models": json.loads(r["answer_models"]), "blocked": json.loads(r["blocked"]),
                       "lesson_ids": None if r["lesson_ids"] is None else json.loads(r["lesson_ids"])}
            for r in rows]


def get_eval_result(cache_key):
    with connect() as conn:
        row = conn.execute("SELECT result FROM eval_cache WHERE cache_key = ?", (cache_key,)).fetchone()
    return json.loads(row["result"]) if row else None


def put_eval_result(cache_key, result):
    with connect(write=True) as conn:
        conn.execute("INSERT INTO eval_cache (cache_key, result) VALUES (?, ?) "
                     "ON CONFLICT(cache_key) DO UPDATE SET result = excluded.result",
                     (cache_key, json.dumps(result, ensure_ascii=False)))


def record_budget_alert(period, level, spend_usd, cap_usd):
    """True the first time this (period, level) is crossed; False if it was already recorded."""
    with connect(write=True) as conn:
        # ON CONFLICT ignores only the duplicate; a bad level still fails its CHECK (OR IGNORE would hide it).
        return conn.execute("INSERT INTO budget_alerts (period, level, spend_usd, cap_usd) VALUES (?, ?, ?, ?) "
                            "ON CONFLICT(period, level) DO NOTHING", (period, level, spend_usd, cap_usd)).rowcount == 1


def list_budget_alerts(limit=20):
    with connect() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM budget_alerts ORDER BY id DESC LIMIT ?", (limit,))]


ERROR_SEVERITIES = ("critical", "functional")
ERROR_SOURCES = ("chat", "api", "model", "tool", "mail", "data")


def record_error(severity, source, code, error_class=None, conversation_id=None, request_id=None):
    """One critical or functional failure (errorlog.py). Only a fixed code and class names: never text. Returns the id."""
    with connect(write=True) as conn:
        return conn.execute(
            "INSERT INTO error_events (severity, source, code, error_class, conversation_id, request_id) "
            "VALUES (?, ?, ?, ?, ?, ?) RETURNING id",
            (severity, source, str(code)[:60], error_class and str(error_class)[:80], conversation_id,
             request_id and str(request_id)[:64])).fetchone()[0]


def list_errors(start, end, severity=None, source=None, status=None, limit=500):
    """Errors created in [start, end] (dates), newest first. status: 'open', 'acknowledged' or None (both)."""
    where, params = ["e.created_at >= ?", "e.created_at < ?"], [start, _next_day(end)]
    for column, value in (("e.severity", severity), ("e.source", source)):
        if value:
            where.append(f"{column} = ?")
            params.append(value)
    if status in ("open", "acknowledged"):
        where.append("a.id IS NULL" if status == "open" else "a.id IS NOT NULL")
    with connect() as conn:
        rows = conn.execute(
            "SELECT e.id, e.created_at, e.severity, e.source, e.code, e.error_class, e.conversation_id, e.request_id, "
            "a.actor AS acknowledged_by, a.note AS ack_note, a.created_at AS acknowledged_at "
            "FROM error_events e LEFT JOIN error_acks a ON a.error_id = e.id "
            f"WHERE {' AND '.join(where)} ORDER BY e.id DESC LIMIT ?", (*params, int(limit))).fetchall()
    return [dict(r) for r in rows]


def acknowledge_error(error_id, actor, note=""):
    """True the first time; False if it was already acknowledged. ValueError for an unknown error."""
    with connect(write=True) as conn:
        if conn.execute("SELECT 1 FROM error_events WHERE id = ?", (error_id,)).fetchone() is None:
            raise ValueError("unknown error")
        return conn.execute("INSERT INTO error_acks (error_id, actor, note) VALUES (?, ?, ?) "
                            "ON CONFLICT(error_id) DO NOTHING", (error_id, str(actor)[:200], str(note or "")[:500])
                            ).rowcount == 1


def take_token(key, capacity, per_second, now=None):
    """Token bucket: refill since the last call (at most `capacity`), then take one. Returns True if a token was
    taken. One IMMEDIATE transaction, so concurrent Streamlit threads cannot both take the last token."""
    now = time.time() if now is None else now
    with connect(write=True) as conn:
        # DESIGN 7 row 13: a new bucket starts full (elapsed 0, the old `row is None` result), then the row is locked,
        # so two threads cannot both read the same tokens and lose an update.
        conn.execute("INSERT INTO rate_buckets (key, tokens, updated_at) VALUES (?, ?, ?) ON CONFLICT(key) DO NOTHING",
                     (key, capacity, now))
        row = conn.execute(dbcore.pick(conn, sqlite="SELECT tokens, updated_at FROM rate_buckets WHERE key = ?",
                                       postgres="SELECT tokens, updated_at FROM rate_buckets WHERE key = ? FOR UPDATE"),
                           (key,)).fetchone()
        tokens = min(capacity, row["tokens"] + max(0.0, now - row["updated_at"]) * per_second)
        allowed = tokens >= 1
        conn.execute("UPDATE rate_buckets SET tokens = ?, updated_at = ? WHERE key = ?",
                     (tokens - 1 if allowed else tokens, now, key))
    return allowed


def reset_bucket(key):
    """Forget a rate bucket: the next take_token starts from a full one (a successful sign-in clears its failures)."""
    with connect(write=True) as conn:
        conn.execute("DELETE FROM rate_buckets WHERE key = ?", (key,))


def thinking_billing_stats(start, end):
    """O3 (e): per model, reply rows with and without thinking blocks, and the mean of output_tokens minus the
    estimated visible output. A clearly positive gap on rows with thinking means thinking is billed as output."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT model, (thinking_blocks > 0) AS with_thinking, COUNT(*) AS calls, "
            "AVG(output_tokens) AS avg_output, AVG(visible_output_est) AS avg_visible_est, "
            "AVG(output_tokens - visible_output_est) AS avg_gap, AVG(thinking_tokens) AS avg_thinking_reported "
            "FROM usage_log WHERE purpose = 'reply' AND status = 'ok' AND visible_output_est IS NOT NULL "
            "AND created_at >= ? AND created_at < ? GROUP BY 1, 2 ORDER BY 1, 2 NULLS FIRST",
            (start, _next_day(end))).fetchall()
    return [dict(r) for r in rows]


# --- V2 weekly review and KPIs: pages/review.py, kpi.py ---------------------------------------------------

REVIEW_FIELDS = ("conversation_id", "week", "sample_reason", "reviewer", "tag", "severity", "disposition", "intent",
                 "linked_case_id", "linked_lesson_id", "linked_revision_id", "supersedes")
NEEDS_DISPOSITION = "A reviewed failure needs a disposition and a severity."


def _check_review(v):
    if v["tag"] not in config.REVIEW_TAGS or v["sample_reason"] not in config.SAMPLE_REASONS:
        raise ValueError("Unknown tag or sample reason.")
    if not v["reviewer"] or not v["week"] or v["conversation_id"] is None:
        raise ValueError("A review needs a reviewer, a week and a conversation.")
    if v["tag"] in config.FAILURE_TAGS and (v["disposition"] is None or v["severity"] is None):
        raise ValueError(NEEDS_DISPOSITION)
    if v["disposition"] is not None and v["disposition"] not in config.DISPOSITIONS:
        raise ValueError("Unknown disposition.")
    if v["severity"] is not None and v["severity"] not in config.SEVERITIES:
        raise ValueError("Unknown severity.")
    if v["intent"] is not None and v["intent"] not in config.REVIEW_INTENTS:
        raise ValueError("Unknown intent.")


def add_review(row):
    """Append one finding. With `supersedes`, it replaces a current finding on the same conversation (the old row
    stays in the history). Raises ValueError for a failure without a disposition (the table CHECK agrees)."""
    v = {k: row.get(k) for k in REVIEW_FIELDS}
    _check_review(v)
    with connect(write=True) as conn:
        if v["supersedes"] is not None:
            old = conn.execute("SELECT conversation_id FROM reviews WHERE id = ?", (v["supersedes"],)).fetchone()
            if old is None or old["conversation_id"] != v["conversation_id"]:
                raise ValueError("The superseded review is not on this conversation.")
            if conn.execute("SELECT 1 FROM reviews WHERE supersedes = ?", (v["supersedes"],)).fetchone():
                raise ValueError("That review was already corrected.")
        try:
            with conn.savepoint():
                return conn.insert_returning_id(
                    "INSERT INTO reviews (conversation_id, week, sample_reason, reviewer, tag, severity, disposition, "
                    "intent, linked_case_id, linked_lesson_id, linked_revision_id, supersedes) VALUES "
                    "(:conversation_id, :week, :sample_reason, :reviewer, :tag, :severity, :disposition, :intent, "
                    ":linked_case_id, :linked_lesson_id, :linked_revision_id, :supersedes)", v,
                )
        except IntegrityError as exc:  # DESIGN 7 row 19: a correction that raced another one (Postgres unique index)
            if exc.constraint == "idx_reviews_supersedes":
                raise ValueError("That review was already corrected.") from exc
            raise


def current_reviews(conversation_ids=None):
    """Findings no later row corrects, oldest first; only for these conversations when ids are given."""
    with connect() as conn:
        if conversation_ids is None:
            rows = conn.execute("SELECT r.* FROM reviews r WHERE NOT EXISTS "
                                "(SELECT 1 FROM reviews s WHERE s.supersedes = r.id) ORDER BY r.id").fetchall()
        else:
            rows = conn.execute(dbcore.pick(
                conn,
                sqlite="SELECT r.* FROM reviews r WHERE NOT EXISTS (SELECT 1 FROM reviews s WHERE s.supersedes = r.id) "
                       "AND r.conversation_id IN (SELECT value FROM json_each(?)) ORDER BY r.id",
                postgres="SELECT r.* FROM reviews r WHERE NOT EXISTS (SELECT 1 FROM reviews s WHERE s.supersedes = r.id) "
                         "AND r.conversation_id = ANY(?) ORDER BY r.id"),
                (dbcore.in_list(conn, conversation_ids),)).fetchall()
    return [dict(r) for r in rows]


def review_history(conversation_id):
    """Every finding on one conversation, corrected ones included, with `current` set."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT r.*, NOT EXISTS (SELECT 1 FROM reviews s WHERE s.supersedes = r.id) AS current "
            "FROM reviews r WHERE r.conversation_id = ? ORDER BY r.id",
            (conversation_id,)).fetchall()
    return [dict(r) | {"current": bool(r["current"])} for r in rows]


# --- A07 judge scores (evals/score_conversations.py) -----------------------------------------

def unscored_closed_conversations(rubric_hash):
    """Ended, not customer-deleted conversations with no score under this rubric, oldest first."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT c.id, c.language FROM conversations c WHERE c.ended_at IS NOT NULL AND c.deleted_at IS NULL "
            "AND NOT EXISTS (SELECT 1 FROM conversation_scores s WHERE s.conversation_id = c.id "
            "AND s.rubric_hash = ?) ORDER BY c.id", (rubric_hash,)).fetchall()
    return [dict(r) for r in rows]


def add_score(conversation_id, verdict, judge_model, rubric_hash, cost_usd):
    with connect(write=True) as conn:
        return conn.insert_returning_id(
            "INSERT INTO conversation_scores (conversation_id, verdict, judge_model, rubric_hash, cost_usd) "
            "VALUES (?, ?, ?, ?, ?)", (conversation_id, verdict, judge_model, rubric_hash, cost_usd))


def score_spend_since(start):
    """USD the judge spent on scores created at or after `start` ('YYYY-MM-DD', UTC)."""
    with connect() as conn:
        return conn.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM conversation_scores WHERE created_at >= ?",
                            (start,)).fetchone()[0] or 0


def latest_scores():
    """The newest score per conversation (any rubric), oldest conversation first."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT s.conversation_id, s.verdict, s.judge_model, s.rubric_hash, s.created_at FROM conversation_scores s "
            "WHERE s.conversation_id IS NOT NULL AND s.id = (SELECT MAX(t.id) FROM conversation_scores t "
            "WHERE t.conversation_id = s.conversation_id) ORDER BY s.conversation_id").fetchall()
    return [dict(r) for r in rows]


def conversation_facts(start, end):
    """One row of counts per conversation created in [start, end) with at least one customer message
    (customer-deleted chats included; the caller decides). Counts and ids only, no text."""
    with connect() as conn:
        rows = conn.execute(dbcore.pick(
            conn,
            sqlite="SELECT c.id, c.language, c.created_at, c.outcome, c.handoff_reason, c.deleted_at, "
                   "(SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id AND m.role = 'user' "
                   " AND json_type(m.content_json) = 'text') AS user_turns, "
                   "(SELECT MAX(m.created_at) FROM messages m WHERE m.conversation_id = c.id) AS last_message_at, "
                   "(SELECT r.value FROM ratings r WHERE r.conversation_id = c.id) AS rating, "
                   "(SELECT COUNT(*) FROM feedback f WHERE f.conversation_id = c.id) AS reply_ratings, "
                   "(SELECT COUNT(*) FROM feedback f WHERE f.conversation_id = c.id AND f.value = -1) AS reply_down, "
                   "(SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id AND m.fallback = TRUE) "
                   " AS fallback_replies, "
                   "(SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id AND m.fallback IS NOT NULL) "
                   " AS checked_replies, "
                   "(SELECT COALESCE(SUM(u.cost_usd), 0) FROM usage_log u WHERE u.conversation_id = c.id) AS cost_usd, "
                   "EXISTS (SELECT 1 FROM handoff_tickets t WHERE t.conversation_id = c.id) AS has_ticket "
                   "FROM conversations c WHERE c.created_at >= ? AND c.created_at < ? ORDER BY c.id",
            # A customer turn's content_json is a JSON string; MAX() of a timestamp needs its precision cast back.
            postgres="SELECT c.id, c.language, c.created_at, c.outcome, c.handoff_reason, c.deleted_at, "
                     "(SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id AND m.role = 'user' "
                     " AND json_typeof(m.content_json::json) = 'string') AS user_turns, "
                     "(SELECT MAX(m.created_at)::timestamptz(0) FROM messages m WHERE m.conversation_id = c.id) "
                     " AS last_message_at, "
                     "(SELECT r.value FROM ratings r WHERE r.conversation_id = c.id) AS rating, "
                     "(SELECT COUNT(*) FROM feedback f WHERE f.conversation_id = c.id) AS reply_ratings, "
                     "(SELECT COUNT(*) FROM feedback f WHERE f.conversation_id = c.id AND f.value = -1) AS reply_down, "
                     "(SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id AND m.fallback = TRUE) "
                     " AS fallback_replies, "
                     "(SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id AND m.fallback IS NOT NULL) "
                     " AS checked_replies, "
                     "(SELECT COALESCE(SUM(u.cost_usd), 0) FROM usage_log u WHERE u.conversation_id = c.id) "
                     " AS cost_usd, "
                     "EXISTS (SELECT 1 FROM handoff_tickets t WHERE t.conversation_id = c.id) AS has_ticket "
                     "FROM conversations c WHERE c.created_at >= ? AND c.created_at < ? ORDER BY c.id"),
            (start, end)).fetchall()
    return [dict(r) | {"cost_usd": r["cost_usd"] or 0} for r in rows if r["user_turns"] > 0]


def _shift(timestamp, days):
    return (datetime.fromisoformat(timestamp) - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")


def _repeats(keyed, start, days, same):
    """(repeats, base): conversations created at or after `start` that have a key, and how many of them share a
    key with another conversation created in the `days` before them. keyed: [(id, created_at, {keys})]."""
    window = [k for k in keyed if k[1] >= start and k[2]]
    repeats = 0
    for cid, created, keys in window:
        since = _shift(created, days)
        if any(oid != cid and since <= other < created and any(same(a, b) for a in keys for b in okeys)
               for oid, other, okeys in keyed):
            repeats += 1
    return repeats, len(window)


def repeat_contacts(start, end, days):
    """(repeats, base) from ticket contacts: a conversation with a ticket whose phone, plate or name matches a ticket
    of another conversation started in the `days` before it. A lower bound: chats without a ticket are not seen."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT c.id, c.created_at, t.contact_phone, t.plate, t.contact_name FROM handoff_tickets t "
            "JOIN conversations c ON c.id = t.conversation_id WHERE c.created_at >= ? AND c.created_at < ?",
            (_shift(start, days), end)).fetchall()
    keys = {}
    for r in rows:
        entry = keys.setdefault(r["id"], [r["created_at"], set()])
        entry[1].update(k for k in map(_contact_key, (r["contact_phone"], r["plate"], r["contact_name"])) if k)
    return _repeats([(cid, v[0], v[1]) for cid, v in keys.items()], start, days, _same_contact)


def repeat_contacts_by_device(start, end, days):
    """[COUNSEL] (config.REPEAT_CONTACT_USE_IP, off by default): (repeats, base) from a SHA-256 of the staff-audit
    IP and browser, computed in memory and never stored or shown."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, created_at, client_ip, user_agent FROM conversations WHERE client_ip IS NOT NULL "
            "AND created_at >= ? AND created_at < ?", (_shift(start, days), end)).fetchall()
    keyed = [(r["id"], r["created_at"],
              {hashlib.sha256(f"{r['client_ip']}\n{r['user_agent'] or ''}".encode()).hexdigest()}) for r in rows]
    return _repeats(keyed, start, days, lambda a, b: a == b)


# --- admin settings (app_settings.py) --------------------------------------------------------------------------

def settings_overrides():
    """{env name: value} for every setting overridden in the UI."""
    with connect() as conn:
        return {r["name"]: r["value"] for r in conn.execute("SELECT name, value FROM settings_values")}


def settings_version():
    """Changes whenever an override is set or removed: the last history row id (0 = never)."""
    with connect() as conn:
        return conn.execute("SELECT COALESCE(MAX(id), 0) FROM settings_revisions").fetchone()[0]


def set_setting(name, value, old_display, new_display, actor, reason):
    """value None removes the override. One history row per change, in the same transaction."""
    with connect(write=True) as conn:
        conn.lock(dbcore.K_SETTINGS)  # DESIGN 7 row 15: history ids commit in order, so settings_version sees each one
        if value is None:
            conn.execute("DELETE FROM settings_values WHERE name = ?", (name,))
        else:
            conn.execute("INSERT INTO settings_values (name, value, updated_at) VALUES (?, ?, ?) ON CONFLICT(name) "
                         "DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                         (name, value, _utcnow()))
        conn.execute("INSERT INTO settings_revisions (name, old_display, new_display, actor, reason) "
                     "VALUES (?, ?, ?, ?, ?)", (name, old_display, new_display, actor, reason))


def settings_history(limit=200):
    with connect() as conn:
        rows = conn.execute("SELECT * FROM settings_revisions ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


# --- data API support (API prompt 4; additive, docs/api/DESIGN.md 3.3 and 5) -------------------------------------

IDEMPOTENCY_STALE_MINUTES = 5  # an unfinished record older than this is an abandoned request: a retry may replace it
IDEMPOTENCY_KEEP_HOURS = 24


def idempotency_begin(scope, key, request_hash):
    """Claims (scope, key) for one request. Returns (state, status_code, response_json):
    ('new', None, None) the caller runs the write and then calls idempotency_finish; ('replay', code, json) the same request
    already finished; ('mismatch', None, None) the key was used with a different request; ('in_progress', None, None) the
    first request has not finished yet. No request body is ever stored, only its hash."""
    with connect(write=True) as conn:
        conn.execute("DELETE FROM api_idempotency WHERE scope = ? AND idem_key = ? AND status_code IS NULL "
                     "AND created_at < ?", (scope, key, _utcnow(minus=timedelta(minutes=IDEMPOTENCY_STALE_MINUTES))))
        if conn.execute("INSERT INTO api_idempotency (scope, idem_key, request_hash, created_at) VALUES (?, ?, ?, ?) "
                        "ON CONFLICT(scope, idem_key) DO NOTHING", (scope, key, request_hash, _utcnow())).rowcount == 1:
            return "new", None, None
        row = conn.execute("SELECT request_hash, status_code, response_json FROM api_idempotency "
                           "WHERE scope = ? AND idem_key = ?", (scope, key)).fetchone()
    if row is None:  # purged between the two statements: treat as a fresh claim next time
        return "in_progress", None, None
    if not hmac.compare_digest(row["request_hash"], request_hash):
        return "mismatch", None, None
    if row["status_code"] is None:
        return "in_progress", None, None
    return "replay", row["status_code"], row["response_json"]


def idempotency_finish(scope, key, status_code, response_json):
    """Stores the outcome of a claimed request (ids and counts only)."""
    with connect(write=True) as conn:
        conn.execute("UPDATE api_idempotency SET status_code = ?, response_json = ? WHERE scope = ? AND idem_key = ?",
                     (status_code, response_json, scope, key))


def idempotency_release(scope, key):
    """Forgets a claim whose write failed before anything was stored, so the client's retry runs it again."""
    with connect(write=True) as conn:
        conn.execute("DELETE FROM api_idempotency WHERE scope = ? AND idem_key = ? AND status_code IS NULL", (scope, key))


def idempotency_purge():
    """Deletes records older than 24 hours; returns how many."""
    with connect(write=True) as conn:
        return conn.execute("DELETE FROM api_idempotency WHERE created_at < ?",
                            (_utcnow(minus=timedelta(hours=IDEMPOTENCY_KEEP_HOURS)),)).rowcount


def conversation_access(conversation_id, proofs):
    """D11: True when this conversation's resume_hash or device_hash is one of `proofs` (the hashes a browser session holds).
    Compared in constant time here, in Python, over the two stored values; a missing conversation is False."""
    with connect() as conn:
        row = conn.execute("SELECT resume_hash, device_hash FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
    if row is None:
        return False
    stored = [h for h in (row["resume_hash"], row["device_hash"]) if h]
    return any([hmac.compare_digest(h.encode(), str(p).encode()) for h in stored for p in proofs])


# --- analytics (analytics.py): counts and ids only, never message text -------------------------------------------

def usage_breakdown(start, end):
    """usage_log grouped by day, provider, model, purpose, status and routing reason; [start, end) timestamps."""
    with connect() as conn:
        rows = conn.execute(dbcore.pick(
            conn,
            sqlite="SELECT date(created_at) AS day, provider, model, purpose, COALESCE(status, 'ok') AS status, "
                   "reason, escalated_from IS NOT NULL AS fallback, COUNT(*) AS calls, SUM(cost_usd) AS cost_usd "
                   "FROM usage_log WHERE created_at >= ? AND created_at < ? GROUP BY 1, 2, 3, 4, 5, 6, 7 "
                   "ORDER BY 1, 2, 3, 4, 5, 6 NULLS FIRST, 7",
            postgres="SELECT created_at::date AS day, provider, model, purpose, COALESCE(status, 'ok') AS status, "
                     "reason, escalated_from IS NOT NULL AS fallback, COUNT(*) AS calls, SUM(cost_usd) AS cost_usd "
                     "FROM usage_log WHERE created_at >= ? AND created_at < ? GROUP BY 1, 2, 3, 4, 5, 6, 7 "
                     "ORDER BY 1, 2, 3, 4, 5, 6 NULLS FIRST, 7"),
            (start, end)).fetchall()
    return [dict(r) for r in rows]


def reply_sources(start, end):
    """source_ids (JSON list or NULL = not checked) of every assistant row created in [start, end)."""
    with connect() as conn:
        rows = conn.execute("SELECT source_ids FROM messages WHERE role = 'assistant' AND source_ids IS NOT NULL "
                            "AND created_at >= ? AND created_at < ? ORDER BY id", (start, end)).fetchall()
    return [json.loads(r["source_ids"]) for r in rows]


def tool_counts(start, end):
    with connect() as conn:
        rows = conn.execute("SELECT tool, status, COUNT(*) AS calls FROM tool_audit WHERE created_at >= ? "
                            "AND created_at < ? GROUP BY 1, 2 ORDER BY 3 DESC, 1, 2", (start, end)).fetchall()
    return [dict(r) for r in rows]


# --- UI translations (i18n.py validates; pages/translations.py) --------------------------------------------------

def ui_languages(enabled_only=False):
    """[{code, label, name_en, enabled}] in the order they were added (Greek first: the default)."""
    with connect() as conn:
        rows = conn.execute(dbcore.pick(
            conn,
            sqlite="SELECT code, label, name_en, enabled FROM ui_languages WHERE enabled OR NOT ? ORDER BY rowid",
            postgres="SELECT code, label, name_en, enabled FROM ui_languages WHERE enabled OR NOT ? ORDER BY seq"),
            (bool(enabled_only),)).fetchall()
    return [dict(r) for r in rows]


def add_ui_language(code, label, name_en, actor):
    """A new language starts disabled: customers see it once an admin enables it."""
    with connect(write=True) as conn:
        # DESIGN 7 row 20: the insert itself decides, so two editors adding one code cannot both get past a check.
        if conn.execute("INSERT INTO ui_languages (code, label, name_en, created_by) VALUES (?, ?, ?, ?) "
                        "ON CONFLICT(code) DO NOTHING", (code, label, name_en, actor)).rowcount == 0:
            raise ValueError(f"The language “{code}” already exists.")


def set_ui_language_enabled(code, enabled):
    with connect(write=True) as conn:
        conn.execute("UPDATE ui_languages SET enabled = ? WHERE code = ?", (bool(enabled), code))


def ensure_ui_strings(defaults, actor="seed"):
    """defaults: {key: {lang: text}} with 'en' always present. Registers keys not in the database yet, each with
    approved revisions (English first, the others as translations of it). Existing keys are never touched."""
    with connect(write=True) as conn:
        conn.lock(dbcore.K_SEED)  # DESIGN 7 row 20: two processes starting together register each key once
        known = {r[0] for r in conn.execute("SELECT key FROM ui_strings")}
        langs = {r[0] for r in conn.execute("SELECT code FROM ui_languages")}
        for key, texts in defaults.items():
            if key in known:
                continue
            conn.execute("INSERT INTO ui_strings (key) VALUES (?)", (key,))
            source = conn.insert_returning_id("INSERT INTO ui_translations (key, lang, text, status, actor, reviewed_by, reviewed_at) "
                                  "VALUES (?, 'en', ?, 'approved', ?, ?, ?)",
                                  (key, texts["en"], actor, actor, _utcnow()))
            for lang, text in texts.items():
                if lang != "en" and lang in langs:
                    conn.execute("INSERT INTO ui_translations (key, lang, text, status, source_id, actor, reviewed_by, "
                                 "reviewed_at) VALUES (?, ?, ?, 'approved', ?, ?, ?, ?)",
                                 (key, lang, text, source, actor, actor, _utcnow()))


def ui_text(lang):
    """{key: live text}: the newest approved revision of each key in this language."""
    with connect() as conn:
        rows = conn.execute("SELECT key, text FROM ui_translations WHERE id IN (SELECT MAX(id) FROM ui_translations "
                            "WHERE lang = ? AND status = 'approved' GROUP BY key)", (lang,)).fetchall()
    return {r["key"]: r["text"] for r in rows}


def ui_translation_rows(lang):
    """One dict per key for the staff table: the live English, the newest revision in `lang` and its live text."""
    with connect() as conn:
        strings = conn.execute("SELECT key, note FROM ui_strings ORDER BY key").fetchall()
        revs = conn.execute("SELECT id, key, lang, text, status, source_id, actor FROM ui_translations "
                            "WHERE lang IN ('en', ?) ORDER BY id", (lang,)).fetchall()
    english, live, latest = {}, {}, {}
    for r in revs:  # ascending id: the last one written wins
        if r["status"] == "approved":
            (english if r["lang"] == "en" else live)[r["key"]] = r
        if r["lang"] == lang:
            latest[r["key"]] = r
    live = english if lang == "en" else live
    rows = []
    for s in strings:
        en, cur, new = english.get(s["key"]), live.get(s["key"]), latest.get(s["key"])
        rows.append({"key": s["key"], "note": s["note"], "english": en["text"] if en else "",
                     "english_id": en["id"] if en else None, "live": cur["text"] if cur else None,
                     "latest_id": new["id"] if new else None, "latest": new["text"] if new else None,
                     "status": new["status"] if new else "missing", "actor": new["actor"] if new else None,
                     "outdated": bool(lang != "en" and cur and en and (cur["source_id"] or 0) < en["id"])})
    return rows


def add_ui_translation(key, lang, text, actor, status="pending"):
    """A new revision (never an edit). source_id = the live English revision, for the 'outdated' filter."""
    with connect(write=True) as conn:
        source = conn.execute("SELECT MAX(id) FROM ui_translations WHERE key = ? AND lang = 'en' AND status = 'approved'",
                              (key,)).fetchone()[0]
        return conn.insert_returning_id("INSERT INTO ui_translations (key, lang, text, status, source_id, actor) "
                            "VALUES (?, ?, ?, ?, ?, ?)", (key, lang, text, status, source, actor))


def ui_translation(revision_id):
    with connect() as conn:
        row = conn.execute("SELECT * FROM ui_translations WHERE id = ?", (revision_id,)).fetchone()
    return dict(row) if row else None


def set_ui_translation_status(revision_id, status, actor):
    """Status change only (the triggers keep the text fixed and an approved row final)."""
    with connect(write=True) as conn:
        conn.execute("UPDATE ui_translations SET status = ?, reviewed_by = ?, reviewed_at = ? WHERE id = ?",
                     (status, actor, _utcnow(), revision_id))
