# Data API: per-turn cost (API prompt 4)

Budget agreed 2026-12-12 (docs/api/DESIGN.md 6.4a): the API adds at most 150 ms p95 to a chat turn, one call is at most 15 ms p95 (same host or
region), and a plain first turn makes at most 13 API calls (about 31 db calls direct, today).

## What is measured, and what is not

`python tools/perf/api_overhead.py --turns 200` runs the chat's routed calls for one turn (8 calls) through `db` and through
`store` -> `eva_api` in one process (test client, SQLite, a Windows development machine, a throw-away database). The difference is
the API layer itself: routing, auth, proof check, JSON codec, middleware, plus the test client. It has **no network**.
Not measured here: PostgreSQL, two processes, a real network, concurrent customers.

## Result (2026-12-13)

| | p50 | p95 | p99 |
|---|---|---|---|
| direct, one turn (8 db calls) | 26.9 ms | 30.3 ms | 34.0 ms |
| through the API, one turn | 98.2 ms | 105.8 ms | 117.5 ms |
| added by the API, one turn | 71.1 ms | 78.6 ms | 91.0 ms |
| added per call | 8.9 ms | 9.8 ms | |

No network latency is included or extrapolated here. The in-process test client and SQLite measurements do not establish production
latency; PostgreSQL, a real network, and concurrent customers could change the result.

## Prompt 7 run (300 sequential turns)

`python tools/perf/api_overhead.py --turns 300` was run against a temporary SQLite database using the in-process API test client.
Each turn exercises 8 routed calls. Reported throughput is sequential turns per second, derived from the summed per-turn timings;
it is not concurrent-load capacity.

| | p50 | p95 | p99 | Throughput |
|---|---:|---:|---:|---:|
| direct, one turn | 28.9 ms | 32.4 ms | 36.3 ms | 34.0 turns/s |
| through the API, one turn | 102.9 ms | 113.4 ms | 146.7 ms | 9.5 turns/s |
| added by the API, one turn | 73.9 ms | 84.8 ms | 113.5 ms | — |
| added per API call | 9.23 ms | 10.60 ms | — | — |

Re-run with `--postgres` (a throw-away database on the `eva-pg16-perf` container, same in-process client): direct p50/p95/p99
31.4 / 34.0 / 42.9 ms, through the API 110.2 / 118.8 / 135.0 ms, added 79.0 / 84.8 / 100.4 ms (9.9 / 10.6 ms per call), 31.5 vs 9.0 turns/s.
The in-process client is not a network: the next section is.

## Real HTTP, separate process, concurrent clients (prompt 7)

`python tools/perf/api_http.py --turns 60 --clients 1,4,8 --workers 1,2 --postgres` starts `uvicorn eva_api.app:create_app --factory` as
its own process on 127.0.0.1 and drives it with the real store client (httpx, keep-alive), N threads, one chat each, 8 routed calls per turn.
Same Windows 11 laptop for server, PostgreSQL 16 (Docker) and load generator, so they compete for the same cores. Per-turn latency:

| PostgreSQL | p50 | p95 | p99 | throughput |
|---|---:|---:|---:|---:|
| direct, 1 client | 31.1 | 36.8 | 37.8 | 31.7 turns/s |
| API, 1 worker, 1 client | 150.4 | 160.7 | 168.1 | 6.6 |
| API, 1 worker, 4 clients | 176.6 | 199.3 | 223.1 | 22.4 |
| API, 1 worker, 8 clients | 273.0 | 322.1 | 348.0 | 28.8 |
| API, 2 workers, 1 client | 152.4 | 171.6 | 913.8 | 6.0 |
| API, 2 workers, 4 clients | 187.2 | 209.7 | 219.4 | 21.2 |
| API, 2 workers, 8 clients | 270.9 | 324.8 | 347.8 | 29.0 |

- **Added by the API for one customer: about 124 ms p95 per turn (160.7 - 36.8), 15.5 ms per call.** The per-turn budget (150 ms) is met
  with little margin; **the per-call budget (15 ms) is missed by 0.5 ms; and with 4 and 8 concurrent clients the turn is 199 and 322 ms p95
  in total, which is over the budget on this machine.** Not a figure for production: **half of it is this machine's HTTP floor.** A no-op
  `GET /healthz` over the same loopback costs 6.5 ms p50 (7.8 ms p95), an authenticated read 12.0 ms (14.7 ms). A Linux host in the
  same region is expected to be well below that; this was not measured.
- **Two workers did not help** (29.0 vs 28.8 turns/s at 8 clients). The load generator and PostgreSQL share the cores and the turn is
  eight sequential calls, so the generator is probably the limit. This run cannot tell. **Workers stay at the documented default (2 on
  PostgreSQL, 1 on SQLite) and the pool at `DB_POOL_MAX`; neither is tuned.** Tune on the production topology.
- SQLite, `--workers 1`, 8 clients: p50 180.7 ms, p95 814 ms, p99 10.3 s. One writer file: SQLite is for development and tests, not for
  concurrent customers behind the API.
- **The batched read (`GET /v1/conversations/{id}/context`) is not added.** Per-call cost is mostly the transport floor, so fewer calls
  would help, but the figure that would justify it (a same-region Linux run) is not in hand. Revisit if that run is over budget.
- **Found and fixed:** the client and uvicorn both close an idle connection after 5 s; a request meeting the close in flight raised
  `RemoteProtocolError`. GETs and keyed writes retry, the unkeyed rate-limit check that starts every turn does not. The store client
  now closes idle connections after 2 s (`KEEPALIVE_EXPIRY_S`), tested.
- Not measured: a second host or a real network, a Linux server, a longer soak, more than 8 clients, the staff portal routes.
