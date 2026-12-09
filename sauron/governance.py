"""Governance policy: fail closed, owner approval, no autonomous money movement."""
from __future__ import annotations

import hmac
from dataclasses import dataclass

from .models import Mission

# Consequential operations require an explicit owner approval recorded on the
# mission.  Financial operations are never executed autonomously, approved or
# not: the owner must act outside the system.
CONSEQUENTIAL_KINDS = frozenset(
    {
        "deploy",
        "release",
        "external_account_change",
        "credential_rotation",
        "production_migration",
    }
)
FINANCIAL_KINDS = frozenset(
    {"payment", "withdrawal", "money_transfer", "financial_action"}
)


@dataclass(frozen=True)
class Decision:
    allowed: bool
    requires_approval: bool
    reason: str | None = None


def evaluate(mission: Mission) -> Decision:
    kind = (mission.kind or "").strip().lower()
    if kind in FINANCIAL_KINDS:
        return Decision(
            allowed=False,
            requires_approval=True,
            reason=(
                "financial actions are disabled: autonomous money movement is not "
                "permitted; the owner must execute this manually"
            ),
        )
    if kind in CONSEQUENTIAL_KINDS:
        if mission.approved:
            return Decision(allowed=True, requires_approval=True)
        return Decision(
            allowed=False,
            requires_approval=True,
            reason=f"mission kind '{kind}' requires owner approval before execution",
        )
    return Decision(allowed=True, requires_approval=False)


class TokenOwnerApproval:
    """Owner approval guarded by a constant-time token comparison."""

    def __init__(self, expected_token: str | None):
        self._expected = expected_token or None

    @property
    def configured(self) -> bool:
        return self._expected is not None

    def authorize(self, supplied_token: str | None) -> bool:
        if not self._expected or not supplied_token:
            return False
        return hmac.compare_digest(self._expected, supplied_token)
