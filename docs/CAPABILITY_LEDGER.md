# SAURON OMEGA — Capability Ledger

The runtime ledger is exposed at `GET /api/capabilities`. This document records
the current conservative status. A route or a UI card is not evidence of a
working capability.

| Capability | Status | Evidence | Limitation |
|---|---|---|---|
| Owner control plane | IMPLEMENTED | `sauron/api.py`, `sauron/auth.py`, `web/` | Same-origin PWA; no multi-user RBAC |
| Mission lifecycle | TESTED | `tests/test_state_machine.py`, `tests/test_orchestrator.py` | Local backends |
| Atomic claim / idempotency | TESTED | `tests/test_store_concurrency.py` | Remote D1 not measured |
| Retry / lease recovery | TESTED | `tests/test_orchestrator.py` | No distributed scheduler |
| Evidence hash chain | TESTED | `sauron/evidence.py`, `tests/test_sauron_core.py` | Local verification |
| Independent evaluation | TESTED | `sauron/evaluators.py`, `tests/test_evaluator.py` | Deterministic, not a second model |
| End-to-end proof | TESTED | `sauron/prove.py`, `tests/test_prove.py`, `sauron prove` | Structural, not semantic truth |
| HTTP probe | REAL_SERVICE_VERIFIED | `tests/test_http_worker.py`; live `https://example.com/` returned HTTP 200, 577 bytes on 2026-12-19 | One live smoke check; not a security certification |
| SSRF / DNS pinning | TESTED | `sauron/workers.py`, `tests/test_http_worker.py` | No external penetration test |
| Runtime settings | IMPLEMENTED | `sauron/runtime_config.py`, `/api/settings` | Restart required; secrets excluded |
| JARVIS console | TESTED | `sauron/jarvis.py`, `POST /api/jarvis`, `tests/test_jarvis.py` | Fixed vocabulary; no shell |
| Kill switch | TESTED | `SAURON_KILL_SWITCH`, `tests/test_jarvis.py`, `tests/test_cli.py` | Environment-only; blocks execution, not queueing |
| OpenAPI contract | TESTED | `docs/openapi.json`, `GET /api/openapi.json`, `tests/test_openapi_contract.py` | Contract matches routes; generated clients not tested |
| SQLite persistence | TESTED | `sauron/sqlite.py`, `tests/test_sqlite_store.py` | Single-host file DB |
| D1 persistence | BLOCKED unless configured | `sauron/d1.py`, `migrations/` | Remote connectivity not verified |
| Model gateway | REAL_SERVICE_VERIFIED after a verified model mission in the store | Live call returned `SAURON_OK` on 2026-12-19 | Configured but unverified providers stay IMPLEMENTED; no paid fallback |
| Council roles | REAL_SERVICE_VERIFIED after verified model evidence in the store | Live three-pass council completed on 2026-12-19 | One model may play several roles; not independent model consensus |
| Owner approval | IMPLEMENTED | `sauron/governance.py` | Protected operations fail closed |
| OpenAlex connector | REAL_SERVICE_VERIFIED | `sauron/workers.py`, live OpenAlex query 2026-12-19 | One public source; no key or paid fallback |
| Scientific discovery engine | IMPLEMENTED | `sauron/workers.py`, `sauron/evaluators.py` | One literature connector; no hypothesis/experiment workflow |
| Economic/product engine | NOT_IMPLEMENTED | `sauron/service.py` | No market/product/revenue worker; no financial action |
| Technology radar | NOT_IMPLEMENTED | `docs/ARCHITECTURE.md` | No automated repository/release/license scanner |
| Integration hub | NOT_IMPLEMENTED | `sauron/gateway.py` | Only optional model provider and HTTP probe adapters |
| Physical frontier | NOT_IMPLEMENTED | `docs/ARCHITECTURE.md` | No simulation, digital twin, robotics or telemetry |
| Autonomy levels | NOT_IMPLEMENTED | `sauron/governance.py` | Level 0-5 metadata is not enforced per network |
| Sandboxed code execution | NOT_IMPLEMENTED | `sauron/service.py` | No isolation boundary |
| Cloud runtime | NOT_IMPLEMENTED | `README.md` | `ThreadingHTTPServer` is not Workers |
| Autonomous evolution | NOT_IMPLEMENTED | `sauron/service.py` | No self-modification path |
| Financial actions | BLOCKED | `sauron/governance.py` | No autonomous money movement |
| Final frontend | NOT_MEASURED | `web/` | Sider redesign not integrated |

Live external checks: `http_probe` against `example.com`, and a Groq
`openai/gpt-oss-20b` gateway/council run. Remote D1 and cloud deployment remain
unverified. Green local tests do not prove remote D1, provider uptime or cloud
deployment.
