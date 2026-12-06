# Open items

These are not decided. Each one needs a person to confirm it. In code, `[CONFIRM]` (config.CONFIRM) marks a placeholder.

## Model lifecycle (config._LIFECYCLE)

| Item | Placeholder in code | Who confirms |
|---|---|---|
| Retirement dates for claude-haiku-5-5, claude-sonnet-5-5 and claude-opus-5-5 | `None` (no retirement announced) | Engineering, from Anthropic's model-deprecations page |
| Successors for claude-haiku-5-5 and claude-sonnet-5-5 | `[CONFIRM] claude-sonnet-5-5` / `[CONFIRM] claude-opus-5-5`. These are the next tier up, not announced successors. | Engineering, after a golden-set run |
| Successor for claude-opus-5-5 | `[CONFIRM]` | Engineering |
| claude-haiku-4-5 retirement date. The report says the deprecations-table row is stale and garbled. | `None` | Engineering, checked on the live page |
| gemini-3.5-flash-lite retirement date and successor | `None` / `[CONFIRM]` | Engineering, from Google's model pages |
| Any model id set from .env that is not in `_LIFECYCLE` | `None` / `[CONFIRM]` | Whoever sets the id adds a row |
| The 90-day warning margin (routing.RETIREMENT_WARNING_DAYS). It is the report's inference, not a source. | 90 | Product or engineering |

## Gemini paid tier (S2a)

- Is the Google account on paid Gemini API terms? `GEMINI_PAID_TIER_CONFIRMED` stays false until someone confirms this from the billing console. The flag records a human decision. Code cannot check it.
- Is `GOOGLE_API_KEY` or Vertex AI ever used instead of `GEMINI_API_KEY`? The flag gates any key, but the deployment should be documented.
- **Legal:** sign Google's Data Processing Addendum for the paid service, and confirm the transfer mechanism.

## AI disclosure and human route (S1, C2)

| Item | Placeholder in code | Who confirms |
|---|---|---|
| **[COUNSEL]** AI disclosure wording and placement: the notice above every chat, the header subtitle and the screen-reader label | i18n.py `disclosure`, `subtitle`, `disclosure_label` (EL and EN) | Legal counsel |
| **[COUNSEL]** The honesty rule Eva follows when asked "are you a person or a bot?" | Content item "AI identity" (Guardrails, knowledge/ai_identity.md) | Legal counsel, then staff edit it in the admin page |
| **[CONFIRM]** Support hours and response time shown under the request number | Content item "Business hours" (Escalation policy). Its `EL:` and `EN:` lines are hidden while they contain [CONFIRM] | Operations, in the admin page |
| Handoff keyword lists (human request, billing dispute, cancellation or refund). Greeklish is not covered. | guardrails.py `_HANDOFF` | A native Greek speaker, plus support staff, for misses and false positives |
| What counts as an "unresolved" turn, and the limit of 3 in a row (the offer appears after 2). Inference, not a source. | guardrails.py `_UNRESOLVED`, chatbot.py `UNRESOLVED_LIMIT` | Product |
| The website widget's own text (panel status "Virtual assistant · Online", footer) is in static/eva-widget.js, not i18n.py | unchanged | Product and counsel, with the disclosure wording |
| Labelling human-agent messages after handoff: staff cannot reply inside a chat yet, so there is nothing to label | none | Product, if a staff-reply channel is built |
| A code-triggered ticket does not stop a later escalate_to_human, so one chat can get two tickets | chatbot.py shortcut comment | Support staff, if duplicates cause trouble |
| A ticket from the button or a trigger has a phone only if the customer typed one in this session; the banner then asks for it | app.py `handoff_no_phone` | Support staff |

## Safety pre-check (C1, S5)

| Item | Placeholder in code | Who confirms |
|---|---|---|
| **[CONFIRM]** Emergency numbers 112 and 100 (police), and the crisis line 1018 in the self-harm reply | i18n.py `safety_reply`, `self_harm_reply` (EL and EN) | The company's safety owner |
| **[COUNSEL]** Wording of the three canned replies: police first, no promise of tracking or recovery, no location in chat; the self-harm reply; the abuse boundary | i18n.py `safety_reply`, `self_harm_reply`, `abuse_reply` | Legal counsel and the safety owner |
| **[CONFIRM]** Keyword lists (Greek, no-accent, Greeklish, English) for self_harm, violence, followed, accident, theft and abuse | Content item "Safety keywords" (Guardrails, default knowledge/safety_keywords.md). Staff edit it in the admin page; it is never sent to the model | A native Greek speaker, plus support staff |
| Reviewed false positives: 20 benign look-alikes and what they do today (some are accepted hits, e.g. "theft alert" questions in Greek, "collision" alerts, "hit me up") | tests/test_safety.py `LOOKALIKES` | Support staff |
| **[CONFIRM]** Abuse threshold. The first strong insult in a chat is answered by the model. From the second on, each abusive message gets the boundary reply with no model call, and the first of them opens a `high` ticket. The limit of 2 is a judgement, not a source. The count lives in session state, so reopening a chat restarts it | chatbot.py `ABUSE_LIMIT`, knowledge/safety_keywords.md `abuse` | Product and support staff |
| `urgent` ticket urgency is written by code only and is outside the tool enum (low, medium, high). The staff ticket view must sort or highlight it | chatbot.py `_SAFETY_URGENCY` | Support staff |
| There is no customer id (no login). The ticket carries the session's conversation ids and the phone and plate typed in this session | chatbot.py `request_human` payload | Product, if login is added |
| Medical, legal and insurance referral wording (S5) is not part of this change | none | Counsel |

