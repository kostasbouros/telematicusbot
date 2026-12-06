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

## Legal (for counsel; not decided here)

- The AI disclosure wording and placement (S1, Art. 50). The current subtitle "Virtual support assistant" is likely not enough.
- The DPA with Anthropic and the transfer impact. The documents read list no EU inference region.
- Everything in the "Items for legal counsel to confirm" table in docs/BEST_PRACTICES.md, which this file does not repeat.
