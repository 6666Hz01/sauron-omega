"""Extensible agent-organization interfaces.

The concrete implementations live in ``workers.py``, ``evaluators.py`` and
``orchestrator.py``.  Keeping these as protocols lets the organization grow
(planners, councils, auditors) without coupling the orchestration engine to a
specific implementation.
"""
from __future__ import annotations

from typing import Protocol, runtime_checkable

from .models import EvaluationResult, Evidence, ExecutionResult, Mission


@runtime_checkable
class Worker(Protocol):
    kind: str

    def can_handle(self, mission: Mission) -> bool: ...

    def execute(self, mission: Mission) -> ExecutionResult: ...


@runtime_checkable
class Planner(Protocol):
    def select(self, mission: Mission) -> Worker: ...


@runtime_checkable
class Evaluator(Protocol):
    def evaluate(
        self,
        mission: Mission,
        execution: ExecutionResult,
        evidence: list[Evidence],
        prior_exists: bool,
    ) -> EvaluationResult: ...


@runtime_checkable
class Auditor(Protocol):
    def audit(
        self,
        mission: Mission,
        evidence: list[Evidence],
        evaluation: EvaluationResult,
    ) -> tuple[bool, str]: ...


@runtime_checkable
class Supervisor(Protocol):
    def run_cycle(self, worker_id: str): ...


@runtime_checkable
class OwnerApproval(Protocol):
    def authorize(self, supplied_token: str | None) -> bool: ...
