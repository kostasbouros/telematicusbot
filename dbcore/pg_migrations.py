"""PostgreSQL schema migrations and their runner (docs/postgres/DESIGN.md section 5).

PG_MIGRATIONS is append-only, like db.MIGRATIONS: never edit a shipped entry (the runner refuses a changed checksum,
and tests/test_pg_migrations.py freezes them). Every schema change after 28 appends one entry here AND one to
db.MIGRATIONS with the same number (DESIGN 5.4). Version 28 is the baseline: docs/postgres/schema.sql parts 1 to 5,
copied verbatim on 2026-12-11; from then on this file, not schema.sql, is the source of truth.

The runner holds a session advisory lock for the whole run (a transaction lock would be released by the first
commit), applies each pending migration in its own transaction and records it with its checksum.
"""
import hashlib

from dbcore.errors import OperationalError
from dbcore.keys import EVA_CLASSID, K_MIGRATE

BASELINE = """\
-- ---------------------------------------------------------------------------------------------------------------
-- Part 1. Guards, schema, shared functions
-- ---------------------------------------------------------------------------------------------------------------
DO $$
BEGIN
    -- Byte-order text comparison, like SQLite BINARY (DESIGN.md 2.8). Any other collation changes ORDER BY results.
    IF (SELECT datcollate FROM pg_database WHERE datname = current_database()) <> 'C' THEN
        RAISE EXCEPTION 'eva needs a database created with LC_COLLATE ''C'' (DESIGN.md 2.8)';
    END IF;
    IF current_setting('server_version_num')::int < 160000 THEN
        RAISE EXCEPTION 'eva needs PostgreSQL 16 or newer';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_collation WHERE collname = 'und-x-icu') THEN
        RAISE EXCEPTION 'eva needs ICU collations (und-x-icu) for the category name index (DESIGN.md 2.7)';
    END IF;
    IF (SELECT count(*) FROM pg_roles WHERE rolname IN ('eva_app', 'eva_ro')) <> 2 THEN
        RAISE EXCEPTION 'roles eva_app and eva_ro must exist (schema.sql part 0)';
    END IF;
END $$;

CREATE SCHEMA eva;
SET search_path = eva;

-- SQLite datetime('now') and strftime('%f') truncate to the second or millisecond and are evaluated per statement.
-- now() is fixed for the whole transaction, and assigning a finer value to timestamptz(0) rounds (up to 0.5 s into
-- the future), so the defaults truncate explicitly.
CREATE FUNCTION eva_now_s() RETURNS timestamptz LANGUAGE sql STABLE PARALLEL SAFE
    AS $$ SELECT date_trunc('second', statement_timestamp()) $$;
CREATE FUNCTION eva_now_ms() RETURNS timestamptz LANGUAGE sql STABLE PARALLEL SAFE
    AS $$ SELECT date_trunc('milliseconds', statement_timestamp()) $$;

-- One function for all 25 append-only triggers (DESIGN.md section 3). The message is the trigger's first argument,
-- byte for byte the SQLite RAISE(ABORT, ...) text. SQLSTATE 23E01: class 23 (integrity constraint violation), so it
-- maps to db.IntegrityError like SQLite's RAISE(ABORT); a code of its own, so tests can tell it from FK RESTRICT
-- (23001) and from unique violations (23505).
CREATE FUNCTION eva_refuse() RETURNS trigger LANGUAGE plpgsql
    AS $$ BEGIN RAISE EXCEPTION USING MESSAGE = TG_ARGV[0], ERRCODE = '23E01'; END $$;

-- ---------------------------------------------------------------------------------------------------------------
-- Part 2. Migration bookkeeping (DESIGN.md section 5)
-- ---------------------------------------------------------------------------------------------------------------
CREATE TABLE schema_migrations (
    version     integer PRIMARY KEY CHECK (version >= 28),
    name        text NOT NULL,
    checksum    text NOT NULL CHECK (checksum ~ '^[0-9a-f]{64}$'),   -- sha256 of the migration text, LF line endings
    applied_at  timestamptz(3) NOT NULL DEFAULT eva_now_ms(),
    applied_by  text NOT NULL DEFAULT current_user
);

-- ---------------------------------------------------------------------------------------------------------------
-- Part 3. Tables, in foreign-key order (28 tables, as built by SQLite init_db at user_version 28)
-- Types: identity bigint ids; timestamptz(0) where SQLite writes 'YYYY-MM-DD HH:MM:SS', timestamptz(3) where it
-- writes 'YYYY-MM-DD HH:MM:SS.fff'; boolean for the 7 flag columns; double precision for REAL; JSON as text.
-- ---------------------------------------------------------------------------------------------------------------

-- Knowledge (K1)
CREATE TABLE content_categories (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name        text NOT NULL,
    position    integer NOT NULL DEFAULT 0,
    active      boolean NOT NULL DEFAULT true,
    created_at  timestamptz(0) NOT NULL DEFAULT eva_now_s()
);
-- Replaces COLLATE NOCASE (ASCII only) with Unicode case folding, final sigma included: contract change C1.
-- lower() before replace(): ICU lowercases a word-final capital sigma to 'ς', so fold 'ς' after lowering.
-- db.py checks the same key in Python (name.lower().replace('ς', 'σ')) for the friendly message on both backends;
-- this index is the race-proof backstop.
CREATE UNIQUE INDEX content_categories_name_key
    ON content_categories (replace(lower(name COLLATE "und-x-icu"), 'ς', 'σ'));

CREATE TABLE content_items (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    category_id bigint NOT NULL REFERENCES content_categories (id) ON DELETE RESTRICT,
    title       text NOT NULL,
    position    integer NOT NULL DEFAULT 0,
    active      boolean NOT NULL DEFAULT true,
    created_at  timestamptz(0) NOT NULL DEFAULT eva_now_s(),
    language    text NOT NULL DEFAULT 'both' CHECK (language IN ('el', 'en', 'both')),
    tags        text NOT NULL DEFAULT '[]'
);

CREATE TABLE content_revisions (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    item_id     bigint NOT NULL REFERENCES content_items (id) ON DELETE RESTRICT,
    body        text NOT NULL,
    created_at  timestamptz(0) NOT NULL DEFAULT eva_now_s(),
    actor       text,
    flags       text,
    status      text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'in_review', 'approved', 'retired')),
    verified_at timestamptz(0),
    verified_by text,
    review_due  timestamptz(0),            -- contract change C2: a date-only input reads back as 'YYYY-MM-DD 00:00:00'
    expires_at  timestamptz(0),            -- C2 as well
    confidence  text NOT NULL DEFAULT 'verified' CHECK (confidence IN ('verified', 'unverified')),
    source_ref  text
);
CREATE INDEX idx_revisions_item ON content_revisions (item_id, id);

CREATE TABLE content_publications (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at  timestamptz(0) NOT NULL DEFAULT eva_now_s(),
    actor       text NOT NULL,
    reason      text NOT NULL
);

CREATE TABLE content_publication_items (
    publication_id bigint NOT NULL REFERENCES content_publications (id) ON DELETE RESTRICT,
    revision_id    bigint NOT NULL REFERENCES content_revisions (id) ON DELETE RESTRICT,
    PRIMARY KEY (publication_id, revision_id)
);

-- Conversations and what hangs off them
CREATE TABLE conversations (
    id                    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    title                 text NOT NULL DEFAULT '',
    verified_customer_id  text,
    outcome               text,
    ended_at              timestamptz(0),
    created_at            timestamptz(0) NOT NULL DEFAULT eva_now_s(),
    lesson_ids            text NOT NULL DEFAULT '[]',
    content_revision_ids  text NOT NULL DEFAULT '[]',
    language              text NOT NULL DEFAULT 'el',
    deleted_at            timestamptz(0),
    client_ip             text,
    user_agent            text,
    disclosure_shown_at   text,            -- kept as text: app.py stores an ISO string with offset, read back verbatim
    handoff_reason        text,
    publication_id        bigint REFERENCES content_publications (id),   -- NO ACTION, as in SQLite
    seed_renderer_version integer NOT NULL DEFAULT 1,
    knowledge_tokens      integer,
    resume_hash           text,
    device_hash           text
);
CREATE INDEX idx_conversations_device ON conversations (device_hash) WHERE device_hash IS NOT NULL;
CREATE UNIQUE INDEX idx_conversations_resume ON conversations (resume_hash) WHERE resume_hash IS NOT NULL;

CREATE TABLE messages (
    id                    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    conversation_id       bigint NOT NULL REFERENCES conversations (id) ON DELETE CASCADE,
    role                  text NOT NULL CHECK (role IN ('user', 'assistant')),
    content_json          text NOT NULL,   -- text, not jsonb: stored history must stay byte-identical (CLAUDE.md)
    hidden                boolean NOT NULL DEFAULT false,
    created_at            timestamptz(0) NOT NULL DEFAULT eva_now_s(),
    model                 text,
    safety_category       text,
    grounding_flags       text,
    grounding_reviewed_at timestamptz(0),
    output_flags          text,
    status                text CHECK (status IN ('partial')),
    fallback              boolean,
    source_ids            text,
    staff_actor           text
);
CREATE INDEX idx_messages_conversation ON messages (conversation_id, id);

CREATE TABLE feedback (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    message_id      bigint NOT NULL UNIQUE REFERENCES messages (id) ON DELETE CASCADE,
    conversation_id bigint NOT NULL REFERENCES conversations (id) ON DELETE CASCADE,
    question        text NOT NULL,
    reply           text NOT NULL,
    model           text,
    value           integer NOT NULL CHECK (value IN (-1, 1)),
    comment         text NOT NULL DEFAULT '',
    status          text NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'approved', 'dismissed')),
    created_at      timestamptz(0) NOT NULL DEFAULT eva_now_s()
);
-- New (Postgres only): Postgres does not index referencing columns; erasure and purge cascade by conversation_id.
CREATE INDEX idx_feedback_conversation ON feedback (conversation_id);

CREATE TABLE handoff_tickets (
    id                     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    conversation_id        bigint NOT NULL REFERENCES conversations (id) ON DELETE CASCADE,
    reason                 text NOT NULL,
    summary                text NOT NULL,
    urgency                text NOT NULL,
    created_at             timestamptz(0) NOT NULL DEFAULT eva_now_s(),
    kind                   text NOT NULL DEFAULT 'escalation',
    request_type           text,
    plate                  text,
    contact_name           text,
    contact_phone          text,
    preferred_contact_time text,
    language               text,
    payload                text,
    idempotency_key        text,
    ref                    text
);
CREATE UNIQUE INDEX idx_ticket_ref ON handoff_tickets (ref);
CREATE UNIQUE INDEX idx_ticket_idempotency ON handoff_tickets (conversation_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
-- New (Postgres only): list_tickets, open_handoffs and the cascade filter on conversation_id alone; the partial
-- idempotency index cannot serve rows without a key.
CREATE INDEX idx_tickets_conversation ON handoff_tickets (conversation_id);

CREATE TABLE ratings (
    conversation_id bigint PRIMARY KEY REFERENCES conversations (id) ON DELETE CASCADE,
    value           integer NOT NULL CHECK (value IN (-1, 1)),
    created_at      timestamptz(0) NOT NULL DEFAULT eva_now_s(),
    comment         text NOT NULL DEFAULT ''
);

CREATE TABLE usage_log (
    id                    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at            timestamptz(3) NOT NULL DEFAULT eva_now_ms(),
    conversation_id       bigint REFERENCES conversations (id) ON DELETE SET NULL,
    message_id            bigint,          -- no FK on purpose: keeps an erased message's id (as in SQLite)
    provider              text NOT NULL,
    model                 text NOT NULL,
    purpose               text NOT NULL CHECK (purpose IN ('screen', 'reply')),
    input_tokens          integer NOT NULL DEFAULT 0,   -- integer, not bigint: SUM(integer) is bigint -> Python int
    output_tokens         integer NOT NULL DEFAULT 0,
    cache_read_tokens     integer NOT NULL DEFAULT 0,
    cache_write_tokens    integer NOT NULL DEFAULT 0,
    cost_usd              double precision NOT NULL DEFAULT 0,
    estimated             boolean NOT NULL DEFAULT false,
    reason                text,
    turn_id               text,
    attempt_no            integer,
    provider_request_id   text,
    escalated_from        text,
    status                text CHECK (status IN ('ok', 'error', 'partial', 'cancelled', 'loop_guard')),
    error_class           text,
    http_status           integer,
    ttft_ms               integer,
    total_ms              integer,
    cache_write_5m_tokens integer,
    cache_write_1h_tokens integer,
    stop_reason           text,
    tool_calls_count      integer,
    price_version         text,
    variant_id            text,
    response_model        text,
    error_kind            text CHECK (error_kind IN ('retryable', 'non_retryable', 'provider_disabled')),
    retry_after_ms        integer,
    thinking_blocks       integer,
    visible_output_est    integer,
    thinking_tokens       integer
);
CREATE INDEX idx_usage_turn ON usage_log (turn_id);
CREATE INDEX idx_usage_conversation ON usage_log (conversation_id);
CREATE INDEX idx_usage_created ON usage_log (created_at);

CREATE TABLE tool_audit (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at      timestamptz(3) NOT NULL DEFAULT eva_now_ms(),
    conversation_id bigint REFERENCES conversations (id) ON DELETE SET NULL,
    tool            text NOT NULL,
    args_hash       text NOT NULL,
    status          text NOT NULL,
    model           text
);
CREATE INDEX idx_tool_audit_conversation ON tool_audit (conversation_id);

CREATE TABLE takeover_events (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at      timestamptz(0) NOT NULL DEFAULT eva_now_s(),
    conversation_id bigint REFERENCES conversations (id) ON DELETE SET NULL,
    actor           text NOT NULL,
    action          text NOT NULL CHECK (action IN ('pickup', 'reply', 'handback'))
);
CREATE INDEX idx_takeover_conversation ON takeover_events (conversation_id);

-- Lessons (V3) and reviews
CREATE TABLE lessons (
    id                     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    text                   text NOT NULL,
    active                 boolean NOT NULL DEFAULT true,   -- legacy column (status replaced it in migration 15)
    created_at             timestamptz(0) NOT NULL DEFAULT eva_now_s(),
    status                 text NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed', 'approved', 'active', 'retired')),
    owner                  text,
    approved_by            text,
    approved_at            timestamptz(0),
    activated_at           timestamptz(0),
    retired_by             text,
    retired_at             timestamptz(0),
    source_conversation_id bigint REFERENCES conversations (id) ON DELETE SET NULL,
    linked_case_id         text,
    expires_at             timestamptz(0),
    token_estimate         integer,
    promoted_revision_id   bigint REFERENCES content_revisions (id)   -- NO ACTION
);
CREATE INDEX idx_lessons_status ON lessons (status);
-- No index on source_conversation_id: the table holds tens of rows (LESSON_MAX_ACTIVE caps the live ones), so the
-- SET NULL check on erase is a trivial scan.

CREATE TABLE reviews (
    id                 bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at         timestamptz(3) NOT NULL DEFAULT eva_now_ms(),
    conversation_id    bigint REFERENCES conversations (id) ON DELETE SET NULL,
    week               text NOT NULL,
    sample_reason      text NOT NULL CHECK (sample_reason IN ('thumbs_down', 'handoff', 'not_solved', 'abandoned', 'random')),
    reviewer           text NOT NULL,
    tag                text NOT NULL CHECK (tag IN ('wrong_answer', 'hallucination', 'missed_handoff', 'unnecessary_handoff',
                                                    'wrong_language', 'tone', 'stale_knowledge', 'missing_knowledge',
                                                    'retrieval_miss', 'tool_error', 'rating_noise', 'good')),
    severity           text CHECK (severity IN ('low', 'medium', 'high')),
    disposition        text CHECK (disposition IN ('regression_case', 'knowledge_edit', 'lesson', 'routing_change', 'none')),
    intent             text,
    linked_case_id     text,
    linked_lesson_id   bigint REFERENCES lessons (id),            -- NO ACTION
    linked_revision_id bigint REFERENCES content_revisions (id),  -- NO ACTION
    supersedes         bigint REFERENCES reviews (id),            -- NO ACTION
    CHECK (tag IN ('good', 'rating_noise') OR (disposition IS NOT NULL AND severity IS NOT NULL))
);
-- UNIQUE on Postgres only (concurrency matrix row 19): a finding is corrected at most once. SQLite relies on its
-- single writer for the same rule. Listed in ALLOWED_DIFFERENCES.
CREATE UNIQUE INDEX idx_reviews_supersedes ON reviews (supersedes) WHERE supersedes IS NOT NULL;
CREATE INDEX idx_reviews_conversation ON reviews (conversation_id);

CREATE TABLE conversation_scores (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at      timestamptz(3) NOT NULL DEFAULT eva_now_ms(),
    conversation_id bigint REFERENCES conversations (id) ON DELETE SET NULL,
    verdict         text NOT NULL CHECK (verdict IN ('pass', 'fail', 'unknown')),
    judge_model     text NOT NULL,
    rubric_hash     text NOT NULL,
    cost_usd        double precision NOT NULL
);
CREATE INDEX idx_scores_created ON conversation_scores (created_at);
CREATE INDEX idx_scores_conversation ON conversation_scores (conversation_id);

CREATE TABLE erasure_log (
    id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at       timestamptz(3) NOT NULL DEFAULT eva_now_ms(),
    actor            text,
    conversation_ids text NOT NULL,
    row_counts       text NOT NULL
);

-- Evals and operations
CREATE TABLE eval_cache (
    cache_key  text PRIMARY KEY,
    result     text NOT NULL,
    created_at timestamptz(0) NOT NULL DEFAULT eva_now_s()
);

CREATE TABLE eval_runs (
    id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at       timestamptz(0) NOT NULL DEFAULT eva_now_s(),
    prompt_hash      text NOT NULL,
    code_hash        text NOT NULL,
    answer_models    text NOT NULL,
    judge_model      text NOT NULL,
    judge_hash       text NOT NULL,
    lesson_count     integer NOT NULL,
    renderer_version integer NOT NULL,
    price_version    text NOT NULL,
    case_count       integer NOT NULL,
    passed           integer NOT NULL,
    failed           integer NOT NULL,
    unknown          integer NOT NULL,
    cached           integer NOT NULL,
    blocked          text NOT NULL,
    cost_usd         double precision NOT NULL,
    lesson_ids       text
);

CREATE TABLE budget_alerts (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at timestamptz(3) NOT NULL DEFAULT eva_now_ms(),
    period     text NOT NULL,
    level      text NOT NULL CHECK (level IN ('alert', 'degraded')),
    spend_usd  double precision NOT NULL,
    cap_usd    double precision NOT NULL,
    UNIQUE (period, level)
);

CREATE TABLE rate_buckets (
    key        text PRIMARY KEY,
    tokens     double precision NOT NULL,
    updated_at double precision NOT NULL   -- Unix epoch seconds from Python time.time(), as in SQLite
);

CREATE TABLE health_check (
    id         integer PRIMARY KEY CHECK (id = 1),
    checked_at timestamptz(3) NOT NULL
);

-- Admin settings
CREATE TABLE settings_values (
    name       text PRIMARY KEY,
    value      text NOT NULL,
    updated_at timestamptz(0) NOT NULL DEFAULT eva_now_s()
);

CREATE TABLE settings_revisions (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at  timestamptz(0) NOT NULL DEFAULT eva_now_s(),
    name        text NOT NULL,
    old_display text,
    new_display text,
    actor       text NOT NULL,
    reason      text NOT NULL
);

CREATE TABLE staff_activity (
    email     text PRIMARY KEY,
    last_seen timestamptz(0) NOT NULL
);

-- UI translations
CREATE TABLE ui_languages (
    code       text PRIMARY KEY,
    label      text NOT NULL,
    name_en    text NOT NULL,
    enabled    boolean NOT NULL DEFAULT false,
    created_at timestamptz(0) NOT NULL DEFAULT eva_now_s(),
    created_by text NOT NULL,
    -- New (Postgres only): insertion order. SQLite orders by its hidden rowid; the ETL fills seq in rowid order.
    seq        bigint GENERATED ALWAYS AS IDENTITY UNIQUE
);
-- The two languages SQLite migration 25 inserts (prompt 5a: missing from the first baseline; owner approved the edit).
INSERT INTO ui_languages (code, label, name_en, enabled, created_by) VALUES
    ('el', 'Ελληνικά', 'Greek', true, 'migration'), ('en', 'English', 'English', true, 'migration');

CREATE TABLE ui_strings (
    key        text PRIMARY KEY,
    note       text NOT NULL DEFAULT '',
    created_at timestamptz(0) NOT NULL DEFAULT eva_now_s()
);

CREATE TABLE ui_translations (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    key         text NOT NULL REFERENCES ui_strings (key),                -- NO ACTION
    lang        text NOT NULL REFERENCES ui_languages (code),             -- NO ACTION
    text        text NOT NULL,
    status      text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'under_review', 'approved')),
    source_id   bigint REFERENCES ui_translations (id),                   -- NO ACTION
    created_at  timestamptz(0) NOT NULL DEFAULT eva_now_s(),
    actor       text NOT NULL,
    reviewed_by text,
    reviewed_at timestamptz(0)
);
CREATE INDEX idx_ui_translations ON ui_translations (lang, key, status);

-- Erased and purged rows should become dead tuples that autovacuum reclaims within minutes, not days
-- (DESIGN.md section 8). Defaults are 0.2 / 50; these tables shrink in bulk on purge and erasure.
ALTER TABLE conversations   SET (autovacuum_vacuum_scale_factor = 0.02, autovacuum_vacuum_threshold = 50);
ALTER TABLE messages        SET (autovacuum_vacuum_scale_factor = 0.02, autovacuum_vacuum_threshold = 50);
ALTER TABLE handoff_tickets SET (autovacuum_vacuum_scale_factor = 0.02, autovacuum_vacuum_threshold = 50);
ALTER TABLE feedback        SET (autovacuum_vacuum_scale_factor = 0.02, autovacuum_vacuum_threshold = 50);
ALTER TABLE ratings         SET (autovacuum_vacuum_scale_factor = 0.02, autovacuum_vacuum_threshold = 50);

-- ---------------------------------------------------------------------------------------------------------------
-- Part 4. Append-only triggers (25). Same name, event, UPDATE OF column list, WHEN condition and message as SQLite.
-- Postgres fires several triggers on one event in name order; each message below is tested alone (DESIGN.md 3.4).
-- ---------------------------------------------------------------------------------------------------------------
CREATE TRIGGER content_categories_no_delete BEFORE DELETE ON content_categories
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('content is archived, never deleted');
CREATE TRIGGER content_items_no_delete BEFORE DELETE ON content_items
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('content is archived, never deleted');
CREATE TRIGGER content_publication_items_no_delete BEFORE DELETE ON content_publication_items
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('publications are append-only');
CREATE TRIGGER content_publication_items_no_update BEFORE UPDATE ON content_publication_items
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('publications are append-only');
CREATE TRIGGER content_publications_no_delete BEFORE DELETE ON content_publications
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('publications are append-only');
CREATE TRIGGER content_publications_no_update BEFORE UPDATE ON content_publications
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('publications are append-only');
CREATE TRIGGER content_revisions_no_delete BEFORE DELETE ON content_revisions
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('content is archived, never deleted');
CREATE TRIGGER content_revisions_no_edit BEFORE UPDATE OF id, item_id, body, created_at, actor, flags ON content_revisions
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('revisions are append-only');
CREATE TRIGGER scores_no_delete BEFORE DELETE ON conversation_scores
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('scores are append-only');
CREATE TRIGGER scores_no_update BEFORE UPDATE OF id, created_at, verdict, judge_model, rubric_hash, cost_usd
    ON conversation_scores FOR EACH ROW EXECUTE FUNCTION eva_refuse('scores are append-only');
CREATE TRIGGER lessons_case_locked BEFORE UPDATE OF linked_case_id ON lessons
    FOR EACH ROW WHEN (OLD.status <> 'proposed') EXECUTE FUNCTION eva_refuse('the regression case is fixed once approved');
CREATE TRIGGER lessons_no_delete BEFORE DELETE ON lessons
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('lessons are archived, never deleted');
CREATE TRIGGER lessons_no_edit BEFORE UPDATE OF id, text, owner, created_at, token_estimate ON lessons
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('lesson text is append-only: propose a new lesson');
CREATE TRIGGER lessons_retired_final BEFORE UPDATE OF status ON lessons
    FOR EACH ROW WHEN (OLD.status = 'retired') EXECUTE FUNCTION eva_refuse('a retired lesson stays retired');
CREATE TRIGGER reviews_no_delete BEFORE DELETE ON reviews
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('reviews are append-only');
CREATE TRIGGER reviews_no_update BEFORE UPDATE OF id, created_at, week, sample_reason, reviewer, tag, severity,
    disposition, intent, linked_case_id, linked_lesson_id, linked_revision_id, supersedes ON reviews
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('reviews are append-only');
CREATE TRIGGER settings_revisions_no_delete BEFORE DELETE ON settings_revisions
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('settings history is append-only');
CREATE TRIGGER settings_revisions_no_update BEFORE UPDATE ON settings_revisions
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('settings history is append-only');
CREATE TRIGGER takeover_no_delete BEFORE DELETE ON takeover_events
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('takeover events are append-only');
CREATE TRIGGER takeover_no_update BEFORE UPDATE OF id, created_at, actor, action ON takeover_events
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('takeover events are append-only');
CREATE TRIGGER ui_languages_no_delete BEFORE DELETE ON ui_languages
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('languages are disabled, never deleted');
CREATE TRIGGER ui_strings_no_delete BEFORE DELETE ON ui_strings
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('strings are never deleted');
CREATE TRIGGER ui_translations_approved_final BEFORE UPDATE ON ui_translations
    FOR EACH ROW WHEN (OLD.status = 'approved') EXECUTE FUNCTION eva_refuse('an approved translation is final');
CREATE TRIGGER ui_translations_no_delete BEFORE DELETE ON ui_translations
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('translations are append-only');
CREATE TRIGGER ui_translations_no_edit BEFORE UPDATE OF id, key, lang, text, source_id, created_at, actor ON ui_translations
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('translations are append-only: save a new one');

-- ---------------------------------------------------------------------------------------------------------------
-- Part 5. Privileges (DESIGN.md section 4). Nothing is granted to PUBLIC. Column lists are exactly the columns
-- db.py writes (UPDATE ... SET and ON CONFLICT DO UPDATE SET), read from db.py on 2026-12-11.
-- FK actions (CASCADE, SET NULL) run with the table owner's rights, so purge and erasure need DELETE on
-- conversations only.
-- ---------------------------------------------------------------------------------------------------------------
REVOKE ALL ON ALL TABLES IN SCHEMA eva FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA eva FROM PUBLIC;
GRANT USAGE ON SCHEMA eva TO eva_app, eva_ro;
GRANT EXECUTE ON FUNCTION eva_now_s(), eva_now_ms() TO eva_app, eva_ro;   -- column defaults run as the inserting role

-- eva_app: append-only by privilege as well as by trigger (INSERT and SELECT only)
GRANT SELECT, INSERT ON
    content_publications, content_publication_items, settings_revisions, takeover_events, reviews,
    conversation_scores, usage_log, tool_audit, erasure_log, eval_runs, budget_alerts, handoff_tickets, ui_strings
    TO eva_app;
-- eva_app: rows whose status or a few columns change
GRANT SELECT, INSERT, DELETE ON conversations TO eva_app;                              -- purge, erasure
GRANT UPDATE (device_hash, language, handoff_reason, deleted_at, outcome, ended_at) ON conversations TO eva_app;
GRANT SELECT, INSERT ON messages TO eva_app;
GRANT UPDATE (grounding_reviewed_at) ON messages TO eva_app;
GRANT SELECT, INSERT ON feedback TO eva_app;
GRANT UPDATE (value, comment, status, created_at) ON feedback TO eva_app;
GRANT SELECT, INSERT ON ratings TO eva_app;
GRANT UPDATE (value, comment, created_at) ON ratings TO eva_app;
GRANT SELECT, INSERT ON lessons TO eva_app;
GRANT UPDATE (linked_case_id, status, approved_by, approved_at, activated_at, expires_at, retired_by, retired_at,
              promoted_revision_id) ON lessons TO eva_app;
GRANT SELECT, INSERT ON content_categories TO eva_app;
GRANT UPDATE (name, position, active) ON content_categories TO eva_app;
GRANT SELECT, INSERT ON content_items TO eva_app;
GRANT UPDATE (title, position, active, category_id, language, tags) ON content_items TO eva_app;
GRANT SELECT, INSERT ON content_revisions TO eva_app;
GRANT UPDATE (status, verified_at, verified_by, review_due, expires_at, confidence, source_ref) ON content_revisions TO eva_app;
GRANT SELECT, INSERT ON eval_cache TO eva_app;
GRANT UPDATE (result, created_at) ON eval_cache TO eva_app;
GRANT SELECT, INSERT ON health_check TO eva_app;
GRANT UPDATE (checked_at) ON health_check TO eva_app;
GRANT SELECT, INSERT, DELETE ON rate_buckets TO eva_app;
GRANT UPDATE (tokens, updated_at) ON rate_buckets TO eva_app;
GRANT SELECT, INSERT, DELETE ON settings_values TO eva_app;
GRANT UPDATE (value, updated_at) ON settings_values TO eva_app;
GRANT SELECT, INSERT, DELETE ON staff_activity TO eva_app;
GRANT UPDATE (last_seen) ON staff_activity TO eva_app;
GRANT SELECT, INSERT ON ui_languages TO eva_app;
GRANT UPDATE (enabled) ON ui_languages TO eva_app;
GRANT SELECT, INSERT ON ui_translations TO eva_app;
GRANT UPDATE (status, reviewed_by, reviewed_at) ON ui_translations TO eva_app;
GRANT SELECT ON schema_migrations TO eva_app;                                          -- version check at start

-- eva_ro: reporting. Every table except staff_activity (staff emails and sessions) and rate_buckets; on the five
-- tables with customer text or contact data, only the columns without it.
GRANT SELECT ON
    content_categories, content_items, content_revisions, content_publications, content_publication_items,
    usage_log, tool_audit, takeover_events, lessons, reviews, conversation_scores, erasure_log, eval_cache, eval_runs,
    budget_alerts, health_check, settings_values, settings_revisions, ui_languages, ui_strings, ui_translations,
    schema_migrations
    TO eva_ro;
GRANT SELECT (id, outcome, ended_at, created_at, lesson_ids, content_revision_ids, language, deleted_at,
              disclosure_shown_at, handoff_reason, publication_id, seed_renderer_version, knowledge_tokens)
    ON conversations TO eva_ro;
GRANT SELECT (id, conversation_id, role, hidden, created_at, model, safety_category, grounding_flags,
              grounding_reviewed_at, output_flags, status, fallback, source_ids, staff_actor)
    ON messages TO eva_ro;
GRANT SELECT (id, conversation_id, created_at, kind, request_type, urgency, language, idempotency_key, ref)
    ON handoff_tickets TO eva_ro;
GRANT SELECT (id, message_id, conversation_id, model, value, status, created_at) ON feedback TO eva_ro;
GRANT SELECT (conversation_id, value, created_at) ON ratings TO eva_ro;
-- rate_buckets is not granted: its keys are hashed IPs and session ids.
"""

