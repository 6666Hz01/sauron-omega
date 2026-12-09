"""Orchestration engine: claim -> govern -> execute -> record -> evaluate -> finalize."""
from __future__ import annotations

import threading
from dataclasses import dataclass

from .agents import Auditor, Evaluator, Planner, Worker
from .config import Settings
from .errors import SauronError, UnsupportedMissionError
from .governance import evaluate as govern
from .models import (
    EvaluationResult,
    Evidence,
    ExecutionResult,
    ExecutionStatus,
    Mission,
    MissionState,
    Verdict,
    sha256_hex,
)
from .redaction import redact
from .store import MissionStore


class RegistryPlanner:
    """Deterministic kind -> worker routing."""

    def __init__(self, workers: list[Worker]):
        self._workers = {w.kind: w for w in workers}

    @property
    def kinds(self) -> list[str]:
        return sorted(self._workers)

    def select(self, mission: Mission) -> Worker:
        worker = self._workers.get(mission.kind)
        if worker is None:
            raise UnsupportedMissionError(
                f"no worker registered for mission kind '{redact(mission.kind)}'"
            )
        return worker


@dataclass
class CycleReport:
    worker_id: str
    mission_id: int | None = None
    state: str | None = None
    outcome: str | None = None
    reason: str = ""
    verified_distinct: bool = False
    execution_time_ms: int = 0

    def as_dict(self) -> dict:
        return {
            "worker_id": self.worker_id,
            "mission_id": self.mission_id,
            "state": self.state,
            "outcome": self.outcome,
            "reason": self.reason,
            "verified_distinct": self.verified_distinct,
            "execution_time_ms": self.execution_time_ms,
        }


