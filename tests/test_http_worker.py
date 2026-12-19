"""HttpProbeWorker tests against a real local HTTP server.

These use real TCP sockets and the real ``http.client``/``ssl`` path, but only
loopback traffic.  No external internet service is contacted.
"""
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from sauron.errors import ValidationError
from sauron.models import ExecutionStatus, Mission
from sauron.workers import (
    HttpProbeWorker,
    resolve_target,
    validate_target_url,
)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        routes = {
            "/ok": (200, b"stable-payload-v1", "text/plain"),
            "/empty": (200, b"", "text/plain"),
            "/fail": (500, b"server error", "text/plain"),
            "/big": (200, b"x" * 4096, "text/plain"),
            "/redirect": (302, b"", "text/plain"),
        }
        status, body, content_type = routes.get(self.path, (404, b"missing", "text/plain"))
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if self.path == "/redirect":
            self.send_header("Location", "/ok")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # silence test output
        return


@pytest.fixture(scope="module")
def server():
    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def mission(url, **payload):
    data = {"url": url}
    data.update(payload)
    return Mission(id=1, mission_text="probe", kind="http_probe", payload=data)


def test_successful_probe_records_external_evidence(server):
    worker = HttpProbeWorker(allow_private=True)
    result = worker.execute(mission(f"{server}/ok"))
    assert result.status is ExecutionStatus.SUCCESS
    assert len(result.evidence) == 1
    entry = result.evidence[0]
    assert entry.source_type.value == "external"
    assert entry.source == f"{server}/ok"
    assert entry.content == "stable-payload-v1"
    assert entry.meta["status"] == 200
    assert entry.meta["content_length"] == len("stable-payload-v1")


def test_non_2xx_is_failure_but_evidence_is_kept(server):
    worker = HttpProbeWorker(allow_private=True)
    result = worker.execute(mission(f"{server}/fail"))
    assert result.status is ExecutionStatus.FAILED
    assert "HTTP 500" in result.error
    assert result.evidence and result.evidence[0].meta["status"] == 500


def test_empty_body_is_not_verifiable(server):
    worker = HttpProbeWorker(allow_private=True)
    result = worker.execute(mission(f"{server}/empty"))
    assert result.status is ExecutionStatus.FAILED
    assert "empty" in result.error


def test_oversized_response_is_rejected(server):
    worker = HttpProbeWorker(allow_private=True, max_bytes=100)
    result = worker.execute(mission(f"{server}/big"))
    assert result.status is ExecutionStatus.FAILED
    assert "exceeded" in result.error


def test_redirect_is_not_followed(server):
    worker = HttpProbeWorker(allow_private=True)
    result = worker.execute(mission(f"{server}/redirect"))
    assert result.status is ExecutionStatus.FAILED
    assert "HTTP 302" in result.error


def test_private_network_is_blocked_by_default(server):
    worker = HttpProbeWorker(allow_private=False)
    result = worker.execute(mission(f"{server}/ok"))
    assert result.status is ExecutionStatus.FAILED
    assert "non-public" in result.error


def test_non_http_scheme_is_rejected():
    worker = HttpProbeWorker(allow_private=True)
    result = worker.execute(mission("file:///etc/passwd"))
    assert result.status is ExecutionStatus.FAILED
    assert "http" in result.error


def test_post_method_is_rejected():
    worker = HttpProbeWorker(allow_private=True)
    result = worker.execute(mission("http://127.0.0.1:1/x", method="POST"))
    assert result.status is ExecutionStatus.FAILED
    assert "not allowed" in result.error


def test_url_credentials_are_rejected():
    with pytest.raises(ValidationError):
        validate_target_url("https://user:pass@example.com/x", allow_private=True)


def test_missing_url_is_rejected():
    worker = HttpProbeWorker(allow_private=True)
    result = worker.execute(Mission(id=1, mission_text="x", kind="http_probe", payload={}))
    assert result.status is ExecutionStatus.FAILED


def _answer(address: str, port: int = 80):
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    sockaddr = (address, port, 0, 0) if family == socket.AF_INET6 else (address, port)
    return (family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", sockaddr)


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.1.2.3",
        "172.16.0.1",
        "192.168.1.1",
        "169.254.169.254",
        "100.64.0.1",
        "0.0.0.0",
        "224.0.0.1",
        "192.0.2.10",
        "198.18.0.1",
        "::1",
        "::ffff:127.0.0.1",
        "fc00::1",
        "fe80::1",
    ],
)
def test_non_public_and_special_addresses_are_rejected(monkeypatch, address):
    monkeypatch.setattr(
        socket, "getaddrinfo", lambda *args, **kwargs: [_answer(address)]
    )
    with pytest.raises(ValidationError, match="non-public"):
        resolve_target("http://example.test/probe")


def test_mixed_public_and_private_answers_are_rejected(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            _answer("93.184.216.34"),
            _answer("127.0.0.1"),
        ],
    )
    with pytest.raises(ValidationError, match="non-public"):
        resolve_target("http://example.test/probe")


def test_allow_private_is_explicit_and_still_returns_a_pinned_address(monkeypatch):
    monkeypatch.setattr(
        socket, "getaddrinfo", lambda *args, **kwargs: [_answer("127.0.0.1", 8080)]
    )
    target = resolve_target("http://example.test:8080/probe?x=1", allow_private=True)
    assert target.address == "127.0.0.1"
    assert target.port == 8080
    assert target.request_target == "/probe?x=1"


def test_worker_connects_to_the_pinned_address_not_a_second_resolution(monkeypatch):
    seen = []

    def fake_create_connection(address, timeout=None):
        seen.append(address)
        raise OSError("stop after pinned connect")

    monkeypatch.setattr(
        socket, "getaddrinfo", lambda *args, **kwargs: [_answer("127.0.0.1", 80)]
    )
    monkeypatch.setattr(socket, "create_connection", fake_create_connection)
    result = HttpProbeWorker(allow_private=True).execute(
        mission("http://example.test/probe")
    )
    assert result.status is ExecutionStatus.FAILED
    assert seen == [("127.0.0.1", 80)]