PERF_INDEXES = """
-- Prompt 9 (docs/postgres/PERF.md): each index is backed by an EXPLAIN (ANALYZE, BUFFERS) plan at 1M messages.
-- On a large live table run these with CREATE INDEX CONCURRENTLY outside a transaction instead (docs/postgres/PERF.md).
CREATE INDEX idx_usage_message ON usage_log (message_id);              -- message_timeline, list_feedback: 146 / 188 ms -> 4 / 5 ms
CREATE INDEX idx_messages_created ON messages (created_at);            -- reply_sources (analytics): 213 -> 109 ms
CREATE INDEX idx_messages_unreviewed_flags ON messages (id DESC)       -- list_grounding_flags (C3 queue): 171 -> 3 ms
    WHERE grounding_flags IS NOT NULL AND grounding_flags != '[]' AND grounding_reviewed_at IS NULL;
CREATE INDEX idx_conversations_open_handoff ON conversations (id)      -- open_handoffs (inbox): scan of 100k rows -> the open ones
    WHERE handoff_reason IS NOT NULL AND deleted_at IS NULL AND ended_at IS NULL;
CREATE INDEX idx_conversations_created ON conversations (created_at);  -- repeat_contacts, repeat_contacts_by_device date ranges
"""

API_IDEMPOTENCY = """
-- API prompt 4 (docs/api/DESIGN.md 5): Idempotency-Key records of the data API. Ids and counts only, never a body.
CREATE TABLE api_idempotency (
    scope         text NOT NULL,
    idem_key      text NOT NULL,
    request_hash  text NOT NULL,
    status_code   integer,
    response_json text,
    created_at    timestamptz(0) NOT NULL DEFAULT eva_now_s(),
    PRIMARY KEY (scope, idem_key)
);
CREATE INDEX idx_api_idempotency_created ON api_idempotency (created_at);
GRANT SELECT, INSERT, DELETE ON api_idempotency TO eva_app;
GRANT UPDATE (status_code, response_json) ON api_idempotency TO eva_app;
"""

