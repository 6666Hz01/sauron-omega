# AGENTS.md - repository memory

## What this repository is

SAURON OMEGA: an evidence-first mission engine with eight architectural layers.
The production path is the `sauron/` package. `sauron_core.py` is the preserved
legacy MVSO step 1 cycle and must keep its original tests passing.

## Commands

```bash
python -m pip install -r requirements.txt
python -m pytest -q
python -m sauron --backend memory status
python -m sauron --backend memory submit --text "hello" --kind echo
python -m sauron --backend memory run --cycles 1
python -m sauron --backend sqlite submit --text "hello" --kind echo
python -m sauron --backend sqlite run --cycles 1
python -m sauron --backend sqlite plan --goal "two checks" \
  --steps '[{"text":"one","kind":"echo"}]' --auto-run
python -m sauron verify-evidence --id <mission_id>
python -m sauron --backend sqlite prove --id <mission_id>
python -m sauron --backend sqlite prove --kind http_probe \
  --text "prove example.com" --payload '{"url":"https://example.com/"}'
node --test web/tests/*.test.mjs

# Owner command center (requires SAURON_API_TOKEN)
SAURON_API_TOKEN=<owner-token> SAURON_SESSION_SECRET=<32+ chars> \
  SAURON_COOKIE_SECURE=false python -m sauron --backend sqlite serve --port 8765

# Process-local auto-runner (only claims already-queued missions)
SAURON_AUTO_CYCLE_SECONDS=60 SAURON_AUTO_CYCLE_MISSIONS=1 \
  python -m sauron --backend sqlite serve --port 8765
```

`--backend` is a global option and must appear before the subcommand.

## Layout

- `sauron/config.py` - env-only settings, redacted rendering
- `sauron/runtime_config.py` - bounded non-secret runtime overrides
- `sauron/capabilities.py` - truthful capability ledger
- `sauron/httpclient.py` - retrying JSON POST with bounded backoff
- `sauron/d1.py` - validated Cloudflare D1 HTTP client
- `sauron/models.py` - mission state machine and domain models
- `sauron/store.py` - `InMemoryStore` and `D1MissionStore`
- `sauron/sqlite.py` - durable local SQLite adapter and `SqliteMissionStore`
- `sauron/evidence.py` - hash-chained append-only ledger
- `sauron/workers.py` - `echo`, `http_probe`, `openalex_search`, `ai_answer`, `council`
- `sauron/jarvis.py` - deterministic owner command router (`POST /api/jarvis`)
- `sauron/openapi.py` - loads `docs/openapi.json`, served publicly
- `sauron/prove.py` - independent end-to-end proof: chain, result hash, evaluator, auditor
- `sauron/evaluators.py` - independent evaluation and audit
- `sauron/governance.py` - approval policy, financial hard block
- `sauron/planner.py` - optional goal-to-mission JSON planner and validation
- `sauron/orchestrator.py` - claim -> execute -> record -> evaluate -> finalize
- `sauron/autonomy.py` - bounded background queue runner
- `sauron/cli.py` - control plane, including `serve`
- `sauron/service.py` - operator-facing application service, kill-switch gate
- `sauron/auth.py` - owner token, HMAC session cookies, CSRF checks
- `sauron/api.py` - HTTP API and static PWA server
- `web/` - installable command center PWA; `web/tests/` uses `node --test`
- `migrations/` - D1 schema; `002` is required by the new engine

## Invariants (do not regress)

1. A worker never certifies its own result; verification reads persisted evidence.
2. A successful DB insert is not a completed mission.
3. `simulated` evidence can never verify a mission.
4. Identical external evidence is `no_change`, not `failed` and not a new
   `verified_distinct`.
5. Financial mission kinds are never executed autonomously.
6. Unknown mission kinds and missing model providers fail closed (`blocked`).
7. Secrets are redacted before storage/logging; never print or commit them.
8. No secret is required for deterministic operation.
9. Workflows keep `permissions: contents: read`; no deploy/release automation.
10. The command API fails closed (503) when `SAURON_API_TOKEN` is unset; it never
    serves missions anonymously.
11. Owner tokens and provider/D1 secrets never reach browser JavaScript,
    `/api/system`, `/api/settings`, logs, or evidence.
12. Mutating API requests require `X-Sauron-Request: 1`; sessions are HttpOnly
    and SameSite=Strict.
13. The Development/Evolution views must not simulate code changes, proposals,
    rollbacks, or self-modification. Report "Not connected" until real workers
    exist.
14. Model-backed council evidence is `model`, never `external`, and requires an
    explicitly configured provider.
15. The plan composer validates every step before persistence. Model planner
    output is untrusted data; it never executes directly and cannot bypass
    governance or owner approval.
16. The auto-runner only claims missions already queued. It is bounded,
    process-local, and must not create financial, deployment or self-modification
    actions.
17. Cancellation is allowed only for pending or blocked missions; running work
    must be recovered by lease expiry, not silently declared cancelled.
