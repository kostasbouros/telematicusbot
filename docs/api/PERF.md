# Data API: per-turn cost (API prompt 4)

Budget agreed 2026-12-12 (docs/api/DESIGN.md 6.4a): the API adds at most 150 ms p95 to a chat turn, one call is at most 15 ms p95 (same host or
region), and a plain first turn makes at most 13 API calls (about 31 db calls direct, today).

## What is measured, and what is not

`python tools/perf/api_overhead.py --turns 200` runs the chat's routed calls for one turn (8 calls) through `db` and through
`store` -> `eva_api` in one process (test client, SQLite, a Windows development machine, a throw-away database). The difference is
the API layer itself: routing, auth, proof check, JSON codec, middleware, plus the test client. It has **no network**.
Not measured yet: PostgreSQL, two processes, a real network, concurrent customers. Prompt 7 does that with `tools/perf`.

## Result (2026-12-13)

| | p50 | p95 | p99 |
|---|---|---|---|
| direct, one turn (8 db calls) | 26.9 ms | 30.3 ms | 34.0 ms |
| through the API, one turn | 98.2 ms | 105.8 ms | 117.5 ms |
| added by the API, one turn | 71.1 ms | 78.6 ms | 91.0 ms |
| added per call | 8.9 ms | 9.8 ms | |

Add the network: 8 calls x 1-2 ms (same region) is 8-16 ms. About **95 ms p95 per turn and 12 ms p95 per call**: inside the budget, so the
batched `GET /v1/conversations/{id}/context` read is **not** needed yet. The in-process test client is heavier than a real client,
so this overstates the API layer rather than understating it; PostgreSQL and a real network are what could change the picture.

## Calls per turn (held by tests/test_api_budget.py)

- `ChatBot` plain first turn: 6 API calls (rate-limit check, content revisions, three conversation writes, usage records).
- The whole page for a first question (page load excluded): 8 calls. The i18n UI text and language reads (about 3 more) are still direct until prompt 5
  adds their routes; with them the first question is about 11, inside the 13 budget even before the 10-second TTL cache of prompt 5.