PRODUCT_SCOPE = """
-- Product-scoped chat (MVP), same as SQLite migration 31: product NULL = shared by every product; starter questions
-- live in categories of purpose 'starters', never in a seed; a moved chat points at the one it came from.
ALTER TABLE content_items ADD COLUMN product text;
ALTER TABLE content_categories ADD COLUMN purpose text NOT NULL DEFAULT 'knowledge'
    CHECK (purpose IN ('knowledge', 'starters'));
ALTER TABLE conversations ADD COLUMN product text;
ALTER TABLE conversations ADD COLUMN continued_from bigint REFERENCES conversations (id) ON DELETE SET NULL;
CREATE INDEX idx_conversations_continued_from ON conversations (continued_from) WHERE continued_from IS NOT NULL;
ALTER TABLE lessons ADD COLUMN product text;
CREATE TRIGGER lessons_product_locked BEFORE UPDATE OF product ON lessons
    FOR EACH ROW WHEN (OLD.status <> 'proposed') EXECUTE FUNCTION eva_refuse('the product is fixed once approved');
GRANT UPDATE (product) ON content_items TO eva_app;
GRANT UPDATE (product) ON lessons TO eva_app;
GRANT SELECT (product, continued_from) ON conversations TO eva_ro;
"""

ERROR_LOG = """
-- Error log (Admin > Errors), same as SQLite migration 32: critical and functional failures only; class names and
-- fixed codes, never message text. conversation_id has no FK on purpose (it survives an erasure, as usage_log does).
CREATE TABLE error_events (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at      timestamptz(3) NOT NULL DEFAULT eva_now_ms(),
    severity        text NOT NULL CHECK (severity IN ('critical', 'functional')),
    source          text NOT NULL CHECK (source IN ('chat', 'api', 'model', 'tool', 'mail', 'data')),
    code            text NOT NULL,
    error_class     text,
    conversation_id bigint,
    request_id      text
);
CREATE INDEX idx_error_events_created ON error_events (created_at);
CREATE TABLE error_acks (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    error_id   bigint NOT NULL UNIQUE REFERENCES error_events (id),
    actor      text NOT NULL,
    note       text NOT NULL DEFAULT '',
    created_at timestamptz(3) NOT NULL DEFAULT eva_now_ms()
);
CREATE TRIGGER error_events_no_update BEFORE UPDATE ON error_events
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('error events are append-only');
CREATE TRIGGER error_acks_no_update BEFORE UPDATE ON error_acks
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('error acknowledgements are append-only');
GRANT SELECT, INSERT, DELETE ON error_events, error_acks TO eva_app;   -- DELETE: the retention purge only
GRANT SELECT ON error_events, error_acks TO eva_ro;
"""