18. `http_probe` resolves once, rejects any non-public A/AAAA answer, connects
    to the pinned address, preserves Host/SNI, and never follows redirects.
19. Runtime settings are non-secret, bounded, atomically written and applied on
    restart; secrets, network-security toggles and the kill switch are
    environment-only.
20. `SAURON_KILL_SWITCH=true` blocks API/CLI execution and the auto-runner; it
    does not delete queued missions and is not mutable through `/api/settings`.
21. JARVIS is a fixed command router, never a shell. It may queue real missions
    but cannot bypass validation, governance or owner approval.
22. `docs/openapi.json` is the checked-in contract; keep it aligned with actual
    routes. `/api/health` and `/api/openapi.json` are the only public API docs.
23. Groq's current verified default is `openai/gpt-oss-20b`; a configured model
    is not a claim of uptime or quality.
24. `sauron prove` is conservative: `accepted` requires a terminal verified or
    no_change mission, valid chain, matching result hash, passing audit and a
    non-rejected evaluation. It never turns pending/failed/blocked into proof.
25. Proof is structural and deterministic. It does not establish semantic truth,
    remote D1 behavior, provider uptime or cloud deployment.
26. `openalex_search` is a fixed-host public connector. It requires a query,
    records external evidence, and treats empty results or non-2xx responses as
    failures. It is not a full scientific discovery engine.

## Testing notes

- All network-dependent tests are explicitly labelled in their docstrings.
- `tests/test_d1_sqlite.py` runs the real migration SQL and store code against
  local SQLite; it does not prove remote D1 works.
- `tests/test_sqlite_store.py` uses a real temporary SQLite file, reopens it to
  prove durability, checks migration idempotency, and races eight threads for
  one claim.
- `tests/test_autonomy.py` uses the real service and memory store to start and
  stop the background runner and to verify conflict handling.
- `tests/test_http_worker.py` and part of `tests/test_orchestrator.py` use real
  loopback HTTP servers. `test_http_worker.py` also covers mixed public/private
  DNS answers, mapped IPv6, CGNAT, link-local, multicast and pinned-connect.
- `tests/test_runtime_settings.py` covers atomic non-secret settings, bounds,
  CSRF/auth and the capability ledger; it starts a real loopback HTTP server.
- `tests/test_api_http.py` starts a real `ThreadingHTTPServer` and uses real
  cookies, CSRF headers, SSE, and static files; it is not a mocked transport.
  It also submits a real loopback `http_probe` mission, verifies it, proves an
  identical second mission becomes `no_change` with one `verified_distinct`, and
  runs a plan whose `auto_run` path executes a real loopback probe.
- `tests/test_api_service.py` uses the real store and orchestrator; its only
  double is a deterministic fake model gateway.
- `tests/test_jarvis.py` uses the real service/store/orchestrator for deterministic
  commands and a labelled fake gateway only for the optional fallback.
- `tests/test_openapi_contract.py` validates `docs/openapi.json` and every `$ref`.
- `tests/test_prove.py` uses a real loopback HTTP server for the external proof;
  it also covers duplicate `no_change`, pending rejection, blocked-model
  rejection, tamper detection and the CLI path. No provider is contacted.
- `tests/test_openalex_worker.py` uses a real loopback HTTP fixture for the
  OpenAlex connector, not a mocked transport. Live OpenAlex evidence is in
  `docs/VERIFICATION.md`.
- `tests/test_cli.py` runs real subprocesses against the memory backend,
  including explicit `plan --auto-run`.
- Other external HTTP tests mock `requests`; never describe them as real
  external integration tests.
- `web/tests/lib.test.mjs` covers pure frontend helpers only.

## Environment

- D1: `CF_ACCOUNT_ID`, `CF_DATABASE_ID`, `CF_TOKEN_D1`
- Optional model: `SAURON_LLM_PROVIDER` (`none|cloudflare|groq|openai_compatible`),
  `SAURON_LLM_API_KEY`, `SAURON_LLM_MODEL`, `SAURON_LLM_BASE_URL`
- Owner approval: `SAURON_OWNER_TOKEN` (operator environment only)
- Command app: `SAURON_API_TOKEN`, optional `SAURON_SESSION_SECRET`,
  `SAURON_COOKIE_SECURE`, `SAURON_SESSION_TTL_SECONDS`, `SAURON_SSE_SECONDS`
- Local durability: `SAURON_SQLITE_PATH`, `SAURON_RUNTIME_SETTINGS`
- Bounded autonomy: `SAURON_AUTO_CYCLE_SECONDS`, `SAURON_AUTO_CYCLE_MISSIONS`
- Emergency stop: `SAURON_KILL_SWITCH`
- Optional Groq default: `SAURON_LLM_PROVIDER=groq`,
  `SAURON_LLM_MODEL=openai/gpt-oss-20b`, key in `SAURON_LLM_API_KEY`

## Workflow

Do not commit, push, merge, release, or deploy without explicit owner approval.
Apply `migrations/001` then `002` before pointing the engine at a new D1 database.
