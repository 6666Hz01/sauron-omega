"""Runtime settings are bounded, non-secret and restart-applied."""
import json
import os

import pytest
import requests

from test_api_http import api_server

from sauron.config import Settings
from sauron.errors import ConfigError
from sauron.runtime_config import (
    load_overrides,
    normalize_overrides,
    save_overrides,
)


def test_save_and_load_are_atomic_and_bounded(tmp_path):
    path = tmp_path / "runtime_settings.json"
    saved = save_overrides({"http_timeout": 9, "max_response_bytes": 1024}, path=path)
    assert saved == {"http_timeout": 9.0, "max_response_bytes": 1024}
    assert load_overrides(path) == saved
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    assert json.loads(path.read_text()) == saved


@pytest.mark.parametrize(
    "values",
    [
        {"unknown": 1},
        {"http_timeout": 0},
        {"http_timeout": 121},
        {"max_response_bytes": 0},
        {"lease_seconds": 29},
        {"auto_cycle_seconds": 0.5},
        {"retry_base_seconds": 10, "retry_max_seconds": 5},
    ],
)
def test_invalid_overrides_fail_closed(values):
    with pytest.raises(ConfigError):
        normalize_overrides(values)


def test_settings_from_env_applies_saved_overrides(tmp_path, monkeypatch):
    path = tmp_path / "runtime_settings.json"
    save_overrides({"http_timeout": 7, "lease_seconds": 90}, path=path)
    monkeypatch.setenv("SAURON_RUNTIME_SETTINGS", str(path))
    settings = Settings.from_env()
    assert settings.http_timeout == 7.0
    assert settings.lease_seconds == 90


def test_settings_api_requires_auth_and_csrf(api_server, tmp_path, monkeypatch):
    monkeypatch.setenv("SAURON_RUNTIME_SETTINGS", str(tmp_path / "settings.json"))
    base, _ = api_server()
    assert requests.get(f"{base}/api/settings", timeout=5).status_code == 401

    client = requests.Session()
    assert client.post(
        f"{base}/api/auth/login",
        json={"token": "test-owner-token-1234567890"},
        headers={"X-Sauron-Request": "1"},
        timeout=5,
    ).status_code == 200
    catalog = client.get(f"{base}/api/settings", timeout=5)
    assert catalog.status_code == 200
    assert catalog.json()["restart_required_after_save"] is True
    assert {field["name"] for field in catalog.json()["fields"]} >= {
        "http_timeout",
        "lease_seconds",
    }

    refused = client.post(
        f"{base}/api/settings",
        json={"values": {"http_timeout": 8}},
        timeout=5,
    )
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == "csrf_refused"


def test_settings_api_saves_valid_values_and_rejects_invalid(
    api_server, tmp_path, monkeypatch
):
    path = tmp_path / "settings.json"
    monkeypatch.setenv("SAURON_RUNTIME_SETTINGS", str(path))
    base, _ = api_server()
    client = requests.Session()
    assert client.post(
        f"{base}/api/auth/login",
        json={"token": "test-owner-token-1234567890"},
        headers={"X-Sauron-Request": "1"},
        timeout=5,
    ).status_code == 200
    headers = {"X-Sauron-Request": "1"}

    saved = client.post(
        f"{base}/api/settings",
        json={"values": {"http_timeout": 8, "max_response_bytes": 4096}},
        headers=headers,
        timeout=5,
    )
    assert saved.status_code == 200
    assert saved.json()["restart_required"] is True
    assert saved.json()["values"] == {
        "http_timeout": 8.0,
        "max_response_bytes": 4096,
    }
    assert json.loads(path.read_text()) == saved.json()["values"]
    assert oct(os.stat(path).st_mode & 0o777) == "0o600"

    invalid = client.post(
        f"{base}/api/settings",
        json={"values": {"http_timeout": 0}},
        headers=headers,
        timeout=5,
    )
    assert invalid.status_code == 400
    assert invalid.json()["error"]["code"] == "invalid_request"


def test_capability_ledger_is_exposed_without_fake_green_claims(api_server):
    base, _ = api_server()
    client = requests.Session()
    assert client.post(
        f"{base}/api/auth/login",
        json={"token": "test-owner-token-1234567890"},
        headers={"X-Sauron-Request": "1"},
        timeout=5,
    ).status_code == 200
    response = client.get(f"{base}/api/capabilities", timeout=5)
    assert response.status_code == 200
    body = response.json()
    by_name = {item["capability"]: item for item in body["items"]}
    assert by_name["http_probe"]["status"] == "REAL_SERVICE_VERIFIED"
    assert by_name["http_probe"]["real_service_verified"] is True
    assert by_name["ssrf_dns_pinning"]["status"] == "TESTED"
    assert by_name["sandboxed_code_execution"]["status"] == "NOT_IMPLEMENTED"
    assert by_name["cloud_runtime"]["status"] == "NOT_IMPLEMENTED"
    assert by_name["d1_persistence"]["status"] == "BLOCKED"
    assert any(
        item["status"] == "REAL_SERVICE_VERIFIED" for item in body["items"]
    )