CONTACT_EMAIL = """
-- Same as SQLite migration 33: the support form's optional email. eva_app already holds table-wide SELECT, INSERT on
-- handoff_tickets; eva_ro reads only the columns granted in the baseline, so the new column stays hidden from it.
ALTER TABLE handoff_tickets ADD COLUMN contact_email text;
"""

TOKEN_MAP = """
-- Same as SQLite migration 38: the redaction tokens a ticket's text uses, mapped to the customer's real values (JSON).
-- eva_app already holds table-wide SELECT, INSERT on handoff_tickets; eva_ro reads only the columns granted in the
-- baseline, so the new column stays hidden from it.
ALTER TABLE handoff_tickets ADD COLUMN token_map text;
-- update_request (db.update_ticket) appends a note to summary, may fill an empty plate, raise urgency and merge token_map.
GRANT UPDATE (plate, summary, token_map, urgency) ON handoff_tickets TO eva_app;
"""

REPLY_TEMPLATES = """
-- Same as SQLite migration 34: the Inbox's reply-template library. Archived, never deleted or edited; eva_ro has no access.
CREATE TABLE reply_templates (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    topic       text NOT NULL,
    language    text NOT NULL,
    title       text NOT NULL,
    body        text NOT NULL,
    created_by  text NOT NULL,
    created_at  timestamptz(0) NOT NULL DEFAULT eva_now_s(),
    archived_at timestamptz(0),
    archived_by text
);
CREATE INDEX idx_reply_templates_topic ON reply_templates (topic, language) WHERE archived_at IS NULL;
CREATE TRIGGER reply_templates_no_delete BEFORE DELETE ON reply_templates
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('reply templates are archived, never deleted');
CREATE TRIGGER reply_templates_fixed BEFORE UPDATE ON reply_templates
    FOR EACH ROW WHEN (OLD.archived_at IS NOT NULL OR NEW.topic IS DISTINCT FROM OLD.topic
        OR NEW.language IS DISTINCT FROM OLD.language OR NEW.title IS DISTINCT FROM OLD.title
        OR NEW.body IS DISTINCT FROM OLD.body OR NEW.created_by IS DISTINCT FROM OLD.created_by)
    EXECUTE FUNCTION eva_refuse('a reply template is not edited: archive it and add a new one');
GRANT SELECT, INSERT ON reply_templates TO eva_app;
GRANT UPDATE (archived_at, archived_by) ON reply_templates TO eva_app;
"""

