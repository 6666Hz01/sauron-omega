# SAURON OMEGA — API Contract

Base URL: same origin as the PWA. No CORS is emitted. The machine-readable
contract is [`docs/openapi.json`](openapi.json), also served at
`GET /api/openapi.json` and `GET /openapi.json`.

## Authentication

1. `POST /api/auth/login` with `{"token": "..."}` and header
   `X-Sauron-Request: 1`.
2. The server returns an `HttpOnly`, `SameSite=Strict` session cookie.
3. Mutating browser requests must include `X-Sauron-Request: 1`.
4. `Authorization: Bearer <owner token>` is accepted for non-browser clients.

`GET /api/health` and `GET /api/openapi.json` are public. Every other `/api/`
route requires an owner session or bearer token. If `SAURON_API_TOKEN` is not
configured, the API fails closed with HTTP 503.

Error shape:

```json
{"error": {"code": "invalid_request", "message": "..."}}
```

## Routes (implemented)

| Method | Route | Purpose |
|---|---|---|
| GET | `/api/health` | Public liveness; no secrets |
| GET | `/api/openapi.json` | Public OpenAPI contract |
| GET | `/api/auth/session` | Session state |
| POST | `/api/auth/login` | Exchange owner token for a cookie |
| POST | `/api/auth/logout` | Clear the cookie |
| GET | `/api/system` | Redacted system status and limits |
| GET | `/api/capabilities` | Truthful capability ledger |
| GET | `/api/settings` | Editable non-secret runtime settings |
| POST | `/api/settings` | Save bounded settings; restart required |
| GET | `/api/config` | Redacted configuration |
| GET | `/api/missions` | List missions (`limit`, `status`, `kind`) |
| POST | `/api/missions` | Submit a mission |
| GET | `/api/missions/<id>` | Mission, evidence and hash-chain verification |
| POST | `/api/missions/<id>/approve` | Record owner approval |
| POST | `/api/missions/<id>/cancel` | Cancel a pending/blocked mission |
| GET | `/api/evidence/<id>` | Evidence chain for one mission |
| POST | `/api/plans` | Validate or model-propose a plan, then queue missions |
| POST | `/api/engine/run` | Run a bounded queue cycle |
| GET | `/api/agents` | Real agent registry/catalogue |
| GET | `/api/alerts` | Operator alerts |
| GET | `/api/governance` | Policies and pending approvals |
| GET | `/api/knowledge` | Verified knowledge search (`q`) |
| GET | `/api/research` | External evidence view |
| GET | `/api/councils` | Council sessions |
| POST | `/api/councils` | Queue a council session |
| GET | `/api/chat/status` | Provider availability |
| POST | `/api/chat` | Ephemeral model chat; not evidence |
| POST | `/api/jarvis` | Deterministic owner command console |
| GET | `/api/development` | Honest development capability gap |
| GET | `/api/evolution` | Honest evolution capability gap |
| GET | `/api/events` | Recent audit events |
| GET | `/api/events/stream` | SSE snapshot stream |

There is no `/api/auth/rotate`, `/api/agent-catalog` or `/api/research/radar`
in this build. Do not design against those paths.

## Mission submission

```json
{
  "text": "Probe the public status page",
  "kind": "http_probe",
  "payload": {"url": "https://example.com/"},
  "dedupe_key": "status-page-2026-12-19",
  "priority": 0,
  "max_attempts": 3
}
```

Allowed kinds are returned by `GET /api/system` (`allowed_kinds`). Financial
kinds are rejected. Consequential kinds require recorded owner approval.
`http_probe` accepts only `GET`, public HTTP(S) URLs, no embedded credentials
and no credential-looking query parameters.

`openalex_search` requires a `query` of 1-200 characters and an optional
`limit` of 1-10. It calls the fixed public host `https://api.openalex.org/works`
and records normalized external evidence; no API key is used.

The response contains `mission`, `created` and `submitted_by`. `created: false`
means the dedupe key already existed; the existing mission is returned.

## Mission status semantics

| Status | Meaning |
|---|---|
| `pending` | Queued, not executed |
| `running` | Claimed under a lease |
| `executed` | Worker result and evidence persisted; not yet evaluated |
| `verified` | Independent evaluator and auditor accepted the evidence |
| `no_change` | Evidence matched previously verified external evidence |
| `rejected` | Evidence or contract check failed |
| `failed` | Execution failed or retries exhausted |
| `blocked` | Governance or missing capability stopped execution |
| `cancelled` | Owner cancelled before execution |

A successful HTTP response from `/api/engine/run` does not mean a mission was
verified. Read `reports[].state`, `reports[].outcome` and
`mission_detail.chain_ok`.

## JARVIS commands

`POST /api/jarvis` with `{"message": "status"}`. Deterministic commands work
without a model:

```text
help | status | capabilities | agents | alerts | governance
knowledge [query] | research | councils | settings
missions [limit] | mission <id> | evidence <id> | prove <id>
probe <url> | openalex <query> | plan <goal> | run [1-5]
approve <id> | cancel <id> [reason] | chat <text>
```

Unknown text falls back to the configured model only when one exists. JARVIS
never executes shell, file or deployment operations. A consequential word such
as `deploy` is refused.

## Settings payload

`GET /api/settings` returns a schema with `name`, `type`, `minimum`,
`maximum`, `current` and `override` for each mutable field.

`POST /api/settings`:

```json
{"values": {"http_timeout": 9, "max_response_bytes": 4096}}
```

Only bounded, non-secret operational fields are accepted. The response is:

```json
{"saved": true, "restart_required": true, "values": {...}}
```

Secrets, provider credentials, owner tokens, D1 credentials, filesystem paths,
network-security toggles and the kill switch are not mutable through this
endpoint. Set `SAURON_KILL_SWITCH=true` in the environment and restart to stop
execution.

## Capability ledger

`GET /api/capabilities` returns items with `capability`, `status`, `evidence`,
`limitation` and `real_service_verified`. Allowed statuses:

`IMPLEMENTED`, `TESTED`, `REAL_SERVICE_VERIFIED`, `BLOCKED`,
`NOT_IMPLEMENTED`, `NOT_MEASURED`.

A green local test does not imply `REAL_SERVICE_VERIFIED`.
