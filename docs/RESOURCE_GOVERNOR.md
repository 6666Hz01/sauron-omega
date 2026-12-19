# SAURON OMEGA — Resource Governor

The governor is a set of enforced bounds, not a separate billing service. All
values below are checked in code or in the database contract.

## Request bounds

| Resource | Limit | Enforcement |
|---|---|---|
| API request body | 64 KiB | `sauron/api.py` `MAX_BODY_BYTES` |
| Mission text | 4,000 chars | `SauronService._prepare_submission` |
| Mission payload | 16 KiB JSON | `_prepare_submission` |
| Mission list | 1-200 rows | API query validation and store clamp |
| Events list | 1-200 rows | API/store clamp |
| Login attempts | 5 per 60 s per client | `LoginRateLimiter` |
| Session lifetime | 300-604800 s | `Settings`/`SessionManager` |
| SSE window | 5-120 s | `SAURON_SSE_SECONDS` |

## Execution bounds

| Resource | Limit | Enforcement |
|---|---|---|
| API engine cycles | 1-5 | `SauronService.run_engine` |
| CLI cycles | 0-100 | `cmd_run` |
| Auto-runner missions | 1-5 per interval | `AutoRunner` and settings |
| Auto-runner interval | 1-3600 s, `0` disables | `Settings.validate` |
| Mission attempts | 1-10 | store validation |
| Claim lease | 30-86400 s | settings validation |
| Retry backoff | base > 0; cap >= base | orchestrator/settings |
| HTTP probe timeout | 1-60 s per request | worker clamp |
| Probe response | 1-10,000,000 bytes | `SAURON_MAX_RESPONSE_BYTES` |
| Provider HTTP attempts | 1-10 | `http_max_retries` |
| Provider/model timeout | 1-120 s | `llm_timeout` |
| Engine concurrency | one cycle per process | `_run_lock` |
| Kill switch | execution off | `SAURON_KILL_SWITCH` |

## Failure behavior

- A worker exception becomes a bounded failure; it cannot crash the process.
- A missing provider returns `blocked`, not a fabricated answer.
- A missing D1 configuration fails closed.
- A stalled lease is recovered by the next cycle; retries stop at the configured
  maximum.
- The auto-runner skips when another cycle holds the lock and records its last
  error in `/api/system`.

## Not implemented

There is no distributed quota service, per-tenant budget, token accounting,
billing integration or cluster-wide concurrency control. Remote D1 concurrency
has not been measured. GitHub Actions is not a 24/7 execution server.

## Measurement

`GET /api/system` exposes the active limits, counts and autonomy state.
`GET /api/events` exposes lifecycle events. Neither is a billing ledger.
