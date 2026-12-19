"""CLI smoke tests in subprocesses with the explicit in-memory dev backend."""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run_cli(*args, env=None):
    return subprocess.run(
        [sys.executable, "-m", "sauron", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        env=env,
    )


def test_status_on_memory_backend():
    result = run_cli("--backend", "memory", "status")
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["verified_distinct"] == 0


def test_submit_echo():
    result = run_cli("--backend", "memory", "submit", "--text", "hello", "--kind", "echo")
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["created"] is True
    assert isinstance(payload["mission_id"], int)


def test_financial_submission_is_refused():
    result = run_cli("--backend", "memory", "submit", "--text", "pay", "--kind", "payment")
    assert result.returncode == 2
    assert "financial" in result.stderr.lower()


def test_approval_is_fail_closed_without_owner_token():
    result = run_cli("--backend", "memory", "approve", "--id", "1", "--owner", "me")
    assert result.returncode == 2
    assert "owner" in result.stderr.lower()


def test_auto_backend_fails_closed_without_d1_configuration():
    env = os.environ.copy()
    for key in ("CF_ACCOUNT_ID", "CF_DATABASE_ID", "CF_TOKEN_D1"):
        env.pop(key, None)
    result = run_cli("status", env=env)
    assert result.returncode == 2
    assert "D1 is not configured" in result.stderr


def test_plan_explicit_steps_and_auto_run():
    steps = json.dumps(
        [{"text": "one", "kind": "echo"}, {"text": "two", "kind": "echo"}]
    )
    result = run_cli(
        "--backend", "memory", "plan", "--goal", "two checks", "--steps", steps,
        "--auto-run",
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["created_count"] == 2
    assert all(item["mission"]["status"] == "verified" for item in payload["missions"])


def test_run_with_empty_memory_queue_is_idle():
    result = run_cli("--backend", "memory", "run", "--cycles", "1")
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["reports"][0]["reason"] == "idle"


def test_kill_switch_blocks_cli_execution():
    env = os.environ.copy()
    env["SAURON_KILL_SWITCH"] = "true"
    result = run_cli("--backend", "memory", "run", "--cycles", "1", env=env)
    assert result.returncode == 2
    assert "kill_switch" in result.stderr.lower()
