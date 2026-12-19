"""Truthful capability ledger.

The ledger is intentionally conservative.  A route or a UI card is not
evidence of a working capability.  ``TESTED`` means a real local test exists;
``REAL_SERVICE_VERIFIED`` is reserved for a live external service check.
"""
from __future__ import annotations


def _item(
    capability: str,
    status: str,
    evidence: str,
    limitation: str,
    *,
    real_service_verified: bool = False,
) -> dict:
    return {
        "capability": capability,
        "status": status,
        "evidence": evidence,
        "limitation": limitation,
        "real_service_verified": real_service_verified,
    }


def ledger(
    *,
    backend: str,
    d1_configured: bool,
    gateway_configured: bool,
    gateway_name: str | None = None,
    gateway_model: str | None = None,
    provider_verified: bool = False,
) -> dict:
    provider_live = bool(
        gateway_configured
        and provider_verified
        and gateway_name in ("groq", "cloudflare", "openai_compatible")
    )
    items = [
        _item(
            "owner_control_plane",
            "IMPLEMENTED",
            "sauron/api.py, sauron/auth.py, web/",
            "Same-origin PWA; owner token is exchanged for an HttpOnly cookie.",
        ),
        _item(
            "mission_lifecycle",
            "TESTED",
            "tests/test_state_machine.py, tests/test_orchestrator.py",
            "Tested on local SQLite/in-memory backends.",
        ),
        _item(
            "atomic_claim_and_idempotency",
            "TESTED",
            "tests/test_store_concurrency.py",
            "Single-writer semantics; remote D1 concurrency not measured.",
        ),
        _item(
            "retry_and_lease_recovery",
            "TESTED",
            "tests/test_orchestrator.py",
            "Bounded retries; no distributed scheduler.",
        ),
        _item(
            "evidence_hash_chain",
            "TESTED",
            "tests/test_sauron_core.py, sauron/evidence.py",
            "Local verification only.",
        ),
        _item(
            "independent_evaluation",
            "TESTED",
            "sauron/evaluators.py, tests/test_evaluator.py",
            "Deterministic evaluator, not a second model provider.",
        ),
        _item(
            "end_to_end_proof",
            "TESTED",
            "sauron/prove.py, tests/test_prove.py, `sauron prove`",
            "Structural proof of chain, result hash, evaluator and auditor; not semantic truth.",
        ),
        _item(
            "http_probe",
            "REAL_SERVICE_VERIFIED",
            "tests/test_http_worker.py; live https://example.com/ returned HTTP 200, "
            "577 bytes, external evidence, 2026-12-19",
            "One live external smoke check; this is not a security certification.",
            real_service_verified=True,
        ),
        _item(
            "ssrf_dns_pinning",
            "TESTED",
            "tests/test_http_worker.py, sauron/workers.py",
            "Resolves once, validates every A/AAAA answer, connects to the pinned IP, "
            "preserves Host/SNI and does not follow redirects.",
        ),
        _item(
            "runtime_settings",
            "IMPLEMENTED",
            "sauron/runtime_config.py, POST /api/settings",
            "Non-secret bounded knobs only; restart required to apply; secrets remain "
            "environment-only.",
        ),
        _item(
            "jarvis_console",
            "TESTED",
            "sauron/jarvis.py, POST /api/jarvis, tests/test_jarvis.py",
            "Deterministic command vocabulary; no shell execution and no autonomous "
            "consequential action.",
        ),
        _item(
            "kill_switch",
            "TESTED",
            "sauron/config.py SAURON_KILL_SWITCH, tests/test_runtime_settings.py",
            "Environment-only emergency stop; blocks execution, not queueing.",
        ),
        _item(
            "openapi_contract",
            "TESTED",
            "docs/openapi.json, GET /api/openapi.json, tests/test_openapi_contract.py",
            "Contract matches implemented routes; generated clients are not yet tested.",
        ),
        _item(
            "sqlite_persistence",
            "TESTED",
            "sauron/sqlite.py, tests/test_sqlite_store.py",
            "Single-host file database.",
        ),
        _item(
            "d1_persistence",
            "BLOCKED" if not d1_configured else "IMPLEMENTED",
            "sauron/d1.py, migrations/",
            "Remote D1 credentials/connectivity are not verified in this environment.",
        ),
        _item(
            "model_gateway",
            (
                "REAL_SERVICE_VERIFIED"
                if provider_live
                else ("IMPLEMENTED" if gateway_configured else "BLOCKED")
            ),
            (
                "sauron/gateway.py; live Groq call to openai/gpt-oss-20b returned "
                "SAURON_OK on 2026-12-19"
                if provider_live
                else "sauron/gateway.py"
            ),
            "No paid fallback. A configured provider is not re-probed on every request.",
            real_service_verified=provider_live,
        ),
        _item(
            "council_roles",
            (
                "REAL_SERVICE_VERIFIED"
                if provider_live
                else ("IMPLEMENTED" if gateway_configured else "BLOCKED")
            ),
            (
                "sauron/workers.py; live three-pass council completed on Groq "
                "openai/gpt-oss-20b on 2026-12-19"
                if provider_live
                else "sauron/workers.py"
            ),
            "One model may play several roles; this is not independent model consensus.",
            real_service_verified=provider_live,
        ),
        _item(
            "owner_approval",
            "IMPLEMENTED",
            "sauron/governance.py, sauron/auth.py",
            "Consequential operations fail closed without owner approval.",
        ),
        _item(
            "openalex_connector",
            "REAL_SERVICE_VERIFIED",
            "sauron/workers.py; live OpenAlex query returned HTTP 200 with 3 results "
            "for 'graph neural networks' on 2026-12-19",
            "One public source; no API key, no paid fallback, no guarantee of source completeness.",
            real_service_verified=True,
        ),
        _item(
            "scientific_discovery_engine",
            "IMPLEMENTED",
            "sauron/workers.py (openalex_search), sauron/evaluators.py",
            "One literature-search connector; no hypothesis design, experiment runner or contradiction engine yet.",
        ),
        _item(
            "economic_product_engine",
            "NOT_IMPLEMENTED",
            "sauron/service.py",
            "No market, product or revenue-evidence worker exists; no financial action is permitted.",
        ),
        _item(
            "technology_radar",
            "NOT_IMPLEMENTED",
            "docs/ARCHITECTURE.md",
            "No automated repository/release/license scanner exists yet.",
        ),
        _item(
            "integration_hub",
            "NOT_IMPLEMENTED",
            "sauron/gateway.py",
            "Only the optional model provider and HTTP probe adapters exist.",
        ),
        _item(
            "physical_frontier",
            "NOT_IMPLEMENTED",
            "docs/ARCHITECTURE.md",
            "No simulation, digital twin, robotics or hardware telemetry integration.",
        ),
        _item(
            "autonomy_levels",
            "NOT_IMPLEMENTED",
            "sauron/governance.py",
            "Owner approval and financial blocks exist, but Level 0-5 metadata is not enforced per network.",
        ),
        _item(
            "sandboxed_code_execution",
            "NOT_IMPLEMENTED",
            "sauron/service.py",
            "No isolation boundary exists; no shell execution from the public API.",
        ),
        _item(
            "cloud_runtime",
            "NOT_IMPLEMENTED",
            "README.md",
            "The current ThreadingHTTPServer is not a Cloudflare Workers runtime.",
        ),
        _item(
            "autonomous_evolution",
            "NOT_IMPLEMENTED",
            "sauron/service.py",
            "No self-modification without proposal, tests, audit and owner approval.",
        ),
        _item(
            "financial_actions",
            "BLOCKED",
            "sauron/governance.py",
            "Hard-blocked; no autonomous money movement.",
        ),
        _item(
            "final_frontend",
            "NOT_MEASURED",
            "web/",
            "Sider visual redesign and real API integration are not complete.",
        ),
    ]
    return {
        "backend": backend,
        "statuses": [
            "IMPLEMENTED",
            "TESTED",
            "REAL_SERVICE_VERIFIED",
            "BLOCKED",
            "NOT_IMPLEMENTED",
            "NOT_MEASURED",
        ],
        "items": items,
        "note": (
            "Live external checks exist for http_probe, OpenAlex and, when "
            "configured, the Groq openai/gpt-oss-20b path. Green local tests do "
            "not prove remote D1, provider uptime or cloud deployment."
        ),
    }
