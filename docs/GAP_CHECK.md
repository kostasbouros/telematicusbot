# Gap check: docs/BEST_PRACTICES.md compared with the repository

Checked against the code on 2026-12-06. The report's "Gap in Eva" lines were written from the CLAUDE.md summary only. This file records what is actually in the code. "Migration" is what each enhancement would append to `db.MIGRATIONS` (the schema was at version 6 when this was written). Since then, migration 7 has implemented S1 and C2; their rows below are updated.

Status key: **gap**: nothing in the code yet. **partly**: some of it exists. **done**: already true.

## Where the repository differs from the report

- **The Anthropic SDK is wired directly.** The report suggests it might not be. `anthropic>=2.0` has been in requirements.txt from the start; the 2026-12-05 approval in CLAUDE.md covers only the dependencies added later. See "Providers really wired" below.
- **Prompt caching already exists (K2).** There is a cache breakpoint at the end of the seed (prompts.py:65) and automatic caching of the conversation (chatbot.py:191). Cache read and write tokens are logged (usage_log, migration 5).
- **usage_log is richer than the report assumed (O1).** It already has `cache_read_tokens`, `cache_write_tokens`, `estimated` (migration 5) and `reason`, the routing reason (migration 6).
- **The golden set has 23 cases, not 20 (V1).** 11 are Greek and 12 English.
- **The admin pages are password-gated (S4).** They use a shared `STAFF_PASSWORD` with a constant-time compare (staff.py:11-19). The gate is not OIDC.
- **Failover exists (O2).** If a model fails before any text or tool call, the next ranked model takes the turn (chatbot.py:236).
- **The user message is not saved before the model call (O5).** The whole turn is saved at the end (chatbot.py:268) and rolled back on error (chatbot.py:258).

## Enhancements

