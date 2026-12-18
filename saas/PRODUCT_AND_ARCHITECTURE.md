# Eva as a multi-tenant SaaS: product spec and architecture

Draft v0.1, 2026-12-09. Output of a brainstorm; the build prompts are in `PROMPTS.md`.
Anything marked **(hypothesis)** is a guess to test with design partners, not a fact.
Market and price figures come from vendor blogs and price indexes (see section 9), not from the vendors' own price pages.

## 1. Decision and positioning

**Decided by the owner (2026-12-09):** sell to any small or medium business that has customer support. Horizontal, not telematics-only.

**Recommendation: build it horizontal, sell it narrow.**
- The horizontal market is crowded and price-anchored: Intercom Fin charges about $0.99 per outcome, HubSpot $0.50 per resolved conversation (April 2026), Zendesk bills per automated resolution inside its plans. One 2026 index puts the median published price at $0.90 per resolution, range $0.20 to $2.00.
- "Upload your PDF and get a chatbot" is what every competitor already sells. Eva will not win on that.
- What Eva has that a quick bot builder does not, because it is already built and tested:
  1. **Governance:** append-only content and audit trail, two-person content approval, lessons that need a linked test case, staff-visible reason for every model choice.
  2. **Privacy by construction:** customer text is redacted before any model sees it, DSAR search and erasure, retention purge, soft delete for customers.
  3. **EU AI Act chatbot disclosure** built into the chat (Article 50 applies from 2 August 2026).
  4. **Local-language quality** (Greek first, plus any language staff enable) and cheap-model routing (Haiku first, escalate only when needed).
  5. **Live human takeover** from a staff inbox.
- Suggested beachhead: **EU small businesses that serve customers in a local language** (e-commerce, services, clinics, schools). The current telematics deployment becomes reference customer number one.
- **Riskiest assumption:** small-business owners will pay for governance and compliance. They usually buy on speed and price. Governance sells more easily to businesses with 20 to 200 staff. Test it before building the whole platform (section 8).

**Non-goals for v1:** a full helpdesk or ticketing product, voice, a marketplace of integrations, white-label for resellers, per-tenant custom models, Postgres.

## 2. Users and jobs

| Who | Job |
|---|---|
| Owner (buys, configures) | "Get a support bot live on my site today, and be sure it will not embarrass me." |
| Support lead (daily user) | "See what the bot said, fix wrong answers, take over a chat, get the hard cases as tickets in my own tool." |
| End customer | "Get a correct answer fast, or a person." |
| Platform operator (you) | "Run many tenants safely, see cost and revenue per tenant, handle abuse and deletion requests." |

## 3. Feature set

"Today" is what the code already does at `master` (e35e1ef).

| Area | Feature | Today | Phase |
|---|---|---|---|
| Chat | Website widget (iframe) with branding colour, language, position | Exists, one host | 1 |
| Chat | Per-tenant site key, allowed origins, name, logo, welcome text | Missing | 1 |
| Chat | Email, WhatsApp, Messenger channels | Missing | later |
| Knowledge | Staff-managed content, uploads (md, txt, pdf, docx), revisions | Exists | 1 |
| Knowledge | Website crawl, re-sync, "answers missing from knowledge" queue | Partial (a "no source" queue exists) | 2 |
| Knowledge | Neutral starter templates by business type | Missing (defaults are telematics and Greek) | 1 |
| Handoff | Live takeover inbox, handoff to a person | Exists | 1 |
| Handoff | Deliver tickets to the tenant's tool: email, webhook, Slack, Zendesk, Freshdesk, HubSpot | Missing (tickets live only in Eva) | 2 |
| Governance | Two-person approval, audit trail, lessons lifecycle | Exists (needs to be a plan feature) | 1 |
| Privacy | PII redaction, DSAR search and erasure, retention | Exists (Greek patterns only) | 1 |
| Privacy | Per-tenant retention, data export, tenant offboarding | Missing | 2 |
| Analytics | KPIs, usage and cost, conversation scoring | Exists (global) | 1 |
| Languages | Greek, English, staff-enabled languages with machine pre-translation | Exists | 1 |
| Platform | Tenants, memberships and roles, invites | Missing | 1 |
| Platform | Plans, quotas, usage metering, billing, dunning | Missing | 1 to 2 |
| Platform | Self-serve signup and onboarding wizard | Missing | 2 |
| Platform | Operator console (all tenants, impersonation with audit) | Missing | 1 |
| Platform | Public API and webhooks | Missing | 3 |
| Platform | Custom domain per tenant, SSO per tenant | Missing | 3 |
| Ops | Backups, health check, migrations | Exists (one database) | 1 (per tenant) |

