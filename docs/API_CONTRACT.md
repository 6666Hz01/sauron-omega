# SAURON OMEGA — API Contract

Base URL: same origin as the PWA. No CORS is emitted.

## Authentication

1. `POST /api/auth/login` with `{"token": "..."}` and header
   `X-Sauron-Request: 1`.
2. The server returns an `HttpOnly`, `SameSite=Strict` session cookie.
3. Mutating requests must include `X-Sauron-Request: 1`.
4. `Authorization: Bearer <owner token>` is accepted for non-browser clients.

Error shape:

```json
{"error": {"code": "invalid_request", "message": "..."}}
```

## Routes

| Method | Route | Purpose |
|---|---|---|
| GET | `/api/health` | Public liveness; no secrets |
| GET | `/api/auth/session` | Session state |
| POST | `/api/auth/login` | Exchange owner token for a cookie |
| POST | `/api/auth/logout` | Clear the cookie |
| POST | `/api/auth/rotate` | Rotate the session secret |
| GET | `/api/system` | Redacted system status and limits |
| GET | `/api/capabilities` | Truthful capability ledger |
| GET | `/api/settings` | Editable non-secret runtime settings |
| POST | `/api/settings` | Save bounded settings; restart required |
| GET | `/api/config` | Redacted configuration |
| GET/POST | `/api/missions` | List or submit missions |
| GET | `/api/missions/<id>` | Mission, evidence and hash-chain verification |
| POST | `/api/missions/<id>/approve` | Record owner approval |
| POST | `/api/missions/<id>/cancel` | Cancel a pending/blocked mission |
| POST | `/api/plans` | Validate or model-propose a plan, then queue missions |
| POST | `/api/engine/run` | Run a bounded queue cycle |
| GET | `/api/agents`, `/api/agent-catalog` | Real agent registry/catalogue |
| GET | `/api/alerts`, `/api/governance`, `/api/knowledge` | Operator views |
| GET | `/api/research`, `/api/research/radar` | Research status |
| GET/POST | `/api/councils` | Council sessions |
| GET | `/api/chat/status` | Provider availability |
| POST | `/api/chat` | Ephemeral model chat |
| GET | `/api/development`, `/api/evolution` | Honest capability gaps |
| GET | `/api/events` | Recent audit events |
| GET | `/api/events/stream` | SSE snapshot stream |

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

Secrets, provider credentials, owner tokens, D1 credentials, filesystem paths
and network-security toggles are not mutable through this endpoint.

## Capability ledger

`GET /api/capabilities` returns items with `capability`, `status`, `evidence`,
`limitation` and `real_service_verified`. Allowed statuses:

`IMPLEMENTED`, `TESTED`, `REAL_SERVICE_VERIFIED`, `BLOCKED`,
`NOT_IMPLEMENTED`, `NOT_MEASURED`.

A green local test does not imply `REAL_SERVICE_VERIFIED`.
