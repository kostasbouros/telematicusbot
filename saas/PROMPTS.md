# Build prompts for the multi-tenant Eva, in sequence

Read `PRODUCT_AND_ARCHITECTURE.md` first. Run the prompts in order, one Claude Code session each, on a new branch. Merge and run `pytest -q` before the next one. Stop and ask the owner where a prompt says **ASK**.

## Shared preamble (paste at the start of every session)

```
You are working in the Eva repository. Read CLAUDE.md fully before changing anything; every rule in it
stays in force unless the prompt names the rule it changes. Read saas/PRODUCT_AND_ARCHITECTURE.md
sections 5 and 5.11. The chosen tenancy model is one SQLite file per tenant plus a control-plane
database (option C). Rules for this work: no new dependency without asking me first; never edit an old
migration (append new ones); SQL only in db.py (and the new control-plane module if I approve a
second file, see prompt 1); parameterized queries only; tests use tmp_path databases; never read,
print or commit any database or secret. Every new test that touches data must run with two tenants.
Finish by running pytest -q and reporting the result, what you skipped, and any risk.
```

## Prompt 0: close the open review findings first

Why first: a SaaS multiplies each of these. Goal: confirm what is fixed, fix the rest.

```
Context: a whole-project review of master (b7710fd) found these. Several may already be fixed by later
commits (#13, #14, #15). First check each against the current code and write a one-line status
(fixed / still present / changed) with file:line. Then fix the ones still present, with a test each.

Important:
1. Renaming or moving a content item or category changes the seed of existing conversations and skips
   review (db.update_item, db.update_category, content_by_revision_ids; prompts renderers). Snapshot
   title and category on each revision (new migration), render from the snapshot, find code-read items
   (safety keywords, business hours, guardrails category) by a stable key, not by title.
2. DSAR search over-matches (db.find_conversations / _same_contact): the 8+ character suffix match
   applies to names and plates. Apply it to digit-only phone keys only; show the matched ticket fields
   before the erase button on the audit page.
3. Redaction false positives: all-caps Greek words become plates (for example "ΑΠΟ ΤΗΝ 2023"), and
   amounts like "1.200 1.500" become coordinates. Add a stopword list and a plausible lat/lon check;
   prefer the first or the confirmed plate for tickets.
4. Device identifiers: number [IMEI] tokens, add a device_id tool field resolved from session state
   like phone and plate, and include it in the ticket.
5. Retention purge runs only at process start: add `ops.py purge` for cron.
Minor, if time: handoff payload JSON corrupted by redaction (redact fields, then dump); the "talk to a
person" button, support form, retry and safety-keyword paths skip rate limits; `_env` cuts values at "#".

Done when: each item has a test, the full suite passes, and you list anything left open.
```

## Prompt 1: tenant foundation (control plane, context, per-tenant database)

```
Goal: the current deployment becomes tenant "default" with no data move, and every database access
goes through a TenantContext. Behaviour for a single tenant must not change.

Build:
1. A control-plane database (file CONTROL_DB_PATH, default data/control.db) with tables tenants(id,
   slug, name, status, plan, created_at, deleted_at), memberships(user_email, tenant_id, role),
   site_keys(tenant_id, key_hash, allowed_origins, created_at, revoked_at). Put its SQL in a new module
   control.py, own migrations list, same rules as db.py. ASK me to approve the second SQL module; if I
   refuse, put it in db.py behind a clearly separate section.
2. tenant.py: TenantContext using contextvars (set, get, reset, a context manager). get() raises when
   unset. Tenant database path = TENANT_DIR/<tenant_id>.db.
3. db.connect() resolves the file from the TenantContext. init_db() runs the 26 migrations lazily when a
   tenant file is first opened (keep the in-process lock; also take BEGIN IMMEDIATE and re-read
   user_version before each migration, review issue "init_db race across processes").
4. A one-off command `ops.py adopt-default` that registers the existing DB_PATH file as tenant 1 by
   path (no copy), and `ops.py tenant create <slug>` that creates an empty tenant file with default
   content.
5. Set the TenantContext at the top of app.py and every page, and in ops.py commands. Single-tenant
   mode (no control DB, env TENANT_MODE=single) keeps working: context is set to the default file.
6. Tests: a two-tenant fixture in conftest; a test that tenant B's file is byte-identical after any
   db.py function runs under tenant A (parametrize over the public functions); a test that opening a
   sqlite file outside db.connect() fails the build (grep-style test like test_security's HTML rule).

Done when: all existing tests pass in single mode, the new isolation tests pass, README documents the
new files and commands.
```

## Prompt 2: per-tenant settings, no process-global mutation

