"""SAURON OMEGA command-line entry point."""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from .api import serve
from .autonomy import AutoRunner
from .config import Settings
from .d1 import D1Client
from .errors import ConfigError, SauronError
from .evaluators import DeterministicAuditor, DeterministicEvaluator
from .gateway import build_gateway
from .governance import FINANCIAL_KINDS, TokenOwnerApproval
from .orchestrator import Orchestrator, RegistryPlanner
from .service import SauronService
from .sqlite import SqliteMissionStore
from .store import D1MissionStore, InMemoryStore, MissionStore
from .workers import AiWorker, CouncilWorker, EchoWorker, HttpProbeWorker, OpenAlexWorker


def build_store(args, settings: Settings) -> MissionStore:
    backend = args.backend
    if backend == "memory":
        print("WARNING: using in-memory store; data is lost when the process exits",
              file=sys.stderr)
        return InMemoryStore()
    if backend == "d1":
        return D1MissionStore(D1Client.from_settings(settings))
    if backend == "sqlite":
        return SqliteMissionStore(settings.sqlite_path)
    if settings.d1_configured():
        return D1MissionStore(D1Client.from_settings(settings))
    raise ConfigError(
        "D1 is not configured. Set CF_ACCOUNT_ID, CF_DATABASE_ID, CF_TOKEN_D1 "
        "or pass --backend sqlite for a durable local database, or --backend memory "
        "for a throwaway development run."
    )


def build_orchestrator(store: MissionStore, settings: Settings) -> Orchestrator:
    gateway = build_gateway(settings)
    planner = RegistryPlanner(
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
            AiWorker(gateway),
            CouncilWorker(gateway),
        ]
    )
    return Orchestrator(store, planner, DeterministicEvaluator(), DeterministicAuditor(), settings)


def cmd_run(args, settings) -> int:
    if settings.kill_switch:
        raise ConfigError(
            "SAURON_KILL_SWITCH is active; mission execution is disabled"
        )
    limit = args.cycles if args.cycles is not None else settings.max_cycles
    if limit < 0 or limit > 100:
        raise ConfigError("--cycles must be between 0 and 100")
    store = build_store(args, settings)
    orchestrator = build_orchestrator(store, settings)
    reports = orchestrator.run(args.worker_id, limit)
    payload = {
        "worker_id": args.worker_id,
        "reports": [r.as_dict() for r in reports],
        "counts": store.counts(),
    }
    text = json.dumps(payload, indent=2, sort_keys=True)
    print(text)
    if args.report:
        path = Path(args.report)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n", encoding="utf-8")
    bad = [r for r in reports if r.state in ("failed", "error", "rejected")]
    return 1 if bad else 0


def cmd_submit(args, settings) -> int:
    store = build_store(args, settings)
    payload = {}
    if args.payload:
        try:
            payload = json.loads(args.payload)
        except ValueError as exc:
            raise ConfigError(f"--payload is not valid JSON: {exc}") from exc
        if not isinstance(payload, dict):
            raise ConfigError("--payload must be a JSON object")
    kind = (args.kind or "echo").lower()
    if kind in FINANCIAL_KINDS:
        raise ConfigError(
            "financial mission kinds cannot be submitted for autonomous execution"
        )
    mission_id, created = store.submit(
        args.text,
        kind=kind,
        payload=payload,
        dedupe_key=args.dedupe_key,
        priority=args.priority,
        max_attempts=args.max_attempts,
        requires_approval=args.requires_approval,
    )
    print(json.dumps({"mission_id": mission_id, "created": created}, sort_keys=True))
    return 0


def cmd_plan(args, settings) -> int:
    body = {"goal": args.goal, "auto_run": bool(args.auto_run)}
    raw_steps = args.steps
    if args.steps_file:
        raw_steps = Path(args.steps_file).read_text(encoding="utf-8")
    if raw_steps:
        try:
            body["steps"] = json.loads(raw_steps)
        except ValueError as exc:
            raise ConfigError(f"--steps is not valid JSON: {exc}") from exc
    store = build_store(args, settings)
    service = SauronService(store, settings)
    result = service.compose_plan(body)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


def cmd_approve(args, settings) -> int:
    approval = TokenOwnerApproval(settings.owner_token)
    if not approval.configured:
        raise ConfigError(
            "SAURON_OWNER_TOKEN is not configured; owner approval is fail-closed"
        )
    supplied = args.token
    if not approval.authorize(supplied):
        raise ConfigError("owner token is missing or invalid")
    store = build_store(args, settings)
    mission = store.get(args.id)
    if mission is None:
        raise ConfigError(f"mission {args.id} not found")
    if (mission.kind or "").lower() in FINANCIAL_KINDS:
        raise ConfigError("financial missions can never be approved for autonomous execution")
    updated = store.approve(args.id, args.owner)
    print(json.dumps({"mission_id": updated.id, "status": updated.status.value,
                      "approved_by": updated.approved_by}, sort_keys=True))
    return 0


def cmd_status(args, settings) -> int:
    store = build_store(args, settings)
    print(json.dumps(store.counts(), indent=2, sort_keys=True))
    return 0


def cmd_verify_evidence(args, settings) -> int:
    store = build_store(args, settings)
    mission = store.get(args.id)
    if mission is None:
        raise ConfigError(f"mission {args.id} not found")
    entries = store.list_evidence(args.id)
    ok, reason = store.verify_evidence(args.id)
    print(json.dumps(
        {
            "mission_id": args.id,
            "status": mission.status.value,
            "entries": len(entries),
            "chain_ok": ok,
            "reason": reason,
            "source_types": sorted({e.source_type for e in entries}),
        },
        indent=2,
        sort_keys=True,
    ))
    return 0 if ok else 1


