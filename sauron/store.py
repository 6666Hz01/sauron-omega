"""Mission persistence with atomic claiming and lease-based recovery.

Two implementations share one contract:

* :class:`D1MissionStore` - production, Cloudflare D1 (SQLite).
* :class:`InMemoryStore` - deterministic tests and local dry runs.

Claiming is concurrency-safe: a single conditional ``UPDATE`` moves exactly one
eligible mission to ``running`` and stamps a unique claim token.  A worker only
wins if the statement reports one changed row.  This prevents two workers from
executing the same mission even when they start at the same instant.
"""
from __future__ import annotations

import copy
import threading
import uuid
from abc import ABC, abstractmethod
from datetime import datetime, timedelta
from typing import Callable

from .d1 import D1Client
from .errors import StoreError, ValidationError
from .evidence import build_evidence, chain_head, verify_chain
from .models import (
    Mission,
    MissionState,
    Evidence,
    EvidenceDraft,
    assert_transition,
    iso,
    utcnow,
)
from .redaction import redact

MISSION_COLUMNS = (
    "id, mission_text, kind, payload, status, dedupe_key, priority, attempts, "
    "max_attempts, claim_token, lease_expires_at, next_attempt_at, worker_id, "
    "result, result_hash, error, outcome, execution_time_ms, requires_approval, "
    "approved_by, approved_at, created_at, updated_at, started_at, completed_at"
)


class MissionStore(ABC):
    """Storage contract used by the orchestrator."""

    @abstractmethod
    def submit(
        self,
        mission_text: str,
        *,
        kind: str = "echo",
        payload: dict | None = None,
        dedupe_key: str | None = None,
        priority: int = 0,
        max_attempts: int = 3,
        requires_approval: bool = False,
    ) -> tuple[int, bool]:
        """Create a mission.  Returns ``(id, created)``; idempotent on dedupe_key."""

    @abstractmethod
    def get(self, mission_id: int) -> Mission | None: ...

    @abstractmethod
    def claim_next(self, worker_id: str, lease_seconds: int) -> Mission | None: ...

    @abstractmethod
    def heartbeat(self, mission_id: int, claim_token: str, lease_seconds: int) -> bool: ...

    @abstractmethod
    def recover_expired(self, lease_seconds: int) -> int: ...

    @abstractmethod
    def mark_executed(
        self, mission_id: int, claim_token: str, result: str, result_hash: str,
        execution_time_ms: int,
    ) -> Mission: ...

    @abstractmethod
    def finalize(
        self, mission_id: int, claim_token: str, state: MissionState,
        result: str | None, result_hash: str | None, outcome: str,
        error: str | None = None,
    ) -> Mission: ...

    @abstractmethod
    def fail_or_retry(
        self, mission_id: int, claim_token: str, error: str, backoff_seconds: float,
    ) -> MissionState: ...

    @abstractmethod
    def block(self, mission_id: int, reason: str, claim_token: str | None = None) -> Mission: ...

    @abstractmethod
    def approve(self, mission_id: int, approved_by: str) -> Mission: ...

    @abstractmethod
    def cancel(self, mission_id: int, reason: str = "cancelled by owner") -> Mission: ...

    @abstractmethod
    def append_evidence(self, mission_id: int, draft: EvidenceDraft) -> Evidence: ...

    @abstractmethod
    def list_evidence(self, mission_id: int) -> list[Evidence]: ...

    @abstractmethod
    def has_prior_evidence(
        self, kind: str, source: str, content_hash: str, exclude_mission_id: int,
    ) -> bool: ...

    @abstractmethod
    def counts(self) -> dict: ...

    @abstractmethod
    def record_event(self, mission_id: int, event: str, detail: str = "") -> None: ...

    @abstractmethod
    def list_missions(
        self, limit: int = 50, status: str | None = None, kind: str | None = None,
    ) -> list[Mission]: ...

    @abstractmethod
    def list_events(self, limit: int = 50, mission_id: int | None = None) -> list[dict]: ...

    @abstractmethod
    def list_recent_evidence(
        self, limit: int = 50, q: str | None = None, verified_only: bool = False,
    ) -> list[dict]: ...


def _copy_mission(mission: Mission) -> Mission:
    return copy.deepcopy(mission)


