"""Application service behind the HTTP API and the command PWA.

This layer owns validation, serialization, safe configuration exposure, and the
bounded engine trigger.  It never returns claim tokens, provider keys, D1
credentials, or owner tokens.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlparse

from .capabilities import ledger as capability_ledger
from .config import Settings
from .errors import (
    ConfigError,
    ConflictError,
    GovernanceError,
    NotFoundError,
    StoreError,
    UnavailableError,
    ValidationError,
)
from .evaluators import DeterministicAuditor, DeterministicEvaluator
from .evidence import sanitize_meta, verify_chain
from .gateway import ModelGateway, build_gateway
from .governance import CONSEQUENTIAL_KINDS, FINANCIAL_KINDS, evaluate as govern
from .jarvis import handle as jarvis_handle
from .models import Mission, MissionState, now_iso, parse_iso, sha256_hex
from .openapi import load_spec
from .orchestrator import Orchestrator, RegistryPlanner
from .planner import GoalPlanner, validate_steps
from .prove import prove as prove_mission
from .redaction import redact
from .runtime_config import catalog as runtime_catalog
from .runtime_config import load_overrides, save_overrides
from .sqlite import SqliteMissionStore
from .store import InMemoryStore, MissionStore
from .workers import AiWorker, CouncilWorker, EchoWorker, HttpProbeWorker, OpenAlexWorker

VERSION = "1.7.0"
KNOWN_KINDS = frozenset({"echo", "http_probe", "openalex_search", "ai_answer", "council"})
PROVIDER_DEFAULT_MODELS = {
    "cloudflare": "@cf/meta/llama-3.1-8b-instruct",
    "groq": "openai/gpt-oss-20b",
    "openai_compatible": "configured model",
    "none": None,
}

AGENT_DEFINITIONS = (
    {
        "id": "echo",
        "name": "Echo Worker",
        "team": "Platform",
        "role": "Deterministic pipeline self-test",
        "kinds": ["echo"],
        "capabilities": ["deterministic", "no network", "evidence chain"],
        "external": False,
        "inline": False,
    },
    {
        "id": "http_probe",
        "name": "External Probe",
        "team": "Research",
        "role": "Collects real external HTTP evidence",
        "kinds": ["http_probe"],
        "capabilities": ["GET only", "SSRF guard", "size cap", "hash chain"],
        "external": True,
        "inline": False,
    },
    {
        "id": "openalex_search",
        "name": "OpenAlex Research",
        "team": "Research",
        "role": "Searches OpenAlex and records normalized external research evidence",
        "kinds": ["openalex_search"],
        "capabilities": ["fixed host", "external evidence", "JSON validation", "hash chain"],
        "external": True,
        "inline": False,
    },
    {
        "id": "ai_answer",
        "name": "Model Analyst",
        "team": "Intelligence",
        "role": "Answers a bounded objective through the configured model",
        "kinds": ["ai_answer"],
        "capabilities": ["provider adapter", "optional", "model evidence"],
        "external": False,
        "inline": False,
    },
    {
        "id": "council",
        "name": "Council Session",
        "team": "Intelligence",
        "role": "Analyst, critic and synthesizer passes over one objective",
        "kinds": ["council"],
        "capabilities": ["multi-role prompts", "disagreement preserved", "model evidence"],
        "external": False,
        "inline": False,
    },
    {
        "id": "jarvis",
        "name": "JARVIS Owner Console",
        "team": "Control",
        "role": "Routes bounded owner commands to real service operations",
        "kinds": [],
        "capabilities": ["deterministic commands", "optional model fallback", "no shell"],
        "external": False,
        "inline": True,
    },
    {
        "id": "prover",
        "name": "Mission Prover",
        "team": "Governance",
        "role": "Re-checks persisted evidence, result integrity and audit before proof",
        "kinds": [],
        "capabilities": ["end-to-end proof", "hash-chain check", "no self-certification"],
        "external": False,
        "inline": True,
    },
    {
        "id": "evaluator",
        "name": "Independent Evaluator",
        "team": "Governance",
        "role": "Validates evidence and the mission contract",
        "kinds": [],
        "capabilities": ["deterministic", "no self-certification", "hash chain"],
        "external": False,
        "inline": True,
    },
    {
        "id": "auditor",
        "name": "Auditor",
        "team": "Governance",
        "role": "Checks secrets, financial blocks and approval invariants",
        "kinds": [],
        "capabilities": ["fail closed", "secret scan", "approval invariant"],
        "external": False,
        "inline": True,
    },
    {
        "id": "owner",
        "name": "Owner Approval",
        "team": "Governance",
        "role": "Final authority for consequential and security-sensitive actions",
        "kinds": sorted(CONSEQUENTIAL_KINDS),
        "capabilities": ["human authority", "explicit approval", "no money movement"],
        "external": False,
        "inline": True,
    },
)

_UNSET = object()


def _now_dt() -> datetime:
    return datetime.now(timezone.utc)


class SauronService:
    def __init__(
        self,
        store: MissionStore,
        settings: Settings,
        *,
        gateway: ModelGateway | None = _UNSET,
        backend_label: str | None = None,
    ):
        self._store = store
        self._settings = settings
        self._gateway = build_gateway(settings) if gateway is _UNSET else gateway
        if backend_label:
            self._backend_label = backend_label
        elif isinstance(store, InMemoryStore):
            self._backend_label = "memory"
        elif isinstance(store, SqliteMissionStore):
            self._backend_label = "sqlite"
        else:
            self._backend_label = "d1"
        self._planner = RegistryPlanner(
            [
                EchoWorker(),
                HttpProbeWorker(
                    allow_private=settings.allow_private_network,
                    max_bytes=settings.max_response_bytes,
                    timeout=settings.http_timeout,
                ),
                OpenAlexWorker(
                    allow_private=settings.allow_private_network,
                    max_bytes=settings.max_response_bytes,
                    timeout=settings.http_timeout,
                ),
                AiWorker(self._gateway),
                CouncilWorker(self._gateway),
            ]
        )
        self._orchestrator = Orchestrator(
            store,
            self._planner,
            DeterministicEvaluator(),
            DeterministicAuditor(),
            settings,
        )
        self._run_lock = threading.Lock()
        self._auto_runner = None
        self._started_monotonic = time.monotonic()

    # -- capability helpers -------------------------------------------------
    @property
    def gateway(self) -> ModelGateway | None:
        return self._gateway

    @property
    def settings(self) -> Settings:
        return self._settings

    @property
    def store(self) -> MissionStore:
        return self._store

    @property
    def backend_label(self) -> str:
        return self._backend_label

    def attach_auto_runner(self, runner) -> None:
        self._auto_runner = runner

    def autonomy(self) -> dict:
        runtime = self._auto_runner.status() if self._auto_runner is not None else None
        return {
            "enabled": self._settings.auto_cycle_seconds > 0,
            "interval_seconds": self._settings.auto_cycle_seconds,
            "missions_per_cycle": self._settings.auto_cycle_missions,
            "runtime": runtime,
            "note": (
                "The runner executes only missions already queued; it never "
                "creates financial, deployment or self-modification actions."
            ),
        }

    def allowed_kinds(self) -> list[str]:
        priority = {
            "echo": 0,
            "http_probe": 1,
            "openalex_search": 2,
            "council": 3,
            "ai_answer": 4,
        }
        return sorted(
            set(self._planner.kinds) | set(CONSEQUENTIAL_KINDS),
            key=lambda kind: (priority.get(kind, 10), kind),
        )

    def _provider_model(self) -> str | None:
        return self._settings.llm_model or PROVIDER_DEFAULT_MODELS.get(
            self._settings.llm_provider, None
        )

    # -- serialization ------------------------------------------------------
    def _mission_dict(self, mission: Mission, *, detail: bool = False) -> dict:
        payload = sanitize_meta(mission.payload or {})
        result = redact(mission.result or "") if detail and mission.result else None
        return {
            "id": mission.id,
            "text": redact(mission.mission_text),
            "kind": mission.kind,
            "status": mission.status.value,
            "priority": mission.priority,
            "attempts": mission.attempts,
            "max_attempts": mission.max_attempts,
            "worker_id": mission.worker_id,
            "outcome": mission.outcome,
            "error": redact(mission.error) if mission.error else None,
            "result_hash": mission.result_hash,
            "result": result,
            "execution_time_ms": mission.execution_time_ms,
            "requires_approval": mission.requires_approval,
            "approved": mission.approved,
            "approved_by": mission.approved_by,
            "approved_at": mission.approved_at,
            "created_at": mission.created_at,
            "updated_at": mission.updated_at,
            "started_at": mission.started_at,
            "completed_at": mission.completed_at,
            "lease_expires_at": mission.lease_expires_at,
            "next_attempt_at": mission.next_attempt_at,
            "payload": payload,
        }

    @staticmethod
    def _evidence_dict(entry, *, max_content: int = 4000) -> dict:
        content = entry.content or ""
        return {
            "id": entry.id,
            "mission_id": entry.mission_id,
            "seq": entry.seq,
            "kind": entry.kind,
            "source_type": entry.source_type,
            "source": entry.source,
            "observed_at": entry.observed_at,
            "content": content[:max_content],
            "content_truncated": len(content) > max_content,
            "content_hash": entry.content_hash,
            "prev_hash": entry.prev_hash,
            "entry_hash": entry.entry_hash,
            "meta": sanitize_meta(entry.meta or {}),
        }

    @staticmethod
    def _knowledge_dict(row: dict, *, max_content: int = 2000) -> dict:
        content = row.get("content") or ""
        return {
            "id": row.get("id"),
            "mission_id": row.get("mission_id"),
            "mission_text": redact(row.get("mission_text") or ""),
            "mission_status": row.get("mission_status"),
            "mission_kind": row.get("mission_kind"),
            "seq": row.get("seq"),
            "kind": row.get("kind"),
            "source_type": row.get("source_type"),
            "source": row.get("source"),
            "observed_at": row.get("observed_at"),
            "content": content[:max_content],
            "content_truncated": len(content) > max_content,
            "content_hash": row.get("content_hash"),
            "prev_hash": row.get("prev_hash"),
            "entry_hash": row.get("entry_hash"),
            "meta": sanitize_meta(row.get("meta") or {}),
        }

    # -- public endpoints ---------------------------------------------------
    def health(self) -> dict:
        return {
            "status": "ok",
            "time": now_iso(),
            "version": VERSION,
            "auth_configured": bool(self._settings.api_token),
            "backend": self._backend_label,
        }

    def system(self) -> dict:
        counts = self._store.counts()
        capabilities = {
            "missions": True,
            "http_probe": True,
            "openalex_search": True,
            "planner": True,
            "model_planner": self._gateway is not None,
            "council": self._gateway is not None,
            "chat": self._gateway is not None,
            "development": False,
            "evolution": False,
            "owner_approval": bool(self._settings.api_token or self._settings.owner_token),
            "prove": True,
        }
        return {
            "ok": True,
            "version": VERSION,
            "server_time": now_iso(),
            "uptime_seconds": int(time.monotonic() - self._started_monotonic),
            "backend": self._backend_label,
            "d1_configured": self._settings.d1_configured(),
            "auth": {
                "configured": bool(self._settings.api_token),
                "cookie_secure": self._settings.cookie_secure,
            },
            "provider": {
                "name": self._settings.llm_provider,
                "configured": self._gateway is not None,
                "model": self._provider_model(),
                "base_url_configured": bool(self._settings.llm_base_url),
            },
            "owner_approval_configured": bool(
                self._settings.api_token or self._settings.owner_token
            ),
            "cli_owner_token_configured": bool(self._settings.owner_token),
            "counts": counts,
            "limits": {
                "lease_seconds": self._settings.lease_seconds,
                "max_cycles": self._settings.max_cycles,
                "http_timeout": self._settings.http_timeout,
                "max_response_bytes": self._settings.max_response_bytes,
            },
            "capabilities": capabilities,
            "autonomy": self.autonomy(),
            "policy": {
                "consequential_kinds": sorted(CONSEQUENTIAL_KINDS),
                "financial_kinds_blocked": sorted(FINANCIAL_KINDS),
                "autonomous_money_movement": False,
                "kill_switch": self._settings.kill_switch,
            },
        }

    def missions(self, *, limit: int = 50, status: str | None = None,
                 kind: str | None = None) -> dict:
        if status and status not in {state.value for state in MissionState}:
            raise ValidationError(f"unknown mission status '{status}'")
        if kind and len(kind) > 40:
            raise ValidationError("mission kind filter is too long")
        missions = self._store.list_missions(limit=limit, status=status, kind=kind)
        return {
            "missions": [self._mission_dict(m) for m in missions],
            "counts": self._store.counts(),
            "filters": {"limit": limit, "status": status, "kind": kind},
        }

    def mission_detail(self, mission_id: int) -> dict:
        mission = self._store.get(mission_id)
        if mission is None:
            raise NotFoundError(f"mission {mission_id} not found")
        entries = self._store.list_evidence(mission_id)
        chain_ok, chain_reason = verify_chain(entries)
        return {
            "mission": self._mission_dict(mission, detail=True),
            "evidence": [self._evidence_dict(e) for e in entries],
            "chain_ok": chain_ok,
            "chain_reason": chain_reason,
            "events": self._store.list_events(limit=100, mission_id=mission_id),
        }

    def _prepare_submission(self, data: dict) -> dict:
        if not isinstance(data, dict):
            raise ValidationError("request body must be a JSON object")
        text = str(data.get("text") or "").strip()
        if not text:
            raise ValidationError("mission text is required")
        if len(text) > 4000:
            raise ValidationError("mission text must be at most 4000 characters")
        kind = str(data.get("kind") or "echo").strip().lower()
        if kind in FINANCIAL_KINDS:
            raise GovernanceError(
                "financial actions are disabled; autonomous money movement is not permitted"
            )
        if kind not in self.allowed_kinds():
            raise ValidationError(
                "unsupported mission kind; allowed: " + ", ".join(self.allowed_kinds())
            )
        payload = data.get("payload") or {}
        if not isinstance(payload, dict):
            raise ValidationError("payload must be a JSON object")
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > 16_384:
            raise ValidationError("payload must be at most 16 KiB")
        if kind == "http_probe":
            self._validate_probe_payload(payload)
        if kind == "openalex_search":
            self._validate_openalex_payload(payload)
        try:
            priority = int(data.get("priority", 0))
            max_attempts = int(data.get("max_attempts", 3))
        except (TypeError, ValueError) as exc:
            raise ValidationError("priority and max_attempts must be integers") from exc
        if not -100 <= priority <= 100:
            raise ValidationError("priority must be between -100 and 100")
        if not 1 <= max_attempts <= 10:
            raise ValidationError("max_attempts must be between 1 and 10")
        dedupe_key = data.get("dedupe_key")
        if dedupe_key is not None:
            dedupe_key = str(dedupe_key).strip()
            if not dedupe_key:
                dedupe_key = None
            elif len(dedupe_key) > 128:
                raise ValidationError("dedupe_key must be at most 128 characters")
        requires_approval = bool(data.get("requires_approval")) or kind in CONSEQUENTIAL_KINDS
        return {
            "text": text,
            "kind": kind,
            "payload": payload,
            "priority": priority,
            "max_attempts": max_attempts,
            "dedupe_key": dedupe_key,
            "requires_approval": requires_approval,
        }

    def _persist_submission(self, prepared: dict, *, actor: str = "owner") -> dict:
        mission_id, created = self._store.submit(
            prepared["text"],
            kind=prepared["kind"],
            payload=prepared["payload"],
            dedupe_key=prepared["dedupe_key"],
            priority=prepared["priority"],
            max_attempts=prepared["max_attempts"],
            requires_approval=prepared["requires_approval"],
        )
        mission = self._store.get(mission_id)
        if mission is None:
            raise NotFoundError(f"mission {mission_id} was not persisted")
        return {
            "mission": self._mission_dict(mission, detail=True),
            "created": created,
            "submitted_by": actor,
        }

    def submit(self, data: dict, *, actor: str = "owner") -> dict:
        return self._persist_submission(self._prepare_submission(data), actor=actor)

    def compose_plan(self, data: dict, *, actor: str = "owner") -> dict:
        if not isinstance(data, dict):
            raise ValidationError("request body must be a JSON object")
        goal = str(data.get("goal") or "").strip()
        if not goal:
            raise ValidationError("plan goal is required")
        if len(goal) > 4000:
            raise ValidationError("plan goal must be at most 4000 characters")
        raw_steps = data.get("steps")
        planner_name = "explicit"
        if raw_steps is None:
            planner = GoalPlanner(self._gateway, self.allowed_kinds())
            steps = planner.propose(goal)
            planner_name = planner.name
        else:
            steps = validate_steps(raw_steps, self.allowed_kinds())
        prepared = [self._prepare_submission(step) for step in steps]
        plan_key = sha256_hex(goal)[:24]
        for index, item in enumerate(prepared):
            if not item["dedupe_key"]:
                payload_json = json.dumps(
                    item["payload"], sort_keys=True, separators=(",", ":")
                )
                digest = sha256_hex(
                    f"{plan_key}\n{index}\n{item['kind']}\n{item['text']}\n{payload_json}"
                )[:32]
                item["dedupe_key"] = f"plan:{plan_key}:{index}:{digest}"
        results = []
        created_count = 0
        for item in prepared:
            result = self._persist_submission(item, actor=actor)
            results.append(result)
            if result["created"]:
                created_count += 1
        run = None
        if bool(data.get("auto_run")):
            run = self.run_engine(
                worker_id="plan-runner", cycles=min(5, max(1, len(results)))
            )
            refreshed = []
            for item in results:
                mission = self._store.get(item["mission"]["id"])
                if mission is not None:
                    item = dict(item)
                    item["mission"] = self._mission_dict(mission, detail=True)
                refreshed.append(item)
            results = refreshed
        return {
            "goal": goal,
            "planner": planner_name,
            "missions": results,
            "created_count": created_count,
            "auto_run": bool(data.get("auto_run")),
            "run": run,
            "note": (
                "Plan steps are validated missions. A model planner is optional; "
                "it never executes a step directly."
            ),
        }

    @staticmethod
    def _validate_probe_payload(payload: dict) -> None:
        url = payload.get("url")
        if not isinstance(url, str) or not url.strip():
            raise ValidationError("http_probe payload requires a url")
        url = url.strip()
        if len(url) > 2048:
            raise ValidationError("url is too long")
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            raise ValidationError("only http and https URLs are allowed")
        if parsed.username or parsed.password:
            raise ValidationError("URLs with embedded credentials are not allowed")
        if not parsed.hostname:
            raise ValidationError("URL has no hostname")
        sensitive = {
            "token", "access_token", "api_key", "apikey", "key", "secret",
            "password", "signature",
        }
        for name, _ in parse_qsl(parsed.query, keep_blank_values=True):
            if name.lower() in sensitive:
                raise ValidationError(
                    f"URL query parameter '{name}' looks like a credential; "
                    "probe only public URLs without secrets"
                )
        method = str(payload.get("method") or "GET").upper()
        if method != "GET":
            raise ValidationError("only GET is allowed")

    @staticmethod
    def _validate_openalex_payload(payload: dict) -> None:
        query = payload.get("query")
        if not isinstance(query, str) or not query.strip():
            raise ValidationError("openalex_search payload requires a query")
        if len(query.strip()) > 200:
            raise ValidationError("openalex query must be at most 200 characters")
        try:
            limit = int(payload.get("limit") or 5)
        except (TypeError, ValueError) as exc:
            raise ValidationError("openalex limit must be an integer") from exc
        if not 1 <= limit <= 10:
            raise ValidationError("openalex limit must be between 1 and 10")

    def approve(self, mission_id: int, *, actor: str = "owner") -> dict:
        mission = self._store.get(mission_id)
        if mission is None:
            raise NotFoundError(f"mission {mission_id} not found")
        if (mission.kind or "").lower() in FINANCIAL_KINDS:
            raise GovernanceError("financial missions can never be approved")
        updated = self._store.approve(mission_id, actor)
        return {"mission": self._mission_dict(updated, detail=True)}

    def cancel(self, mission_id: int, *, reason: str = "cancelled by owner") -> dict:
        mission = self._store.get(mission_id)
        if mission is None:
            raise NotFoundError(f"mission {mission_id} not found")
        try:
            updated = self._store.cancel(mission_id, reason)
        except StoreError as exc:
            raise ConflictError(redact(str(exc))) from exc
        return {"mission": self._mission_dict(updated, detail=True)}

    def run_engine(self, *, worker_id: str = "command-app", cycles: int = 3) -> dict:
        if self._settings.kill_switch:
            raise GovernanceError(
                "kill switch is active; mission execution is disabled until the "
                "owner clears SAURON_KILL_SWITCH"
            )
        if not worker_id or len(worker_id) > 64:
            raise ValidationError("worker_id must be 1-64 characters")
        try:
            cycles = int(cycles)
        except (TypeError, ValueError) as exc:
            raise ValidationError("cycles must be an integer") from exc
        if not 1 <= cycles <= 5:
            raise ValidationError("cycles must be between 1 and 5")
        if not self._run_lock.acquire(blocking=False):
            raise ConflictError("another engine run is already active")
        started = now_iso()
        try:
            reports = self._orchestrator.run(worker_id, cycles)
        finally:
            self._run_lock.release()
        return {
            "worker_id": worker_id,
            "started_at": started,
            "finished_at": now_iso(),
            "reports": [r.as_dict() for r in reports],
            "counts": self._store.counts(),
        }

    def alerts(self) -> dict:
        missions = self._store.list_missions(limit=100)
        now = _now_dt()
        alerts = []
        for mission in missions:
            base = {
                "mission_id": mission.id,
                "kind": mission.kind,
                "status": mission.status.value,
                "created_at": mission.created_at,
            }
            if mission.status is MissionState.FAILED:
                alerts.append({
                    **base,
                    "level": "critical",
                    "title": "Mission failed",
                    "detail": redact(mission.error or "execution failed"),
                })
            elif mission.status is MissionState.BLOCKED:
                alerts.append({
                    **base,
                    "level": "warning",
                    "title": "Mission blocked",
                    "detail": redact(mission.error or "governance or capability block"),
                })
            elif mission.status is MissionState.REJECTED:
                alerts.append({
                    **base,
                    "level": "warning",
                    "title": "Result rejected",
                    "detail": redact(mission.error or "independent evaluation rejected the result"),
                })
            if mission.status is MissionState.RUNNING and mission.lease_expires_at:
                try:
                    if parse_iso(mission.lease_expires_at) < now:
                        alerts.append({
                            **base,
                            "level": "critical",
                            "title": "Stalled mission",
                            "detail": "lease expired; the next cycle will recover it",
                        })
                except ValueError:
                    pass
            if (
                mission.requires_approval
                and not mission.approved
                and mission.status in (MissionState.PENDING, MissionState.BLOCKED)
            ):
                alerts.append({
                    **base,
                    "level": "warning",
                    "title": "Owner approval required",
                    "detail": f"kind '{mission.kind}' cannot execute without approval",
                })
        order = {"critical": 0, "warning": 1, "info": 2}
        alerts.sort(key=lambda a: (order.get(a["level"], 3), -(a["mission_id"] or 0)))
        return {"alerts": alerts[:20], "count": len(alerts)}

    def agents(self) -> dict:
        missions = self._store.list_missions(limit=100)
        by_kind: dict[str, dict] = {}
        for mission in missions:
            bucket = by_kind.setdefault(
                mission.kind,
                {"pending": 0, "running": 0, "failed": 0, "verified": 0,
                 "last_activity": None},
            )
            if mission.status is MissionState.PENDING:
                bucket["pending"] += 1
            elif mission.status is MissionState.RUNNING:
                bucket["running"] += 1
            elif mission.status is MissionState.FAILED:
                bucket["failed"] += 1
            elif mission.status is MissionState.VERIFIED:
                bucket["verified"] += 1
            if mission.updated_at and (
                bucket["last_activity"] is None or mission.updated_at > bucket["last_activity"]
            ):
                bucket["last_activity"] = mission.updated_at

        agents = []
        for definition in AGENT_DEFINITIONS:
            item = dict(definition)
            needs_provider = definition["id"] in ("ai_answer", "council")
            item["status"] = (
                "unavailable"
                if needs_provider and self._gateway is None
                else "ready"
            )
            if needs_provider and self._gateway is None:
                item["status_reason"] = "no model provider configured"
            elif definition["id"] == "owner" and not (
                self._settings.api_token or self._settings.owner_token
            ):
                item["status"] = "unavailable"
                item["status_reason"] = "no owner token or API session configured"
            else:
                item["status_reason"] = None
            kinds = definition.get("kinds") or []
            metrics = {"pending": 0, "running": 0, "failed": 0, "verified": 0,
                       "last_activity": None}
            for kind in kinds:
                bucket = by_kind.get(kind)
                if not bucket:
                    continue
                for key in ("pending", "running", "failed", "verified"):
                    metrics[key] += bucket[key]
                if bucket["last_activity"] and (
                    metrics["last_activity"] is None
                    or bucket["last_activity"] > metrics["last_activity"]
                ):
                    metrics["last_activity"] = bucket["last_activity"]
            item["metrics"] = metrics
            item["external_evidence"] = bool(definition.get("external"))
            item["inline"] = bool(definition.get("inline"))
            agents.append(item)

        teams: dict[str, list[str]] = {}
        for agent in agents:
            teams.setdefault(agent["team"], []).append(agent["id"])
        return {
            "agents": agents,
            "teams": [{"name": name, "agents": ids} for name, ids in sorted(teams.items())],
            "window": 100,
            "note": "Built-in workers and governance roles; no simulated agents.",
        }

    def governance(self) -> dict:
        missions = self._store.list_missions(limit=100)
        pending = [
            self._mission_dict(m)
            for m in missions
            if m.requires_approval
            and not m.approved
            and m.status in (MissionState.PENDING, MissionState.BLOCKED)
        ]
        return {
            "policies": {
                "consequential_kinds": sorted(CONSEQUENTIAL_KINDS),
                "financial_kinds_blocked": sorted(FINANCIAL_KINDS),
                "autonomous_money_movement": False,
                "rule": (
                    "Consequential actions require recorded owner approval. "
                    "Financial actions are never executed autonomously."
                ),
            },
            "pending_approvals": pending,
            "recent_events": self._store.list_events(limit=30),
            "approval_channels": [
                channel
                for channel, enabled in (
                    ("web owner session", bool(self._settings.api_token)),
                    ("CLI SAURON_OWNER_TOKEN", bool(self._settings.owner_token)),
                )
                if enabled
            ],
            "secrets_policy": (
                "Provider, D1 and owner secrets stay server-side and are never "
                "returned to browser JavaScript."
            ),
        }

    def knowledge(self, *, q: str | None = None, limit: int = 50) -> dict:
        rows = self._store.list_recent_evidence(limit=limit, q=q, verified_only=True)
        return {
            "available": True,
            "query": (q or "").strip(),
            "results": [self._knowledge_dict(row) for row in rows],
            "note": "Only verified or no_change missions are indexed.",
        }

    def research(self) -> dict:
        missions = self._store.list_missions(limit=30, kind="http_probe")
        evidence = [
            row
            for row in self._store.list_recent_evidence(limit=50)
            if row.get("source_type") == "external"
        ][:30]
        return {
            "available": True,
            "missions": [self._mission_dict(m) for m in missions],
            "evidence": [self._knowledge_dict(row) for row in evidence],
            "note": "External evidence comes from real GET probes, not simulations.",
        }

    def councils(self) -> dict:
        missions = self._store.list_missions(limit=30, kind="council")
        available = self._gateway is not None
        return {
            "available": available,
            "reason": None if available else "No model provider is configured.",
            "provider": self._gateway.name if self._gateway else None,
            "model": self._provider_model(),
            "sessions": [self._mission_dict(m) for m in missions],
            "note": (
                "Council runs use separate analyst, critic and synthesizer prompts "
                "on the configured model. They are model artifacts, not external evidence."
            ),
        }

    def jarvis(self, message: str) -> dict:
        return jarvis_handle(self, message)

    def prove(self, mission_id: int) -> dict:
        try:
            mission_id = int(mission_id)
        except (TypeError, ValueError) as exc:
            raise ValidationError("mission id must be an integer") from exc
        if mission_id < 1:
            raise ValidationError("mission id must be positive")
        return prove_mission(self._store, mission_id)

    def chat(self, message: str) -> dict:
        if self._gateway is None:
            raise UnavailableError(
                "No model provider is configured; chat is unavailable. "
                "Deterministic missions still work."
            )
        text = (message or "").strip()
        if not text:
            raise ValidationError("message is required")
        if len(text) > 4000:
            raise ValidationError("message must be at most 4000 characters")
        prompt = (
            "You are the Central Intelligence console of SAURON OMEGA. "
            "Be concise, distinguish evidence from assumptions, and never claim "
            "an action was executed unless the system reports it.\n\n"
            f"Owner message:\n{text}"
        )
        answer = self._gateway.complete(prompt).strip()
        if not answer:
            raise UnavailableError("model returned an empty answer")
        return {
            "answer": answer,
            "provider": self._gateway.name,
            "model": self._provider_model(),
            "ephemeral": True,
            "saved": False,
            "note": "Chat is ephemeral. Save verified work as a mission.",
        }

    def development(self) -> dict:
        self_tests = self._store.list_missions(limit=10, kind="echo")
        return {
            "available": False,
            "reason": (
                "No sandboxed code-execution worker is registered. The command app "
                "will not pretend to run or modify code."
            ),
            "self_tests": [self._mission_dict(m) for m in self_tests],
            "required_capabilities": [
                "sandboxed execution",
                "test harness",
                "proposal store",
                "rollback store",
            ],
            "note": "Deterministic echo missions are self-tests, not code development.",
        }

    def evolution(self) -> dict:
        return {
            "available": False,
            "reason": (
                "Controlled self-modification is not enabled. Architecture proposals "
                "and rollback history require an owner-approved change pipeline."
            ),
            "proposals": [],
            "rollbacks": [],
            "policy": "No self-modification without owner approval.",
        }

    def capabilities(self) -> dict:
        gateway_name = self._gateway.name if self._gateway is not None else None
        gateway_model = self._provider_model() if self._gateway is not None else None
        provider_verified = False
        if gateway_name in ("groq", "cloudflare", "openai_compatible"):
            try:
                rows = self._store.list_recent_evidence(limit=100, verified_only=True)
                provider_verified = any(
                    row.get("source_type") == "model" and row.get("source") == gateway_name
                    for row in rows
                )
            except SauronError:
                provider_verified = False
        return capability_ledger(
            backend=self._backend_label,
            d1_configured=self._settings.d1_configured(),
            gateway_configured=self._gateway is not None,
            gateway_name=gateway_name,
            gateway_model=gateway_model,
            provider_verified=provider_verified,
        )

    def openapi(self) -> dict:
        return load_spec()

    def settings_catalog(self) -> dict:
        current = {
            name: getattr(self._settings, name)
            for name in (
                "http_timeout",
                "max_response_bytes",
                "lease_seconds",
                "max_cycles",
                "retry_base_seconds",
                "retry_max_seconds",
                "auto_cycle_seconds",
                "auto_cycle_missions",
            )
        }
        return runtime_catalog(current, load_overrides())

    def save_settings(self, values: dict) -> dict:
        try:
            saved = save_overrides(values)
        except ConfigError as exc:
            raise ValidationError(str(exc)) from exc
        return {
            "saved": True,
            "restart_required": True,
            "values": saved,
            "note": (
                "Non-secret runtime settings were saved atomically. Restart the "
                "service to apply them. Secrets and network-security toggles are "
                "environment-only."
            ),
        }

    def safe_config(self) -> dict:
        return {
            "backend": self._backend_label,
            "d1_configured": self._settings.d1_configured(),
            "provider": {
                "name": self._settings.llm_provider,
                "configured": self._gateway is not None,
                "model": self._provider_model(),
                "base_url_configured": bool(self._settings.llm_base_url),
            },
            "auth": {
                "configured": bool(self._settings.api_token),
                "cookie_secure": self._settings.cookie_secure,
                "session_ttl_seconds": self._settings.session_ttl_seconds,
            },
            "autonomy": self.autonomy(),
            "owner_approval_configured": bool(
                self._settings.api_token or self._settings.owner_token
            ),
            "cli_owner_token_configured": bool(self._settings.owner_token),
            "limits": {
                "lease_seconds": self._settings.lease_seconds,
                "max_cycles": self._settings.max_cycles,
                "http_timeout": self._settings.http_timeout,
                "http_max_retries": self._settings.http_max_retries,
                "max_response_bytes": self._settings.max_response_bytes,
                "retry_base_seconds": self._settings.retry_base_seconds,
                "retry_max_seconds": self._settings.retry_max_seconds,
            },
            "allowed_kinds": self.allowed_kinds(),
            "version": VERSION,
        }

    def stream_snapshot(self) -> dict:
        return {
            "type": "snapshot",
            "server_time": now_iso(),
            "counts": self._store.counts(),
            "alerts": self.alerts()["alerts"][:5],
            "recent_events": self._store.list_events(limit=10),
        }

    def councils_submit(self, objective: str) -> dict:
        return self.submit(
            {"text": objective, "kind": "council", "max_attempts": 2},
            actor="owner",
        )

    def governance_check(self, mission: Mission) -> dict:
        decision = govern(mission)
        return {
            "allowed": decision.allowed,
            "requires_approval": decision.requires_approval,
            "reason": decision.reason,
        }