## 4. Packaging and pricing (hypothesis)

Price on **conversations**, not on "resolutions": counting resolutions is disputed, and the code can already judge closed conversations (A07), so resolution pricing can be added later. Flat tiers with an included allowance, then a small overage. Small businesses dislike surprise bills, so offer a hard cap setting.

| Tier | Price per month | Included conversations | Notes |
|---|---|---|---|
| Starter | about 29 EUR | 300 | Single editor, no two-person approval, email handoff |
| Growth | about 99 EUR | 1,500 | Live takeover, integrations, 3 languages |
| Business | about 299 EUR | 6,000 | Two-person approval, audit export, SSO, EU data residency promise |
| Overage | 0.08 to 0.15 EUR per conversation | | Hard cap optional |

**Unit economics (my estimate, measure it on `usage_log`):** with Haiku 5.5 at $0.10 / $0.50 per million tokens and a cached knowledge base of about 20k tokens, a six-turn conversation costs well under one cent, because the cache read is $0.01 per million tokens. Turns routed to Sonnet cost roughly 20 times more. Gross margin is therefore dominated by support and free-tier abuse, not by model cost.

## 5. Architecture

### 5.1 What is single-tenant today

- One SQLite file (`DB_PATH`), 2,205 lines in `db.py`, 26 migrations. `db.py` is the only module with SQL: a very good seam.
- `config` is a process-global module with about 99 distinct `config.X` reads. `app_settings.refresh()` rewrites those globals when an admin saves a setting. In a process that serves several tenants this would leak one tenant's settings into another's requests.
- Staff access comes from environment variables (`STAFF_EDITORS`, `STAFF_VIEWERS`, `STAFF_ADMINS`).
- API keys can be saved from the Admin settings page in plain text in `settings_values`. That was an accepted decision for one company; it is not acceptable for a SaaS.
- The assistant's name, the company description (`prompts._IDENTITY`), the default knowledge, the safety keywords, the redaction patterns (Greek phones, plates, IMEI) and the UI text are telematics and Greek specific.
- The customer chat is a Streamlit app: one server-side session and websocket per visitor.

### 5.2 Tenancy model: decision

| Option | Isolation | Effort here | Main risk |
|---|---|---|---|
| A. Shared database, `tenant_id` on every table, Postgres row-level security | Database-enforced if configured correctly (the application role must not bypass it) | Highest: rewrite `db.py` for Postgres (new dependency), add `tenant_id` to about 30 tables, rewrite triggers | One missed filter or a role that bypasses RLS leaks data |
| B. Postgres schema per tenant | Good | High | Migrations across many schemas; connection handling |
| **C. One SQLite file per tenant plus a small control-plane database** | **The file is the boundary** | **Lowest: `db.connect()` picks the file from a tenant context; the 26 migrations and all triggers work unchanged per file** | One node; cross-tenant reporting needs the control plane; migrations run per file |

**Recommendation: C for the first 6 to 12 months.**
- A tenant's export, retention purge, backup and deletion (offboarding, DSAR at tenant level) become file operations.
- No `tenant_id` column to forget, so the most common SaaS leak bug cannot happen inside tenant data.
- SQLite has no row-level security, so option C is the safe SQLite design: isolation by file, not by filter.
- Per-tenant databases on SQLite are a recognised pattern (Turso markets it); its operational limits for migrations across thousands of files are not covered by my sources, so test them.
- **Exit path:** when you need more than one application node, or more than a few thousand tenants, move tenant files to libSQL/Turso or to Postgres schemas behind the same `db.py` seam, and the control plane to Postgres. Decide this by measurement, not now.

### 5.3 Components

