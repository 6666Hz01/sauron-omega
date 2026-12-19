"""Independent, deterministic evaluation and auditing.

A worker's own success claim is never trusted.  The evaluator only looks at the
persisted evidence chain and the mission contract, and the auditor enforces
governance invariants on top of that.
"""
from __future__ import annotations

from .evidence import verify_chain
from .governance import FINANCIAL_KINDS
from .models import (
    EvaluationResult,
    Evidence,
    ExecutionResult,
    ExecutionStatus,
    Mission,
    Verdict,
)
from .redaction import contains_secret

EXTERNAL_KINDS = frozenset({"http_probe", "openalex_search", "external_research", "data_fetch"})
PLACEHOLDER_MARKERS = ("lorem ipsum", "placeholder", "<insert", "fixme", "tbd", "todo:")


class DeterministicEvaluator:
    def evaluate(
        self,
        mission: Mission,
        execution: ExecutionResult,
        evidence: list[Evidence],
        prior_exists: bool,
    ) -> EvaluationResult:
        if execution.status is ExecutionStatus.BLOCKED:
            return EvaluationResult(Verdict.REJECTED, f"execution blocked: {execution.error}")
        if execution.status is ExecutionStatus.FAILED:
            return EvaluationResult(Verdict.REJECTED, f"execution failed: {execution.error}")
        if not evidence:
            return EvaluationResult(Verdict.REJECTED, "no evidence was recorded")

        chain_ok, chain_reason = verify_chain(evidence)
        if not chain_ok:
            return EvaluationResult(Verdict.REJECTED, f"evidence chain invalid: {chain_reason}")

        if any(e.source_type == "simulated" for e in evidence):
            return EvaluationResult(Verdict.REJECTED, "simulated evidence cannot verify a mission")

        external = any(e.source_type == "external" for e in evidence)
        requires_external = (mission.kind or "").lower() in EXTERNAL_KINDS
        if requires_external and not external:
            return EvaluationResult(
                Verdict.REJECTED, "mission requires external evidence but none was recorded"
            )

        content = (execution.content or "").strip()
        if not content:
            return EvaluationResult(Verdict.REJECTED, "worker produced no content")

        lowered = content.lower()
        if any(marker in lowered for marker in PLACEHOLDER_MARKERS):
            return EvaluationResult(Verdict.REJECTED, "worker content looks like a placeholder")

        if mission.kind == "http_probe":
            ok, reason = self._validate_http(mission, evidence)
            if not ok:
                return EvaluationResult(Verdict.REJECTED, reason)

        primary_hash = evidence[-1].content_hash
        if execution.status is ExecutionStatus.NO_CHANGE or prior_exists:
            return EvaluationResult(
                Verdict.NO_CHANGE,
                "identical evidence was already verified; not a failure",
                content_hash=primary_hash,
                external_evidence=external,
                distinct=False,
            )

        return EvaluationResult(
            Verdict.VERIFIED,
            "evidence chain valid and mission contract satisfied",
            content_hash=primary_hash,
            external_evidence=external,
            distinct=True,
        )

    @staticmethod
    def _validate_http(mission: Mission, evidence: list[Evidence]) -> tuple[bool, str]:
        probes = [e for e in evidence if e.kind == "http_probe" and e.source_type == "external"]
        if not probes:
            return False, "http_probe mission has no external probe evidence"
        entry = probes[-1]
        status = entry.meta.get("status")
        try:
            status_int = int(status)
        except (TypeError, ValueError):
            return False, "probe evidence is missing a numeric HTTP status"
        if status_int < 200 or status_int >= 300:
            return False, f"probe status {status_int} is not a success status"
        if not entry.content.strip():
            return False, "probe evidence body is empty"
        expected_url = str((mission.payload or {}).get("url") or "")
        if expected_url and entry.source != expected_url:
            return False, "probe evidence source does not match the mission target"
        return True, "ok"


class DeterministicAuditor:
    def audit(
        self,
        mission: Mission,
        evidence: list[Evidence],
        evaluation: EvaluationResult,
    ) -> tuple[bool, str]:
        chain_ok, chain_reason = verify_chain(evidence)
        if not chain_ok:
            return False, f"audit: evidence chain invalid: {chain_reason}"
        for entry in evidence:
            if contains_secret(entry.content) or contains_secret(entry.source):
                return False, f"audit: secret material detected in evidence seq {entry.seq}"
        if evaluation.verdict is Verdict.VERIFIED:
            kind = (mission.kind or "").lower()
            if kind in FINANCIAL_KINDS:
                return False, "audit: financial mission must never be verified autonomously"
            if mission.requires_approval and not mission.approved:
                return False, "audit: consequential mission lacks owner approval"
            if kind in EXTERNAL_KINDS and not evaluation.external_evidence:
                return False, "audit: verified external mission has no external evidence"
        return True, "ok"
