"""Concrete workers.

* :class:`EchoWorker` - deterministic pipeline self-test.  Not external evidence.
* :class:`HttpProbeWorker` - real external observation with SSRF guards.
* :class:`AiWorker` - optional model call; blocked when no provider is configured.

Workers never certify their own output; evaluation happens elsewhere.
"""
from __future__ import annotations

import http.client
import ipaddress
import json
import socket
import ssl
import time
from dataclasses import dataclass
from urllib.parse import urlencode, urlparse

from .errors import ValidationError
from .gateway import ModelGateway
from .models import (
    EvidenceDraft,
    EvidenceSource,
    ExecutionResult,
    Mission,
    canonical_json,
)
from .redaction import redact

ALLOWED_METHODS = frozenset({"GET"})
BLOCKED_HOSTNAMES = frozenset({"localhost", "localhost.localdomain", "metadata.google.internal"})


_CGNAT_V4 = ipaddress.ip_network("100.64.0.0/10")


@dataclass(frozen=True)
class PinnedTarget:
    """A URL resolved once to a concrete, validated destination address."""

    url: str
    scheme: str
    host: str
    port: int
    address: str
    request_target: str


def _is_non_public(address: ipaddress._BaseAddress) -> bool:
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    if address.version == 4 and address in _CGNAT_V4:
        return True
    return (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
        or not address.is_global
    )


def _resolve_addresses(host: str, port: int) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValidationError(f"cannot resolve host '{host}'") from exc
    addresses: list[str] = []
    for info in infos:
        raw = str(info[4][0]).split("%", 1)[0]
        try:
            address = ipaddress.ip_address(raw)
        except ValueError as exc:
            raise ValidationError(f"host '{host}' returned an invalid address") from exc
        normalized = str(address)
        if normalized not in addresses:
            addresses.append(normalized)
    if not addresses:
        raise ValidationError(f"host '{host}' resolved to no addresses")
    return addresses


def resolve_target(url: str, *, allow_private: bool = False) -> PinnedTarget:
    """Validate a URL and resolve it exactly once.

    Every A/AAAA answer is checked before a connection is attempted.  The
    worker then connects to the selected literal address, so a second DNS
    lookup cannot redirect the request (DNS rebinding / TOCTOU).
    """
    if not isinstance(url, str) or not url.strip():
        raise ValidationError("url is required")
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise ValidationError("only http and https URLs are allowed")
    if parsed.username or parsed.password:
        raise ValidationError("URLs with embedded credentials are not allowed")
    host = (parsed.hostname or "").lower()
    if not host:
        raise ValidationError("URL has no hostname")
    if host in BLOCKED_HOSTNAMES:
        raise ValidationError(f"host '{host}' is blocked")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValidationError("URL contains an invalid port") from exc
    if port is None:
        port = 443 if parsed.scheme == "https" else 80
    if not 1 <= port <= 65535:
        raise ValidationError("URL port is out of range")

    addresses = _resolve_addresses(host, port)
    if not allow_private and any(
        _is_non_public(ipaddress.ip_address(address)) for address in addresses
    ):
        raise ValidationError(
            f"host '{host}' resolves to a non-public address; set "
            "SAURON_ALLOW_PRIVATE_NETWORK=true only for trusted local testing"
        )

    request_target = parsed.path or "/"
    if parsed.query:
        request_target += "?" + parsed.query
    return PinnedTarget(
        url=url.strip(),
        scheme=parsed.scheme,
        host=host,
        port=port,
        address=addresses[0],
        request_target=request_target,
    )