```
Browser widget (static JS, site key) ──► Edge / reverse proxy (TLS, tenant by subdomain or site key)
                                              │
                    ┌─────────────────────────┴───────────────────────────┐
                    ▼                                                     ▼
          Chat runtime (Streamlit now,                        Staff portal (Streamlit)
          chat API later, see 5.8)                            admin, review, inbox, audit, billing
                    │                                                     │
                    └────────── TenantContext (contextvars) ──────────────┘
                                              │
              ┌───────────────────────────────┼──────────────────────────────┐
              ▼                               ▼                              ▼
   Control plane DB                  Tenant DB (one SQLite file     Model providers (platform keys)
   tenants, memberships, plans,      per tenant: conversations,     Anthropic, Gemini, Ollama
   site keys, usage rollups,         content, tickets, usage_log,   via chatbot.ChatBot only
   billing state, operator audit     settings, audit …)
                                              │
                                    Workers: ticket outbox, usage rollup, backups, retention purge
                                              │
                                    Billing provider (Stripe Billing meter events)
```

### 5.4 Tenant resolution and context

- **Public chat:** a site key in the widget script (`data-site-key`) or a tenant subdomain maps to a tenant in the control plane. The server checks the request origin against that tenant's allowed origins and sets `frame-ancestors` for that tenant only. Unknown key: stop, no database opened.
- **Staff:** OIDC login, then a `memberships(user, tenant, role)` lookup. A user may belong to several tenants and picks one. Roles: owner, admin, editor, viewer, translator.
- **TenantContext:** set once at the top of every script run or request (contextvars, per thread). `db.connect()` reads it to choose the file. Reading it when it is not set raises an error, never falls back to a default.
- **Rule:** no module-level cache may hold tenant data: the `functools.cache` Anthropic and Gemini clients are fine (platform keys), but anything keyed by settings or content must include the tenant id.

### 5.5 Settings and secrets

- Replace process-global mutation by a per-tenant lookup behind the existing `config.X` call sites (a module-level `__getattr__` reading the TenantContext), so the roughly 99 call sites do not all change at once.
- Per-tenant overrides already fit the per-tenant database (`settings_values`, `settings_revisions`). Add a platform layer: plan limits that a tenant cannot override (quotas, allowed models, features).
- Secrets: platform keys stay in the environment. A tenant's own provider key (bring your own key, an enterprise option) is encrypted at rest with a key from the environment or a key service. This needs a new dependency (`cryptography`): ask first.

### 5.6 Prompting per tenant

