"""D1MissionStore against a real SQLite engine.

The Cloudflare D1 HTTP API is not reachable in this environment.  These tests
apply the *same migration SQL* to a local SQLite database and drive the store
through an adapter with D1's ``rows/changes/last_row_id`` contract.  This
validates SQL syntax, parameter counts, state transitions, and triggers.  It
does NOT prove the remote D1 deployment works; that still needs credentials.
"""
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from sauron.config import Settings
from sauron.d1 import D1Result
from sauron.errors import StoreError
from sauron.evaluators import DeterministicAuditor, DeterministicEvaluator
from sauron.evidence import verify_chain
from sauron.models import EvidenceDraft, EvidenceSource, MissionState, sha256_hex
from sauron.orchestrator import Orchestrator, RegistryPlanner
from sauron.store import D1MissionStore
from sauron.workers import AiWorker, EchoWorker

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


class FakeClock:
    def __init__(self):
        self.now = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += timedelta(seconds=seconds)


class SqliteD1Adapter:
    """Adapts sqlite3 to the D1Client.execute/query surface."""

    def __init__(self, connection: sqlite3.Connection):
        self.connection = connection
        self.lock = threading.RLock()
        self.statements = []

    def execute(self, sql: str, params=None):
        params = params or []
        placeholders = sql.count("?")
        assert placeholders == len(params), (
            f"parameter count mismatch: {placeholders} placeholders, {len(params)} params"
        )
        with self.lock:
            cursor = self.connection.execute(sql, params)
            rows = []
            if cursor.description:
                columns = [d[0] for d in cursor.description]
                rows = [dict(zip(columns, row)) for row in cursor.fetchall()]
            changes = cursor.rowcount if cursor.rowcount is not None else 0
            last_row_id = cursor.lastrowid
            self.connection.commit()
            self.statements.append(sql)
            return D1Result(rows=rows, changes=max(0, changes), last_row_id=last_row_id)

    def query(self, sql: str, params=None):
        return self.execute(sql, params).rows


@pytest.fixture
def store():
    connection = sqlite3.connect(":memory:", check_same_thread=False)
    connection.executescript((MIGRATIONS / "001_create_missions.sql").read_text())
    connection.executescript((MIGRATIONS / "002_mission_engine.sql").read_text())
    adapter = SqliteD1Adapter(connection)
    clock = FakeClock()
    yield D1MissionStore(adapter, clock=clock), adapter, clock
    connection.close()


def test_submit_get_and_dedupe(store):
    d1, _, _ = store
    mission_id, created = d1.submit("do work", kind="echo", dedupe_key="k1")
    assert created is True
    same_id, created_again = d1.submit("do work", kind="echo", dedupe_key="k1")
    assert same_id == mission_id
    assert created_again is False
    mission = d1.get(mission_id)
    assert mission.mission_text == "do work"
    assert mission.status is MissionState.PENDING


def test_claim_is_exclusive(store):
    d1, _, _ = store
    mission_id, _ = d1.submit("x")
    first = d1.claim_next("w1", 30)
    assert first.id == mission_id
    assert first.attempts == 1
    assert d1.claim_next("w2", 30) is None


def test_priority_order(store):
    d1, _, _ = store
    low, _ = d1.submit("low", priority=0)
    high, _ = d1.submit("high", priority=5)
    assert d1.claim_next("w", 30).id == high
    assert d1.claim_next("w", 30).id == low


def test_lease_recovery_requeues(store):
    d1, adapter, clock = store
    mission_id, _ = d1.submit("x", max_attempts=2)
    d1.claim_next("w1", 30)
    assert d1.recover_expired(30) == 0
    clock.advance(31)
    assert d1.recover_expired(30) == 1
    assert d1.get(mission_id).status is MissionState.PENDING
    second = d1.claim_next("w2", 30)
    assert second.id == mission_id
    assert second.attempts == 2
    clock.advance(31)
    d1.recover_expired(30)
    assert d1.get(mission_id).status is MissionState.FAILED
    rows = adapter.query(
        "SELECT event, detail FROM mission_events WHERE mission_id=? AND event='recovered' "
        "ORDER BY id",
        [mission_id],
    )
    assert [(r["event"], r["detail"]) for r in rows] == [
        ("recovered", "requeued"),
        ("recovered", "failed"),
    ]


def test_backoff(store):
    d1, _, clock = store
    mission_id, _ = d1.submit("x", max_attempts=3)
    mission = d1.claim_next("w", 30)
    state = d1.fail_or_retry(mission.id, mission.claim_token, "boom", 60)
    assert state is MissionState.PENDING
    assert d1.claim_next("w", 30) is None
    clock.advance(61)
    assert d1.claim_next("w", 30).id == mission_id


