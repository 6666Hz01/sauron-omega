"""Optional goal-to-mission planner.

The planner is an adapter, not a dependency.  Without a configured model the
owner must provide explicit steps.  With a model, its output is treated as
untrusted JSON and every step is validated again by the service before any
mission is persisted.  No planner output is executed directly.
"""
from __future__ import annotations

import json

from .errors import UnavailableError, ValidationError
from .governance import FINANCIAL_KINDS

MAX_STEPS = 8
MAX_STEP_BYTES = 16_384


def _extract_object(raw: str) -> dict:
    text = (raw or "").strip()
    start = text.find("{")
    if start < 0:
        raise ValidationError("planner returned no JSON object")
    try:
        value, _ = json.JSONDecoder().raw_decode(text[start:])
    except ValueError as exc:
        raise ValidationError(f"planner returned invalid JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ValidationError("planner JSON must be an object")
    return value


def validate_steps(steps, allowed_kinds: list[str], *, max_steps: int = MAX_STEPS) -> list[dict]:
    if not isinstance(steps, list) or not steps:
        raise ValidationError("plan requires a non-empty steps list")
    if len(steps) > max_steps:
        raise ValidationError(f"plan may contain at most {max_steps} steps")
    allowed = {kind.lower() for kind in allowed_kinds}
    normalized = []
    for index, step in enumerate(steps, start=1):
        if not isinstance(step, dict):
            raise ValidationError(f"step {index} must be an object")
        text = str(step.get("text") or "").strip()
        if not text:
            raise ValidationError(f"step {index} requires text")
        if len(text) > 4000:
            raise ValidationError(f"step {index} text must be at most 4000 characters")
        kind = str(step.get("kind") or "echo").strip().lower()
        if kind in FINANCIAL_KINDS:
            raise ValidationError(f"step {index} uses a financial kind that is disabled")
        if kind not in allowed:
            raise ValidationError(
                f"step {index} kind must be one of: " + ", ".join(sorted(allowed))
            )
        payload = step.get("payload") or {}
        if not isinstance(payload, dict):
            raise ValidationError(f"step {index} payload must be an object")
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > MAX_STEP_BYTES:
            raise ValidationError(f"step {index} payload is too large")
        try:
            priority = int(step.get("priority", 0))
            max_attempts = int(step.get("max_attempts", 3))
        except (TypeError, ValueError) as exc:
            raise ValidationError(f"step {index} priority/max_attempts must be integers") from exc
        if not -100 <= priority <= 100:
            raise ValidationError(f"step {index} priority must be between -100 and 100")
        if not 1 <= max_attempts <= 10:
            raise ValidationError(f"step {index} max_attempts must be between 1 and 10")
        dedupe_key = step.get("dedupe_key")
        if dedupe_key is not None:
            dedupe_key = str(dedupe_key).strip() or None
            if dedupe_key and len(dedupe_key) > 128:
                raise ValidationError(f"step {index} dedupe_key is too long")
        normalized.append(
            {
                "text": text,
                "kind": kind,
                "payload": payload,
                "priority": priority,
                "max_attempts": max_attempts,
                "dedupe_key": dedupe_key,
                "requires_approval": bool(step.get("requires_approval")),
            }
        )
    return normalized


class GoalPlanner:
    def __init__(self, gateway, allowed_kinds: list[str], *, max_steps: int = MAX_STEPS):
        self._gateway = gateway
        self._allowed_kinds = list(allowed_kinds)
        self._max_steps = max_steps

    @property
    def available(self) -> bool:
        return self._gateway is not None

    @property
    def name(self) -> str:
        return getattr(self._gateway, "name", "model") if self._gateway else "unavailable"

    def propose(self, goal: str) -> list[dict]:
        if self._gateway is None:
            raise UnavailableError(
                "No model provider is configured; provide explicit plan steps."
            )
        prompt = (
            "You are the planning module of SAURON OMEGA. Return ONLY a JSON object "
            "with a 'steps' array. Each step must have 'text' and 'kind'. Optional "
            "keys are 'payload', 'priority', 'max_attempts', and 'dedupe_key'. "
            f"Allowed kinds: {', '.join(sorted(self._allowed_kinds))}. "
            f"Return between 1 and {self._max_steps} steps. Do not include secrets, "
            "do not claim execution, and do not invent evidence.\n\n"
            f"Owner goal:\n{goal}"
        )
        raw = self._gateway.complete(prompt)
        data = _extract_object(raw)
        return validate_steps(
            data.get("steps"), self._allowed_kinds, max_steps=self._max_steps
        )
