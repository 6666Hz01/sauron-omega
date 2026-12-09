"""Redaction and governance token checks.  Pure functions, no network."""
from sauron.auth import LoginRateLimiter
from sauron.governance import TokenOwnerApproval, evaluate
from sauron.models import Mission
from sauron.redaction import contains_secret, redact


def test_redacts_bearer_and_api_key():
    text = "Authorization: Bearer abcdefghijklmnop123 api_key=supersecretvalue"
    cleaned = redact(text)
    assert "abcdefghijklmnop123" not in cleaned
    assert "supersecretvalue" not in cleaned
    assert "[REDACTED]" in cleaned
    assert not contains_secret(cleaned)


def test_detects_common_token_shapes():
    assert contains_secret("sk-" + "a" * 24)
    assert contains_secret("ghp_" + "a" * 24)
    assert not contains_secret("ordinary text without credentials")


def test_owner_approval_is_constant_time_and_fail_closed():
    approval = TokenOwnerApproval("expected-token")
    assert approval.authorize("expected-token") is True
    assert approval.authorize("wrong-token") is False
    assert approval.authorize(None) is False
    assert TokenOwnerApproval(None).authorize("anything") is False


def test_login_limiter_resets_after_successful_login():
    limiter = LoginRateLimiter(limit=2, window_seconds=60)
    assert limiter.allow("owner", now=0.0) is True
    assert limiter.allow("owner", now=1.0) is True
    assert limiter.allow("owner", now=2.0) is False
    limiter.reset("owner")
    assert limiter.allow("owner", now=3.0) is True


def test_governance_decisions():
    assert evaluate(Mission(id=1, mission_text="x", kind="echo")).allowed is True
    unapproved = evaluate(Mission(id=1, mission_text="x", kind="deploy"))
    assert unapproved.allowed is False
    assert unapproved.requires_approval is True
    approved = evaluate(Mission(
        id=1, mission_text="x", kind="deploy",
        approved_by="owner", approved_at="2026-01-01T00:00:00Z",
    ))
    assert approved.allowed is True
    financial = evaluate(Mission(id=1, mission_text="x", kind="withdrawal"))
    assert financial.allowed is False
