"""End-to-end proof tests.

The external path uses a real loopback HTTP server, not a mocked transport.
The provider path is not used here.
"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from sauron.config import Settings
from sauron.service import SauronService
from sauron.store import InMemoryStore

ROOT = Path(__file__).resolve().parents[1]


class _DataHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - stdlib signature
        body = b'{"proof":"real-loopback","value":42}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        return


@pytest.fixture
def probe_url():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _DataHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    try:
        yield f"http://{host}:{port}/data"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _service(**overrides):
    settings = Settings(
        allow_private_network=True,
        http_timeout=5,
        http_max_retries=1,
        **overrides,
    )
    return SauronService(InMemoryStore(), settings, gateway=None, backend_label="memory")


def test_prove_verifies_real_loopback_external_mission(probe_url):
    service = _service()
    submitted = service.submit(
        {
            "text": "prove loopback",
            "kind": "http_probe",
            "payload": {"url": probe_url},
        }
    )
    mission_id = submitted["mission"]["id"]
    run = service.run_engine(cycles=1)
    assert run["reports"][0]["state"] == "verified"

    proof = service.prove(mission_id)
    assert proof["accepted"] is True
    assert proof["status"] == "verified"
    assert proof["verified_distinct"] is True
    assert proof["chain"]["ok"] is True
    assert proof["result_integrity"]["ok"] is True
    assert proof["audit"]["ok"] is True
    assert proof["evaluation"]["external_evidence"] is True
    assert proof["evidence"][0]["source_type"] == "external"


def test_prove_reports_no_change_for_duplicate_external_evidence(probe_url):
    service = _service()
    first = service.submit(
        {"text": "first", "kind": "http_probe", "payload": {"url": probe_url},
         "dedupe_key": "proof-first"}
    )
    service.run_engine(cycles=1)
    first_proof = service.prove(first["mission"]["id"])

    second = service.submit(
        {"text": "second", "kind": "http_probe", "payload": {"url": probe_url},
         "dedupe_key": "proof-second"}
    )
    service.run_engine(cycles=1)
    second_proof = service.prove(second["mission"]["id"])
    assert first_proof["status"] == "verified"
    assert second_proof["status"] == "no_change"
    assert second_proof["accepted"] is True
    assert second_proof["verified_distinct"] is False


def test_prove_rejects_pending_mission():
    service = _service()
    submitted = service.submit({"text": "not run", "kind": "echo"})
    proof = service.prove(submitted["mission"]["id"])
    assert proof["accepted"] is False
    assert proof["status"] == "rejected"
    assert "pending" in proof["evaluation"]["reason"]


def test_prove_rejects_blocked_model_mission():
    service = _service()
    submitted = service.submit({"text": "model without provider", "kind": "ai_answer"})
    run = service.run_engine(cycles=1)
    assert run["reports"][0]["state"] == "blocked"
    proof = service.prove(submitted["mission"]["id"])
    assert proof["accepted"] is False
    assert proof["status"] == "rejected"


def test_prove_cli_emits_report():
    result = subprocess.run(
        [sys.executable, "-m", "sauron", "--backend", "memory", "prove",
         "--kind", "echo", "--text", "cli proof"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["proof"]["accepted"] is True
    assert payload["proof"]["status"] == "verified"
    assert payload["proof"]["chain"]["ok"] is True


def test_prove_detects_tampered_result():
    service = _service()
    submitted = service.submit({"text": "tamper result", "kind": "echo"})
    mission_id = submitted["mission"]["id"]
    service.run_engine(cycles=1)

    store = service.store
    store._missions[mission_id].result = "tampered after execution"
    proof = service.prove(mission_id)
    assert proof["accepted"] is False
    assert proof["result_integrity"]["ok"] is False
    assert proof["status"] == "rejected"


def test_prove_detects_tampered_evidence():
    service = _service()
    submitted = service.submit({"text": "tamper evidence", "kind": "echo"})
    mission_id = submitted["mission"]["id"]
    service.run_engine(cycles=1)

    store = service.store
    store._evidence[mission_id][0].content = "tampered after append"
    proof = service.prove(mission_id)
    assert proof["accepted"] is False
    assert proof["chain"]["ok"] is False
    assert "hash mismatch" in proof["chain"]["reason"]