class InMemoryStore(MissionStore):
    """Thread-safe store mirroring D1 semantics.  Test/dev only."""

    def __init__(self, clock: Callable[[], datetime] = utcnow):
        self._clock = clock
        self._lock = threading.RLock()
        self._missions: dict[int, Mission] = {}
        self._evidence: dict[int, list[Evidence]] = {}
        self._events: list[dict] = []
        self._next_id = 1

    def _now(self) -> datetime:
        return self._clock()

    def _now_iso(self) -> str:
        return iso(self._now())

    def submit(self, mission_text, *, kind="echo", payload=None, dedupe_key=None,
               priority=0, max_attempts=3, requires_approval=False):
        if not (mission_text or "").strip():
            raise ValidationError("mission_text must not be empty")
        if not 1 <= max_attempts <= 10:
            raise ValidationError("max_attempts must be between 1 and 10")
        with self._lock:
            if dedupe_key:
                for m in self._missions.values():
                    if m.dedupe_key == dedupe_key:
                        return m.id, False
            now = self._now_iso()
            mission = Mission(
                id=self._next_id,
                mission_text=redact(mission_text).strip(),
                kind=kind,
                payload=dict(payload or {}),
                dedupe_key=dedupe_key,
                priority=priority,
                max_attempts=max_attempts,
                requires_approval=requires_approval,
                created_at=now,
                updated_at=now,
                next_attempt_at=now,
            )
            self._missions[mission.id] = mission
            self._evidence[mission.id] = []
            self._next_id += 1
            self._event(mission.id, "submitted", kind)
            return mission.id, True

    def get(self, mission_id):
        with self._lock:
            mission = self._missions.get(mission_id)
            return _copy_mission(mission) if mission else None

    def _eligible(self, mission: Mission, now: str) -> bool:
        if mission.requires_approval and not mission.approved:
            return False
        if mission.status is MissionState.PENDING:
            return mission.next_attempt_at is None or mission.next_attempt_at <= now
        if mission.status is MissionState.RUNNING:
            return bool(
                mission.lease_expires_at
                and mission.lease_expires_at <= now
                and mission.attempts < mission.max_attempts
            )
        return False

    def claim_next(self, worker_id, lease_seconds):
        with self._lock:
            now_dt = self._now()
            now = iso(now_dt)
            candidates = sorted(
                self._missions.values(), key=lambda m: (-m.priority, m.id)
            )
            for mission in candidates:
                if not self._eligible(mission, now):
                    continue
                mission.status = MissionState.RUNNING
                mission.claim_token = uuid.uuid4().hex
                mission.worker_id = worker_id
                mission.attempts += 1
                mission.lease_expires_at = iso(now_dt + timedelta(seconds=lease_seconds))
                mission.started_at = mission.started_at or now
                mission.updated_at = now
                self._event(mission.id, "claimed", f"{worker_id} attempt={mission.attempts}")
                return _copy_mission(mission)
            return None

    def heartbeat(self, mission_id, claim_token, lease_seconds):
        with self._lock:
            mission = self._missions.get(mission_id)
            if not mission or mission.claim_token != claim_token:
                return False
            if mission.status is not MissionState.RUNNING:
                return False
            mission.lease_expires_at = iso(self._now() + timedelta(seconds=lease_seconds))
            mission.updated_at = self._now_iso()
            return True

    def recover_expired(self, lease_seconds):
        with self._lock:
            now_dt = self._now()
            now = iso(now_dt)
            grace_cutoff = iso(now_dt - timedelta(seconds=max(1, lease_seconds * 2)))
            recovered = 0
            for mission in self._missions.values():
                if mission.status is not MissionState.RUNNING:
                    continue
                expired = bool(mission.lease_expires_at and mission.lease_expires_at <= now)
                orphaned = bool(
                    not mission.lease_expires_at
                    and mission.updated_at
                    and mission.updated_at <= grace_cutoff
                )
                if not (expired or orphaned):
                    continue
                mission.claim_token = None
                mission.lease_expires_at = None
                mission.worker_id = None
                mission.updated_at = now
                if mission.attempts < mission.max_attempts:
                    mission.status = MissionState.PENDING
                    mission.next_attempt_at = now
                    mission.error = "lease expired; requeued"
                    self._event(mission.id, "recovered", "requeued")
                else:
                    mission.status = MissionState.FAILED
                    mission.outcome = "failed"
                    mission.error = "lease expired and retries exhausted"
                    mission.completed_at = now
                    self._event(mission.id, "recovered", "failed")
                recovered += 1
            return recovered

    def _owned(self, mission_id, claim_token):
        mission = self._missions.get(mission_id)
        if not mission:
            raise StoreError(f"mission {mission_id} not found")
        if mission.claim_token != claim_token:
            raise StoreError(f"mission {mission_id} claim token mismatch")
        return mission

    def mark_executed(self, mission_id, claim_token, result, result_hash, execution_time_ms):
        with self._lock:
            mission = self._owned(mission_id, claim_token)
            if mission.status not in (MissionState.RUNNING, MissionState.EXECUTED):
                raise StoreError(f"mission {mission_id} is {mission.status.value}, not executable")
            if mission.status is MissionState.RUNNING:
                assert_transition(mission.status, MissionState.EXECUTED)
                mission.status = MissionState.EXECUTED
            mission.result = result
            mission.result_hash = result_hash
            mission.execution_time_ms = execution_time_ms
            mission.updated_at = self._now_iso()
            self._event(mission_id, "executed", f"{execution_time_ms}ms")
            return _copy_mission(mission)

    def finalize(self, mission_id, claim_token, state, result, result_hash, outcome, error=None):
        if state not in (MissionState.VERIFIED, MissionState.NO_CHANGE, MissionState.REJECTED):
            raise ValidationError(f"finalize does not accept state {state.value}")
        with self._lock:
            mission = self._owned(mission_id, claim_token)
            if mission.status not in (MissionState.EXECUTED, MissionState.RUNNING):
                raise StoreError(f"mission {mission_id} is {mission.status.value}, not finalizable")
            assert_transition(mission.status, state)
            mission.status = state
            mission.outcome = outcome
            if result is not None:
                mission.result = result
            if result_hash is not None:
                mission.result_hash = result_hash
            mission.error = redact(error) if error else None
            mission.completed_at = self._now_iso()
            mission.updated_at = mission.completed_at
            mission.claim_token = None
            mission.lease_expires_at = None
            self._event(mission_id, state.value, outcome)
            return _copy_mission(mission)

    def fail_or_retry(self, mission_id, claim_token, error, backoff_seconds):
        with self._lock:
            mission = self._owned(mission_id, claim_token)
            now_dt = self._now()
            now = iso(now_dt)
            mission.error = redact(error)
            mission.claim_token = None
            mission.lease_expires_at = None
            mission.worker_id = None
            mission.updated_at = now
            if mission.attempts < mission.max_attempts:
                mission.status = MissionState.PENDING
                mission.next_attempt_at = iso(now_dt + timedelta(seconds=backoff_seconds))
                self._event(mission_id, "retry_scheduled", f"attempt={mission.attempts}")
                return MissionState.PENDING
            mission.status = MissionState.FAILED
            mission.outcome = "failed"
            mission.completed_at = now
            self._event(mission_id, "failed", mission.error)
            return MissionState.FAILED

    def block(self, mission_id, reason, claim_token=None):
        with self._lock:
            mission = self._missions.get(mission_id)
            if not mission:
                raise StoreError(f"mission {mission_id} not found")
            if claim_token is not None and mission.claim_token != claim_token:
                raise StoreError(f"mission {mission_id} claim token mismatch")
            assert_transition(mission.status, MissionState.BLOCKED)
            mission.status = MissionState.BLOCKED
            mission.outcome = "blocked"
            mission.error = redact(reason)
            mission.claim_token = None
            mission.lease_expires_at = None
            mission.completed_at = self._now_iso()
            mission.updated_at = mission.completed_at
            self._event(mission_id, "blocked", mission.error)
            return _copy_mission(mission)

    def approve(self, mission_id, approved_by):
        with self._lock:
            mission = self._missions.get(mission_id)
            if not mission:
                raise StoreError(f"mission {mission_id} not found")
            if mission.status not in (MissionState.PENDING, MissionState.BLOCKED):
                raise StoreError(f"mission {mission_id} is {mission.status.value}, not approvable")
            now = self._now_iso()
            mission.approved_by = approved_by
            mission.approved_at = now
            mission.requires_approval = True
            if mission.status is MissionState.BLOCKED:
                assert_transition(mission.status, MissionState.PENDING)
                mission.status = MissionState.PENDING
            mission.next_attempt_at = now
            mission.updated_at = now
            self._event(mission_id, "approved", approved_by)
            return _copy_mission(mission)

    def cancel(self, mission_id, reason="cancelled by owner"):
        with self._lock:
            mission = self._missions.get(mission_id)
            if not mission:
                raise StoreError(f"mission {mission_id} not found")
            if mission.status not in (MissionState.PENDING, MissionState.BLOCKED):
                raise StoreError(
                    f"mission {mission_id} is {mission.status.value}, not cancellable"
                )
            assert_transition(mission.status, MissionState.CANCELLED)
            now = self._now_iso()
            mission.status = MissionState.CANCELLED
            mission.outcome = "cancelled"
            mission.error = redact(reason)
            mission.claim_token = None
            mission.lease_expires_at = None
            mission.worker_id = None
            mission.completed_at = now
            mission.updated_at = now
            self._event(mission_id, "cancelled", mission.error)
            return _copy_mission(mission)

    def append_evidence(self, mission_id, draft):
        with self._lock:
            if mission_id not in self._missions:
                raise StoreError(f"mission {mission_id} not found")
            entries = self._evidence.setdefault(mission_id, [])
            seq = len(entries) + 1
            prev = chain_head(entries)
            entry = build_evidence(mission_id, seq, prev, draft)
            entries.append(entry)
            self._event(mission_id, "evidence", f"seq={seq} kind={entry.kind}")
            return copy.deepcopy(entry)

    def list_evidence(self, mission_id):
        with self._lock:
            return [copy.deepcopy(e) for e in self._evidence.get(mission_id, [])]

    def verify_evidence(self, mission_id):
        return verify_chain(self.list_evidence(mission_id))

    def has_prior_evidence(self, kind, source, content_hash, exclude_mission_id):
        with self._lock:
            for mid, entries in self._evidence.items():
                if mid == exclude_mission_id:
                    continue
                mission = self._missions.get(mid)
                if not mission or mission.status not in (
                    MissionState.VERIFIED, MissionState.NO_CHANGE
                ):
                    continue
                for entry in entries:
                    if (
                        entry.kind == kind
                        and entry.source == source
                        and entry.content_hash == content_hash
                    ):
                        return True
            return False

    def counts(self):
        with self._lock:
            by_state: dict[str, int] = {}
            for mission in self._missions.values():
                by_state[mission.status.value] = by_state.get(mission.status.value, 0) + 1
            distinct_evidence = set()
            for mission in self._missions.values():
                if mission.status is not MissionState.VERIFIED:
                    continue
                for entry in self._evidence.get(mission.id, []):
                    if entry.source_type == "external":
                        distinct_evidence.add((entry.source, entry.content_hash))
            return {
                "by_state": by_state,
                "verified_distinct": len(distinct_evidence),
                "evidence_entries": sum(len(v) for v in self._evidence.values()),
            }

    def record_event(self, mission_id, event, detail=""):
        with self._lock:
            self._event(mission_id, event, detail)

    def _event(self, mission_id, event, detail=""):
        self._events.append(
            {
                "id": len(self._events) + 1,
                "mission_id": mission_id,
                "event": event,
                "detail": redact(detail or ""),
                "created_at": self._now_iso(),
            }
        )

    def list_missions(self, limit=50, status=None, kind=None):
        limit = max(1, min(int(limit), 100))
        with self._lock:
            missions = sorted(
                self._missions.values(), key=lambda m: int(m.id or 0), reverse=True
            )
            if status:
                missions = [m for m in missions if m.status.value == status]
            if kind:
                missions = [m for m in missions if m.kind == kind]
            return [_copy_mission(m) for m in missions[:limit]]

    def list_events(self, limit=50, mission_id=None):
        limit = max(1, min(int(limit), 200))
        with self._lock:
            events = [
                copy.deepcopy(e)
                for e in self._events
                if mission_id is None or e["mission_id"] == mission_id
            ]
        return events[-limit:][::-1]

    def list_recent_evidence(self, limit=50, q=None, verified_only=False):
        limit = max(1, min(int(limit), 100))
        needle = (q or "").strip().lower()
        rows = []
        with self._lock:
            for mission_id, entries in self._evidence.items():
                mission = self._missions.get(mission_id)
                if mission is None:
                    continue
                if verified_only and mission.status not in (
                    MissionState.VERIFIED, MissionState.NO_CHANGE
                ):
                    continue
                for entry in entries:
                    haystack = " ".join(
                        (entry.content, entry.source, mission.mission_text)
                    ).lower()
                    if needle and needle not in haystack:
                        continue
                    rows.append(
                        {
                            "id": entry.id,
                            "mission_id": entry.mission_id,
                            "seq": entry.seq,
                            "kind": entry.kind,
                            "source_type": entry.source_type,
                            "source": entry.source,
                            "observed_at": entry.observed_at,
                            "content": entry.content,
                            "content_hash": entry.content_hash,
                            "prev_hash": entry.prev_hash,
                            "entry_hash": entry.entry_hash,
                            "meta": copy.deepcopy(entry.meta),
                            "mission_text": mission.mission_text,
                            "mission_status": mission.status.value,
                            "mission_kind": mission.kind,
                        }
                    )
        rows.sort(key=lambda r: (r["observed_at"], int(r["id"] or 0)), reverse=True)
        return rows[:limit]