GRID_LAYOUTS = """
-- Same as SQLite migration 35: each staff person's saved column widths, order and sort per grid (ids and numbers only).
CREATE TABLE grid_layouts (
    staff_email text NOT NULL,
    grid_id     text NOT NULL,
    layout      text NOT NULL,
    updated_at  timestamptz(0) NOT NULL DEFAULT eva_now_s(),
    PRIMARY KEY (staff_email, grid_id)
);
GRANT SELECT, INSERT, UPDATE, DELETE ON grid_layouts TO eva_app;
"""

STAFF_SESSIONS = """
-- Same as SQLite migration 36: staff sessions that survive a browser refresh (SHA-256 of the cookie token only).
CREATE TABLE staff_sessions (
    token_hash  text PRIMARY KEY,
    staff_email text NOT NULL,
    created_at  timestamptz(0) NOT NULL DEFAULT eva_now_s(),
    last_seen   timestamptz(0) NOT NULL DEFAULT eva_now_s()
);
GRANT SELECT, INSERT, UPDATE, DELETE ON staff_sessions TO eva_app;
"""

RBAC = """
-- Same as SQLite migration 37: staff users, roles, ACL templates, groups, their links and the append-only audit trail.
-- Users are disabled, roles/templates/groups archived, never deleted; link tables hold the current assignments.
CREATE TABLE staff_users (
    email        text PRIMARY KEY,
    display_name text NOT NULL DEFAULT '',
    status       text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'disabled')),
    created_by   text NOT NULL,
    created_at   timestamptz(0) NOT NULL DEFAULT eva_now_s()
);
CREATE TABLE rbac_roles (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name        text NOT NULL UNIQUE,
    tier        text NOT NULL CHECK (tier IN ('admin', 'editor', 'viewer', 'translator')),
    created_by  text NOT NULL,
    created_at  timestamptz(0) NOT NULL DEFAULT eva_now_s(),
    archived_at timestamptz(0)
);
CREATE TABLE rbac_templates (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name        text NOT NULL UNIQUE,
    created_by  text NOT NULL,
    created_at  timestamptz(0) NOT NULL DEFAULT eva_now_s(),
    archived_at timestamptz(0)
);
CREATE TABLE rbac_template_perms (
    template_id bigint NOT NULL REFERENCES rbac_templates (id),
    permission  text NOT NULL,
    PRIMARY KEY (template_id, permission)
);
CREATE TABLE rbac_groups (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name        text NOT NULL UNIQUE,
    created_by  text NOT NULL,
    created_at  timestamptz(0) NOT NULL DEFAULT eva_now_s(),
    archived_at timestamptz(0)
);
CREATE TABLE rbac_role_templates (
    role_id     bigint NOT NULL REFERENCES rbac_roles (id),
    template_id bigint NOT NULL REFERENCES rbac_templates (id),
    PRIMARY KEY (role_id, template_id)
);
CREATE TABLE rbac_user_roles (
    email   text NOT NULL REFERENCES staff_users (email),
    role_id bigint NOT NULL REFERENCES rbac_roles (id),
    PRIMARY KEY (email, role_id)
);
CREATE TABLE rbac_group_roles (
    group_id bigint NOT NULL REFERENCES rbac_groups (id),
    role_id  bigint NOT NULL REFERENCES rbac_roles (id),
    PRIMARY KEY (group_id, role_id)
);
CREATE TABLE rbac_group_members (
    group_id bigint NOT NULL REFERENCES rbac_groups (id),
    email    text NOT NULL REFERENCES staff_users (email),
    PRIMARY KEY (group_id, email)
);
CREATE TABLE rbac_events (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    actor       text NOT NULL,
    action      text NOT NULL,
    target_type text NOT NULL,
    target_id   text NOT NULL,
    created_at  timestamptz(0) NOT NULL DEFAULT eva_now_s()
);
CREATE TRIGGER staff_users_no_delete BEFORE DELETE ON staff_users
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('staff users are disabled, never deleted');
CREATE TRIGGER rbac_roles_no_delete BEFORE DELETE ON rbac_roles
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('roles are archived, never deleted');
CREATE TRIGGER rbac_templates_no_delete BEFORE DELETE ON rbac_templates
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('ACL templates are archived, never deleted');
CREATE TRIGGER rbac_groups_no_delete BEFORE DELETE ON rbac_groups
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('groups are archived, never deleted');
CREATE TRIGGER rbac_events_no_update BEFORE UPDATE ON rbac_events
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('rbac events are append-only');
CREATE TRIGGER rbac_events_no_delete BEFORE DELETE ON rbac_events
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('rbac events are append-only');
GRANT SELECT, INSERT, UPDATE ON staff_users, rbac_roles, rbac_templates, rbac_groups TO eva_app;
GRANT SELECT, INSERT, DELETE ON rbac_template_perms, rbac_role_templates, rbac_user_roles, rbac_group_roles,
    rbac_group_members TO eva_app;
GRANT SELECT, INSERT ON rbac_events TO eva_app;
"""

