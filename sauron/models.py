"""Domain models and the mission state machine."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from .errors import InvalidTransition

GENESIS_HASH = "0" * 64
ISO_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime(ISO_FORMAT)


def now_iso() -> str:
    return iso(utcnow())


def parse_iso(value: str) -> datetime:
    return datetime.strptime(value, ISO_FORMAT).replace(tzinfo=timezone.utc)


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def sha256_hex(data: str | bytes) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


class MissionState(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    EXECUTED = "executed"
    VERIFIED = "verified"
    NO_CHANGE = "no_change"
    REJECTED = "rejected"
    FAILED = "failed"
    BLOCKED = "blocked"
    CANCELLED = "cancelled"


_ALLOWED = {
    MissionState.PENDING: {MissionState.RUNNING, MissionState.BLOCKED, MissionState.CANCELLED},
    MissionState.RUNNING: {
        MissionState.EXECUTED,
        MissionState.FAILED,
        MissionState.PENDING,
        MissionState.BLOCKED,
    },
    MissionState.EXECUTED: {
        MissionState.VERIFIED,
        MissionState.NO_CHANGE,
        MissionState.REJECTED,
        MissionState.FAILED,
    },
    MissionState.BLOCKED: {MissionState.PENDING, MissionState.CANCELLED},
    MissionState.VERIFIED: set(),
    MissionState.NO_CHANGE: set(),
    MissionState.REJECTED: set(),
    MissionState.FAILED: set(),
    MissionState.CANCELLED: set(),
}

TERMINAL_STATES = frozenset(
    {
        MissionState.VERIFIED,
        MissionState.NO_CHANGE,
        MissionState.REJECTED,
        MissionState.FAILED,
        MissionState.CANCELLED,
    }
)


def allowed_transition(current: MissionState, new: MissionState) -> bool:
    return new in _ALLOWED.get(current, set())


def assert_transition(current: MissionState, new: MissionState) -> None:
    if not allowed_transition(current, new):
        raise InvalidTransition(f"illegal mission transition {current.value} -> {new.value}")


class EvidenceSource(str, Enum):
    EXTERNAL = "external"
    DETERMINISTIC = "deterministic"
    MODEL = "model"
    SIMULATED = "simulated"


class ExecutionStatus(str, Enum):
    SUCCESS = "success"
    NO_CHANGE = "no_change"
    FAILED = "failed"
    BLOCKED = "blocked"


class Verdict(str, Enum):
    VERIFIED = "verified"
    NO_CHANGE = "no_change"
    REJECTED = "rejected"


@dataclass
class EvidenceDraft:
    kind: str
    source_type: EvidenceSource
    source: str
    content: str
    meta: dict = field(default_factory=dict)
    observed_at: str | None = None


@dataclass
class Evidence:
    id: int | None
    mission_id: int
    seq: int
    kind: str
    source_type: str
    source: str
    observed_at: str
    content: str
    content_hash: str
    prev_hash: str
    entry_hash: str
    meta: dict = field(default_factory=dict)

    def chain_payload(self) -> str:
        return canonical_json(
            {
                "mission_id": self.mission_id,
                "seq": self.seq,
                "kind": self.kind,
                "source_type": self.source_type,
                "source": self.source,
                "observed_at": self.observed_at,
                "content_hash": self.content_hash,
                "prev_hash": self.prev_hash,
                "meta": self.meta,
            }
        )

    def compute_hash(self) -> str:
        return sha256_hex(self.chain_payload())


@dataclass
class ExecutionResult:
    status: ExecutionStatus
    content: str = ""
    error: str | None = None
    evidence: list[EvidenceDraft] = field(default_factory=list)
    execution_time_ms: int = 0
    reason: str | None = None

    @classmethod
    def success(cls, content: str, evidence: list[EvidenceDraft], execution_time_ms: int = 0):
        return cls(ExecutionStatus.SUCCESS, content=content, evidence=evidence,
                   execution_time_ms=execution_time_ms)

    @classmethod
    def no_change(cls, content: str, evidence: list[EvidenceDraft], reason: str):
        return cls(ExecutionStatus.NO_CHANGE, content=content, evidence=evidence,
                   reason=reason)

    @classmethod
    def failed(cls, error: str, evidence: list[EvidenceDraft] | None = None,
               execution_time_ms: int = 0):
        return cls(ExecutionStatus.FAILED, error=error, evidence=evidence or [],
                   execution_time_ms=execution_time_ms)

    @classmethod
    def blocked(cls, reason: str):
        return cls(ExecutionStatus.BLOCKED, error=reason, reason=reason)


@dataclass
class EvaluationResult:
    verdict: Verdict
    reason: str
    content_hash: str | None = None
    external_evidence: bool = False
    distinct: bool = False

    @property
    def verified(self) -> bool:
        return self.verdict is Verdict.VERIFIED


@dataclass
class Mission:
    id: int | None
    mission_text: str
    kind: str = "echo"
    payload: dict = field(default_factory=dict)
    status: MissionState = MissionState.PENDING
    dedupe_key: str | None = None
    priority: int = 0
    attempts: int = 0
    max_attempts: int = 3
    claim_token: str | None = None
    lease_expires_at: str | None = None
    next_attempt_at: str | None = None
    worker_id: str | None = None
    result: str | None = None
    result_hash: str | None = None
    error: str | None = None
    outcome: str | None = None
    execution_time_ms: int | None = None
    requires_approval: bool = False
    approved_by: str | None = None
    approved_at: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    started_at: str | None = None
    completed_at: str | None = None

    @property
    def approved(self) -> bool:
        return bool(self.approved_at and self.approved_by)

    @classmethod
    def from_row(cls, row: dict) -> "Mission":
        def _bool(value: Any) -> bool:
            if isinstance(value, bool):
                return value
            if value is None:
                return False
            return str(value).lower() in ("1", "true", "yes", "on")

        def _json(value: Any) -> dict:
            if isinstance(value, dict):
                return value
            if not value:
                return {}
            try:
                parsed = json.loads(value)
                return parsed if isinstance(parsed, dict) else {}
            except (TypeError, ValueError):
                return {}

        status_raw = str(row.get("status") or "pending")
        if status_raw == "done":  # legacy rows from MVSO step 1
            status_raw = MissionState.VERIFIED.value
        try:
            status = MissionState(status_raw)
        except ValueError:
            status = MissionState.PENDING

        return cls(
            id=row.get("id"),
            mission_text=row.get("mission_text") or "",
            kind=row.get("kind") or "echo",
            payload=_json(row.get("payload")),
            status=status,
            dedupe_key=row.get("dedupe_key"),
            priority=int(row.get("priority") or 0),
            attempts=int(row.get("attempts") or 0),
            max_attempts=int(row.get("max_attempts") or 3),
            claim_token=row.get("claim_token"),
            lease_expires_at=row.get("lease_expires_at"),
            next_attempt_at=row.get("next_attempt_at"),
            worker_id=row.get("worker_id"),
            result=row.get("result"),
            result_hash=row.get("result_hash"),
            error=row.get("error"),
            outcome=row.get("outcome"),
            execution_time_ms=row.get("execution_time_ms"),
            requires_approval=_bool(row.get("requires_approval")),
            approved_by=row.get("approved_by"),
            approved_at=row.get("approved_at"),
            created_at=row.get("created_at"),
            updated_at=row.get("updated_at"),
            started_at=row.get("started_at"),
            completed_at=row.get("completed_at"),
        )
