# SAURON OMEGA — Architecture

Status: implemented foundation, not a production certification. The runtime
capability ledger is authoritative for what is actually available.

## System boundary

```text
Owner browser / CLI
        |
        v
Owner Control Plane  (sauron/api.py, sauron/auth.py, sauron/cli.py)
        |
        v
JARVIS command router (sauron/jarvis.py)  --- optional model fallback ---+
        |                                                              |
        v                                                              v
SauronService (validation, serialization, bounded triggers)       ModelGateway
        |
        v
Orchestrator (claim -> govern -> execute -> evidence -> evaluate -> audit)
        |                                   |
        |                                   +--> sauron prove (independent re-check)
        |                                   |
        v                                   v
MissionStore                         Evidence ledger
(InMemory / SQLite / D1)             (hash chain, append-only)
        |
        v
Workers: echo | http_probe | openalex_search | ai_answer | council
```

There is no hidden second execution path. Every worker result passes through
persisted evidence, `DeterministicEvaluator` and `DeterministicAuditor` before
a terminal state is written.

## Components

| Layer | Implementation | Actual status |
|---|---|---|
| Owner control plane | `sauron/api.py`, `sauron/auth.py`, `sauron/cli.py`, `web/` | IMPLEMENTED |
| JARVIS console | `sauron/jarvis.py`, `POST /api/jarvis` | TESTED (deterministic; model fallback optional) |
| Orchestration | `sauron/orchestrator.py`, `sauron/planner.py` | TESTED |
| Agent interfaces | `sauron/agents.py`, `sauron/service.py` catalogue | IMPLEMENTED |
| Persistent memory | `sauron/store.py`, `sauron/sqlite.py`, `sauron/d1.py`, `migrations/` | SQLite TESTED; D1 BLOCKED without remote credentials |
| Scientific engine | `openalex_search`, `http_probe`, evidence ledger | OpenAlex connector REAL_SERVICE_VERIFIED; one source only |
| Execution fabric | HTTP GET probes and model calls | PARTIAL; no sandboxed code execution |
| Security/governance | `sauron/governance.py`, `sauron/auth.py`, `sauron/redaction.py` | TESTED |
| Observability | `/api/system`, `/api/events`, `/api/alerts`, SSE | IMPLEMENTED |
| End-to-end proof | `sauron/prove.py`, `sauron prove`, JARVIS `prove <id>` | TESTED (structural) |
| Controlled evolution | proposal/rollback surfaces | NOT_IMPLEMENTED |

## Mission lifecycle

```text
pending --claim--> running --execute--> executed --evaluate--> verified
   |                  |                    |                    no_change
   |                  |                    +--> rejected
   |                  +--> failed (retry or terminal)
   +--> blocked <--> pending (owner approval)
   +--> cancelled
```

- `claim_next` is one conditional update with a unique claim token. A second
  worker cannot claim the same row.
- A lease and heartbeat cover long calls. Expired running rows are requeued
  while attempts remain, otherwise failed.
- `finalize` is guarded by the claim token. A stale worker cannot overwrite a
  newer owner's result.
- `dedupe_key` is unique at the database layer and is also checked before
  insert. Repeated submissions return the existing mission id.
- Retries are bounded by `max_attempts` and exponential backoff.

## Evidence and independent evaluation

Each mission has its own append-only chain:

```text
entry_hash = SHA256(canonical(mission_id, seq, kind, source_type, source,
                              observed_at, content_hash, prev_hash, meta))
```

`GET /api/missions/<id>` returns `chain_ok` and `chain_reason`. SQLite triggers
reject evidence updates/deletes. A worker's success claim is not enough:
the evaluator requires persisted evidence, checks the mission contract, rejects
simulated evidence, and requires external evidence for external mission kinds.
The auditor separately checks the chain, secret leakage, financial blocks and
owner-approval invariants.

`verified_distinct` counts distinct `(source, content_hash)` pairs from verified
external evidence. Re-observing identical bytes is `no_change`, not a new
verified result and not a failure.

`sauron prove` reloads the mission and evidence, recomputes the chain and result
hash, reruns the evaluator and auditor, and emits an `accepted` flag. It refuses
to turn a pending, failed, blocked, rejected or cancelled mission into a proof.

## Trust boundaries

- Browser: receives no provider, D1 or owner secrets; only an HttpOnly session.
- Public API: all data routes require owner auth; `/api/health` and
  `/api/openapi.json` are the only public API documents.
- HTTP probe: validates scheme, credentials, sensitive query names, DNS answers
  and size; connects to a pinned address; does not follow redirects.
- Model: output is untrusted text and is labelled `model`, never `external`.
- Filesystem: runtime settings are non-secret and bounded; no arbitrary file or
  shell operation is exposed.
- GitHub Actions: a bounded scheduler, not a 24/7 server.

## Deliberate gaps

- No sandboxed code execution. Development/Evolution must remain
  `NOT_IMPLEMENTED` until a real isolation boundary exists.
- No Cloudflare Workers adapter. The current server uses `ThreadingHTTPServer`.
- No remote D1 verification in this environment.
- No multi-tenant RBAC; the product is owner-controlled.
- No independent second-model consensus; council roles are one model.
- Scientific engine has one connector (OpenAlex); no hypothesis design,
  experiment runner or contradiction engine yet.
- No economic engine, technology radar, integration hub, autonomy-level
  enforcement or physical frontier yet.
