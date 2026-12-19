"""End-to-end proof for a persisted mission.

``sauron prove`` is deliberately conservative.  It does not trust the worker's
success claim or even the stored mission status alone.  It re-checks the
persisted evidence chain, the result hash, the mission contract and the
independent auditor before reporting a proof.

A proof is structural and deterministic.  It proves provenance and integrity,
not the semantic truth of arbitrary model or web content.
"""
from __future__ import annotations

from .errors import NotFoundError
from .evaluators import DeterministicAuditor, DeterministicEvaluator
from .evidence import chain_head, sanitize_meta, verify_chain
from .models import (
    EvaluationResult,
    Evidence,
    ExecutionResult,
    Mission,
    MissionState,
    Verdict,
    sha256_hex,
)
from .redaction import redact
from .store import MissionStore

PROOFABLE_STATES = frozenset({MissionState.VERIFIED, MissionState.NO_CHANGE})
LIMITATIONS = (
    "Deterministic structural proof only; it does not establish semantic truth.",
    "Model evidence is not external evidence and cannot count as verified_distinct.",
    "Remote D1 and cloud runtime are not exercised by this command.",
)


class Prover:
    def __init__(
        self,
        store: MissionStore,
        *,
        evaluator: DeterministicEvaluator | None = None,
        auditor: DeterministicAuditor | None = None,
    ):
        self._store = store
        self._evaluator = evaluator or DeterministicEvaluator()
        self._auditor = auditor or DeterministicAuditor()

    def prove(self, mission_id: int) -> dict:
        mission = self._store.get(mission_id)
        if mission is None:
            raise NotFoundError(f"mission {mission_id} not found")
        evidence = self._store.list_evidence(mission_id)
        chain_ok, chain_reason = verify_chain(evidence)
        integrity_ok, integrity_reason = self._check_result(mission)

        evaluation = self._evaluate(mission, evidence, chain_ok, integrity_ok)
        audit_ok, audit_reason = self._auditor.audit(mission, evidence, evaluation)
        accepted = bool(
            mission.status in PROOFABLE_STATES
            and chain_ok
            and integrity_ok
            and audit_ok
            and evaluation.verdict in (Verdict.VERIFIED, Verdict.NO_CHANGE)
        )
        return {
            "mission_id": mission_id,
            "mission": {
                "kind": mission.kind,
                "status": mission.status.value,
                "text": redact(mission.mission_text),
                "result_hash": mission.result_hash,
                "execution_time_ms": mission.execution_time_ms,
                "created_at": mission.created_at,
                "completed_at": mission.completed_at,
            },
            "chain": {
                "ok": chain_ok,
                "reason": chain_reason,
                "entries": len(evidence),
                "head": chain_head(evidence),
            },
            "result_integrity": {"ok": integrity_ok, "reason": integrity_reason},
            "evidence": [
                {
                    "seq": entry.seq,
                    "kind": entry.kind,
                    "source_type": entry.source_type,
                    "source": redact(entry.source),
                    "observed_at": entry.observed_at,
                    "content_hash": entry.content_hash,
                    "prev_hash": entry.prev_hash,
                    "entry_hash": entry.entry_hash,
                    "meta": sanitize_meta(entry.meta or {}),
                }
                for entry in sorted(evidence, key=lambda item: item.seq)
            ],
            "evaluation": {
                "verdict": evaluation.verdict.value,
                "reason": evaluation.reason,
                "content_hash": evaluation.content_hash,
                "external_evidence": evaluation.external_evidence,
                "distinct": evaluation.distinct,
            },
            "audit": {"ok": audit_ok, "reason": audit_reason},
            "accepted": accepted,
            "verified_distinct": bool(
                accepted
                and evaluation.verdict is Verdict.VERIFIED
                and evaluation.external_evidence
                and evaluation.distinct
            ),
            "status": evaluation.verdict.value,
            "limitations": list(LIMITATIONS),
        }

    def _check_result(self, mission: Mission) -> tuple[bool, str]:
        if mission.result is None:
            return True, "no result recorded; evaluator will reject empty content"
        if mission.result_hash is None:
            return False, "result is present but result_hash is missing"
        if sha256_hex(mission.result) != mission.result_hash:
            return False, "result hash does not match the stored result"
        return True, "result hash matches"

    def _evaluate(
        self,
        mission: Mission,
        evidence: list[Evidence],
        chain_ok: bool,
        integrity_ok: bool,
    ) -> EvaluationResult:
        if mission.status not in PROOFABLE_STATES:
            return EvaluationResult(
                Verdict.REJECTED,
                f"mission is {mission.status.value}, not a proofable verified/no_change state",
            )
        if not chain_ok:
            return EvaluationResult(Verdict.REJECTED, "evidence chain is invalid")
        if not integrity_ok:
            return EvaluationResult(Verdict.REJECTED, "stored result integrity check failed")

        if mission.status is MissionState.NO_CHANGE:
            execution = ExecutionResult.no_change(
                mission.result or "", [], "stored mission is no_change"
            )
        else:
            execution = ExecutionResult.success(
                mission.result or "", [], mission.execution_time_ms or 0
            )
        prior_exists = False
        for entry in evidence:
            try:
                if self._store.has_prior_evidence(
                    entry.kind, entry.source, entry.content_hash, mission.id
                ):
                    prior_exists = True
                    break
            except Exception:  # noqa: BLE001 - a store read must not fake a proof
                prior_exists = True
                break
        return self._evaluator.evaluate(mission, execution, evidence, prior_exists)


def prove(store: MissionStore, mission_id: int) -> dict:
    return Prover(store).prove(mission_id)