- `identity(lang)` becomes `identity(lang, profile)` with the tenant's assistant name, company name and one-line description. Keep it short (CLAUDE.md: system prompt is identity only).
- Knowledge, examples and guardrails stay in the tenant's content tables. Ship neutral starter templates (retail, services, clinic) instead of telematics.
- Locale packs: redaction patterns, safety keywords and handoff keywords by country or language (Greek pack = today's behaviour). A tenant with no pack gets generic patterns (email, card, generic phone).
- Freeze the identity text version on each conversation, the way the seed renderer version is frozen, so an edit does not change a running chat.

### 5.7 Metering and billing

- `usage_log` already stores tokens and cost per model call with the price frozen. Add a nightly rollup per tenant into the control plane: conversations, messages, cost, by day.
- Quotas are checked at the same place as the existing budget and rate checks (`limits.py`), at tenant level: soft limit sends a warning, hard limit pauses the AI (customers still reach a person).
- Billing: Stripe Billing with a meter for conversations above the allowance; plan changes by webhook. A failed payment moves the tenant to read-only after a grace period; the chat shows the "talk to a person" path, never an error. (New dependency `stripe`: ask first. A hand-written REST client with urllib is the alternative.)

### 5.8 Chat runtime and scale

- Streamlit keeps a session per visitor. That is fine for tens of tenants with modest traffic; it is the first thing to break at hundreds of tenants with busy sites. I could not find a source that gives its concurrency limits, so load-test it before choosing.
- Plan: phase 1 keeps Streamlit for chat and staff pages. Phase 3, triggered by a measured limit, adds a small chat API (FastAPI with streaming) behind the same `chatbot.ChatBot`, and a plain JavaScript widget that talks to it instead of an iframe. The staff portal can stay in Streamlit.
- Custom domains per tenant are not possible on Streamlit Community Cloud; self-host behind your own proxy.

### 5.9 Isolation guarantees and tests

1. A two-tenant test fixture is the default for every new test that touches data.
2. Property test: run every `db.py` function under tenant A, then assert tenant B's file is byte-identical.
3. A test that fails the build if code opens a SQLite file other than through `db.connect()`.
4. A test that every page and every entry point sets the TenantContext before any data access.
5. Operator impersonation is read-only by default and writes an audit row visible to the tenant.

### 5.10 Compliance

- **EU AI Act, Article 50:** users must be told they are talking to an AI before or at the start of the chat. Eva already shows this; make the text per tenant and per language, with the wording reviewed by counsel. Penalties quoted by law firms go up to 15 million EUR or 3% of turnover.
- **GDPR (general knowledge, not covered by my sources, have counsel confirm):** the tenant is normally the controller of its customers' chat data and Eva the processor. That needs a data processing agreement, a published sub-processor list (Anthropic, Google, hosting), EU hosting for EU tenants, and tenant-level export and deletion.
- Chat images are sent to the model unredacted today (documented open item); decide per plan whether to allow images.

### 5.11 Rules in CLAUDE.md that must change

- "DB file is DB_PATH" becomes "one control-plane file plus one file per tenant under `TENANT_DIR`".
- "Staff pages: allowlists from env" becomes membership rows; env keeps only the platform operators.
- "Secrets set by an admin on Admin > Settings in plain text" is replaced by encrypted per-tenant secrets.
- "Read config values as config.X" stays, but resolves per tenant.
- "Never read, print or commit DB contents" extends to every tenant file and the control plane.
- Add: "Never open a tenant database except through db.connect() with a TenantContext."

## 6. Metrics that decide whether this works

- Time from signup to first correct answer (target under 30 minutes, hypothesis).
- Share of conversations resolved without a person (use the existing scoring).
- Paying tenants after a 30-day trial; cost per conversation; support minutes per tenant per month.
- Tenant-isolation test failures (target zero, blocks release).

## 7. Risks

| Risk | Mitigation |
|---|---|
| Crowded market, price pressure from bundled AI (Zendesk, HubSpot) | Narrow beachhead, governance and local-language wedge |
| Cross-tenant data leak | File-per-tenant, context that fails closed, isolation tests, no tenant data in process caches |
| Streamlit does not scale | Measure; chat API in phase 3 |
| One tenant's abuse costs money | Per-tenant quotas, rate limits, hard caps, platform keys never exposed |
| Prompt injection through a tenant's own uploaded content or a customer's message | Existing output checks and redaction stay; per-tenant guardrail items; tenant admins cannot edit platform safety rules |
| Single node is a single point of failure | Backups per tenant, restore test, planned move off one node |

## 8. Validation before the full build

1. Run Phase 0 and 1 of `PROMPTS.md` (about the first five prompts) to get two or three real tenants on one deployment.
2. Recruit 10 design partners; offer free use for 60 days in return for weekly feedback and a price conversation.
3. Decide on Phase 2 only if at least 4 of 10 say they would pay and time-to-first-answer is under an hour.

## 9. Open decisions for the owner

1. Beachhead market and country (affects locale packs and sales).
2. Brand: keep "Eva" as the product name, or each tenant names its assistant (my advice: tenant picks the assistant name; the product name is separate).
3. Hosting: one EU region on a single server for now?
4. Dependencies to approve when reached: `stripe` (or a urllib client), `cryptography`, a crawler (or an urllib crawler for static sites).
5. Free trial or free tier, and the cap on it.
6. Counsel review of the terms, the DPA and the AI disclosure wording.

## Sources

- Pricing (vendor blogs and indexes, not price pages): [Intercom pricing comparison](https://fin.ai/learn/ai-customer-service-agent-pricing-comparison), [Macha pricing index](https://www.getmacha.com/blog/ai-customer-support-pricing-index-2026), [eesel pricing roundup](https://www.eesel.ai/blog/ai-customer-service-pricing). Tidio, Chatbase and the new Zendesk rate were not found.
- Tenancy: [AWS decision matrix](https://docs.aws.amazon.com/prescriptive-guidance/latest/saas-multitenant-managed-postgresql/matrix.html), [Turso on database-per-tenant](https://turso.tech/blog/multi-tenancy-at-scale), [SQLite per-user files vs row-level](https://dev.to/helperx/multi-tenant-data-isolation-in-sqlite-per-user-database-files-vs-row-level-5glm). Blogs and a vendor; no benchmark.
- EU AI Act: [Commission news item](https://commission.europa.eu/news-and-media/news/safer-and-more-transparent-ai-2026-08-02_en), [Article 50 guide](https://artificialintelligenceact.eu/transparency-rules-article-50/).
- Usage billing: [Stripe usage-based billing](https://stripe.com/billing/usage-based-billing) (vendor).
- Streamlit hosting limits: [Community Cloud limits](https://docs.streamlit.io/streamlit-community-cloud/troubleshooting).