def cmd_prove(args, settings) -> int:
    if args.id is None and not args.text:
        raise ConfigError("prove requires either --id or --text")
    store = build_store(args, settings)
    service = SauronService(store, settings)
    run = None
    if args.id is not None:
        mission_id = args.id
        if args.run:
            run = service.run_engine(worker_id=args.worker_id, cycles=1)
    else:
        payload = {}
        if args.payload:
            try:
                payload = json.loads(args.payload)
            except ValueError as exc:
                raise ConfigError(f"--payload is not valid JSON: {exc}") from exc
            if not isinstance(payload, dict):
                raise ConfigError("--payload must be a JSON object")
        submitted = service.submit(
            {
                "text": args.text,
                "kind": args.kind,
                "payload": payload,
                "dedupe_key": args.dedupe_key,
            }
        )
        mission_id = submitted["mission"]["id"]
        if not args.no_run:
            run = service.run_engine(worker_id=args.worker_id, cycles=1)
    proof = service.prove(mission_id)
    payload_out = {"mission_id": mission_id, "run": run, "proof": proof}
    text = json.dumps(payload_out, indent=2, sort_keys=True)
    print(text)
    if args.report:
        path = Path(args.report)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n", encoding="utf-8")
    return 0 if proof["accepted"] else 1


def cmd_serve(args, settings) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    store = build_store(args, settings)
    backend_label = None if args.backend == "auto" else args.backend
    service = SauronService(store, settings, backend_label=backend_label)
    if not settings.api_token:
        print(
            "WARNING: SAURON_API_TOKEN is not set; the API will return 503 until "
            "it is configured. No unauthenticated data is served.",
            file=sys.stderr,
        )
    if settings.cookie_secure:
        print(
            "NOTE: session cookies are Secure. Use HTTPS, or set "
            "SAURON_COOKIE_SECURE=false for local http development.",
            file=sys.stderr,
        )
    runner = None
    if settings.kill_switch:
        print(
            "SAURON_KILL_SWITCH is active; the auto-runner will not start.",
            file=sys.stderr,
        )
    elif settings.auto_cycle_seconds > 0:
        runner = AutoRunner(
            service,
            settings.auto_cycle_seconds,
            missions_per_cycle=settings.auto_cycle_missions,
        )
        service.attach_auto_runner(runner)
        runner.start()
        print(
            f"Auto-runner enabled: every {settings.auto_cycle_seconds:g}s, "
            f"up to {settings.auto_cycle_missions} mission(s) per cycle.",
            file=sys.stderr,
        )
    try:
        serve(service, settings, host=args.host, port=args.port)
    finally:
        if runner is not None:
            runner.stop()
        close = getattr(store, "close", None)
        if callable(close):
            close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sauron", description="SAURON OMEGA control plane")
    parser.add_argument("--backend", choices=["auto", "d1", "sqlite", "memory"], default="auto")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="claim and execute missions")
    run.add_argument("--worker-id", default="worker-1")
    run.add_argument("--cycles", type=int, default=None)
    run.add_argument("--report", default=None, help="write the JSON report to this path")
    run.set_defaults(func=cmd_run)

    submit = sub.add_parser("submit", help="submit a mission")
    submit.add_argument("--text", required=True)
    submit.add_argument("--kind", default="echo")
    submit.add_argument("--payload", default=None, help="JSON object")
    submit.add_argument("--dedupe-key", default=None)
    submit.add_argument("--priority", type=int, default=0)
    submit.add_argument("--max-attempts", type=int, default=3)
    submit.add_argument("--requires-approval", action="store_true")
    submit.set_defaults(func=cmd_submit)

    plan = sub.add_parser("plan", help="validate and queue a goal as missions")
    plan.add_argument("--goal", required=True)
    plan.add_argument("--steps", default=None, help="JSON array of explicit steps")
    plan.add_argument("--steps-file", default=None, help="read explicit steps from JSON")
    plan.add_argument("--auto-run", action="store_true")
    plan.set_defaults(func=cmd_plan)

    approve = sub.add_parser("approve", help="record owner approval")
    approve.add_argument("--id", type=int, required=True)
    approve.add_argument("--owner", required=True)
    approve.add_argument("--token", default=None)
    approve.set_defaults(func=cmd_approve)

    status = sub.add_parser("status", help="show mission counters")
    status.set_defaults(func=cmd_status)

    verify = sub.add_parser("verify-evidence", help="verify a mission evidence chain")
    verify.add_argument("--id", type=int, required=True)
    verify.set_defaults(func=cmd_verify_evidence)

    prove_cmd = sub.add_parser(
        "prove", help="execute or re-check a mission and emit a proof report"
    )
    prove_cmd.add_argument("--id", type=int, default=None, help="existing mission id")
    prove_cmd.add_argument("--kind", default="echo", help="kind for a new mission")
    prove_cmd.add_argument("--text", default=None, help="mission text for a new mission")
    prove_cmd.add_argument("--payload", default=None, help="JSON payload for a new mission")
    prove_cmd.add_argument("--dedupe-key", default=None)
    prove_cmd.add_argument("--worker-id", default="prove")
    prove_cmd.add_argument("--run", action="store_true", help="run an existing pending mission")
    prove_cmd.add_argument("--no-run", action="store_true", help="queue but do not execute")
    prove_cmd.add_argument("--report", default=None, help="write the proof JSON to this path")
    prove_cmd.set_defaults(func=cmd_prove)

    serve_cmd = sub.add_parser("serve", help="run the command application API and PWA")
    serve_cmd.add_argument("--host", default="127.0.0.1")
    serve_cmd.add_argument("--port", type=int, default=8000)
    serve_cmd.set_defaults(func=cmd_serve)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        settings = Settings.from_env()
        return args.func(args, settings)
    except SauronError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