class D1MissionStore(MissionStore):
    """Production store backed by Cloudflare D1."""

    def __init__(self, client: D1Client, clock: Callable[[], datetime] = utcnow):
        self._client = client
        self._clock = clock

    def _now(self) -> datetime:
        return self._clock()

    def _now_iso(self) -> str:
        return iso(self._now())

    def _q(self, sql, params=None):
        return self._client.query(sql, params)

    def _x(self, sql, params=None):
        return self._client.execute(sql, params)

    def submit(self, mission_text, *, kind="echo", payload=None, dedupe_key=None,
               priority=0, max_attempts=3, requires_approval=False):
        import json

        if not (mission_text or "").strip():
            raise ValidationError("mission_text must not be empty")
        if not 1 <= max_attempts <= 10:
            raise ValidationError("max_attempts must be between 1 and 10")
        if dedupe_key:
            rows = self._q("SELECT id FROM missions WHERE dedupe_key=? LIMIT 1", [dedupe_key])
            if rows:
                return int(rows[0]["id"]), False
        now = self._now_iso()
        try:
            result = self._x(
                "INSERT INTO missions (mission_text, kind, payload, dedupe_key, priority, "
                "max_attempts, requires_approval, status, created_at, updated_at, next_attempt_at) "
                "VALUES (?,?,?,?,?,?,?,'pending',?,?,?)",
                [
                    redact(mission_text).strip(), kind, json.dumps(payload or {}), dedupe_key,
                    priority, max_attempts, 1 if requires_approval else 0, now, now, now,
                ],
            )
        except Exception:
            if dedupe_key:
                rows = self._q("SELECT id FROM missions WHERE dedupe_key=? LIMIT 1", [dedupe_key])
                if rows:
                    return int(rows[0]["id"]), False
            raise
        if result.last_row_id is None:
            raise StoreError("D1 did not return a mission id")
        self.record_event(int(result.last_row_id), "submitted", kind)
        return int(result.last_row_id), True

    def get(self, mission_id):
        rows = self._q(f"SELECT {MISSION_COLUMNS} FROM missions WHERE id=?", [mission_id])
        return Mission.from_row(rows[0]) if rows else None

    def claim_next(self, worker_id, lease_seconds):
        now_dt = self._now()
        now = iso(now_dt)
        lease = iso(now_dt + timedelta(seconds=lease_seconds))
        token = uuid.uuid4().hex
        sql = """
            UPDATE missions
               SET status='running', claim_token=?, worker_id=?, lease_expires_at=?,
                   attempts=attempts+1, started_at=COALESCE(started_at, ?), updated_at=?
             WHERE id = (
                   SELECT id FROM missions
                    WHERE (
                          (status='pending' AND (next_attempt_at IS NULL OR next_attempt_at <= ?))
                       OR (status='running' AND lease_expires_at IS NOT NULL
                           AND lease_expires_at <= ? AND attempts < max_attempts)
                    )
                      AND (requires_approval = 0 OR approved_at IS NOT NULL)
                    ORDER BY priority DESC, id ASC
                    LIMIT 1
             )
               AND (
                     (status='pending' AND (next_attempt_at IS NULL OR next_attempt_at <= ?))
                  OR (status='running' AND lease_expires_at IS NOT NULL
                      AND lease_expires_at <= ? AND attempts < max_attempts)
               )
               AND (requires_approval = 0 OR approved_at IS NOT NULL)
        """
        result = self._x(sql, [token, worker_id, lease, now, now, now, now, now, now])
        if result.changes != 1:
            return None
        rows = self._q(f"SELECT {MISSION_COLUMNS} FROM missions WHERE claim_token=?", [token])
        if not rows:
            raise StoreError("claimed mission vanished")
        mission = Mission.from_row(rows[0])
        self.record_event(mission.id, "claimed", f"{worker_id} attempt={mission.attempts}")
        return mission

    def heartbeat(self, mission_id, claim_token, lease_seconds):
        lease = iso(self._now() + timedelta(seconds=lease_seconds))
        result = self._x(
            "UPDATE missions SET lease_expires_at=?, updated_at=? "
            "WHERE id=? AND claim_token=? AND status='running'",
            [lease, self._now_iso(), mission_id, claim_token],
        )
        return result.changes == 1

    def recover_expired(self, lease_seconds):
        now_dt = self._now()
        now = iso(now_dt)
        grace = iso(now_dt - timedelta(seconds=max(1, lease_seconds * 2)))
        expired = (
            "(lease_expires_at IS NOT NULL AND lease_expires_at <= ?) "
            "OR (lease_expires_at IS NULL AND updated_at IS NOT NULL AND updated_at <= ?)"
        )
        candidates = self._q(
            "SELECT id, attempts, max_attempts FROM missions "
            "WHERE status='running' AND (" + expired + ")",
            [now, grace],
        )
        recovered = 0
        for row in candidates:
            mission_id = int(row["id"])
            if int(row["attempts"]) < int(row["max_attempts"]):
                result = self._x(
                    "UPDATE missions SET status='pending', claim_token=NULL, worker_id=NULL, "
                    "lease_expires_at=NULL, error='lease expired; requeued', "
                    "next_attempt_at=?, updated_at=? WHERE id=? AND status='running' AND ("
                    + expired + ")",
                    [now, now, mission_id, now, grace],
                )
                if result.changes == 1:
                    self.record_event(mission_id, "recovered", "requeued")
                    recovered += 1
                continue
            result = self._x(
                "UPDATE missions SET status='failed', outcome='failed', claim_token=NULL, "
                "worker_id=NULL, lease_expires_at=NULL, "
                "error='lease expired and retries exhausted', completed_at=?, updated_at=? "
                "WHERE id=? AND status='running' AND (" + expired + ")",
                [now, now, mission_id, now, grace],
            )
            if result.changes == 1:
                self.record_event(mission_id, "recovered", "failed")
        return recovered

    def mark_executed(self, mission_id, claim_token, result, result_hash, execution_time_ms):
        res = self._x(
            "UPDATE missions SET status='executed', result=?, result_hash=?, "
            "execution_time_ms=?, updated_at=? "
            "WHERE id=? AND claim_token=? AND status IN ('running','executed')",
            [result, result_hash, execution_time_ms, self._now_iso(), mission_id, claim_token],
        )
        if res.changes != 1:
            raise StoreError(f"mission {mission_id} could not be marked executed")
        self.record_event(mission_id, "executed", f"{execution_time_ms}ms")
        return self.get(mission_id)

    def finalize(self, mission_id, claim_token, state, result, result_hash, outcome, error=None):
        if state not in (MissionState.VERIFIED, MissionState.NO_CHANGE, MissionState.REJECTED):
            raise ValidationError(f"finalize does not accept state {state.value}")
        now = self._now_iso()
        res = self._x(
            "UPDATE missions SET status=?, outcome=?, result=COALESCE(?, result), "
            "result_hash=COALESCE(?, result_hash), error=?, completed_at=?, updated_at=?, "
            "claim_token=NULL, lease_expires_at=NULL "
            "WHERE id=? AND claim_token=? AND status IN ('running','executed')",
            [state.value, outcome, result, result_hash, redact(error) if error else None,
             now, now, mission_id, claim_token],
        )
        if res.changes != 1:
            raise StoreError(f"mission {mission_id} could not be finalized")
        self.record_event(mission_id, state.value, outcome)
        return self.get(mission_id)

    def fail_or_retry(self, mission_id, claim_token, error, backoff_seconds):
        mission = self.get(mission_id)
        if not mission:
            raise StoreError(f"mission {mission_id} not found")
        if mission.claim_token != claim_token:
            raise StoreError(f"mission {mission_id} claim token mismatch")
        now_dt = self._now()
        now = iso(now_dt)
        safe_error = redact(error)
        if mission.attempts < mission.max_attempts:
            self._x(
                "UPDATE missions SET status='pending', claim_token=NULL, worker_id=NULL, "
                "lease_expires_at=NULL, error=?, next_attempt_at=?, updated_at=? "
                "WHERE id=? AND claim_token=?",
                [safe_error, iso(now_dt + timedelta(seconds=backoff_seconds)), now,
                 mission_id, claim_token],
            )
            self.record_event(mission_id, "retry_scheduled", f"attempt={mission.attempts}")
            return MissionState.PENDING
        self._x(
            "UPDATE missions SET status='failed', outcome='failed', error=?, "
            "claim_token=NULL, worker_id=NULL, lease_expires_at=NULL, completed_at=?, "
            "updated_at=? WHERE id=? AND claim_token=?",
            [safe_error, now, now, mission_id, claim_token],
        )
        self.record_event(mission_id, "failed", safe_error)
        return MissionState.FAILED

    def block(self, mission_id, reason, claim_token=None):
        now = self._now_iso()
        if claim_token is not None:
            res = self._x(
                "UPDATE missions SET status='blocked', outcome='blocked', error=?, "
                "claim_token=NULL, lease_expires_at=NULL, completed_at=?, updated_at=? "
                "WHERE id=? AND claim_token=? AND status IN ('pending','running')",
                [redact(reason), now, now, mission_id, claim_token],
            )
        else:
            res = self._x(
                "UPDATE missions SET status='blocked', outcome='blocked', error=?, "
                "claim_token=NULL, lease_expires_at=NULL, completed_at=?, updated_at=? "
                "WHERE id=? AND status IN ('pending','running')",
                [redact(reason), now, now, mission_id],
            )
        if res.changes != 1:
            raise StoreError(f"mission {mission_id} could not be blocked")
        self.record_event(mission_id, "blocked", reason)
        return self.get(mission_id)

    def approve(self, mission_id, approved_by):
        now = self._now_iso()
        res = self._x(
            "UPDATE missions SET approved_by=?, approved_at=?, requires_approval=1, "
            "status='pending', next_attempt_at=?, updated_at=? "
            "WHERE id=? AND status IN ('pending','blocked')",
            [approved_by, now, now, now, mission_id],
        )
        if res.changes != 1:
            raise StoreError(f"mission {mission_id} is not approvable")
        self.record_event(mission_id, "approved", approved_by)
        return self.get(mission_id)

    def cancel(self, mission_id, reason="cancelled by owner"):
        now = self._now_iso()
        res = self._x(
            "UPDATE missions SET status='cancelled', outcome='cancelled', error=?, "
            "claim_token=NULL, lease_expires_at=NULL, worker_id=NULL, "
            "completed_at=?, updated_at=? "
            "WHERE id=? AND status IN ('pending','blocked')",
            [redact(reason), now, now, mission_id],
        )
        if res.changes != 1:
            raise StoreError(f"mission {mission_id} is not cancellable")
        self.record_event(mission_id, "cancelled", redact(reason))
        return self.get(mission_id)

    def append_evidence(self, mission_id, draft):
        for _ in range(3):
            rows = self._q(
                "SELECT COALESCE(MAX(seq),0) AS seq FROM evidence WHERE mission_id=?",
                [mission_id],
            )
            seq = int(rows[0]["seq"]) + 1 if rows else 1
            head = self._q(
                "SELECT entry_hash FROM evidence WHERE mission_id=? ORDER BY seq DESC LIMIT 1",
                [mission_id],
            )
            prev = head[0]["entry_hash"] if head else "0" * 64
            entry = build_evidence(mission_id, seq, prev, draft)
            import json

            try:
                self._x(
                    "INSERT INTO evidence (mission_id, seq, kind, source_type, source, "
                    "observed_at, content, content_hash, prev_hash, entry_hash, meta) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    [mission_id, seq, entry.kind, entry.source_type, entry.source,
                     entry.observed_at, entry.content, entry.content_hash, entry.prev_hash,
                     entry.entry_hash, json.dumps(entry.meta)],
                )
            except Exception:
                continue
            self.record_event(mission_id, "evidence", f"seq={seq} kind={entry.kind}")
            return entry
        raise StoreError(f"could not append evidence for mission {mission_id}")

    def list_evidence(self, mission_id):
        rows = self._q(
            "SELECT id, mission_id, seq, kind, source_type, source, observed_at, content, "
            "content_hash, prev_hash, entry_hash, meta FROM evidence "
            "WHERE mission_id=? ORDER BY seq ASC",
            [mission_id],
        )
        import json

        out = []
        for row in rows:
            try:
                meta = json.loads(row.get("meta") or "{}")
            except (TypeError, ValueError):
                meta = {}
            out.append(
                Evidence(
                    id=row.get("id"), mission_id=int(row["mission_id"]),
                    seq=int(row["seq"]), kind=row["kind"], source_type=row["source_type"],
                    source=row["source"], observed_at=row["observed_at"],
                    content=row.get("content") or "", content_hash=row["content_hash"],
                    prev_hash=row["prev_hash"], entry_hash=row["entry_hash"],
                    meta=meta if isinstance(meta, dict) else {},
                )
            )
        return out

    def verify_evidence(self, mission_id):
        return verify_chain(self.list_evidence(mission_id))

    def has_prior_evidence(self, kind, source, content_hash, exclude_mission_id):
        rows = self._q(
            "SELECT 1 AS found FROM evidence e JOIN missions m ON m.id=e.mission_id "
            "WHERE e.kind=? AND e.source=? AND e.content_hash=? AND e.mission_id!=? "
            "AND m.status IN ('verified','no_change') LIMIT 1",
            [kind, source, content_hash, exclude_mission_id],
        )
        return bool(rows)

    def counts(self):
        rows = self._q("SELECT status, COUNT(*) AS n FROM missions GROUP BY status")
        by_state = {r["status"]: int(r["n"]) for r in rows}
        distinct = self._q(
            "SELECT COUNT(*) AS n FROM ("
            "SELECT DISTINCT e.source, e.content_hash FROM evidence e "
            "JOIN missions m ON m.id=e.mission_id "
            "WHERE m.status='verified' AND e.source_type='external')"
        )
        evidence_count = self._q("SELECT COUNT(*) AS n FROM evidence")
        return {
            "by_state": by_state,
            "verified_distinct": int(distinct[0]["n"]) if distinct else 0,
            "evidence_entries": int(evidence_count[0]["n"]) if evidence_count else 0,
        }

    def record_event(self, mission_id, event, detail=""):
        self._x(
            "INSERT INTO mission_events (mission_id, event, detail, created_at) VALUES (?,?,?,?)",
            [mission_id, event, redact(detail or ""), self._now_iso()],
        )

    def list_missions(self, limit=50, status=None, kind=None):
        limit = max(1, min(int(limit), 100))
        clauses, params = [], []
        if status:
            clauses.append("status=?")
            params.append(status)
        if kind:
            clauses.append("kind=?")
            params.append(kind)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(limit)
        rows = self._q(
            f"SELECT {MISSION_COLUMNS} FROM missions{where} ORDER BY id DESC LIMIT ?",
            params,
        )
        return [Mission.from_row(row) for row in rows]

    def list_events(self, limit=50, mission_id=None):
        limit = max(1, min(int(limit), 200))
        clauses, params = [], []
        if mission_id is not None:
            clauses.append("mission_id=?")
            params.append(mission_id)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(limit)
        rows = self._q(
            "SELECT id, mission_id, event, detail, created_at FROM mission_events"
            f"{where} ORDER BY id DESC LIMIT ?",
            params,
        )
        return [dict(row) for row in rows]

    def list_recent_evidence(self, limit=50, q=None, verified_only=False):
        limit = max(1, min(int(limit), 100))
        needle = (q or "").strip()
        clauses, params = [], []
        if verified_only:
            clauses.append("m.status IN ('verified','no_change')")
        if needle:
            escaped = (
                needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            )
            like = f"%{escaped}%"
            clauses.append(
                "(e.content LIKE ? ESCAPE '\\' OR e.source LIKE ? ESCAPE '\\' "
                "OR m.mission_text LIKE ? ESCAPE '\\')"
            )
            params.extend([like, like, like])
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(limit)
        rows = self._q(
            "SELECT e.id, e.mission_id, e.seq, e.kind, e.source_type, e.source, "
            "e.observed_at, e.content, e.content_hash, e.prev_hash, e.entry_hash, "
            "e.meta, m.mission_text, m.status AS mission_status, m.kind AS mission_kind "
            "FROM evidence e JOIN missions m ON m.id=e.mission_id"
            f"{where} ORDER BY e.id DESC LIMIT ?",
            params,
        )
        import json

        out = []
        for row in rows:
            try:
                meta = json.loads(row.get("meta") or "{}")
            except (TypeError, ValueError):
                meta = {}
            out.append(
                {
                    "id": row.get("id"),
                    "mission_id": int(row["mission_id"]),
                    "seq": int(row["seq"]),
                    "kind": row["kind"],
                    "source_type": row["source_type"],
                    "source": row["source"],
                    "observed_at": row["observed_at"],
                    "content": row.get("content") or "",
                    "content_hash": row["content_hash"],
                    "prev_hash": row["prev_hash"],
                    "entry_hash": row["entry_hash"],
                    "meta": meta if isinstance(meta, dict) else {},
                    "mission_text": row.get("mission_text") or "",
                    "mission_status": row.get("mission_status") or "",
                    "mission_kind": row.get("mission_kind") or "",
                }
            )
        return out