EXPORT_EVENTS = """
-- Same as SQLite migration 39: one row per admin data export (who, datasets, window, row counts; never the rows).
-- Append-only, and the retention purge leaves it alone.
CREATE TABLE export_events (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at   timestamptz(0) NOT NULL DEFAULT eva_now_s(),
    actor        text NOT NULL,
    datasets     text NOT NULL,
    format       text NOT NULL,
    window_start text NOT NULL,
    window_end   text NOT NULL,
    row_counts   text NOT NULL
);
CREATE TRIGGER export_events_no_update BEFORE UPDATE ON export_events
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('export events are append-only');
CREATE TRIGGER export_events_no_delete BEFORE DELETE ON export_events
    FOR EACH ROW EXECUTE FUNCTION eva_refuse('export events are append-only');
GRANT SELECT, INSERT ON export_events TO eva_app;
"""

PG_MIGRATIONS = [
    (28, "baseline = SQLite migrations 1-28", BASELINE),
    (29, "perf indexes (prompt 9)", PERF_INDEXES),
    (30, "api idempotency records (API prompt 4)", API_IDEMPOTENCY),
    (31, "product-scoped chat (product MVP)", PRODUCT_SCOPE),
    (32, "error log (Admin > Errors)", ERROR_LOG),
    (33, "support form email (handoff_tickets.contact_email)", CONTACT_EMAIL),
    (34, "inbox reply templates", REPLY_TEMPLATES),
    (35, "saved grid layouts", GRID_LAYOUTS),
    (36, "staff sessions that survive a refresh", STAFF_SESSIONS),
    (37, "RBAC: staff users, roles, ACL templates, groups", RBAC),
    (38, "ticket token map (handoff_tickets.token_map)", TOKEN_MAP),
    (39, "admin data export audit (export_events)", EXPORT_EVENTS),
]
NEWER = "database is newer than this code: deploy the newer code or restore"