## Grounding contract (C3)

| Item | Placeholder in code | Who confirms |
|---|---|---|
| Decided 2026-12-06: the default is `exclude` ([CONFIRM] text is left out of the seed). Staff can switch to `mark` in the admin radio; the change reaches new conversations only | Content item "Unverified [CONFIRM] items" (Guardrails, default knowledge/confirm_items.md) | Decided; the knowledge owner may revisit (BEST_PRACTICES K1) |
| `exclude` drops whole lines. A marker can sit inside a sentence that otherwise reads as fact, and a bare prefix (`EL: [CONFIRM] Ωράριο…`) would read as fact if only the marker were cut. Cost: the answer lines of FAQ 1, 2, 4–8 and 10 leave the seed, sourced text included (for example "median about 5 days") | prompts.py `_rendered_body` | The knowledge owner. The other option is to cut only `[CONFIRM: …]` notes |
| Hide a flagged reply from the customer? Today: flag and review only. Option: a display filter that, on reload, shows a placeholder with retry and "Talk to a person". The live reply streams before the check runs, so hiding it live would mean buffering the whole reply (no streaming) | not built | Product |
| The customer's own figures are not a source, so Eva repeating "you paid €50" is flagged (noise in the queue, nothing hidden) | chatbot.py `stream_reply` sources | Product |
| The check is seed-wide: a figure counts as sourced if it appears anywhere in the knowledge. The English platform manual mentions many durations (24 and 48 hours, 7 and 10 days, 2 weeks), so a reply using those values passes in any context | guardrails.py `ungrounded_figures` | Engineering, if reviews show misses |
| Only amounts and durations (€, $, %, minutes to years, EL/EN number words up to ten) are checked. Dates ("by 15 March"), bare numbers and unit-less figures in knowledge ("6 for swaps") are not | guardrails.py `_UNITS`, `_NUMBER_WORDS` | Engineering |
| The live database still has "Give typical timings only as 'usually'" in the "Guardrails" item, which conflicts with the verbatim rule. Default content reaches an existing database only as new items | Content item "Guardrails" | Staff, in the admin page |
| Greek wording of the "Grounding" item ("Δεν το γνωρίζω") and of the Greek number words and unit stems | knowledge/grounding.md, guardrails.py | A native Greek speaker |
| Golden cases G1–G4 (price with none in knowledge, "my plan includes Y") are mock-checked in tests only. They have not been judge-graded on a live run | evals/cases.jsonl | Engineering, with an approved live eval run |

## Staff access, injection and tickets (S3, S4, C4)

