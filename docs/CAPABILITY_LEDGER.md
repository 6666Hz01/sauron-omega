# SAURON OMEGA — Capability Ledger

The runtime ledger is exposed at `GET /api/capabilities`. This document records
the current conservative status.

| Capability | Status | Evidence | Limitation |
|---|---|---|---|
| Owner control plane | IMPLEMENTED | `sauron/api.py`, `sauron/auth.py`, `web/` | Same-origin PWA; no multi-user RBAC |
| Mission lifecycle | TESTED | `tests/test_state_machine.py`, `tests/test_orchestrator.py` | Local backends |
| Atomic claim / idempotency | TESTED | `tests/test_store_concurrency.py` | Remote D1 not measured |
| Retry / lease recovery | TESTED | `tests/test_orchestrator.py` | No distributed scheduler |
| Evidence hash chain | TESTED | `sauron/evidence.py`, `tests/test_sauron_core.py` | Local verification |
| Independent evaluation | TESTED | `sauron/evaluators.py`, `tests/test_evaluator.py` | Deterministic, not a second model |
| HTTP probe | REAL_SERVICE_VERIFIED | `tests/test_http_worker.py`; live `https://example.com/` returned HTTP 200, 577 bytes on 2026-12-19 | One live smoke check; not a security certification |
| SSRF / DNS pinning | TESTED | `sauron/workers.py`, `tests/test_http_worker.py` | No external penetration test |
| Runtime settings | IMPLEMENTED | `sauron/runtime_config.py`, `/api/settings` | Restart required; secrets excluded |
| SQLite persistence | TESTED | `sauron/sqlite.py`, `tests/test_sqlite_store.py` | Single-host file DB |
| D1 persistence | BLOCKED unless configured | `sauron/d1.py`, `migrations/` | Remote connectivity not verified |
| Model gateway | BLOCKED unless configured | `sauron/gateway.py` | No paid fallback |
| Council roles | BLOCKED unless configured | `sauron/workers.py` | One model may play several roles |
| Owner approval | IMPLEMENTED | `sauron/governance.py` | Protected operations fail closed |
| Sandboxed code execution | NOT_IMPLEMENTED | `sauron/service.py` | No isolation boundary |
| Cloud runtime | NOT_IMPLEMENTED | `README.md` | ThreadingHTTPServer is not Workers |
| Autonomous evolution | NOT_IMPLEMENTED | `sauron/service.py` | No self-modification path |
| Financial actions | BLOCKED | `sauron/governance.py` | No autonomous money movement |
| Final frontend | NOT_MEASURED | `web/` | Sider redesign not integrated |

Only `http_probe` currently has a live external smoke check. Remote D1, provider and cloud deployment remain unverified.
