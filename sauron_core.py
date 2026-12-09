#!/usr/bin/env python3
"""SAURON OMEGA - MVSO step 1: one mission cycle."""
import os
import sys
import time
import requests

CF_API_BASE = "https://api.cloudflare.com/client/v4"
AI_MODEL = "@cf/meta/llama-3.1-8b-instruct"
REQUEST_TIMEOUT = 30
REQUIRED_ENV = ("CF_ACCOUNT_ID", "CF_DATABASE_ID", "CF_TOKEN_D1", "CF_TOKEN_AI")
CONFIG = {}


class SauronError(Exception):
    pass


class ConfigError(SauronError):
    pass


class CloudflareError(SauronError):
    pass


def log(level, message):
    print(f"[{level}] {message}", flush=True)


def load_config():
    missing = [k for k in REQUIRED_ENV if not (os.environ.get(k) or "").strip()]
    if missing:
        log("ERROR", "Missing required environment variables: " + ", ".join(missing))
        sys.exit(1)
    CONFIG.clear()
    CONFIG.update({k: os.environ[k].strip() for k in REQUIRED_ENV})
    log("INFO", "Configuration loaded.")
    return CONFIG


def _post_json(url, headers, payload):
    try:
        response = requests.post(url, headers=headers, json=payload, timeout=REQUEST_TIMEOUT)
    except requests.RequestException as exc:
        raise CloudflareError(f"Network error calling {url}: {exc}") from exc
    try:
        data = response.json()
    except ValueError as exc:
        raise CloudflareError(f"Invalid JSON response from {url}: {exc}") from exc
    if not isinstance(data, dict):
        raise CloudflareError(f"Unexpected response type: {type(data).__name__}")
    if response.status_code >= 400 or data.get("success") is False:
        raise CloudflareError(f"API error: status={response.status_code} errors={data.get('errors')}")
    return data


def d1_query(sql, params=None):
    try:
        url = f"{CF_API_BASE}/accounts/{CONFIG['CF_ACCOUNT_ID']}/d1/database/{CONFIG['CF_DATABASE_ID']}/query"
        headers = {"Authorization": f"Bearer {CONFIG['CF_TOKEN_D1']}", "Content-Type": "application/json"}
        data = _post_json(url, headers, {"sql": sql, "params": params or []})
        result = data.get("result")
        if not isinstance(result, list):
            raise CloudflareError("D1 response missing 'result' list.")
        rows = []
        for block in result:
            if isinstance(block, dict):
                rows.extend(block.get("results") or [])
        return rows
    except SauronError:
        raise
    except KeyError as exc:
        raise ConfigError(f"Missing config key: {exc}") from exc
    except Exception as exc:
        raise CloudflareError(f"Unexpected D1 failure: {exc}") from exc


def fetch_pending_mission():
    rows = d1_query("SELECT id, mission_text FROM missions WHERE status='pending' ORDER BY id ASC LIMIT 1")
    if not rows:
        log("INFO", "No pending missions.")
        return None
    log("INFO", f"Fetched mission id={rows[0].get('id')}.")
    return rows[0]


def ask_ai(prompt):
    url = f"{CF_API_BASE}/accounts/{CONFIG['CF_ACCOUNT_ID']}/ai/run/{AI_MODEL}"
    headers = {"Authorization": f"Bearer {CONFIG['CF_TOKEN_AI']}", "Content-Type": "application/json"}
    payload = {"messages": [{"role": "system", "content": "You are SAURON OMEGA. Answer concisely."},
                            {"role": "user", "content": prompt}]}
    data = _post_json(url, headers, payload)
    result = data.get("result")
    if not isinstance(result, dict):
        raise CloudflareError("AI response missing 'result'.")
    text = result.get("response")
    if not isinstance(text, str) or not text.strip():
        raise CloudflareError("AI returned no text.")
    return text.strip()


def mark_running(mid):
    d1_query("UPDATE missions SET status='running' WHERE id=?", [mid])
    log("INFO", f"Mission id={mid} running.")


def mark_done(mid, result, exec_ms):
    d1_query("UPDATE missions SET status='done', result=?, execution_time_ms=?, completed_at=datetime('now') WHERE id=?",
             [result, exec_ms, mid])
    log("INFO", f"Mission id={mid} done.")


def mark_failed(mid, error):
    d1_query("UPDATE missions SET status='failed', error=?, completed_at=datetime('now') WHERE id=?",
             [error, mid])
    log("INFO", f"Mission id={mid} failed.")


def main():
    load_config()
    try:
        mission = fetch_pending_mission()
    except SauronError as exc:
        log("ERROR", f"Aborting: {exc}")
        return 1
    if mission is None:
        return 0
    mid = mission.get("id")
    try:
        mark_running(mid)
    except SauronError as exc:
        log("ERROR", f"Aborting mission {mid}: {exc}")
        return 1
    prompt = (mission.get("mission_text") or "").strip()
    if not prompt:
        try:
            mark_failed(mid, "Empty mission_text.")
        except SauronError:
            pass
        return 1
    started = time.monotonic()
    try:
        result = ask_ai(prompt)
    except SauronError as exc:
        log("ERROR", f"Mission {mid} failed: {exc}")
        try:
            mark_failed(mid, str(exc))
        except SauronError:
            pass
        return 1
    exec_ms = int((time.monotonic() - started) * 1000)
    try:
        mark_done(mid, result, exec_ms)
    except SauronError as exc:
        log("ERROR", f"Could not record success for {mid}: {exc}")
        return 1
    log("SUCCESS", f"Mission {mid} completed in {exec_ms} ms.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