| Item | Placeholder in code | Who confirms |
|---|---|---|
| **[CONFIRM]** Idle timeout for staff pages (30 minutes) | config.py `STAFF_IDLE_MINUTES` | Security owner |
| **[CONFIRM]** Roles come from email allowlists in `.env`, not from identity-provider group claims (claim names depend on the provider) | config.py `STAFF_EDITORS`, `STAFF_VIEWERS` | IT / identity-provider admin |
| A separate process, port or VPN/proxy allowlist for the staff pages (S4 "prefer") is not built: staff pages share the customer app's host | none | IT / hosting |
| Password mode (`STAFF_AUTH=password`) stays as a development fallback, read-only. Production must run `oidc` | staff.py `_password_gate` | Engineering |
| **[CONFIRM]** Model-made support requests per conversation (3). Safety and code-triggered handoffs are not limited | config.py `MAX_TICKETS_PER_CONVERSATION` | Support staff |
| **[CONFIRM]** "Yes" words that confirm a support request (EN, EL, Greeklish), start of message, ≤ 80 characters. A miss makes Eva ask again | tools.py `_YES` | A native Greek speaker, plus support staff |
| **[CONFIRM]** Instruction-like patterns flagged at content save (EN and EL). Greek phrasing not reviewed by a native speaker | guardrails.py `_INSTRUCTION` | A native Greek speaker, plus the knowledge owner |
| **[CONFIRM]** Leak threshold: a run of 12 words copied from the system prompt or the Guardrails / Escalation policy items withholds a reply. Lower catches more and hides more legitimate replies | guardrails.py `LEAK_WORDS` | Engineering, after reviewing `messages.output_flags` |
| A withheld reply streams until the chunk that trips the check, then the screen shows the fallback. Avoiding that means buffering the whole reply (no streaming) | chatbot.py `stream_reply` shortcut comment | Product |
| The output check treats any phone, plate, email or VIN that is in neither the knowledge nor the customer's own words as foreign. A legitimate company number missing from the knowledge would withhold the reply | guardrails.py `output_flags` | Knowledge owner: put every number Eva may give in the knowledge |
| Greek wording of the two Greek examples ("I don't know", support request with confirmation) | knowledge/example_dont_know.md, example_ticket.md | A native Greek speaker |
| The new "Reference data and tools" guardrail and the four examples reach an existing database as new items, so new conversations only. The live "Tools & escalation" item still says to call create_support_request "once the details are complete" without a readback; the tool now enforces the readback anyway | Content items in Guardrails and Examples | Staff, in the admin page |
| Haiku screen: S3 calls it optional and opt-in. It is already on by default (`SCREEN_INPUTS=true`); left unchanged | config.py `SCREEN_INPUTS` | Product, with an eval run |
| Not built from S3: routing tool-enabled turns to the strongest model, and throttling repeat offenders per session | none | Product / engineering |
| **[COUNSEL]** Retention of `tool_audit` (no argument text, kept after the conversation purge) and of staff emails in `staff_activity` and `content_revisions.actor` | db.py migration 10 | Legal counsel |

## Data minimisation and erasure (S2 b–e)

| Item | Placeholder in code | Who confirms |
|---|---|---|
| **[COUNSEL]** Retention period for each data class (docs/DATA_MAP.md). Today: conversations and everything tied to them after `RETENTION_DAYS` (90); usage, tool audit and erasure log kept for good | `RETENTION_DAYS=90` | Legal counsel |
| **[COUNSEL]** Lawful basis for each purpose: support answers, callbacks, staff audit of IP and browser, feedback and lessons | none | Legal counsel |
| **[COUNSEL]** How staff verify who is asking before an export or erasure. There is no customer login, so a phone or plate match is weak proof | none (the page trusts the editor) | Legal counsel, then support staff |
| **[COUNSEL]** The tooltip on the customer's delete button, which says it is not erasure | i18n.py `delete_help` (EL and EN) | Legal counsel |
| **[COUNSEL]** Is it acceptable to keep conversation numbers in `erasure_log`, and usage and tool-audit rows (no text) after an erasure? | db.py migration 11, `erase_conversations` | Legal counsel |
| Lessons drawn from feedback may quote a customer. They outlive erasure, because old chats need them to rebuild their exact history | db.py `erase_conversations` docstring | Legal counsel and product: retire and reword a lesson by hand if it quotes someone |
| Backups and other copies of the database (O5). Erasure overwrites the live file and truncates the WAL, but not copies | none | Engineering and hosting |
| A theft report's location (coordinates, address) is redacted before it reaches the model and the ticket. Staff learn it by phone | guardrails.py `_PII` | Operations |
| The telematics device serial format. Today a serial is caught only after a cue word ("device id", "serial", "συσκευή") | guardrails.py `[DEVICE_ID]` pattern | Engineering, from the device vendor |
| Name and address coverage. These patterns are cue-based ("my name is", "με λένε", "οδός", "address:"), so a bare name or "Πατησίων 12" is missed. Needs a native Greek reviewer | guardrails.py `_NAME_CUE`, `_ADDRESS_CUE` | A native Greek speaker, plus support staff |
| Erasure finds conversations by conversation number or by ticket phone, plate or name. It does not follow the other chats of the same browser session (`payload.session_conversation_ids`). Staff add those numbers by hand | db.py `find_conversations` shortcut | Support staff, if it is missed in practice |

## usage_log trace and pricing (O1)

| Item | Placeholder in code | Who confirms |
|---|---|---|
| **[CONFIRM]** Haiku 5.5 long-prompt step: does the 100K threshold count cache reads and writes (code: yes), and do cache read and write rates scale with the long input price (code: yes, same ratios)? | config.py `_CLAUDE_LONG`, routing.py `cost` | Engineering, from Anthropic's pricing page |
| **[CONFIRM]** The 1-hour cache write multiplier for the 5.5 family | routing.py `CACHE_WRITE_1H = 2.0` | Engineering, from Anthropic's pricing page |
| **[CONFIRM]** The price table version and who bumps it when any price changes | config.py `PRICE_VERSION = "2026-12-06"` | Engineering |
| Decided in O2 (2026-12-06): the Anthropic SDK runs with `max_retries=0` and Gemini with one attempt per call; ChatBot retries, so every attempt has a usage_log row | chatbot.py `_default_client`, providers.py `_gemini` | Done |
| A failed or interrupted attempt is logged with 0 tokens and $0, even if the provider billed part of a stream | chatbot.py `_NO_USAGE` shortcut | Engineering, if partial-stream costs matter |
| `variant_id` is always NULL until experiments exist (V4) | db.py migration 12 | Product |

