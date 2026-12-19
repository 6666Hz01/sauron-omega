"""Capability ledger truthfulness tests (pure, no network)."""
from __future__ import annotations

from sauron.capabilities import ledger


def _by_name(data):
    return {item["capability"]: item for item in data["items"]}


def test_unconfigured_provider_is_blocked():
    items = _by_name(ledger(backend="memory", d1_configured=False, gateway_configured=False))
    assert items["model_gateway"]["status"] == "BLOCKED"
    assert items["council_roles"]["status"] == "BLOCKED"
    assert items["model_gateway"]["real_service_verified"] is False


def test_configured_but_unverified_provider_is_not_real_service_verified():
    items = _by_name(
        ledger(
            backend="memory",
            d1_configured=False,
            gateway_configured=True,
            gateway_name="groq",
            gateway_model="openai/gpt-oss-20b",
            provider_verified=False,
        )
    )
    assert items["model_gateway"]["status"] == "IMPLEMENTED"
    assert items["model_gateway"]["real_service_verified"] is False


def test_persisted_model_evidence_promotes_provider_status():
    items = _by_name(
        ledger(
            backend="memory",
            d1_configured=False,
            gateway_configured=True,
            gateway_name="groq",
            gateway_model="openai/gpt-oss-20b",
            provider_verified=True,
        )
    )
    assert items["model_gateway"]["status"] == "REAL_SERVICE_VERIFIED"
    assert items["model_gateway"]["real_service_verified"] is True
    assert items["council_roles"]["status"] == "REAL_SERVICE_VERIFIED"


def test_financial_and_sandbox_capabilities_remain_blocked_or_not_implemented():
    items = _by_name(ledger(backend="memory", d1_configured=False, gateway_configured=False))
    assert items["financial_actions"]["status"] == "BLOCKED"
    assert items["sandboxed_code_execution"]["status"] == "NOT_IMPLEMENTED"
    assert items["autonomous_evolution"]["status"] == "NOT_IMPLEMENTED"
