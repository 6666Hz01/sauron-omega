"""Independent evaluation and audit.  Pure functions, no network, no mocks."""
from sauron.evaluators import DeterministicAuditor, DeterministicEvaluator
from sauron.evidence import build_evidence
from sauron.models import (
    EvaluationResult,
    Evidence,
    EvidenceDraft,
    EvidenceSource,
    ExecutionResult,
    Mission,
    Verdict,
)


def make_chain(*drafts: EvidenceDraft) -> list[Evidence]:
    entries = []
    prev = "0" * 64
    for seq, draft in enumerate(drafts, start=1):
        entry = build_evidence(1, seq, prev, draft)
        entries.append(entry)
        prev = entry.entry_hash
    return entries


def external_draft(content="payload", status=200, url="https://example.com"):
    return EvidenceDraft(
        kind="http_probe",
        source_type=EvidenceSource.EXTERNAL,
        source=url,
        content=content,
        meta={"status": status},
    )


def http_mission(url="https://example.com"):
    return Mission(id=1, mission_text="probe", kind="http_probe", payload={"url": url})


def test_no_evidence_is_rejected():
    evaluator = DeterministicEvaluator()
    result = evaluator.evaluate(
        http_mission(), ExecutionResult.success("done", []), [], prior_exists=False
    )
    assert result.verdict is Verdict.REJECTED


def test_worker_self_certification_without_evidence_is_rejected():
    evaluator = DeterministicEvaluator()
    execution = ExecutionResult.success("VERIFIED: I checked it myself", [])
    result = evaluator.evaluate(http_mission(), execution, [], prior_exists=False)
    assert result.verdict is Verdict.REJECTED


def test_simulated_evidence_never_verifies():
    evaluator = DeterministicEvaluator()
    entries = make_chain(EvidenceDraft(
        kind="http_probe", source_type=EvidenceSource.SIMULATED,
        source="simulation", content="fake", meta={"status": 200},
    ))
    result = evaluator.evaluate(
        http_mission(), ExecutionResult.success("fake", entries), entries, False
    )
    assert result.verdict is Verdict.REJECTED
    assert "simulated" in result.reason


def test_placeholder_content_is_rejected():
    evaluator = DeterministicEvaluator()
    entries = make_chain(external_draft("TODO: fill this in later"))
    result = evaluator.evaluate(
        http_mission(), ExecutionResult.success("TODO: fill this in later", entries), entries, False
    )
    assert result.verdict is Verdict.REJECTED
    assert "placeholder" in result.reason


def test_external_mission_requires_external_evidence():
    evaluator = DeterministicEvaluator()
    entries = make_chain(EvidenceDraft(
        kind="echo", source_type=EvidenceSource.DETERMINISTIC,
        source="local", content="deterministic",
    ))
    result = evaluator.evaluate(
        http_mission(), ExecutionResult.success("deterministic", entries), entries, False
    )
    assert result.verdict is Verdict.REJECTED
    assert "external evidence" in result.reason


def test_valid_external_evidence_verifies_distinct():
    evaluator = DeterministicEvaluator()
    entries = make_chain(external_draft("real body"))
    result = evaluator.evaluate(
        http_mission(), ExecutionResult.success("real body", entries), entries, prior_exists=False
    )
    assert result.verdict is Verdict.VERIFIED
    assert result.external_evidence is True
    assert result.distinct is True


def test_prior_identical_evidence_is_no_change_not_failure():
    evaluator = DeterministicEvaluator()
    entries = make_chain(external_draft("same body"))
    result = evaluator.evaluate(
        http_mission(), ExecutionResult.success("same body", entries), entries, prior_exists=True
    )
    assert result.verdict is Verdict.NO_CHANGE
    assert result.distinct is False


def test_tampered_chain_is_rejected():
    evaluator = DeterministicEvaluator()
    entries = make_chain(external_draft("body"))
    entries[0].content = "tampered"
    result = evaluator.evaluate(
        http_mission(), ExecutionResult.success("tampered", entries), entries, False
    )
    assert result.verdict is Verdict.REJECTED
    assert "chain" in result.reason


def test_http_status_must_be_success():
    evaluator = DeterministicEvaluator()
    entries = make_chain(external_draft("error page", status=500))
    result = evaluator.evaluate(
        http_mission(), ExecutionResult.success("error page", entries), entries, False
    )
    assert result.verdict is Verdict.REJECTED
    assert "not a success status" in result.reason


def test_http_source_must_match_mission_target():
    evaluator = DeterministicEvaluator()
    entries = make_chain(external_draft("body", url="https://evil.example"))
    result = evaluator.evaluate(
        http_mission("https://example.com"),
        ExecutionResult.success("body", entries), entries, False,
    )
    assert result.verdict is Verdict.REJECTED
    assert "does not match" in result.reason


def test_auditor_blocks_financial_verification():
    auditor = DeterministicAuditor()
    mission = Mission(id=1, mission_text="pay", kind="payment")
    evaluation = EvaluationResult(Verdict.VERIFIED, "ok", external_evidence=True)
    ok, reason = auditor.audit(mission, make_chain(external_draft()), evaluation)
    assert ok is False
    assert "financial" in reason


def test_auditor_blocks_unapproved_consequential_mission():
    auditor = DeterministicAuditor()
    mission = Mission(id=1, mission_text="deploy", kind="deploy", requires_approval=True)
    evaluation = EvaluationResult(Verdict.VERIFIED, "ok", external_evidence=True)
    ok, reason = auditor.audit(mission, make_chain(external_draft()), evaluation)
    assert ok is False
    assert "approval" in reason


def test_auditor_accepts_approved_consequential_mission():
    auditor = DeterministicAuditor()
    mission = Mission(
        id=1, mission_text="deploy", kind="deploy", requires_approval=True,
        approved_by="owner", approved_at="2026-01-01T00:00:00Z",
    )
    evaluation = EvaluationResult(Verdict.VERIFIED, "ok", external_evidence=True)
    ok, reason = auditor.audit(mission, make_chain(external_draft()), evaluation)
    assert ok is True
    assert reason == "ok"
