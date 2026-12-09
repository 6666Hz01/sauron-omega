"""Bounded background autonomy tests using the real service and memory store."""
from __future__ import annotations

import time

from sauron.autonomy import AutoRunner
from sauron.config import Settings
from sauron.service import SauronService
from sauron.store import InMemoryStore


def _service(auto_seconds=60.0):
    return SauronService(
        InMemoryStore(),
        Settings(
            lease_seconds=30,
            auto_cycle_seconds=auto_seconds,
            auto_cycle_missions=1,
        ),
    )


def test_auto_runner_executes_queued_mission_and_stops():
    service = _service()
    mission_id = service.submit({"text": "automatic echo", "kind": "echo"})["mission"]["id"]
    runner = AutoRunner(service, 0.05, missions_per_cycle=1)
    service.attach_auto_runner(runner)
    assert runner.start() is True
    deadline = time.monotonic() + 3
    try:
        while time.monotonic() < deadline:
            if service.store.get(mission_id).status.value == "verified":
                break
            time.sleep(0.02)
        assert service.store.get(mission_id).status.value == "verified"
        status = service.system()["autonomy"]
        assert status["enabled"] is True
        assert status["runtime"]["running"] is True
        assert status["runtime"]["runs"] >= 1
    finally:
        assert runner.stop() is True
    assert runner.status()["running"] is False
    assert service.store.counts()["by_state"] == {"verified": 1}


def test_auto_runner_reports_conflict_without_crashing():
    service = _service()
    runner = AutoRunner(service, 60.0)
    service.attach_auto_runner(runner)
    assert service._run_lock.acquire(blocking=False) is True
    try:
        runner.run_once()
        assert runner.status()["last_error"] == "another engine run is active"
    finally:
        service._run_lock.release()
    assert runner.status()["runs"] == 1
