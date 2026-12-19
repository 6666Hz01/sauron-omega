"""OpenAlex connector tests.

The transport test uses a real loopback HTTP server, not a mocked requests
object.  It does not contact the real OpenAlex service; the live service check
is recorded in docs/VERIFICATION.md.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from sauron.config import Settings
from sauron.errors import ValidationError
from sauron.models import Mission
from sauron.service import SauronService
from sauron.store import InMemoryStore
from sauron.workers import OpenAlexWorker


class _OpenAlexHandler(BaseHTTPRequestHandler):
    status = 200
    payload = {
        "meta": {"count": 2},
        "results": [
            {
                "id": "https://openalex.org/W1",
                "display_name": "Graph neural networks",
                "publication_year": 2024,
                "cited_by_count": 740,
                "doi": "https://doi.org/10.1/example",
            },
            {
                "id": "https://openalex.org/W2",
                "display_name": "Message passing",
                "publication_year": 2023,
                "cited_by_count": 12,
                "doi": None,
            },
        ],
    }

    def do_GET(self):  # noqa: N802 - stdlib signature
        body = json.dumps(self.payload).encode()
        self.send_response(self.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        return


@pytest.fixture
def openalex_url():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _OpenAlexHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    try:
        yield f"http://{host}:{port}/works"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _mission(**payload):
    return Mission(
        id=1,
        mission_text="research",
        kind="openalex_search",
        payload={"query": "graph neural networks", **payload},
    )


def test_openalex_worker_records_external_evidence(openalex_url):
    worker = OpenAlexWorker(base_url=openalex_url, allow_private=True, timeout=5)
    result = worker.execute(_mission(limit=2))
    assert result.status.value == "success"
    assert result.error is None
    assert len(result.evidence) == 1
    evidence = result.evidence[0]
    assert evidence.kind == "openalex_search"
    assert evidence.source_type.value == "external"
    assert evidence.meta["provider"] == "openalex"
    assert evidence.meta["result_count"] == 2
    assert evidence.meta["status"] == 200
    assert "Graph neural networks" in evidence.content


def test_openalex_worker_rejects_empty_query_without_network():
    result = OpenAlexWorker(base_url="http://127.0.0.1:9/works").execute(
        _mission(query="  ")
    )
    assert result.status.value == "failed"
    assert "query is required" in result.error


def test_openalex_worker_rejects_invalid_limit_without_network():
    result = OpenAlexWorker(base_url="http://127.0.0.1:9/works").execute(
        _mission(limit=11)
    )
    assert result.status.value == "failed"
    assert "between 1 and 10" in result.error


def test_openalex_worker_records_non_2xx_as_failed_external_evidence(openalex_url):
    _OpenAlexHandler.status = 503
    try:
        worker = OpenAlexWorker(base_url=openalex_url, allow_private=True, timeout=5)
        result = worker.execute(_mission())
    finally:
        _OpenAlexHandler.status = 200
    assert result.status.value == "failed"
    assert "HTTP 503" in result.error
    assert result.evidence[0].source_type.value == "external"
    assert result.evidence[0].meta["status"] == 503


def test_service_rejects_openalex_without_query():
    service = SauronService(
        InMemoryStore(),
        Settings(allow_private_network=True),
        gateway=None,
        backend_label="memory",
    )
    with pytest.raises(ValidationError, match="requires a query"):
        service.submit({"text": "research", "kind": "openalex_search", "payload": {}})
