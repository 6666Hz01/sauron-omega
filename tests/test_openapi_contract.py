"""The checked-in OpenAPI contract must match implemented routes."""
from __future__ import annotations

import json
from pathlib import Path

from sauron.openapi import load_spec


def _refs(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "$ref" and isinstance(item, str):
                yield item
            else:
                yield from _refs(item)
    elif isinstance(value, list):
        for item in value:
            yield from _refs(item)


def test_openapi_contract_is_valid_and_covers_core_routes():
    from openapi_spec_validator import validate

    spec = load_spec()
    validate(spec)
    assert spec["openapi"].startswith("3.")
    assert spec["info"]["version"] == "1.6.0"
    required = {
        "/api/health",
        "/api/openapi.json",
        "/api/auth/login",
        "/api/system",
        "/api/capabilities",
        "/api/settings",
        "/api/missions",
        "/api/missions/{id}",
        "/api/plans",
        "/api/engine/run",
        "/api/jarvis",
        "/api/events/stream",
    }
    assert required.issubset(spec["paths"])
    assert spec["components"]["securitySchemes"]["cookieAuth"]["name"] == "sauron_session"
    assert spec["paths"]["/api/health"]["get"]["security"] == []
    assert spec["paths"]["/api/openapi.json"]["get"]["security"] == []


def test_all_openapi_refs_resolve():
    spec = load_spec()
    components = spec["components"]
    for ref in _refs(spec):
        assert ref.startswith("#/components/")
        section, name = ref.removeprefix("#/components/").split("/", 1)
        assert name in components[section], f"missing {ref}"


def test_openapi_is_served_by_the_service():
    from sauron.config import Settings
    from sauron.service import SauronService
    from sauron.store import InMemoryStore

    svc = SauronService(
        InMemoryStore(),
        Settings(api_token="test-owner-token-1234567890", session_secret="s" * 32),
        gateway=None,
        backend_label="memory",
    )
    assert svc.openapi()["info"]["title"] == "SAURON OMEGA API"