```
Goal: settings changes by one tenant can never reach another tenant's requests.
Today app_settings.refresh() rewrites attributes on the config module. Replace that with a per-tenant
lookup: config.X reads resolve through the TenantContext (module __getattr__ or a thin proxy) to the
tenant's override, else the platform default (env), keeping locked settings platform-only. Keep the
call sites as config.X at call time (CLAUDE.md rule). Add a platform layer for plan limits that tenants
cannot override (quotas, allowed models, features such as CONTENT_TWO_PERSON).
Tests: tenant A saves a setting; tenant B and the platform default are unchanged, including from
another thread; locked settings cannot be saved by a tenant; settings history stays per tenant.
Do not add provider API keys per tenant here (prompt 3).
```

## Prompt 3: per-tenant secrets

```
Goal: no tenant secret is stored in plain text. Today API keys saved on Admin > Settings are stored as
plain text in settings_values (a decision made for one company, 2026-12-06).
ASK me to approve the dependency `cryptography` (or propose the stdlib-only alternative and its
weakness). Design: envelope encryption, a data key per tenant wrapped by SECRETS_MASTER_KEY from the
environment; settings of kind "secret" are encrypted on write and decrypted only when a provider call
needs them; history and UI show only app_settings.display (already the rule). Platform keys stay in the
environment and are the default; a tenant key is an optional override (bring your own key), and
usage on a tenant key is logged with a flag so it is not billed as platform usage.
Add a master key rotation command to ops.py. Tests: ciphertext at rest, wrong tenant key cannot
decrypt another tenant's secret, rotation keeps working, a backup never contains a plain secret.
```

## Prompt 4: tenant profile, identity and neutral content

```
Goal: Eva stops being telematics and Greek only.
1. Tenant profile (stored in the tenant database settings): assistant name, company name, one-line
   description, default language, brand colour, logo URL, welcome text.
2. prompts.identity(lang, profile): same short form, with those fields; escape and length-limit them.
   Freeze an identity_version on each conversation like seed_renderer_version, so editing the profile
   never changes a running conversation. Add the new prompts renderer version rule from CLAUDE.md if
   the seed changes; never edit an old renderer.
3. Neutral starter content templates (retail, services, clinic) in knowledge/templates/<type>/, used by
   `tenant create --template`. Keep the telematics default as its own template.
4. Locale packs: move Greek phone, plate and IMEI patterns, safety keywords and handoff keywords into a
   pack selected per tenant (el, en, generic). The generic pack keeps email, card and a generic phone
   pattern. Keep today's behaviour byte-for-byte for the el pack (existing tests must pass unchanged).
5. UI text: the "Telematix" and "Eva" names in i18n come from the profile.
Tests: two tenants with different names and packs in one process; redaction under each pack; the
disclosure text names the tenant's assistant.
```

## Prompt 5: staff access by membership

```
Goal: staff access is data, not environment variables.
Replace the STAFF_EDITORS / STAFF_VIEWERS / STAFF_ADMINS allowlists for tenants by control-plane
memberships with roles owner, admin, editor, viewer, translator. Keep STAFF_ADMINS in the environment
only as the platform operators. require_staff() resolves the OIDC identity to memberships, asks the
user to pick a tenant if there are several, sets the TenantContext, and re-checks membership on every
run (as the allowlist is re-checked today). Add invites (single-use token, expiry, role), role change,
remove member, and "last owner cannot be removed". Keep the idle timeout and the password mode for
development. CONTENT_TWO_PERSON becomes a plan feature: off on Starter, on from Business; when it is
on and a tenant has only one editor, show the existing warning and block publishing, do not silently
disable it.
Tests: a user in two tenants cannot read the other tenant's pages after switching; a removed member
loses access on the next run; viewer cannot save; invite token reuse fails.
```

## Prompt 6: public entry point, site keys, branding, quotas

```
Goal: the widget and chat page work for many tenants safely.
1. Tenant resolution for the chat page by site key (query parameter) or subdomain; an unknown or
   revoked key stops before any tenant database is opened.
2. static/eva-widget.js gets data-site-key (replacing data-eva-url assumptions where needed), reads the
   tenant's colour, name, position and welcome text from a small public config endpoint or query
   string. Per-tenant allowed origins: set frame-ancestors for that tenant only; check the Origin of
   the config request. Document the proxy configuration.
3. Per-tenant rate limits and quotas next to limits.py: sessions and conversations per minute, plan
   monthly conversation allowance with soft warning and hard pause (a paused AI still offers the
   "talk to a person" path and tells the visitor plainly).
4. Make the retry, support form, safety-keyword and talk-to-a-person paths pass the same gate (review
   issue: they skip limits and can open unlimited tickets).
Tests: a key for tenant A on tenant B's origin is refused; a revoked key stops; a hard-paused tenant
returns the handoff message and makes no model call; a ticket flood from one session is stopped.
```

## Prompt 7: metering, plans and billing

