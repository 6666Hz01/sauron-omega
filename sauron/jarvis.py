"""Deterministic JARVIS owner console.

JARVIS is intentionally a command router, not a second autonomous agent.  It
maps a bounded vocabulary to existing service operations, so it works without
a model provider and cannot execute arbitrary shell commands.  Natural-language
fallback is used only when a model gateway is configured.
"""
from __future__ import annotations

import shlex
from typing import Any

from .errors import SauronError, ValidationError
from .redaction import redact

HELP_TEXT = (
    "Commands: help, status, capabilities, agents, alerts, governance, "
    "knowledge [query], research, councils, settings, missions [limit], "
    "mission <id>, evidence <id>, prove <id>, probe <url>, openalex <query>, "
    "plan <goal>, run [1-5], approve <id>, cancel <id> [reason], chat <text>."
)

_CONSEQUENTIAL = frozenset(
    {"deploy", "release", "payment", "withdrawal", "money_transfer", "financial_action"}
)


def _int_arg(value: str, name: str) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"{name} must be an integer") from exc
    if parsed < 1:
        raise ValidationError(f"{name} must be positive")
    return parsed


def _result(intent: str, result: Any, *, message: str = "", handled: bool = True) -> dict:
    return {
        "intent": intent,
        "handled": handled,
        "message": message,
        "result": result,
    }


def handle(service, message: str) -> dict:
    """Route one owner message through the safe JARVIS vocabulary."""
    if not isinstance(message, str) or not message.strip():
        raise ValidationError("message is required")
    text = message.strip()
    if len(text) > 4000:
        raise ValidationError("message must be at most 4000 characters")
    try:
        parts = shlex.split(text)
    except ValueError as exc:
        raise ValidationError(f"could not parse command: {exc}") from exc
    if not parts:
        raise ValidationError("message is required")
    command = parts[0].lower()
    args = parts[1:]

    if command in ("help", "?", "commands"):
        return _result("help", {"commands": HELP_TEXT}, message=HELP_TEXT)
    if command in ("status", "system", "health"):
        return _result("status", service.system())
    if command in ("capabilities", "capability"):
        return _result("capabilities", service.capabilities())
    if command == "agents":
        return _result("agents", service.agents())
    if command == "alerts":
        return _result("alerts", service.alerts())
    if command == "governance":
        return _result("governance", service.governance())
    if command == "knowledge":
        query = " ".join(args).strip() or None
        return _result("knowledge", service.knowledge(q=query))
    if command == "research":
        return _result("research", service.research())
    if command == "councils":
        return _result("councils", service.councils())
    if command in ("settings", "config"):
        return _result("settings", service.settings_catalog())
    if command in ("missions", "list"):
        limit = _int_arg(args[0], "limit") if args else 20
        return _result("missions", service.missions(limit=min(limit, 100)))
    if command in ("mission", "show"):
        if not args:
            raise ValidationError("mission requires an id")
        return _result("mission", service.mission_detail(_int_arg(args[0], "mission id")))
    if command in ("evidence", "verify"):
        if not args:
            raise ValidationError("evidence requires an id")
        detail = service.mission_detail(_int_arg(args[0], "mission id"))
        return _result(
            "evidence",
            {
                "mission_id": detail["mission"]["id"],
                "chain_ok": detail["chain_ok"],
                "chain_reason": detail["chain_reason"],
                "evidence": detail["evidence"],
            },
        )
    if command in ("prove", "proof"):
        if not args:
            raise ValidationError("prove requires a mission id")
        return _result("prove", service.prove(_int_arg(args[0], "mission id")))
    if command in ("probe", "http_probe"):
        if len(args) != 1:
            raise ValidationError("probe requires exactly one URL")
        url = args[0]
        result = service.submit(
            {
                "text": f"JARVIS external probe: {url}",
                "kind": "http_probe",
                "payload": {"url": url},
            }
        )
        return _result(
            "probe",
            result,
            message="Probe queued. Use 'run 1' to execute it, then 'mission <id>'.",
        )
    if command in ("openalex", "papers", "literature"):
        query = " ".join(args).strip()
        if not query:
            raise ValidationError("openalex requires a query")
        result = service.submit(
            {
                "text": f"JARVIS OpenAlex research: {query}",
                "kind": "openalex_search",
                "payload": {"query": query},
            }
        )
        return _result(
            "openalex",
            result,
            message="Research mission queued. Use 'run 1' to execute it, then 'prove <id>'.",
        )
    if command == "plan":
        goal = " ".join(args).strip()
        if not goal:
            raise ValidationError("plan requires a goal")
        return _result("plan", service.compose_plan({"goal": goal}))
    if command == "run":
        cycles = _int_arg(args[0], "cycles") if args else 1
        if cycles > 5:
            raise ValidationError("cycles must be between 1 and 5")
        return _result("run", service.run_engine(cycles=cycles, worker_id="jarvis"))
    if command == "approve":
        if not args:
            raise ValidationError("approve requires an id")
        return _result("approve", service.approve(_int_arg(args[0], "mission id")))
    if command == "cancel":
        if not args:
            raise ValidationError("cancel requires an id")
        reason = " ".join(args[1:]).strip() or "cancelled by JARVIS"
        return _result(
            "cancel",
            service.cancel(_int_arg(args[0], "mission id"), reason=reason),
        )
    if command in ("chat", "ask"):
        prompt = " ".join(args).strip()
        if not prompt:
            raise ValidationError("chat requires text")
        return _result("chat", service.chat(prompt))
    if command in _CONSEQUENTIAL:
        return _result(
            "blocked",
            None,
            handled=False,
            message=(
                "Consequential actions are not executed from JARVIS. Submit an "
                "explicit mission and record owner approval first."
            ),
        )

    if service.gateway is not None:
        try:
            answer = service.chat(text)
        except SauronError as exc:
            return _result("model_chat", None, handled=False, message=redact(str(exc)))
        return _result("model_chat", answer)

    return _result(
        "unknown",
        {"commands": HELP_TEXT},
        handled=False,
        message="Unknown command in deterministic mode. " + HELP_TEXT,
    )