## Resilience: retries, breaker, partial replies, persist-first (O2, O5 first half)

| Item | Placeholder in code | Who confirms |
|---|---|---|
| **[CONFIRM]** Which provider error codes mean a spend cap or a billing stop. Until someone fills them in, only HTTP 402 and Anthropic's `billing_error` type disable a provider, and a spend-cap 429 is retried like any other 429 (so it ends at the breaker and failover, not at "disabled"). The tests use a placeholder code | config.py `SPEND_CAP_CODES` (empty) | Engineering, from Anthropic's and Google's error docs |
| **[CONFIRM]** Gemini billing and quota markers: 402 is "disabled", 403 is "non-retryable", and a daily-quota 429 is retried like any 429 | providers.py `classify` | Engineering |
| **[CONFIRM]** How long a provider stays off after a spend-cap or billing error | config.py `PROVIDER_DISABLE_S = 3600` | Engineering / finance |
| **[CONFIRM]** Turn deadline of 25 s, 3 attempts per model, and backoff with base 0.5 s and cap 4 s. The report says "roughly 20–30 seconds"; the other numbers are judgement | config.py `TURN_DEADLINE_S`, `MAX_ATTEMPTS_PER_MODEL`, `BACKOFF_*` | Product (how long a customer waits) and engineering |
| **[CONFIRM]** Breaker opens after 5 failures in 60 s and half-opens after 45 s (the report gives 30–60 s) | config.py `BREAKER_*` | Engineering |
| **[CONFIRM]** At most 6 model calls in flight at once (the notes suggest 4–8). Beyond that, a call waits in a queue until the turn deadline | config.py `MAX_CONCURRENT_MODEL_CALLS` | Engineering, after a load test |
| Breakers, disabled providers and the model-call semaphore live in one process. A deployment with several Streamlit workers would need shared state (for example a small SQLite table) | providers.py `Breaker` shortcut, chatbot.py `_SLOTS` | Engineering, if the deployment scales out |
| The deadline stops new attempts. It does not cut a reply that is already streaming. Anthropic calls get a per-read timeout of the time left (at least 5 s); Gemini and Ollama calls have no per-call timeout | chatbot.py `_stream` | Engineering |
| The customer's message is stored **after** the Haiku screen, not before it. A blocked message is stored as hidden, and stored rows are never edited. The message is lost only if the process dies during the roughly one-second screen call; a screen error already lets the message through | chatbot.py `route` / `stream_reply` | Decided 2026-12-06 |
| A partial reply is stored with `status='partial'`, shown with "The reply was interrupted", and never replayed to a model. A retry reruns the same stored customer message | chatbot.py `_replayed` | Decided 2026-12-06 |
| A browser refresh still starts a new chat: restore works by conversation id within the session only. Surviving a refresh would need a resume token in the URL, which can leak through browser history; that needs counsel | none | Product and counsel, if wanted |
| A retry after a tool chain stays on that chain's model. If that model's breaker stays open, the retry fails until it closes ("Talk to a person" still works) | chatbot.py `retry_turn` | Product |
| If the customer types a new message instead of retrying, the history holds two customer turns in a row. The Anthropic API merges them, and Gemini and Ollama accept them | chatbot.py `stream_reply` | Engineering, if replies suffer |
| Provider request ids are logged for Anthropic only. Gemini and Ollama calls have none | chatbot.py `_request_id` | Engineering |
| Gemini thought signatures: tool calls that Claude made, replayed to Gemini, carry no signature. Gemini checks signatures only for calls made in the current turn, and a tool chain never switches model, so this should not fail. Not checked against a live Gemini call | providers.py `to_gemini` | Engineering, with an approved live test |
| Greek wording of `unavailable_saved`, `retry`, `partial_note` and `queued` | i18n.py | A native Greek speaker |
| Not built (O5 second half): nightly backups and a restore test, degraded mode (a ticket flagged `ai_unavailable`, static contact text, an FTS5 answer tier), and the health-check script. Not built (O2): cascade signals beyond the empty Gemini block, and the tiered-pricing cost correction (a 120k-token estimate) | none | Next phase |

## Legal (for counsel; not decided here)

- The AI disclosure wording and placement (S1, Art. 50): see the table above.
- The DPA with Anthropic and the transfer impact. The documents read list no EU inference region.
- The data map for counsel: docs/DATA_MAP.md.
- Everything in the "Items for legal counsel to confirm" table in docs/BEST_PRACTICES.md, which this file does not repeat.