def test_cancel_pending_and_blocked_only(store):
    d1, _, _ = store
    pending_id, _ = d1.submit("cancel me")
    cancelled = d1.cancel(pending_id, "owner changed plan")
    assert cancelled.status is MissionState.CANCELLED
    blocked_id, _ = d1.submit("deploy", kind="deploy", requires_approval=True)
    d1.block(blocked_id, "owner approval required")
    assert d1.cancel(blocked_id, "not approved").status is MissionState.CANCELLED
    running_id, _ = d1.submit("running")
    d1.claim_next("w", 30)
    with pytest.raises(StoreError):
        d1.cancel(running_id)


def test_approval_gating(store):
    d1, _, _ = store
    mission_id, _ = d1.submit("deploy", kind="deploy", requires_approval=True)
    assert d1.claim_next("w", 30) is None
    d1.approve(mission_id, "owner")
    assert d1.claim_next("w", 30).id == mission_id


def test_full_lifecycle_and_evidence_chain(store):
    d1, adapter, _ = store
    mission_id, _ = d1.submit("probe", kind="http_probe")
    mission = d1.claim_next("w", 30)
    entry = d1.append_evidence(mission_id, EvidenceDraft(
        kind="http_probe", source_type=EvidenceSource.EXTERNAL,
        source="https://example.com", content="body", meta={"status": 200},
    ))
    assert entry.seq == 1
    d1.mark_executed(mission_id, mission.claim_token, "body", sha256_hex("body"), 12)
    finalized = d1.finalize(
        mission_id, mission.claim_token, MissionState.VERIFIED, "body",
        sha256_hex("body"), "verified",
    )
    assert finalized.status is MissionState.VERIFIED
    entries = d1.list_evidence(mission_id)
    assert verify_chain(entries) == (True, "ok")
    counts = d1.counts()
    assert counts["by_state"]["verified"] == 1
    assert counts["verified_distinct"] == 1
    assert counts["evidence_entries"] == 1


def test_evidence_is_append_only_at_database_level(store):
    d1, adapter, _ = store
    mission_id, _ = d1.submit("x")
    d1.append_evidence(mission_id, EvidenceDraft(
        kind="echo", source_type=EvidenceSource.DETERMINISTIC,
        source="local", content="v1",
    ))
    with pytest.raises(sqlite3.Error):
        adapter.execute("UPDATE evidence SET content='v2' WHERE mission_id=?", [mission_id])
    with pytest.raises(sqlite3.Error):
        adapter.execute("DELETE FROM evidence WHERE mission_id=?", [mission_id])


def test_finalize_rejects_stale_claim(store):
    d1, _, _ = store
    mission_id, _ = d1.submit("x")
    d1.claim_next("w", 30)
    with pytest.raises(Exception):
        d1.finalize(mission_id, "wrong-token", MissionState.VERIFIED, "r",
                    sha256_hex("r"), "verified")


def test_mission_events_are_recorded(store):
    d1, adapter, _ = store
    mission_id, _ = d1.submit("x")
    d1.claim_next("w", 30)
    rows = adapter.query(
        "SELECT event FROM mission_events WHERE mission_id=? ORDER BY id", [mission_id]
    )
    events = [r["event"] for r in rows]
    assert "submitted" in events
    assert "claimed" in events


def test_orchestrator_lifecycle_on_d1_store(store):
    d1, _, _ = store
    mission_id, _ = d1.submit("hello", kind="echo")
    orchestrator = Orchestrator(
        d1,
        RegistryPlanner([EchoWorker(), AiWorker(None)]),
        DeterministicEvaluator(),
        DeterministicAuditor(),
        Settings(lease_seconds=30),
    )
    report = orchestrator.run_cycle("worker-1")
    assert report.state == MissionState.VERIFIED.value
    assert d1.get(mission_id).status is MissionState.VERIFIED
    assert d1.verify_evidence(mission_id) == (True, "ok")
    assert d1.counts()["by_state"]["verified"] == 1


def test_parameter_counts_match_placeholders(store):
    # The adapter asserts placeholder/parameter parity on every statement.
    d1, adapter, clock = store
    mission_id, _ = d1.submit("x", kind="echo", payload={"a": 1}, dedupe_key="p1")
    d1.claim_next("w", 30)
    d1.recover_expired(30)
    clock.advance(1000)
    d1.recover_expired(30)
    assert adapter.statements
