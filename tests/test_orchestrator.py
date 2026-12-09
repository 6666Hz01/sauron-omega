"""End-to-end orchestration.

Real EchoWorker and real HttpProbeWorker paths run in-process; a local HTTP
server supplies external evidence.  Small deterministic test workers are used
only to simulate failure, retry, and approval scenarios.
"""
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from sauron.config import Settings
from sauron.evaluators import DeterministicAuditor, DeterministicEvaluator
from sauron.models import (
    EvidenceDraft,
    EvidenceSource,
    ExecutionResult,
    Mission,
    MissionState,
)
from sauron.orchestrator import Orchestrator, RegistryPlanner
from sauron.store import InMemoryStore
from sauron.workers import AiWorker, EchoWorker, HttpProbeWorker


class FakeClock:
    def __init__(self):
        self.now = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += timedelta(seconds=seconds)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        body = b"external-body-v1"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        return


@pytest.fixture(scope="module")
def server():
    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


class FlakyWorker:
    """Test double: fails once, then succeeds deterministically."""

    kind = "flaky"

    def __init__(self):
        self.calls = 0

    def execute(self, mission: Mission) -> ExecutionResult:
        self.calls += 1
        if self.calls == 1:
            return ExecutionResult.failed("transient upstream error")
        draft = EvidenceDraft(
            kind="flaky", source_type=EvidenceSource.DETERMINISTIC,
            source="test-double", content="recovered",
        )
        return ExecutionResult.success("recovered", [draft])


class CrashingWorker:
    kind = "crash"

    def execute(self, mission: Mission) -> ExecutionResult:
        raise RuntimeError("boom")


class SelfCertifyingWorker:
    kind = "selfcert"

    def execute(self, mission: Mission) -> ExecutionResult:
        return ExecutionResult.success("I verified my own work", [])


class DeployWorker:
    kind = "deploy"

    def execute(self, mission: Mission) -> ExecutionResult:
        draft = EvidenceDraft(
            kind="deploy", source_type=EvidenceSource.DETERMINISTIC,
            source="test-double", content="deploy plan executed",
        )
        return ExecutionResult.success("deploy plan executed", [draft])


def settings(**overrides):
    base = dict(
        lease_seconds=30,
        retry_base_seconds=1.0,
        retry_max_seconds=2.0,
        max_cycles=10,
    )
    base.update(overrides)
    return Settings(**base)


def build(store, extra_workers=()):
    workers = [EchoWorker(), HttpProbeWorker(allow_private=True), AiWorker(None), *extra_workers]
    return Orchestrator(
        store,
        RegistryPlanner(workers),
        DeterministicEvaluator(),
        DeterministicAuditor(),
        settings(),
    )


def test_echo_end_to_end_verifies_but_is_not_external():
    store = InMemoryStore()
    mission_id, _ = store.submit("hello", kind="echo")
    orchestrator = build(store)
    report = orchestrator.run_cycle("w1")
    assert report.state == MissionState.VERIFIED.value
    assert report.verified_distinct is False
    assert store.verify_evidence(mission_id) == (True, "ok")
    assert store.counts()["verified_distinct"] == 0


def test_http_probe_end_to_end_verifies_distinct(server):
    store = InMemoryStore()
    mission_id, _ = store.submit("probe", kind="http_probe", payload={"url": f"{server}/ok"})
    orchestrator = build(store)
    report = orchestrator.run_cycle("w1")
    assert report.state == MissionState.VERIFIED.value
    assert report.verified_distinct is True
    assert store.counts()["verified_distinct"] == 1
    entries = store.list_evidence(mission_id)
    assert entries[0].source_type == "external"


def test_identical_external_evidence_becomes_no_change(server):
    store = InMemoryStore()
    url = f"{server}/ok"
    store.submit("probe one", kind="http_probe", payload={"url": url})
    store.submit("probe two", kind="http_probe", payload={"url": url})
    orchestrator = build(store)
    first = orchestrator.run_cycle("w1")
    second = orchestrator.run_cycle("w1")
    assert first.state == MissionState.VERIFIED.value
    assert second.state == MissionState.NO_CHANGE.value
    assert store.counts()["verified_distinct"] == 1


def test_ai_mission_without_provider_is_blocked_not_faked():
    store = InMemoryStore()
    store.submit("answer this", kind="ai_answer")
    report = build(store).run_cycle("w1")
    assert report.state == MissionState.BLOCKED.value
    assert "no model provider" in report.reason
    assert store.counts()["by_state"].get("verified", 0) == 0


def test_unknown_kind_is_blocked():
    store = InMemoryStore()
    store.submit("mystery", kind="unknown_kind")
    report = build(store).run_cycle("w1")
    assert report.state == MissionState.BLOCKED.value
    assert "no worker" in report.reason


def test_financial_kind_is_never_executed():
    store = InMemoryStore()
    store.submit("send money", kind="payment")
    report = build(store).run_cycle("w1")
    assert report.state == MissionState.BLOCKED.value
    assert "financial" in report.reason


