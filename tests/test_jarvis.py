"""JARVIS deterministic console tests.

These use the real service, real in-memory store and real orchestrator.  The
only double is a deterministic fake gateway for the optional model fallback.
No external network or paid provider is contacted.
"""
from __future__ import annotations

import pytest

from sauron.config import Settings
from sauron.errors import GovernanceError, UnavailableError, ValidationError
from sauron.jarvis import handle
from sauron.service import SauronService
from sauron.store import InMemoryStore


class FakeGateway:
    name = "fake-gateway"

    def __init__(self):
        self.prompts: list[str] = []

    def complete(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return "Deterministic fake answer."


def service(*, gateway=None, kill_switch=False) -> SauronService:
    settings = Settings(
        api_token="test-owner-token-1234567890",
        session_secret="s" * 32,
        cookie_secure=False,
        kill_switch=kill_switch,
    )
    return SauronService(InMemoryStore(), settings, gateway=gateway, backend_label="memory")


def test_help_and_status_work_without_a_model():
    svc = service(gateway=None)
    help_result = handle(svc, "help")
    assert help_result["intent"] == "help"
    assert "prove <id>" in help_result["message"]
    assert "probe <url>" in help_result["message"]

    status = handle(svc, "status")
    assert status["intent"] == "status"
    assert status["result"]["version"] == "1.7.0"
    assert status["result"]["policy"]["kill_switch"] is False

    capabilities = handle(svc, "capabilities")
    assert capabilities["intent"] == "capabilities"
    assert any(item["capability"] == "jarvis_console" for item in capabilities["result"]["items"])


def test_probe_queues_a_mission_and_run_executes_echo():
    svc = service(gateway=None)
    queued = handle(svc, "probe https://example.com/")
    assert queued["intent"] == "probe"
    mission_id = queued["result"]["mission"]["id"]
    assert queued["result"]["mission"]["kind"] == "http_probe"
    assert queued["result"]["mission"]["status"] == "pending"

    with pytest.raises(UnavailableError):
        handle(svc, "plan one echo step")
    svc.submit({"text": "echo", "kind": "echo", "priority": 100})

    run = handle(svc, "run 1")
    assert run["intent"] == "run"
    assert run["result"]["reports"][0]["state"] in ("verified", "blocked", "failed", "no_change")

    detail = handle(svc, f"mission {mission_id}")
    assert detail["intent"] == "mission"
    assert detail["result"]["mission"]["id"] == mission_id


def test_unknown_command_is_honest_without_a_model():
    result = handle(service(gateway=None), "what is the meaning of life")
    assert result["handled"] is False
    assert result["intent"] == "unknown"
    assert "Unknown command" in result["message"]


def test_unknown_command_uses_optional_model_fallback():
    gateway = FakeGateway()
    result = handle(service(gateway=gateway), "what is the meaning of life")
    assert result["handled"] is True
    assert result["intent"] == "model_chat"
    assert result["result"]["answer"] == "Deterministic fake answer."
    assert gateway.prompts


def test_consequential_commands_are_blocked_by_jarvis():
    result = handle(service(gateway=None), "deploy production")
    assert result["handled"] is False
    assert result["intent"] == "blocked"


def test_kill_switch_blocks_engine_but_not_queueing():
    svc = service(gateway=None, kill_switch=True)
    submitted = svc.submit({"text": "echo", "kind": "echo"})
    assert submitted["created"] is True
    with pytest.raises(GovernanceError, match="kill switch"):
        svc.run_engine(cycles=1)
    with pytest.raises(ValidationError):
        handle(svc, "run 99")


def test_prove_command_returns_a_proof():
    svc = service(gateway=None)
    submitted = svc.submit({"text": "jarvis proof", "kind": "echo"})
    mission_id = submitted["mission"]["id"]
    handle(svc, "run 1")
    result = handle(svc, f"prove {mission_id}")
    assert result["intent"] == "prove"
    assert result["result"]["accepted"] is True
    assert result["result"]["chain"]["ok"] is True


def test_openalex_command_queues_a_research_mission():
    svc = service(gateway=None)
    result = handle(svc, "openalex graph neural networks")
    assert result["intent"] == "openalex"
    mission = result["result"]["mission"]
    assert mission["kind"] == "openalex_search"
    assert mission["status"] == "pending"
    assert mission["payload"]["query"] == "graph neural networks"
