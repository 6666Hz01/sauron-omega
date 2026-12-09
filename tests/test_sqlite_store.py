"""Real SQLite file backend tests.

These tests exercise the same migrations and D1MissionStore contract against a
durable local file.  They do not contact Cloudflare D1.
"""
from __future__ import annotations

import threading

from sauron.config import Settings
from sauron.evaluators import DeterministicAuditor, DeterministicEvaluator
from sauron.models import MissionState
from sauron.orchestrator import Orchestrator, RegistryPlanner
from sauron.service import SauronService
from sauron.sqlite import SqliteMissionStore
from sauron.workers import EchoWorker


def _run_echo(store, cycles=1):
    orchestrator = Orchestrator(
        store,
        RegistryPlanner([EchoWorker()]),
        DeterministicEvaluator(),
        DeterministicAuditor(),
        Settings(lease_seconds=30, max_cycles=cycles),
    )
    return orchestrator.run("sqlite-worker", cycles)


def test_sqlite_mission_and_evidence_survive_reopen(tmp_path):
    path = tmp_path / "sauron.db"
    store = SqliteMissionStore(path)
    mission_id, created = store.submit("persist me", kind="echo")
    assert created is True
    reports = _run_echo(store)
    assert reports[0].state == "verified"
    store.close()

    reopened = SqliteMissionStore(path)
    try:
        mission = reopened.get(mission_id)
        assert mission is not None
        assert mission.status is MissionState.VERIFIED
        assert len(reopened.list_evidence(mission_id)) == 1
        assert reopened.verify_evidence(mission_id) == (True, "ok")
        counts = reopened.counts()
        assert counts["by_state"] == {"verified": 1}
        # echo evidence is deterministic, so it is not external distinct evidence
        assert counts["verified_distinct"] == 0
    finally:
        reopened.close()


def test_sqlite_migrations_are_idempotent(tmp_path):
    path = tmp_path / "sauron.db"
    first = SqliteMissionStore(path)
    first.submit("one", kind="echo")
    first.close()

    second = SqliteMissionStore(path)
    try:
        assert second.counts()["by_state"] == {"pending": 1}
    finally:
        second.close()


def test_sqlite_claim_is_exclusive_across_threads(tmp_path):
    store = SqliteMissionStore(tmp_path / "sauron.db")
    try:
        mission_id, _ = store.submit("one winner", kind="echo")
        barrier = threading.Barrier(8)
        results = []
        lock = threading.Lock()

        def claim(index):
            barrier.wait()
            claimed = store.claim_next(f"worker-{index}", 30)
            with lock:
                results.append(claimed)

        threads = [threading.Thread(target=claim, args=(index,)) for index in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        winners = [mission for mission in results if mission is not None]
        assert len(winners) == 1
        assert winners[0].id == mission_id
        assert store.get(mission_id).status is MissionState.RUNNING
    finally:
        store.close()


def test_service_reports_sqlite_backend(tmp_path):
    store = SqliteMissionStore(tmp_path / "sauron.db")
    try:
        service = SauronService(store, Settings(lease_seconds=30))
        assert service.backend_label == "sqlite"
        assert service.system()["backend"] == "sqlite"
    finally:
        store.close()