def checksum(text):
    """sha256 of the migration text with LF line endings, so a Windows checkout does not "edit" a migration."""
    return hashlib.sha256(text.replace("\r\n", "\n").encode()).hexdigest()


def code_version():
    return PG_MIGRATIONS[-1][0]


def applied(conn):
    """{version: checksum} already in the database (empty before the baseline)."""
    if conn.execute("SELECT to_regclass('eva.schema_migrations')").fetchone()[0] is None:
        return {}
    return dict(conn.execute("SELECT version, checksum FROM eva.schema_migrations").fetchall())


def check(done, migrations=None):
    """Refuses a database newer than the code, or a shipped migration whose text changed."""
    migrations = PG_MIGRATIONS if migrations is None else migrations
    known = {version: checksum(text) for version, _, text in migrations}
    if any(version not in known for version in done):
        raise OperationalError(NEWER)
    for version, stored in sorted(done.items()):
        if stored != known[version]:
            raise OperationalError(f"migration {version} was edited after it shipped")


def run(migrator_url, migrations=None):
    """Applies the pending migrations as eva_migrator; returns the versions applied (empty: nothing to do)."""
    import psycopg
    migrations = PG_MIGRATIONS if migrations is None else migrations
    options = "-c TimeZone=UTC -c search_path=eva -c statement_timeout=0 -c lock_timeout=10000"
    with psycopg.connect(migrator_url, autocommit=True, options=options, application_name="eva-migrate") as conn:
        conn.execute("SELECT pg_advisory_lock(%s, %s)", (EVA_CLASSID, K_MIGRATE))
        try:
            done = applied(conn)
            check(done, migrations)
            new = []
            for version, name, text in migrations:
                if version in done:
                    continue
                with conn.transaction():
                    conn.execute(text)
                    conn.execute("INSERT INTO eva.schema_migrations (version, name, checksum) VALUES (%s, %s, %s)",
                                 (version, name, checksum(text)))
                new.append(version)
            return new
        finally:
            conn.execute("SELECT pg_advisory_unlock(%s, %s)", (EVA_CLASSID, K_MIGRATE))