| Id | Status | Evidence | Migration it would need |
|---|---|---|---|
| C1 Deterministic safety pre-check | gap | Escalation is model-chosen only (config.py `escalate_to_human`). The Haiku screen (guardrails.py:102) is an LLM, not keywords. The theft rule exists only as prompt content (knowledge/guardrails.md:8). | Flag column on `messages` for canned turns |
| C2 Handoff triggers, human button | **done** (migration 7), open items in OPEN_ITEMS.md | A persistent "Talk to a person" button calls `ChatBot.request_human` with no model call. Code triggers run after each turn (chatbot.py `_after_turn`): human request, billing dispute, cancellation or refund (guardrails.py `handoff_category`), tool failure, and 3 unresolved turns in a row (an offer appears after 2). The ticket payload is in `handoff_tickets.payload`; the trigger is in `conversations.handoff_reason`. Hours come from the "Business hours" content item. There are no human-agent messages to label (no staff-reply channel). The C1 categories are not included: C1 is still open. | `conversations.handoff_reason`, `handoff_tickets.payload` (added) |
| C3 Grounding contract | **done** (migration 9), open items in OPEN_ITEMS.md | A new content item "Grounding" (Guardrails) holds the "I don't know", verbatim-figures, entitlement and same-message handoff rules. "Give typical timings only as usually" is gone from knowledge/guardrails.md (fresh databases only). The content item "Unverified [CONFIRM] items" is an admin radio: `exclude` drops lines that contain [CONFIRM] from the seed, `mark` sends them as before. It is frozen with the revision ids, so a resumed chat keeps its seed. Chats from before have no setting and render as before. `guardrails.ungrounded_figures` checks each reply's amounts and durations against the seed and the turn's tool results. The result goes in `messages.grounding_flags` and the "Unsupported figures" queue in pages/feedback.py. Stored text is never changed. | `messages.grounding_flags`, `grounding_reviewed_at` (added) |
| C4 Structured ticket creation | partly | Strict tool schema with enums (config.py `_tool`, `strict: True`). Phone and plate checks are in tools.py. Language comes from the session (chatbot.py `handle_tool_use`). There is no confirmation step, idempotency key or per-conversation cap. | Idempotency key column on `handoff_tickets` |
| C5 Greek handling | partly | The language line comes from the toggle (prompts.identity). The plate regex accepts Greek or Latin letters (guardrails.py `_PII`) but does not normalise them to one key. There is no glossary and no Greeklish rule. The golden set is 48% Greek, against about 69% in the corpus. | none (content), or a plate key column if plates are stored |
| K1 Knowledge governance, publish step | partly | Revisions are append-only (db.py `add_revision`) and items are archived, never deleted (`active` flag). There is no status, verification date, expiry or publish pointer. | Columns on `content_revisions` or `content_items`, and a publish pointer table |
| K2 Prompt caching, deterministic render | partly | Breakpoints at prompts.py:65 and chatbot.py:191. Revision ids are frozen per conversation. There is no seed renderer version, so changing `seed_messages` would change old chats. | `conversations.renderer_version` |
| K3 Stuffing versus RAG rule | partly | The admin page shows prompt size in characters and approximate tokens (pages/admin.py:34). There is no threshold warning and no `search_knowledge` tool. | none for the warning; an FTS5 table for retrieval |
| K4 Citations, provenance | gap | Entry ids used are not logged anywhere. | Used-entry ids column on `messages` |
| S1 AI disclosure (Art. 50) | **done** (migration 7); the wording is a [COUNSEL] placeholder | The notice is the first item of every chat, in one language, from i18n.py only, with role="note" and an aria-label. The header subtitle repeats it. It is display-only. `conversations.disclosure_shown_at` is set on new chats. The "AI identity" content item covers "are you a bot?". The assistant avatar is now a robot icon. Golden eval cases for honesty are not added yet (no live evals run). | `conversations.disclosure_shown_at` (added) |
| S2 GDPR, provider terms, minimisation | partly | (a) **Done in this change:** Gemini needs `GEMINI_PAID_TIER_CONFIRMED`. (b) Redaction covers email, VIN, phone, card and plate (guardrails.py `_PII`), but not IMEI, device id, coordinates, names or addresses. (c) usage_log holds no text (db.py migration 5): done. (d) The only hard delete is `purge_older_than` (db.py:291). There is no DSAR export and no WAL checkpoint. | (d) an erasure audit table |
| S3 Prompt injection, content hygiene | partly | Knowledge is wrapped in `<knowledge>` tags with escaped attributes (prompts.task_instructions); the body is not escaped. An opt-out Haiku jailbreak screen is logged (guardrails.py:102). There is no save-time scan. Model text goes through `st.write`/markdown; `unsafe_allow_html` is used only on static CSS and i18n strings (app.py:118, 122, 141, 189, 190). | none |
| S4 Tool and admin access | partly | Shared password with constant-time compare (staff.py:19). Tool identity and language come from the session. There are no roles, no idle timeout and no `tool_audit` table. | `tool_audit` table |
| S5 Abuse, minors, medical, legal | partly | Theft and emergency rules are in the content (knowledge/guardrails.md:8). Nothing on minors, medical, legal or insurance, and no must-pass cases. | none (content) |
| V1 Eval foundation | partly | 23 cases with fields id, language, faq, input, expected (evals/cases.jsonl). The judge is FAST_MODEL, the same Haiku that answers simple turns (evals/run_evals.py:42). There is no case schema, `eval_runs` table or deterministic checks. | `eval_runs` table |
| V2 Online KPIs, weekly review | partly | Ratings, reply feedback, outcomes (db.py:283) and accuracy stats (db.py:402); usage and audit page (pages/audit.py). There is no `reviews` table or tag taxonomy. | `reviews` table |
| V3 Lessons lifecycle | partly | Lessons come from approved feedback (db.py:369), can be retired (db.py:397), and their ids are frozen per conversation. There is no status, owner, expiry, cap or linked case. | Columns on `lessons` |
| V4 Experimentation | gap | No variant id anywhere. | `variant_id` on `conversations` and `usage_log` |
| O1 usage_log as the trace | partly | It has cache tokens, `estimated`, `reason`, and cost frozen at call time. Failed turns still log usage (chatbot.py:259). There is no attempt_no, status, ttft, request id, price_version or returned model id. | `ALTER TABLE usage_log ADD COLUMN …` (the report's list) |
| O2 Retries, failover, partial streams | partly | Pre-reply fallback down the ranked list (chatbot.py:236-256). There is no error classification, breaker, turn deadline or partial status. routing.rank does not model the Haiku over-100k price step (config.py shortcut comment). | `messages.status` for partial replies |
| O3 Cost budgets, abuse limits | partly | MAX_INPUT_CHARS (config.py:27), MAX_TOOL_ROUNDS (config.py:24) and MAX_TOKENS exist. There are no daily or monthly caps, loop guard or rate limit. | A rate-limit table, if it is kept in SQLite |
| O4 Model pinning, retirement | partly, **done in this change** | Ids are explicit (no "latest"). `retire_after` and `replacement` are now on every MODELS entry, with warnings at startup and on the admin page. No config names claude-sonnet-4-5 (grep). The returned model id is not stored yet (O1). | none |
| O5 Durability, backups, degraded mode | partly | WAL, foreign keys, busy_timeout and short-lived connections (db.py `connect`). The user message is not saved first (chatbot.py:258, 268). There are no backups and no degraded mode. | `messages.status` (shared with O2) |
| O6 Leaving Streamlit or SQLite | gap (decision item) | Streamlit plus SQLite. No load test or trigger metrics, which depend on O1. | none |

## Providers really wired

| Provider | SDK (requirements.txt) | Where calls are made | Enabled when |
|---|---|---|---|
| Anthropic | `anthropic>=2.0`, a base dependency since the start | chatbot.py:45 builds `anthropic.Anthropic()` from the environment. Replies use `client.beta.messages.stream` (chatbot.py:305), with the thinking-binding beta and adaptive thinking. The screen uses `client.messages.create` (guardrails.py:102). | Always: `FAST_MODEL` (tier 1) and `MODEL` (tier 2). Missing ids are priced as Sonnet. |
| Gemini | `google-genai>=1.30` | providers.GeminiStream, with the SDK imported lazily. The SDK reads `GEMINI_API_KEY` or `GOOGLE_API_KEY`. | `GEMINI_API_KEY` set **and** `GEMINI_PAID_TIER_CONFIRMED=true`. routing.rank excludes Gemini without the flag, and GeminiStream refuses as a second line of defence. |
| Ollama | `ollama>=0.5` | providers.OllamaStream | `OLLAMA_HOST` set |

Only `chatbot.ChatBot` calls providers.py. app.py does not import anthropic for generation.
