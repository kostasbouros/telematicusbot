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

## Legal (for counsel; not decided here)

- The AI disclosure wording and placement (S1, Art. 50): see the table above.
- The DPA with Anthropic and the transfer impact. The documents read list no EU inference region.
- Everything in the "Items for legal counsel to confirm" table in docs/BEST_PRACTICES.md, which this file does not repeat.
