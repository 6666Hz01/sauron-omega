"""Concrete workers.

* :class:`EchoWorker` - deterministic pipeline self-test.  Not external evidence.
* :class:`HttpProbeWorker` - real external observation with SSRF guards.
* :class:`AiWorker` - optional model call; blocked when no provider is configured.

Workers never certify their own output; evaluation happens elsewhere.
"""
from __future__ import annotations

import ipaddress
import socket
import time
from typing import Any
from urllib.parse import urlparse

import requests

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


def validate_target_url(url: str, *, allow_private: bool = False) -> str:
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
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    except OSError as exc:
        raise ValidationError(f"cannot resolve host '{host}'") from exc
    if not allow_private:
        for info in infos:
            address = ipaddress.ip_address(info[4][0])
            if (
                address.is_private
                or address.is_loopback
                or address.is_link_local
                or address.is_multicast
                or address.is_reserved
                or address.is_unspecified
            ):
                raise ValidationError(
                    f"host '{host}' resolves to a non-public address; set "
                    "SAURON_ALLOW_PRIVATE_NETWORK=true only for trusted local testing"
                )
    return url.strip()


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
    """Fetch a public URL and record a verifiable external observation."""

    kind = "http_probe"

    def __init__(
        self,
        *,
        allow_private: bool = False,
        max_bytes: int = 262_144,
        timeout: float = 20.0,
        session: Any = None,
    ):
        self._allow_private = allow_private
        self._max_bytes = max_bytes
        self._timeout = timeout
        self._session = session or requests

    def can_handle(self, mission: Mission) -> bool:
        return mission.kind == self.kind

    def execute(self, mission: Mission) -> ExecutionResult:
        payload = mission.payload or {}
        url = payload.get("url")
        method = str(payload.get("method") or "GET").upper()
        if method not in ALLOWED_METHODS:
            return ExecutionResult.failed(f"method '{redact(method)}' is not allowed")
        try:
            target = validate_target_url(str(url or ""), allow_private=self._allow_private)
        except ValidationError as exc:
            return ExecutionResult.failed(str(exc))

        try:
            timeout = float(payload.get("timeout") or self._timeout)
        except (TypeError, ValueError):
            return ExecutionResult.failed("timeout must be numeric")
        timeout = min(max(timeout, 1.0), 60.0)

        started = time.monotonic()
        try:
            response = self._session.get(
                target,
                timeout=timeout,
                allow_redirects=False,
                stream=True,
                headers={"User-Agent": "sauron-omega/1.2 (+evidence-probe)"},
            )
        except requests.RequestException as exc:
            return ExecutionResult.failed(f"request failed: {exc.__class__.__name__}")

        chunks = []
        status = int(getattr(response, "status_code", 0))
        headers = getattr(response, "headers", {}) or {}
        total = 0
        try:
            for chunk in response.iter_content(chunk_size=8192):
                if not chunk:
                    continue
                total += len(chunk)
                if total > self._max_bytes:
                    return ExecutionResult.failed(
                        f"response exceeded {self._max_bytes} bytes"
                    )
                chunks.append(chunk)
        except (requests.RequestException, AttributeError) as exc:
            return ExecutionResult.failed(f"response read failed: {exc.__class__.__name__}")
        finally:
            close = getattr(response, "close", None)
            if callable(close):
                close()

        elapsed_ms = int((time.monotonic() - started) * 1000)
        body = b"".join(chunks)
        meta = {
            "status": status,
            "content_type": str(headers.get("Content-Type") or ""),
            "content_length": total,
            "elapsed_ms": elapsed_ms,
            "method": method,
            "url": target,
        }
        if status < 200 or status >= 300:
            draft = EvidenceDraft(
                kind="http_probe",
                source_type=EvidenceSource.EXTERNAL,
                source=target,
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
            source=target,
            content=text,
            meta=meta,
        )
        summary = f"HTTP {status} {total} bytes from {target} in {elapsed_ms}ms"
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