def validate_target_url(url: str, *, allow_private: bool = False) -> str:
    return resolve_target(url, allow_private=allow_private).url


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, target: PinnedTarget, timeout: float):
        super().__init__(target.host, target.port, timeout=timeout)
        self._target = target

    def connect(self) -> None:
        self.sock = socket.create_connection(
            (self._target.address, self._target.port), self.timeout
        )
        self.sock.settimeout(self.timeout)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, target: PinnedTarget, timeout: float):
        super().__init__(
            target.host,
            target.port,
            timeout=timeout,
            context=ssl.create_default_context(),
        )
        self._target = target

    def connect(self) -> None:
        sock = socket.create_connection(
            (self._target.address, self._target.port), self.timeout
        )
        sock.settimeout(self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class EchoWorker:
    kind = "echo"

    def can_handle(self, mission: Mission) -> bool:
        return mission.kind == self.kind

    def execute(self, mission: Mission) -> ExecutionResult:
        content = canonical_json(
            {"mission": mission.mission_text, "payload": mission.payload}
        )
        draft = EvidenceDraft(
            kind="echo",
            source_type=EvidenceSource.DETERMINISTIC,
            source="local-deterministic",
            content=content,
            meta={"deterministic": True},
        )
        return ExecutionResult.success(content, [draft])


class HttpProbeWorker:
    """Fetch a public URL and record a verifiable external observation.

    The URL is resolved once to a literal address and the socket is opened to
    that address.  The original hostname is retained for the Host header, TLS
    SNI and certificate verification.  Redirects are never followed.
    """

    kind = "http_probe"

    def __init__(
        self,
        *,
        allow_private: bool = False,
        max_bytes: int = 262_144,
        timeout: float = 20.0,
    ):
        self._allow_private = allow_private
        self._max_bytes = max_bytes
        self._timeout = timeout

    def can_handle(self, mission: Mission) -> bool:
        return mission.kind == self.kind

    def execute(self, mission: Mission) -> ExecutionResult:
        payload = mission.payload or {}
        url = payload.get("url")
        method = str(payload.get("method") or "GET").upper()
        if method not in ALLOWED_METHODS:
            return ExecutionResult.failed(f"method '{redact(method)}' is not allowed")
        try:
            target = resolve_target(str(url or ""), allow_private=self._allow_private)
        except ValidationError as exc:
            return ExecutionResult.failed(str(exc))

        try:
            timeout = float(payload.get("timeout") or self._timeout)
        except (TypeError, ValueError):
            return ExecutionResult.failed("timeout must be numeric")
        timeout = min(max(timeout, 1.0), 60.0)

        started = time.monotonic()
        connection: http.client.HTTPConnection | None = None
        try:
            if target.scheme == "https":
                connection = _PinnedHTTPSConnection(target, timeout)
            else:
                connection = _PinnedHTTPConnection(target, timeout)
            connection.request(
                "GET",
                target.request_target,
                headers={"User-Agent": "sauron-omega/1.7 (+evidence-probe)"},
            )
            response = connection.getresponse()
            status = int(response.status)
            headers = response.headers
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = response.read(8192)
                if not chunk:
                    break
                total += len(chunk)
                if total > self._max_bytes:
                    return ExecutionResult.failed(
                        f"response exceeded {self._max_bytes} bytes"
                    )
                chunks.append(chunk)
        except (OSError, ssl.SSLError, http.client.HTTPException) as exc:
            return ExecutionResult.failed(f"request failed: {exc.__class__.__name__}")
        finally:
            if connection is not None:
                connection.close()

        elapsed_ms = int((time.monotonic() - started) * 1000)
        body = b"".join(chunks)
        meta = {
            "status": status,
            "content_type": str(headers.get("Content-Type") or ""),
            "content_length": total,
            "elapsed_ms": elapsed_ms,
            "method": method,
            "url": target.url,
        }
        if status < 200 or status >= 300:
            draft = EvidenceDraft(
                kind="http_probe",
                source_type=EvidenceSource.EXTERNAL,
                source=target.url,
                content=f"HTTP {status}",
                meta=meta,
            )
            return ExecutionResult.failed(
                f"upstream returned HTTP {status}", evidence=[draft], execution_time_ms=elapsed_ms
            )
        if total == 0:
            return ExecutionResult.failed("empty response body is not verifiable")

        text = body.decode("utf-8", errors="replace")
        draft = EvidenceDraft(
            kind="http_probe",
            source_type=EvidenceSource.EXTERNAL,
            source=target.url,
            content=text,
            meta=meta,
        )
        summary = f"HTTP {status} {total} bytes from {target.url} in {elapsed_ms}ms"
        return ExecutionResult.success(summary, [draft], execution_time_ms=elapsed_ms)


class OpenAlexWorker:
    """Search OpenAlex and persist normalized external research evidence.

    The base host is fixed.  The query is user input, but it is only placed in
    the query string of the trusted OpenAlex endpoint; it cannot redirect the
    connection.  The connection is still pinned to one validated address.
    """

    kind = "openalex_search"
    base_url = "https://api.openalex.org/works"

    def __init__(
        self,
        *,
        base_url: str | None = None,
        allow_private: bool = False,
        max_bytes: int = 262_144,
        timeout: float = 20.0,
    ):
        self._base_url = base_url or self.base_url
        self._allow_private = allow_private
        self._max_bytes = max_bytes
        self._timeout = timeout

    def can_handle(self, mission: Mission) -> bool:
        return mission.kind == self.kind

    def execute(self, mission: Mission) -> ExecutionResult:
        payload = mission.payload or {}
        query = str(payload.get("query") or "").strip()
        if not query:
            return ExecutionResult.failed("openalex query is required")
        if len(query) > 200:
            return ExecutionResult.failed("openalex query must be at most 200 characters")
        try:
            limit = int(payload.get("limit") or 5)
        except (TypeError, ValueError):
            return ExecutionResult.failed("openalex limit must be numeric")
        if not 1 <= limit <= 10:
            return ExecutionResult.failed("openalex limit must be between 1 and 10")

        params = urlencode(
            {
                "search": query,
                "per-page": limit,
                "select": "id,display_name,publication_year,cited_by_count,doi",
            }
        )
        try:
            target = resolve_target(
                f"{self._base_url}?{params}", allow_private=self._allow_private
            )
        except ValidationError as exc:
            return ExecutionResult.failed(str(exc))

        started = time.monotonic()
        connection: http.client.HTTPConnection | None = None
        try:
            if target.scheme == "https":
                connection = _PinnedHTTPSConnection(target, self._timeout)
            else:
                connection = _PinnedHTTPConnection(target, self._timeout)
            connection.request(
                "GET",
                target.request_target,
                headers={"User-Agent": "sauron-omega/1.7 (+openalex-research)"},
            )
            response = connection.getresponse()
            status = int(response.status)
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = response.read(8192)
                if not chunk:
                    break
                total += len(chunk)
                if total > self._max_bytes:
                    return ExecutionResult.failed(
                        f"response exceeded {self._max_bytes} bytes"
                    )
                chunks.append(chunk)
        except (OSError, ssl.SSLError, http.client.HTTPException) as exc:
            return ExecutionResult.failed(f"request failed: {exc.__class__.__name__}")
        finally:
            if connection is not None:
                connection.close()

        elapsed_ms = int((time.monotonic() - started) * 1000)
        body = b"".join(chunks)
        if status < 200 or status >= 300:
            return ExecutionResult.failed(
                f"OpenAlex returned HTTP {status}",
                evidence=[
                    EvidenceDraft(
                        kind=self.kind,
                        source_type=EvidenceSource.EXTERNAL,
                        source=target.url,
                        content=f"HTTP {status}",
                        meta={"provider": "openalex", "status": status},
                    )
                ],
                execution_time_ms=elapsed_ms,
            )
        if total == 0:
            return ExecutionResult.failed("OpenAlex returned an empty response")
        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return ExecutionResult.failed("OpenAlex returned invalid JSON")
        if not isinstance(data, dict):
            return ExecutionResult.failed("OpenAlex returned an unexpected JSON shape")
        results = data.get("results")
        if not isinstance(results, list) or not results:
            return ExecutionResult.failed("OpenAlex returned no results")

        items = []
        for row in results[:limit]:
            if not isinstance(row, dict):
                continue
            items.append(
                {
                    "id": row.get("id"),
                    "title": row.get("display_name"),
                    "year": row.get("publication_year"),
                    "cited_by_count": row.get("cited_by_count"),
                    "doi": row.get("doi"),
                }
            )
        if not items:
            return ExecutionResult.failed("OpenAlex results had no usable records")

        meta_block = data.get("meta") if isinstance(data.get("meta"), dict) else {}
        content = canonical_json(
            {
                "provider": "openalex",
                "query": query,
                "total": meta_block.get("count"),
                "results": items,
            }
        )
        draft = EvidenceDraft(
            kind=self.kind,
            source_type=EvidenceSource.EXTERNAL,
            source=target.url,
            content=content,
            meta={
                "provider": "openalex",
                "query": query,
                "result_count": len(items),
                "status": status,
                "content_length": total,
                "elapsed_ms": elapsed_ms,
            },
        )
        summary = (
            f"OpenAlex: {len(items)} result(s) for '{query}' "
            f"(total {meta_block.get('count')}) in {elapsed_ms}ms"
        )
        return ExecutionResult.success(summary, [draft], execution_time_ms=elapsed_ms)


COUNCIL_ROLES = (
    (
        "analyst",
        "Analyze the objective. State assumptions, relevant evidence, and the "
        "strongest practical path. Do not invent facts.",
    ),
    (
        "critic",
        "Critique the objective and the analyst's likely blind spots. Identify "
        "risks, missing evidence, and failure modes. Be specific.",
    ),
)


class CouncilWorker:
    """Real multi-role model council persisted through the evidence ledger.

    The configured gateway is called with separate role prompts, then a
    synthesis pass receives both opinions.  This is one model playing distinct
    roles, not several independent models; the payload says so explicitly.
    """

    kind = "council"

    def __init__(self, gateway: ModelGateway | None):
        self._gateway = gateway

    def can_handle(self, mission: Mission) -> bool:
        return mission.kind == self.kind

    def execute(self, mission: Mission) -> ExecutionResult:
        if self._gateway is None:
            return ExecutionResult.blocked(
                "no model provider configured; council sessions require a provider"
            )
        objective = (mission.mission_text or "").strip()
        if not objective:
            return ExecutionResult.failed("council objective is empty")
        started = time.monotonic()
        opinions = []
        for role, instruction in COUNCIL_ROLES:
            prompt = (
                f"You are the {role} in a SAURON OMEGA council.\n"
                f"{instruction}\n\nObjective:\n{objective}"
            )
            try:
                text = self._gateway.complete(prompt).strip()
            except Exception as exc:  # gateway errors are already sanitized
                return ExecutionResult.failed(
                    f"council role '{role}' failed: {redact(str(exc))}",
                    execution_time_ms=int((time.monotonic() - started) * 1000),
                )
            if not text:
                return ExecutionResult.failed(f"council role '{role}' returned empty text")
            opinions.append({"role": role, "text": text})

        synthesis_prompt = (
            "You are the synthesizer in a SAURON OMEGA council. Compare the "
            "opinions, preserve disagreements, and give one recommendation. "
            "Do not claim consensus that the opinions do not support.\n\n"
            f"Objective:\n{objective}\n\n"
            f"Analyst:\n{opinions[0]['text']}\n\n"
            f"Critic:\n{opinions[1]['text']}"
        )
        try:
            synthesis = self._gateway.complete(synthesis_prompt).strip()
        except Exception as exc:
            return ExecutionResult.failed(
                f"council synthesis failed: {redact(str(exc))}",
                execution_time_ms=int((time.monotonic() - started) * 1000),
            )
        if not synthesis:
            return ExecutionResult.failed("council synthesis returned empty text")

        payload = {
            "objective": objective,
            "provider": self._gateway.name,
            "roles": [item["role"] for item in opinions],
            "opinions": opinions,
            "synthesis": synthesis,
            "note": (
                "One configured model played separate roles. This is a model "
                "artifact, not independent external evidence."
            ),
        }
        content = canonical_json(payload)
        draft = EvidenceDraft(
            kind="council",
            source_type=EvidenceSource.MODEL,
            source=self._gateway.name,
            content=content,
            meta={
                "provider": self._gateway.name,
                "roles": payload["roles"],
                "single_model_multi_role": True,
            },
        )
        return ExecutionResult.success(
            content, [draft], execution_time_ms=int((time.monotonic() - started) * 1000)
        )


class AiWorker:
    kind = "ai_answer"

    def __init__(self, gateway: ModelGateway | None):
        self._gateway = gateway

    def can_handle(self, mission: Mission) -> bool:
        return mission.kind == self.kind

    def execute(self, mission: Mission) -> ExecutionResult:
        if self._gateway is None:
            return ExecutionResult.blocked(
                "no model provider configured; deterministic mode cannot answer ai_answer missions"
            )
        started = time.monotonic()
        try:
            text = self._gateway.complete(mission.mission_text)
        except Exception as exc:  # gateway errors are already sanitized
            return ExecutionResult.failed(
                f"model call failed: {redact(str(exc))}",
                execution_time_ms=int((time.monotonic() - started) * 1000),
            )
        if not text.strip():
            return ExecutionResult.failed("model returned empty text")
        draft = EvidenceDraft(
            kind="ai_answer",
            source_type=EvidenceSource.MODEL,
            source=self._gateway.name,
            content=text,
            meta={"provider": self._gateway.name},
        )
        return ExecutionResult.success(
            text, [draft], execution_time_ms=int((time.monotonic() - started) * 1000)
        )