def test_unapproved_consequential_kind_is_blocked():
    store = InMemoryStore()
    store.submit("deploy", kind="deploy")
    report = build(store, [DeployWorker()]).run_cycle("w1")
    assert report.state == MissionState.BLOCKED.value
    assert "owner approval" in report.reason


def test_approved_consequential_kind_runs():
    store = InMemoryStore()
    mission_id, _ = store.submit("deploy", kind="deploy", requires_approval=True)
    store.approve(mission_id, "owner")
    report = build(store, [DeployWorker()]).run_cycle("w1")
    assert report.state == MissionState.VERIFIED.value
    assert report.verified_distinct is False


def test_requires_approval_mission_is_not_claimed_until_approved():
    store = InMemoryStore()
    store.submit("deploy", kind="deploy", requires_approval=True)
    report = build(store, [DeployWorker()]).run_cycle("w1")
    assert report.reason == "idle"


def test_transient_failure_retries_then_verifies():
    clock = FakeClock()
    store = InMemoryStore(clock=clock)
    mission_id, _ = store.submit("flaky", kind="flaky", max_attempts=3)
    orchestrator = build(store, [FlakyWorker()])
    first = orchestrator.run_cycle("w1")
    assert first.state == MissionState.PENDING.value
    assert first.outcome == "retry_scheduled"
    clock.advance(5)
    second = orchestrator.run_cycle("w1")
    assert second.state == MissionState.VERIFIED.value
    assert store.get(mission_id).attempts == 2


def test_worker_crash_is_recorded_as_failure():
    store = InMemoryStore()
    store.submit("crash", kind="crash", max_attempts=1)
    report = build(store, [CrashingWorker()]).run_cycle("w1")
    assert report.state == MissionState.FAILED.value
    assert "worker crashed" in report.reason


def test_self_certifying_worker_is_rejected():
    store = InMemoryStore()
    mission_id, _ = store.submit("selfcert", kind="selfcert", max_attempts=1)
    report = build(store, [SelfCertifyingWorker()]).run_cycle("w1")
    assert report.state == MissionState.REJECTED.value
    assert store.counts()["by_state"].get("verified", 0) == 0
    assert store.get(mission_id).status is MissionState.REJECTED


def test_stuck_mission_is_recovered_by_another_worker(server):
    clock = FakeClock()
    store = InMemoryStore(clock=clock)
    mission_id, _ = store.submit("probe", kind="http_probe", payload={"url": f"{server}/ok"})
    abandoned = store.claim_next("dead-worker", 30)
    assert abandoned.id == mission_id
    clock.advance(31)
    report = build(store).run_cycle("recovery-worker")
    assert report.state == MissionState.VERIFIED.value
    mission = store.get(mission_id)
    assert mission.attempts == 2
    assert mission.worker_id == "recovery-worker"


class SlowWorker:
    kind = "slow"

    def execute(self, mission: Mission) -> ExecutionResult:
        time.sleep(0.15)
        draft = EvidenceDraft(
            kind="slow", source_type=EvidenceSource.DETERMINISTIC,
            source="test-double", content="finished slowly",
        )
        return ExecutionResult.success("finished slowly", [draft])


class CountingStore(InMemoryStore):
    def __init__(self):
        super().__init__()
        self.heartbeats = 0

    def heartbeat(self, mission_id, claim_token, lease_seconds):
        self.heartbeats += 1
        return super().heartbeat(mission_id, claim_token, lease_seconds)


def test_long_worker_is_heartbeated_during_execution():
    store = CountingStore()
    store.submit("slow", kind="slow")
    orchestrator = Orchestrator(
        store,
        RegistryPlanner([SlowWorker()]),
        DeterministicEvaluator(),
        DeterministicAuditor(),
        Settings(lease_seconds=30),
        heartbeat_interval=0.02,
    )
    report = orchestrator.run_cycle("w1")
    assert report.state == MissionState.VERIFIED.value
    assert store.heartbeats >= 3


class FailingEvidenceStore(InMemoryStore):
    """Test double: simulates a database write failure for evidence."""

    def append_evidence(self, mission_id, draft):
        from sauron.errors import StoreError

        raise StoreError("evidence write failed")


def test_evidence_write_failure_never_verifies():
    store = FailingEvidenceStore()
    store.submit("hello", kind="echo", max_attempts=1)
    report = build(store).run_cycle("w1")
    assert report.state == MissionState.FAILED.value
    assert "evidence" in report.reason
    assert store.counts()["by_state"].get("verified", 0) == 0


def test_idle_cycle_is_reported():
    report = build(InMemoryStore()).run_cycle("w1")
    assert report.reason == "idle"
    assert report.mission_id is None


def test_run_stops_when_queue_is_empty():
    store = InMemoryStore()
    store.submit("one", kind="echo")
    store.submit("two", kind="echo")
    reports = build(store).run("w1", 10)
    assert len(reports) == 3
    assert reports[-1].reason == "idle"
