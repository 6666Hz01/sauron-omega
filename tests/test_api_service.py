"""Service-level tests for the command application API.

These tests use the real InMemoryStore and real orchestrator.  The only test
double is a deterministic FakeGateway for model-backed paths; no network call
is made.  Remote D1 and remote providers are not exercised here.
"""
from __future__ import annotations

import json

import pytest

from sauron.config import Settings
from sauron.errors import ConflictError, GovernanceError, UnavailableError, ValidationError
from sauron.service import SauronService
from sauron.store import InMemoryStore


class FakeGateway:
    name = "fake-gateway"

    def __init__(self):
        self.prompts: list[str] = []

    def complete(self, prompt: str) -> str:
        self.prompts.append(prompt)
        if "You are the critic" in prompt:
            return "Critic: the plan lacks an explicit rollback."
        if "You are the synthesizer" in prompt:
            return "Synthesis: proceed in a bounded pilot with a rollback gate."
        if "Central Intelligence" in prompt:
            return "Use a bounded probe first, then evaluate the evidence."
        return "Analyst: gather evidence before committing resources."


def settings(**overrides) -> Settings:
    values = {
        "api_token": "test-owner-token-1234567890",
        "session_secret": "s" * 32,
        "cookie_secure": False,
    }
    values.update(overrides)
    return Settings(**values)


def service(gateway=None, backend_label="memory", **overrides) -> SauronService:
    return SauronService(
        InMemoryStore(),
        settings(**overrides),
        gateway=gateway,
        backend_label=backend_label,
    )


def test_system_is_honest_and_does_not_leak_secrets():
    svc = service(gateway=None)
    data = svc.system()
    rendered = json.dumps(data)
    assert data["backend"] == "memory"
    assert data["capabilities"]["development"] is False
    assert data["capabilities"]["evolution"] is False
    assert data["capabilities"]["chat"] is False
    assert data["policy"]["autonomous_money_movement"] is False
    assert "test-owner-token" not in rendered
    assert "s" * 32 not in rendered
    assert "cf_token" not in rendered


def test_submit_echo_is_idempotent_and_validated():
    svc = service()
    first = svc.submit({"text": "hello", "kind": "echo", "dedupe_key": "k1"})
    second = svc.submit({"text": "hello again", "kind": "echo", "dedupe_key": "k1"})
    assert first["created"] is True
    assert second["created"] is False
    assert first["mission"]["id"] == second["mission"]["id"]
    with pytest.raises(ValidationError):
        svc.submit({"text": "   ", "kind": "echo"})
    with pytest.raises(ValidationError):
        svc.submit({"text": "x", "kind": "not_a_kind"})
    with pytest.raises(ValidationError):
        svc.submit({"text": "x", "kind": "http_probe", "payload": {"url": "file:///etc/passwd"}})


def test_probe_url_rejects_credential_query_parameters():
    svc = service()
    with pytest.raises(ValidationError):
        svc.submit(
            {
                "text": "probe",
                "kind": "http_probe",
                "payload": {"url": "https://example.com/data?token=secret"},
            }
        )


def test_financial_kind_is_rejected_and_cannot_be_approved():
    svc = service()
    with pytest.raises(GovernanceError):
        svc.submit({"text": "pay", "kind": "payment"})
    mission_id, _ = svc.store.submit("pay", kind="payment")
    with pytest.raises(GovernanceError):
        svc.approve(mission_id)


def test_consequential_mission_requires_and_records_owner_approval():
    svc = service()
    result = svc.submit({"text": "release build", "kind": "release"})
    mission = result["mission"]
    assert mission["requires_approval"] is True
    assert mission["approved"] is False
    pending = svc.governance()["pending_approvals"]
    assert any(item["id"] == mission["id"] for item in pending)
    approved = svc.approve(mission["id"])
    assert approved["mission"]["approved"] is True
    assert approved["mission"]["approved_by"] == "owner"