class Orchestrator:
    def __init__(
        self,
        store: MissionStore,
        planner: Planner,
        evaluator: Evaluator,
        auditor: Auditor,
        settings: Settings,
        heartbeat_interval: float | None = None,
    ):
        self._store = store
        self._planner = planner
        self._evaluator = evaluator
        self._auditor = auditor
        self._settings = settings
        self._heartbeat_interval = heartbeat_interval

    def _execute_with_heartbeat(self, mission: Mission, worker: Worker) -> ExecutionResult:
        interval = self._heartbeat_interval
        if interval is None:
            interval = max(1.0, self._settings.lease_seconds / 3)
        stop = threading.Event()

        def beat() -> None:
            while not stop.wait(interval):
                try:
                    self._store.heartbeat(
                        mission.id, mission.claim_token, self._settings.lease_seconds
                    )
                except SauronError:
                    return

        thread = threading.Thread(target=beat, name=f"heartbeat-{mission.id}", daemon=True)
        thread.start()
        try:
            return worker.execute(mission)
        finally:
            stop.set()
            thread.join(timeout=1.0)

    def _backoff(self, attempts: int) -> float:
        exponent = max(0, attempts - 1)
        return min(
            self._settings.retry_max_seconds,
            self._settings.retry_base_seconds * (2 ** exponent),
        )

    def run_cycle(self, worker_id: str) -> CycleReport:
        try:
            self._store.recover_expired(self._settings.lease_seconds)
        except SauronError as exc:
            return CycleReport(worker_id, reason=f"recovery failed: {redact(str(exc))}")

        try:
            mission = self._store.claim_next(worker_id, self._settings.lease_seconds)
        except SauronError as exc:
            return CycleReport(worker_id, reason=f"claim failed: {redact(str(exc))}")
        if mission is None:
            return CycleReport(worker_id, reason="idle")

        report = CycleReport(worker_id, mission_id=mission.id)

        decision = govern(mission)
        if not decision.allowed:
            self._store.block(mission.id, decision.reason or "governance refused", mission.claim_token)
            report.state = MissionState.BLOCKED.value
            report.outcome = "blocked"
            report.reason = decision.reason or "governance refused"
            return report

        try:
            worker = self._planner.select(mission)
        except UnsupportedMissionError as exc:
            self._store.block(mission.id, str(exc), mission.claim_token)
            report.state = MissionState.BLOCKED.value
            report.outcome = "blocked"
            report.reason = str(exc)
            return report

        self._store.heartbeat(mission.id, mission.claim_token, self._settings.lease_seconds)
        try:
            execution = self._execute_with_heartbeat(mission, worker)
        except Exception as exc:  # noqa: BLE001 - worker boundary must not crash the cycle
            execution = ExecutionResult.failed(f"worker crashed: {redact(str(exc))}")

        entries: list[Evidence] = []
        try:
            for draft in execution.evidence:
                entries.append(self._store.append_evidence(mission.id, draft))
        except SauronError as exc:
            execution = ExecutionResult.failed(f"could not record evidence: {redact(str(exc))}")

        if execution.status is ExecutionStatus.BLOCKED:
            self._store.block(mission.id, execution.error or "blocked", mission.claim_token)
            report.state = MissionState.BLOCKED.value
            report.outcome = "blocked"
            report.reason = execution.error or "blocked"
            return report

        if execution.status is ExecutionStatus.FAILED:
            state = self._store.fail_or_retry(
                mission.id,
                mission.claim_token,
                execution.error or "execution failed",
                self._backoff(mission.attempts),
            )
            report.state = state.value
            report.outcome = "failed" if state is MissionState.FAILED else "retry_scheduled"
            report.reason = execution.error or "execution failed"
            report.execution_time_ms = execution.execution_time_ms
            return report

        result = redact(execution.content)
        result_hash = sha256_hex(result)
        try:
            self._store.mark_executed(
                mission.id, mission.claim_token, result, result_hash, execution.execution_time_ms
            )
        except SauronError as exc:
            state = self._store.fail_or_retry(
                mission.id, mission.claim_token, str(exc), self._backoff(mission.attempts)
            )
            report.state = state.value
            report.outcome = "failed" if state is MissionState.FAILED else "retry_scheduled"
            report.reason = redact(str(exc))
            return report

        try:
            prior_exists = any(
                self._store.has_prior_evidence(e.kind, e.source, e.content_hash, mission.id)
                for e in entries
            )
            evaluation = self._evaluator.evaluate(mission, execution, entries, prior_exists)
            audit_ok, audit_reason = self._auditor.audit(mission, entries, evaluation)
        except Exception as exc:  # noqa: BLE001 - evaluation must never crash the cycle
            evaluation = EvaluationResult(
                Verdict.REJECTED, f"evaluation error: {redact(str(exc))}"
            )
            audit_ok, audit_reason = False, "audit skipped after evaluation error"

        if not audit_ok:
            evaluation = EvaluationResult(
                Verdict.REJECTED, f"audit failed: {audit_reason}", evaluation.content_hash,
                evaluation.external_evidence, False,
            )

        state = {
            Verdict.VERIFIED: MissionState.VERIFIED,
            Verdict.NO_CHANGE: MissionState.NO_CHANGE,
            Verdict.REJECTED: MissionState.REJECTED,
        }[evaluation.verdict]

        try:
            finalized = self._store.finalize(
                mission.id,
                mission.claim_token,
                state,
                result,
                result_hash,
                evaluation.verdict.value,
                None if state is not MissionState.REJECTED else evaluation.reason,
            )
        except SauronError as exc:
            report.state = "error"
            report.outcome = "error"
            report.reason = f"could not finalize: {redact(str(exc))}"
            return report

        report.state = finalized.status.value if finalized else state.value
        report.outcome = evaluation.verdict.value
        report.reason = evaluation.reason
        report.execution_time_ms = execution.execution_time_ms
        report.verified_distinct = bool(
            evaluation.verdict is Verdict.VERIFIED and evaluation.external_evidence
        )
        return report

    def run(self, worker_id: str, max_cycles: int | None = None) -> list[CycleReport]:
        limit = max_cycles if max_cycles is not None else self._settings.max_cycles
        reports: list[CycleReport] = []
        for _ in range(max(0, limit)):
            report = self.run_cycle(worker_id)
            reports.append(report)
            if report.reason == "idle":
                break
        return reports
