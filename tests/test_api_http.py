"""Real HTTP tests for the command API.

Each test starts a real ThreadingHTTPServer on loopback and talks to it with
requests.  No HTTP transport is mocked.  The model provider is disabled, so no
external service is contacted.
"""
from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import requests

from sauron.api import build_server
from sauron.config import Settings
from sauron.service import SauronService
from sauron.store import InMemoryStore

TOKEN = "test-owner-token-1234567890"
SESSION_SECRET = "s" * 32
WEB_ROOT = Path(__file__).resolve().parents[1] / "web"


@pytest.fixture
def api_server():
    servers = []

    def start(**overrides):
        values = {
            "api_token": TOKEN,
            "session_secret": SESSION_SECRET,
            "cookie_secure": False,
        }
        values.update(overrides)
        settings = Settings(**values)
        service = SauronService(
            InMemoryStore(), settings, gateway=None, backend_label="memory"
        )
        server = build_server(
            service, settings, host="127.0.0.1", port=0, web_root=WEB_ROOT
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        servers.append((server, thread))
        host, port = server.server_address
        return f"http://{host}:{port}", service

    yield start

    for server, thread in servers:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def login(client: requests.Session, base: str, token: str = TOKEN):
    response = client.post(
        f"{base}/api/auth/login",
        json={"token": token},
        headers={"X-Sauron-Request": "1"},
    )
    return response


class _ProbeHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - stdlib signature
        body = b'{"value":42,"source":"real-loopback"}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # silence the test server
        return


@pytest.fixture
def probe_url():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _ProbeHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    try:
        yield f"http://{host}:{port}/data"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_health_is_public_and_system_requires_auth(api_server):
    base, _ = api_server()
    health = requests.get(f"{base}/api/health", timeout=5)
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert health.json()["auth_configured"] is True

    response = requests.get(f"{base}/api/system", timeout=5)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


def test_login_sets_httponly_strict_cookie_and_session_works(api_server):
    base, _ = api_server()
    client = requests.Session()
    response = login(client, base)
    assert response.status_code == 200
    cookie = response.headers.get("Set-Cookie", "")
    assert "HttpOnly" in cookie
    assert "SameSite=Strict" in cookie
    assert "sauron_session=" in cookie

    session = client.get(f"{base}/api/auth/session", timeout=5)
    assert session.json() == {
        "authenticated": True,
        "configured": True,
        "role": "owner",
    }
    system = client.get(f"{base}/api/system", timeout=5)
    assert system.status_code == 200
    assert system.json()["backend"] == "memory"


def test_wrong_token_is_rejected_and_rate_limit_applies(api_server):
    base, _ = api_server()
    client = requests.Session()
    for _ in range(5):
        response = login(client, base, token="wrong-token-1234567890")
        assert response.status_code == 401
    blocked = login(client, base, token="wrong-token-1234567890")
    assert blocked.status_code == 429


def test_mutations_require_csrf_header(api_server):
    base, _ = api_server()
    client = requests.Session()
    assert login(client, base).status_code == 200
    response = client.post(
        f"{base}/api/missions", json={"text": "hello", "kind": "echo"}, timeout=5
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf_refused"
    planned = client.post(
        f"{base}/api/plans",
        json={"goal": "csrf check", "steps": [{"text": "one", "kind": "echo"}]},
        timeout=5,
    )
    assert planned.status_code == 403
    assert planned.json()["error"]["code"] == "csrf_refused"


def test_plan_endpoint_and_owner_cancel_over_http(api_server):
    base, _ = api_server()
    client = requests.Session()
    assert login(client, base).status_code == 200
    planned = client.post(
        f"{base}/api/plans",
        json={
            "goal": "two checks",
            "steps": [
                {"text": "first", "kind": "echo"},
                {"text": "second", "kind": "echo"},
            ],
        },
        headers={"X-Sauron-Request": "1"},
        timeout=5,
    )
    assert planned.status_code == 201
    missions = planned.json()["missions"]
    assert len(missions) == 2
    mission_id = missions[0]["mission"]["id"]

    cancelled = client.post(
        f"{base}/api/missions/{mission_id}/cancel",
        json={"reason": "owner changed plan"},
        headers={"X-Sauron-Request": "1"},
        timeout=5,
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["mission"]["status"] == "cancelled"


def test_submit_run_and_inspect_mission_over_http(api_server):
    base, _ = api_server()
    client = requests.Session()
    assert login(client, base).status_code == 200

    submitted = client.post(
        f"{base}/api/missions",
        json={"text": "hello", "kind": "echo", "dedupe_key": "http-1"},
        headers={"X-Sauron-Request": "1"},
        timeout=5,
    )
    assert submitted.status_code == 201
    mission_id = submitted.json()["mission"]["id"]

    duplicate = client.post(
        f"{base}/api/missions",
        json={"text": "hello again", "kind": "echo", "dedupe_key": "http-1"},
        headers={"X-Sauron-Request": "1"},
        timeout=5,
    )
    assert duplicate.status_code == 200
    assert duplicate.json()["mission"]["id"] == mission_id

    run = client.post(
        f"{base}/api/engine/run",
        json={"cycles": 1},
        headers={"X-Sauron-Request": "1"},
        timeout=15,
    )
    assert run.status_code == 200
    assert run.json()["reports"][0]["state"] == "verified"

    detail = client.get(f"{base}/api/missions/{mission_id}", timeout=5)
    assert detail.status_code == 200
    body = detail.json()
    assert body["chain_ok"] is True
    assert body["mission"]["status"] == "verified"
    assert body["evidence"][0]["source_type"] == "deterministic"


def test_bearer_token_can_authenticate_api_clients(api_server):
    base, _ = api_server()
    headers = {"Authorization": f"Bearer {TOKEN}", "X-Sauron-Request": "1"}
    response = requests.post(
        f"{base}/api/missions",
        json={"text": "bearer mission", "kind": "echo"},
        headers=headers,
        timeout=5,
    )
    assert response.status_code == 201


def test_financial_and_probe_credential_inputs_are_rejected(api_server):
    base, _ = api_server()
    client = requests.Session()
    assert login(client, base).status_code == 200
    headers = {"X-Sauron-Request": "1"}

    financial = client.post(
        f"{base}/api/missions",
        json={"text": "pay", "kind": "payment"},
        headers=headers,
        timeout=5,
    )
    assert financial.status_code == 403
    assert financial.json()["error"]["code"] == "governance_refused"

    probe = client.post(
        f"{base}/api/missions",
        json={
            "text": "probe",
            "kind": "http_probe",
            "payload": {"url": "https://example.com/data?api_key=secret"},
        },
        headers=headers,
        timeout=5,
    )
    assert probe.status_code == 400
    assert probe.json()["error"]["code"] == "invalid_request"


def test_plan_with_real_probe_verifies_and_persists_evidence(api_server, probe_url):
    """Real loopback HTTP: the plan composer queues a probe that really executes."""
    base, _ = api_server(allow_private_network=True)
    client = requests.Session()
    assert login(client, base).status_code == 200
    response = client.post(
        f"{base}/api/plans",
        json={
            "goal": "probe one real loopback source",
            "steps": [
                {
                    "text": "loopback data",
                    "kind": "http_probe",
                    "payload": {"url": probe_url},
                }
            ],
            "auto_run": True,
        },
        headers={"X-Sauron-Request": "1"},
        timeout=10,
    )
    assert response.status_code == 201
    mission = response.json()["missions"][0]["mission"]
    assert mission["status"] == "verified"
    detail = client.get(f"{base}/api/missions/{mission['id']}", timeout=5).json()
    assert detail["chain_ok"] is True
    assert detail["evidence"][-1]["source"] == probe_url
    assert detail["evidence"][-1]["source_type"] == "external"


def test_real_http_probe_over_api_is_verified_and_duplicate_is_no_change(
    api_server, probe_url
):
    """Real loopback HTTP: the probe worker uses requests against a real socket."""
    base, _ = api_server(allow_private_network=True)
    client = requests.Session()
    assert login(client, base).status_code == 200
    headers = {"X-Sauron-Request": "1"}

    first = client.post(
        f"{base}/api/missions",
        json={
            "text": "observe loopback data",
            "kind": "http_probe",
            "payload": {"url": probe_url},
        },
        headers=headers,
        timeout=5,
    )
    assert first.status_code == 201
    first_id = first.json()["mission"]["id"]
    run = client.post(
        f"{base}/api/engine/run",
        json={"cycles": 1},
        headers=headers,
        timeout=10,
    )
    assert run.status_code == 200
    detail = client.get(f"{base}/api/missions/{first_id}", timeout=5).json()
    assert detail["mission"]["status"] == "verified"
    assert detail["chain_ok"] is True
    assert any(e["source_type"] == "external" for e in detail["evidence"])

    second = client.post(
        f"{base}/api/missions",
        json={
            "text": "observe the same loopback data again",
            "kind": "http_probe",
            "payload": {"url": probe_url},
        },
        headers=headers,
        timeout=5,
    )
    assert second.status_code == 201
    second_id = second.json()["mission"]["id"]
    assert client.post(
        f"{base}/api/engine/run",
        json={"cycles": 1},
        headers=headers,
        timeout=10,
    ).status_code == 200
    second_detail = client.get(f"{base}/api/missions/{second_id}", timeout=5).json()
    assert second_detail["mission"]["status"] == "no_change"
    counts = client.get(f"{base}/api/system", timeout=5).json()["counts"]
    assert counts["verified_distinct"] == 1


def test_query_limits_are_bounded(api_server):
    base, _ = api_server()
    client = requests.Session()
    assert login(client, base).status_code == 200
    for limit in ("0", "201", "not-a-number"):
        response = client.get(f"{base}/api/missions?limit={limit}", timeout=5)
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "invalid_request"
    assert client.get(f"{base}/api/missions?limit=200", timeout=5).status_code == 200
    assert client.get(f"{base}/api/events?limit=0", timeout=5).status_code == 400


def test_static_pwa_headers_manifest_and_traversal_guard(api_server):
    base, _ = api_server()
    index = requests.get(f"{base}/", timeout=5)
    assert index.status_code == 200
    assert "text/html" in index.headers["Content-Type"]
    csp = index.headers["Content-Security-Policy"]
    assert "default-src 'self'" in csp
    assert "script-src 'self'" in csp
    assert "unsafe-inline" not in csp

    manifest = requests.get(f"{base}/manifest.webmanifest", timeout=5)
    assert manifest.status_code == 200
    assert "manifest" in manifest.headers["Content-Type"]
    assert "icon-512.png" in manifest.text

    service_worker = requests.get(f"{base}/sw.js", timeout=5)
    assert service_worker.status_code == 200
    assert service_worker.headers["Service-Worker-Allowed"] == "/"

    traversal = requests.get(f"{base}/../README.md", timeout=5)
    assert traversal.status_code == 404


def test_sse_stream_emits_a_snapshot(api_server):
    base, _ = api_server()
    client = requests.Session()
    assert login(client, base).status_code == 200
    response = client.get(f"{base}/api/events/stream", stream=True, timeout=10)
    assert response.status_code == 200
    assert response.headers["Content-Type"].startswith("text/event-stream")
    saw_snapshot = False
    try:
        for line in response.iter_lines(decode_unicode=True):
            if line and line.startswith("event: snapshot"):
                saw_snapshot = True
                break
    finally:
        response.close()
    assert saw_snapshot is True


def test_auth_not_configured_fails_closed():
    settings = Settings(api_token=None, session_secret=None, cookie_secure=False)
    service = SauronService(
        InMemoryStore(), settings, gateway=None, backend_label="memory"
    )
    server = build_server(
        service, settings, host="127.0.0.1", port=0, web_root=WEB_ROOT
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    base = f"http://{host}:{port}"
    try:
        system = requests.get(f"{base}/api/system", timeout=5)
        assert system.status_code == 503
        assert system.json()["error"]["code"] == "auth_not_configured"
        login_response = requests.post(
            f"{base}/api/auth/login",
            json={"token": "anything"},
            headers={"X-Sauron-Request": "1"},
            timeout=5,
        )
        assert login_response.status_code == 503
        session = requests.get(f"{base}/api/auth/session", timeout=5)
        assert session.json()["configured"] is False
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_openapi_is_public_and_jarvis_requires_auth_and_csrf(api_server):
    base, _ = api_server()
    contract = requests.get(f"{base}/api/openapi.json", timeout=5)
    assert contract.status_code == 200
    assert contract.json()["info"]["version"] == "1.6.0"
    assert "/api/jarvis" in contract.json()["paths"]

    anonymous = requests.post(
        f"{base}/api/jarvis", json={"message": "status"}, timeout=5
    )
    assert anonymous.status_code == 401

    client = requests.Session()
    assert login(client, base).status_code == 200
    missing_csrf = client.post(f"{base}/api/jarvis", json={"message": "status"}, timeout=5)
    assert missing_csrf.status_code == 403

    response = client.post(
        f"{base}/api/jarvis",
        json={"message": "status"},
        headers={"X-Sauron-Request": "1"},
        timeout=5,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["intent"] == "status"
    assert body["result"]["version"] == "1.6.0"


def test_kill_switch_blocks_engine_endpoint(api_server):
    base, _ = api_server(kill_switch=True)
    client = requests.Session()
    assert login(client, base).status_code == 200
    response = client.post(
        f"{base}/api/engine/run",
        json={"cycles": 1},
        headers={"X-Sauron-Request": "1"},
        timeout=5,
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "governance_refused"