def test_pending_mission_can_be_cancelled_but_running_cannot():
    svc = service()
    pending_id = svc.submit({"text": "cancel me", "kind": "echo"})["mission"]["id"]
    cancelled = svc.cancel(pending_id, reason="owner changed plan")
    assert cancelled["mission"]["status"] == "cancelled"
    assert cancelled["mission"]["outcome"] == "cancelled"
    events = svc.store.list_events(mission_id=pending_id)
    assert any(event["event"] == "cancelled" for event in events)

    running_id = svc.submit({"text": "running", "kind": "echo"})["mission"]["id"]
    svc.store.claim_next("test-worker", 30)
    with pytest.raises(ConflictError):
        svc.cancel(running_id)


class PlanningGateway:
    name = "planning-fake"

    def __init__(self, response: str):
        self.response = response
        self.prompts: list[str] = []

    def complete(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return self.response


def test_explicit_plan_is_idempotent_and_auto_runs():
    svc = service()
    body = {
        "goal": "two deterministic checks",
        "steps": [
            {"text": "first check", "kind": "echo"},
            {"text": "second check", "kind": "echo"},
        ],
        "auto_run": True,
    }
    first = svc.compose_plan(body)
    assert first["planner"] == "explicit"
    assert first["created_count"] == 2
    ids = [item["mission"]["id"] for item in first["missions"]]
    assert all(item["mission"]["status"] == "verified" for item in first["missions"])
    second = svc.compose_plan(body)
    assert second["created_count"] == 0
    assert [item["mission"]["id"] for item in second["missions"]] == ids


def test_plan_dedupe_includes_step_payload():
    svc = service()
    first = svc.compose_plan(
        {
            "goal": "same label, different target",
            "steps": [
                {
                    "text": "probe",
                    "kind": "http_probe",
                    "payload": {"url": "https://example.com"},
                }
            ],
        }
    )
    second = svc.compose_plan(
        {
            "goal": "same label, different target",
            "steps": [
                {
                    "text": "probe",
                    "kind": "http_probe",
                    "payload": {"url": "https://www.iana.org"},
                }
            ],
        }
    )
    assert first["created_count"] == 1
    assert second["created_count"] == 1
    assert first["missions"][0]["mission"]["id"] != second["missions"][0]["mission"]["id"]


def test_plan_consequential_step_waits_for_owner_approval():
    svc = service()
    result = svc.compose_plan(
        {
            "goal": "release later",
            "steps": [{"text": "release artifact", "kind": "release"}],
            "auto_run": True,
        }
    )
    mission = result["missions"][0]["mission"]
    assert mission["requires_approval"] is True
    assert mission["status"] == "pending"
    assert mission["approved"] is False


def test_plan_without_provider_requires_explicit_steps():
    svc = service(gateway=None)
    with pytest.raises(UnavailableError):
        svc.compose_plan({"goal": "plan without a model"})


def test_plan_rejects_financial_steps():
    svc = service()
    with pytest.raises(ValidationError):
        svc.compose_plan(
            {"goal": "bad plan", "steps": [{"text": "pay", "kind": "payment"}]}
        )


def test_model_planner_validates_json_before_persisting():
    gateway = PlanningGateway(
        '{"steps":[{"text":"probe public source","kind":"http_probe",'
        '"payload":{"url":"https://example.com"}}]}'
    )
    svc = service(gateway=gateway)
    result = svc.compose_plan({"goal": "research a public source"})
    assert result["planner"] == "planning-fake"
    assert result["created_count"] == 1
    assert result["missions"][0]["mission"]["kind"] == "http_probe"
    assert result["missions"][0]["mission"]["status"] == "pending"
    assert gateway.prompts


def test_model_planner_rejects_malformed_json():
    svc = service(gateway=PlanningGateway("I cannot return JSON today"))
    with pytest.raises(ValidationError):
        svc.compose_plan({"goal": "research"})


def test_engine_runs_echo_and_detail_exposes_valid_chain():
    svc = service()
    mission_id = svc.submit({"text": "hello", "kind": "echo"})["mission"]["id"]
    result = svc.run_engine(worker_id="test-worker", cycles=1)
    assert result["reports"][0]["state"] == "verified"
    detail = svc.mission_detail(mission_id)
    assert detail["mission"]["status"] == "verified"
    assert detail["chain_ok"] is True
    assert len(detail["evidence"]) == 1
    assert detail["evidence"][0]["source_type"] == "deterministic"


def test_council_uses_real_multi_role_calls_and_persists_evidence():
    gateway = FakeGateway()
    svc = service(gateway=gateway)
    mission_id = svc.submit({"text": "Should we launch a pilot?", "kind": "council"})["mission"]["id"]
    result = svc.run_engine(worker_id="council-worker", cycles=1)
    assert result["reports"][0]["state"] == "verified"
    assert len(gateway.prompts) == 3
    assert any("analyst" in prompt.lower() for prompt in gateway.prompts)
    assert any("critic" in prompt.lower() for prompt in gateway.prompts)
    assert any("synthesizer" in prompt.lower() for prompt in gateway.prompts)
    detail = svc.mission_detail(mission_id)
    payload = json.loads(detail["mission"]["result"])
    assert [item["role"] for item in payload["opinions"]] == ["analyst", "critic"]
    assert "Synthesis" in payload["synthesis"]
    assert detail["evidence"][0]["source_type"] == "model"
    assert detail["chain_ok"] is True


def test_chat_is_unavailable_without_provider_and_works_with_fake_provider():
    unavailable = service(gateway=None)
    with pytest.raises(UnavailableError):
        unavailable.chat("hello")
    available = service(gateway=FakeGateway())
    answer = available.chat("What next?")
    assert answer["ephemeral"] is True
    assert "bounded probe" in answer["answer"]


def test_blocked_model_mission_produces_an_alert():
    svc = service(gateway=None)
    svc.submit({"text": "answer this", "kind": "ai_answer"})
    result = svc.run_engine(worker_id="test-worker", cycles=1)
    assert result["reports"][0]["state"] == "blocked"
    alerts = svc.alerts()
    assert alerts["count"] >= 1
    assert any(alert["title"] == "Mission blocked" for alert in alerts["alerts"])


def test_knowledge_only_indexes_verified_or_no_change_missions():
    svc = service()
    verified_id = svc.submit({"text": "verified knowledge", "kind": "echo"})["mission"]["id"]
    svc.submit({"text": "unverified knowledge", "kind": "echo"})
    svc.run_engine(worker_id="test-worker", cycles=1)
    data = svc.knowledge(q="knowledge")
    assert data["available"] is True
    assert data["results"]
    assert all(row["mission_id"] == verified_id for row in data["results"])


def test_agents_and_governance_expose_real_registry_and_policies():
    svc = service(gateway=None)
    agents = svc.agents()
    ids = {agent["id"] for agent in agents["agents"]}
    assert {"echo", "http_probe", "evaluator", "auditor", "owner"} <= ids
    assert any(agent["status"] == "unavailable" for agent in agents["agents"])
    gov = svc.governance()
    assert gov["policies"]["autonomous_money_movement"] is False
    assert "payment" in gov["policies"]["financial_kinds_blocked"]
    assert gov["approval_channels"] == ["web owner session"]
    assert "browser JavaScript" in gov["secrets_policy"]


def test_mission_text_is_redacted_in_output():
    svc = service()
    mission_id = svc.submit(
        {"text": "use api_key=supersecretvalue for this", "kind": "echo"}
    )["mission"]["id"]
    detail = svc.mission_detail(mission_id)
    assert "supersecretvalue" not in detail["mission"]["text"]
    assert "[REDACTED]" in detail["mission"]["text"]