```
Goal: know each tenant's usage and charge for it.
1. Nightly rollup (ops.py rollup) from every tenant's usage_log into control-plane usage_daily(tenant,
   day, conversations, messages, tokens, cost_usd, model mix). It must be re-runnable for a day.
2. plans table: tier, included conversations, features, overage price; a tenant sees usage against
   its allowance in the staff portal (new "Plan and usage" page, editors and viewers read, owner edits).
3. Billing with Stripe Billing: ASK me whether to add the `stripe` dependency or write a urllib client.
   Create customer and subscription on signup, report overage as meter events, handle webhooks
   (verify signatures) for payment failure and plan change, move a tenant to read-only after a grace
   period (the chat still offers a person), and back to active when paid.
4. Operator console page (platform operators only): all tenants with status, plan, usage, margin
   (revenue minus cost_usd), suspend and resume. Impersonation is read-only and writes an audit row the
   tenant can see.
Tests: rollup twice gives the same totals; quota states; webhook signature failure is rejected; a
suspended tenant makes no model calls; impersonation leaves an audit row.
```

## Prompt 8: onboarding and self-serve signup

```
Goal: a stranger gets a working bot in under 30 minutes.
Signup (email login through the existing OIDC), create tenant, pick a template, enter the profile,
add knowledge by uploading files or pasting a website address, preview chat in a sandbox that does not
count against the allowance, copy the install snippet, send a test message. The website import
fetches pages with the standard library only (respect robots.txt, same host, page and size limits,
strip scripts) and creates content drafts for the tenant to review; ASK me before adding a crawler
dependency. Imported text is untrusted: it passes the same safe_markdown and guardrail checks and never
goes live without the tenant's own approval. Record onboarding step timestamps for the "time to first
correct answer" metric.
Tests: a crawl of a local test server; robots.txt respected; oversize pages rejected; drafts are not
live until approved.
```

## Prompt 9: ticket delivery to the tenant's own tools

```
Goal: handoffs reach the people who work them.
Add a per-tenant outbox: when a ticket or handoff is created, queue deliveries to the destinations the
tenant configured. Start with email (SMTP settings per tenant or platform sender) and a signed webhook;
then Slack incoming webhook; then one helpdesk (Zendesk first) behind the same interface. Retries with
backoff, a dead-letter list the tenant can see, and one tool_audit row per delivery attempt. Ticket
content follows the existing rule: redacted text, with only phone, plate, name and device id as real
values. Destination credentials are tenant secrets (prompt 3).
Tests: failed delivery retries and then dead-letters; a webhook signature verifies; one tenant's
failure does not delay another's; the delivery payload contains no unredacted free text.
```

## Prompt 10: compliance pack and offboarding

```
Goal: sell to businesses that ask for a DPA.
Per-tenant retention setting (bounded by plan), tenant-level data export (a zip of conversations,
tickets and audit as JSON and CSV), tenant deletion: staff owner requests it, 14-day grace, then the
tenant file and its backups are deleted and the control-plane row keeps only the minimum needed for
billing and the audit of the deletion. Per-tenant AI disclosure text and language, with the Article 50
wording marked [COUNSEL] until a lawyer approves it. Pages for the sub-processor list and a
downloadable DPA template (text supplied by counsel, not written by you). Operator audit export.
Tests: export contains only that tenant; deletion removes the file and all its backups; the audit
survives; retention purge runs per tenant.
```

## Prompt 11: operations at tenant scale

```
Goal: run many tenant files safely on one node.
ops.py: backup and restore-test per tenant (and the control plane), prune per plan, health per tenant,
`migrate-all` that opens every tenant file and reports failures without stopping, a limit on open
connections, tenant-tagged logs (no customer text in logs, as today). Load test script under
evals/ or tools/: 200 tenants, 20 concurrent chats, report p95 turn latency and memory; measure how
long migrate-all takes. Write the result in saas/LOAD_TEST.md and recommend whether the next step is
a second node, libSQL/Turso, or the chat API (prompt 12).
```

## Prompt 12: chat API (only if prompt 11 shows Streamlit is the limit)

```
Goal: move visitor traffic off Streamlit sessions; keep Streamlit for staff.
ASK me to approve FastAPI and uvicorn. Build a small chat service that calls the same chatbot.ChatBot
(all model calls still go through it), streams replies, sets the TenantContext from the site key,
applies the same gate and quotas, and exposes only: create session, send message, stream, retry,
talk-to-person, resume. Replace the iframe in the widget with plain JavaScript talking to it, with the
accessibility fixes the current page has (page language, reply announcement, labels, contrast). Keep
the Streamlit chat working until the new widget passes the same tests.
Tests: parity tests for the redaction-before-model rule, append-only history, tool gating, and
isolation; a streaming test with a failing provider.
```

## Prompt 13: release hardening

```
Goal: ready for strangers' data.
Isolation fuzz test across all public functions and all pages with three tenants; review every
module-level cache and global; an authorization matrix test (role x page x action); secrets scan of
git history and logs; dependency list and licence check; a written threat model in saas/THREAT_MODEL.md
covering the widget, site keys, staff login, operator impersonation, billing webhooks and the crawler;
a runbook for a suspected cross-tenant leak (who to tell, what to freeze, how to notify tenants).
Done when: zero failing isolation tests, the matrix test is green, and the runbook exists.
```
