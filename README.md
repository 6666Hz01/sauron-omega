# SAURON OMEGA

An extensible, evidence-first multi-agent foundation. The long-term vision is a
digital organization with eight layers; this repository implements the
executable core of layers 1-8 without pretending that mocked tests are
production readiness.

## Honest status

| Area | Status |
|---|---|
| Mission engine (claim, lease, retry, recovery) | Implemented and tested |
| Persistent schema + migrations | Implemented; SQL validated on local SQLite |
| Durable local SQLite backend | Implemented and tested; **not** a D1 deployment |
| Remote Cloudflare D1 deployment | **Not verified** (no credentials in this session) |
| Bounded auto-runner | Implemented and tested; runs only while `serve` is alive |
| Owner plan composer + optional model planner | Implemented and tested; model is optional |
| Evidence ledger + hash chain | Implemented and tested |
| Real external execution path | Implemented (`http_probe`, `openalex_search`), tested against real local servers and live public endpoints |
| Independent evaluation | Implemented and tested |
| End-to-end proof (`sauron prove`) | Implemented and tested; re-checks chain, result hash, evaluator and auditor |
| Governance / owner approval | Implemented and tested |
| Owner command center (HTTP API + installable PWA) | Implemented and tested on loopback |
| Council worker (analyst / critic / synthesizer) | Implemented; requires a configured model provider |
| Sandboxed code-development worker | **Not implemented**; the app says so explicitly |
| Optional LLM gateway (Groq/OpenAI-compatible/Cloudflare) | Implemented; live Groq `openai/gpt-oss-20b` verified on 2026-12-19; no paid fallback |
| JARVIS owner console | Implemented and tested; deterministic commands work without a model |
| OpenAPI contract | Implemented and validated; served at `/api/openapi.json` |
| Kill switch | Implemented and tested; blocks execution and the auto-runner |
| GitHub Actions automation | [CI run 50535348515](https://github.com/6666Hz01/sauron-omega/actions/runs/50535348515) passed on Python 3.11/3.13 and web tests (2026-12-19) |
| Deployment / release | **Not performed** (owner approval required) |

The legacy `sauron_core.py` MVSO step 1 cycle is preserved and still passes its
original 24 tests. It is not the production path.

## Architecture (eight layers)

| Layer | Where it lives |
|---|---|
| 1. Control Plane | `sauron/cli.py` (`run`, `submit`, `plan`, `approve`, `status`, `verify-evidence`, `prove`, `serve`); `sauron/api.py`; `sauron/jarvis.py`; `web/` PWA |
| 2. Orchestration Engine | `sauron/orchestrator.py`, `sauron/planner.py`, `sauron/autonomy.py` |
| 3. Agent Organization | `sauron/workers.py`, `sauron/orchestrator.RegistryPlanner`, council roles |
| 4. Knowledge & Memory | `sauron/store.py`, `sauron/sqlite.py`, `migrations/002_mission_engine.sql` |
| 5. Scientific Engine | `sauron/workers.py` (`openalex_search`), `sauron/evaluators.py`, `sauron/evidence.py` |
| 6. Execution Fabric | `sauron/workers.HttpProbeWorker`, `sauron/gateway.py`, `sauron/autonomy.py`, GitHub Actions |
| 7. Security & Governance | `sauron/auth.py`, `sauron/governance.py`, `sauron/redaction.py`, `sauron/config.py` |
| 8. Observability & Evolution | `mission_events`, evidence ledger, SSE snapshots, autonomy status, JSON cycle reports |

```
submit -> pending -> running -> executed -> verified
                          |           |  \-> no_change
                          |           \----> rejected
                          \-> pending (backoff) / failed
blocked (approval or governance)
```

## Quick start

```bash
python -m pip install -r requirements.txt
python -m pytest -q

# Local, non-persistent development backend
python -m sauron --backend memory submit --text "hello" --kind echo
python -m sauron --backend memory run --cycles 1

# Durable local backend (free, no Cloudflare credentials)
python -m sauron --backend sqlite submit --text "hello" --kind echo
python -m sauron --backend sqlite run --cycles 1

# Owner plan composer from the CLI
python -m sauron --backend sqlite plan --goal "two checks" \
  --steps '[{"text":"one","kind":"echo"},{"text":"two","kind":"echo"}]' --auto-run

# End-to-end proof: execute a real external mission and emit a proof report
python -m sauron --backend sqlite prove --kind http_probe \
  --text "prove example.com" --payload '{"url":"https://example.com/"}' \
  --report artifacts/proof.json
python -m sauron --backend sqlite prove --id 1

# Real OpenAlex research connector (no API key, external evidence)
python -m sauron --backend sqlite prove --kind openalex_search \
  --text "research graph neural networks" \
  --payload '{"query":"graph neural networks","limit":3}'

# Owner command center (HTTP API + installable PWA)
export SAURON_API_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export SAURON_SESSION_SECRET="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
export SAURON_COOKIE_SECURE=false   # local http only; keep true behind HTTPS
python -m sauron --backend sqlite serve --host 127.0.0.1 --port 8765
# Open http://127.0.0.1:8765/ and unlock with SAURON_API_TOKEN.

# Optional bounded autonomy while the server process is alive:
export SAURON_AUTO_CYCLE_SECONDS=60
export SAURON_AUTO_CYCLE_MISSIONS=1
python -m sauron --backend sqlite serve --host 127.0.0.1 --port 8765
```

`--backend sqlite` creates `SAURON_SQLITE_PATH` (default `data/sauron.db`) and
runs the same migrations as D1. It is a durable local fallback, not a substitute
for verifying the remote D1 deployment.

Production execution requires D1 configuration; the CLI refuses to silently
fall back to memory. Exit code 0 means the cycle ran, not that missions
verified: read each report's `state`/`outcome` and the `counts` block.

## Configuration

All configuration is environment-only. Never commit real values.

| Variable | Required | Purpose |
|---|---|---|
| `CF_ACCOUNT_ID` | D1 | Cloudflare account |
| `CF_DATABASE_ID` | D1 | D1 database |
| `CF_TOKEN_D1` | D1 | D1 API token (secret) |
| `CF_TOKEN_AI` | Cloudflare AI only | Cloudflare AI token (secret) |
| `SAURON_LLM_PROVIDER` | No | `none` (default), `cloudflare`, `groq`, `openai_compatible` |
| `SAURON_LLM_API_KEY` | Provider-dependent | Model provider key (secret) |
| `SAURON_LLM_MODEL` | No | Model name |
| `SAURON_LLM_BASE_URL` | `openai_compatible` | Base URL ending in `/v1` |
| `SAURON_HTTP_TIMEOUT` | No | HTTP timeout seconds (default 20) |
| `SAURON_HTTP_MAX_RETRIES` | No | Total HTTP attempts (default 3) |
| `SAURON_MAX_RESPONSE_BYTES` | No | Evidence body cap (default 262144) |
| `SAURON_LEASE_SECONDS` | No | Claim lease (default 300, minimum 30) |
| `SAURON_MAX_CYCLES` | No | Bounded work per run (default 1) |
| `SAURON_SQLITE_PATH` | No | Durable local database path (default `data/sauron.db`) |
| `SAURON_RUNTIME_SETTINGS` | No | Owner-editable non-secret settings file (default `data/runtime_settings.json`) |
| `SAURON_AUTO_CYCLE_SECONDS` | No | Background queue interval; `0` disables (default `0`, max 3600) |
| `SAURON_AUTO_CYCLE_MISSIONS` | No | Missions per auto cycle (default 1, max 5) |
| `SAURON_RETRY_BASE_SECONDS` | No | Exponential backoff base (default 5) |
| `SAURON_RETRY_MAX_SECONDS` | No | Backoff cap (default 300) |
| `SAURON_ALLOW_PRIVATE_NETWORK` | No | SSRF guard override; `false` in production |
| `SAURON_KILL_SWITCH` | No | Emergency stop; blocks execution and the auto-runner (default `false`) |
| `SAURON_OWNER_TOKEN` | Approval | Constant-time owner approval token for CLI approval (secret) |
| `SAURON_API_TOKEN` | Command app | Unlocks the HTTP API/PWA; at least 16 characters (secret) |
| `SAURON_SESSION_SECRET` | No | Separate cookie-signing key; at least 32 characters. Derived from `SAURON_API_TOKEN` when empty |
| `SAURON_COOKIE_SECURE` | No | `true` by default. Set `false` only for local plain-HTTP development |
| `SAURON_SESSION_TTL_SECONDS` | No | Session lifetime (default 43200, minimum 300) |
| `SAURON_SSE_SECONDS` | No | Event-stream window before reconnect (default 55, bounded 5-120) |

`.env.example` lists the same names with placeholders.

## Engineering documents

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — components, mission lifecycle, trust boundaries and gaps.
- [`docs/SECURITY.md`](docs/SECURITY.md) — threat model, SSRF/DNS-pinning fix, JARVIS/kill switch, residual risks.
- [`docs/API_CONTRACT.md`](docs/API_CONTRACT.md) — auth, exact routes, status semantics and capability ledger.
- [`docs/openapi.json`](docs/openapi.json) — machine-readable contract served at `/api/openapi.json`.
- [`docs/CAPABILITY_LEDGER.md`](docs/CAPABILITY_LEDGER.md) — truthful implementation status.
- [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) — free-first local/D1/Cloudflare boundaries.
- [`docs/RESOURCE_GOVERNOR.md`](docs/RESOURCE_GOVERNOR.md) — enforced request/execution bounds.
- [`docs/RECOVERY.md`](docs/RECOVERY.md) — lease recovery, backup and rollback boundaries.
- [`docs/adr/`](docs/adr/) — architecture decision records.
- [`docs/PROVE.md`](docs/PROVE.md) — proof semantics, usage and boundaries.
- [`docs/VERIFICATION.md`](docs/VERIFICATION.md) — exact test and real-probe evidence.
- [`CHANGELOG.md`](CHANGELOG.md) — versioned change history.

## Owner command center

`python -m sauron serve` starts a small HTTP API and serves the installable PWA
in `web/`. It is an operator surface, not a multi-tenant SaaS.

```bash
python -m sauron --backend memory serve --host 127.0.0.1 --port 8765
```

Views: Command (health, alerts, recent missions), Agents (real registry and
governance roles), Missions (submit, filter, run the queue, inspect evidence),
Intel (research probes, development status, verified knowledge), and More
(councils, governance, settings). The Development Lab deliberately reports
"Not connected" until a sandboxed code-execution worker exists; it does not
fake code changes.

Key API routes:

| Route | Method | Purpose |
|---|---|---|
| `/api/health` | GET | Public liveness only; no secrets |
| `/api/openapi.json` | GET | Public machine-readable contract |
| `/api/auth/login` | POST | Exchange the owner token for an HttpOnly session cookie |
| `/api/auth/session` | GET | Session state |
| `/api/system` | GET | Redacted capabilities, limits, counts |
| `/api/missions` | GET/POST | List or submit a mission |
| `/api/missions/<id>` | GET | Mission, evidence and chain verification |
| `/api/missions/<id>/approve` | POST | Record owner approval |
| `/api/missions/<id>/cancel` | POST | Cancel a pending or blocked mission |
| `/api/plans` | POST | Validate explicit steps, or ask the optional model planner, then queue them |
| `/api/engine/run` | POST | Bounded queue cycle |
| `/api/jarvis` | POST | Deterministic owner command console |
| `/api/events/stream` | GET | SSE snapshot stream |
| `/api/agents`, `/api/governance`, `/api/knowledge`, `/api/alerts` | GET | Operator views |
| `/api/capabilities` | GET | Truthful capability ledger |
| `/api/settings` | GET/POST | Read or save bounded non-secret runtime settings |

Security model:

- If `SAURON_API_TOKEN` is unset, the API fails closed with HTTP 503. It never
  serves missions anonymously.
- The token is exchanged for an HMAC-signed, `HttpOnly`, `SameSite=Strict`
  session cookie. The token is never stored in browser JavaScript.
- Mutating requests require `X-Sauron-Request: 1`; requests without it are
  refused as CSRF. Login attempts are rate-limited.
- Responses carry a strict CSP (`script-src 'self'`), `X-Frame-Options: DENY`,
  `nosniff`, `Referrer-Policy`, and `Cache-Control: no-store` for API data.
- Provider keys, the D1 token and the owner token stay server-side and are never
  returned by `/api/system` or `/api/settings`.
- Static file serving rejects path traversal and unknown files.
- The service worker caches only the app shell; live API data is not cached.

Limitations of this surface: it uses the memory backend unless `--backend d1`
is supplied, SSE is single-process, there is no multi-user role model, and
notifications are local to an open tab (no push service).

## Database setup

Apply both migrations once, in order:

```bash
wrangler d1 execute <DATABASE> --remote --file migrations/001_create_missions.sql
wrangler d1 execute <DATABASE> --remote --file migrations/002_mission_engine.sql
```

`002` adds mission lifecycle columns, the unique dedupe index, the append-only
`evidence` ledger, and the append-only `mission_events` audit log. Database
triggers reject `UPDATE` and `DELETE` on both audit tables.

## Mission kinds and evidence

| Kind | Evidence source | Meaning |
|---|---|---|
| `echo` | `deterministic` | Pipeline self-test. Verifiable, but **not** external research. |
| `http_probe` | `external` | Real HTTP observation of a public URL. Counts as `verified_distinct`. |
| `openalex_search` | `external` | Real OpenAlex search with normalized titles, years, citation counts and DOIs. Counts as `verified_distinct`. |
| `council` | `model` | Three bounded model passes (analyst, critic, synthesizer) with preserved disagreement. |
| `ai_answer` | `model` | Optional model answer. Blocked when no provider is configured. |
| `deploy`, `release`, ... | any | Consequential: requires recorded owner approval. |
| `payment`, `withdrawal`, ... | none | Hard-blocked. No autonomous money movement. |

Evidence rules:

- Every entry stores source, timestamp, content, content hash, previous hash,
  and entry hash. A per-mission hash chain makes silent tampering detectable.
- Mission text, results and evidence are redacted before storage; the auditor
  rejects any residual secret match. Probe URLs with credential-like query
  parameters are refused at submission.
- A successful insert is never treated as a successful mission. A mission is
  `verified` only after independent evaluation and audit.
- Identical external evidence from the same source is `no_change`, not a
  failure. `verified_distinct` counts distinct `(source, content hash)` pairs.
- Simulated evidence can never verify a mission.
- A worker cannot certify its own result: evaluation only reads persisted
  evidence and the mission contract.

### `http_probe` payload

```json
{"url": "https://example.com/data.json", "method": "GET", "timeout": 15}
```

Only `GET` is allowed, redirects are not followed, private/loopback/link-local
addresses are blocked unless `SAURON_ALLOW_PRIVATE_NETWORK=true`, responses are
size-capped, and non-2xx or empty bodies are failures.

### `openalex_search` payload

```json
{"query": "graph neural networks", "limit": 3}
```

The base host is fixed to `https://api.openalex.org/works`; the query is only a
search parameter. The response is validated as JSON with a non-empty `results`
list, normalized into a small evidence record, and persisted as `external`
evidence. No API key is used. An empty result set is a failure, not a fake
success.

## Reliability semantics

- Claiming is one conditional SQL `UPDATE` guarded by a unique claim token; two
  workers cannot win the same mission.
- Leases expire; another worker requeues the mission if attempts remain,
  otherwise it becomes `failed`. Running rows without a lease are recovered
  after a grace period.
- Retries use bounded exponential backoff via `next_attempt_at`.
- Submission is idempotent when a `dedupe_key` is supplied (unique partial
  index plus conflict re-read).
- Every external call has an explicit timeout, retry cap, and sanitized errors.
- Unknown mission kinds and missing providers fail closed (`blocked`), never
  fake success.

## Governance

- Consequential kinds require `approved_by` / `approved_at` recorded through
  `python -m sauron approve`, which is fail-closed without `SAURON_OWNER_TOKEN`.
- Financial kinds are refused at submission and blocked at execution even if an
  approval is attempted.
- Repository workflows use `permissions: contents: read`; no deployment
  permission, no release step, no secret printing.
- No secret is written to source, reports, artifacts, evidence, or exceptions.

## Plans and bounded autonomy

`POST /api/plans` turns an owner goal into queued missions:

```json
{
  "goal": "check two public sources",
  "steps": [
    {"text": "first source", "kind": "http_probe", "payload": {"url": "https://example.com"}},
    {"text": "second source", "kind": "http_probe", "payload": {"url": "https://www.iana.org"}}
  ],
  "auto_run": true
}
```

- Explicit steps are validated before any mission is persisted.
- If `steps` is omitted, the optional model planner is asked for JSON. Without
  a provider the request fails closed with a clear error; it never invents
  steps locally.
- Model output is untrusted data: every step is re-validated, financial kinds
  are rejected, and consequential kinds still require owner approval.
- Plan steps get stable dedupe keys, so resubmitting the same plan is
  idempotent.
- `auto_run` executes only the bounded queue; it does not bypass approval.

Set `SAURON_AUTO_CYCLE_SECONDS` to let the `serve` process run the queue in the
background. The runner only claims missions already queued, skips when a manual
cycle holds the engine lock, records its last error, and exposes status in
`/api/system` under `autonomy`. It stops with the server process; GitHub Actions
remains the scheduler for runs that must survive the phone and laptop being off.

## Automation

`.github/workflows/sauron_cycle.yml` runs every 6 hours and on manual dispatch:

1. installs dependencies and runs the full Python and frontend test suites;
2. fails fast with a named error when `CF_ACCOUNT_ID`, `CF_DATABASE_ID`, or
   `CF_TOKEN_D1` is missing (no silent mock fallback);
3. runs a bounded cycle (`--cycles`, default 5) with `timeout-minutes: 15`;
4. uploads `artifacts/cycle.json` even on failure.

`concurrency` prevents overlapping cycles. GitHub Actions is a scheduler, not a
24/7 server; the system assumes short, bounded runs.

`.github/workflows/ci.yml` runs the Python suite on Python 3.11 and 3.13, plus
the frontend syntax check and unit tests, on pushes, pull requests, and manual
dispatch.

## Tests: real vs mocked

`python -m pytest -q` currently reports **229 passed**. The frontend suite runs
with `node --test web/tests/*.test.mjs` and reports **7 passed**.

| Test file | Network | Notes |
|---|---|---|
| `tests/test_sauron_core.py` | Mocked | Original 24 legacy tests; `requests.post` is monkeypatched. |
| `tests/test_http_and_d1_client.py` | Mocked | Retry/backoff, D1 response parsing, secret leakage checks. |
| `tests/test_state_machine.py` | None | Pure state/model logic. |
| `tests/test_store_concurrency.py` | None | Real threads and locks in `InMemoryStore`. |
| `tests/test_evaluator.py` | None | Pure evaluation/audit logic. |
| `tests/test_gateway.py` | Mocked | Provider adapters; no paid API calls. |
| `tests/test_d1_sqlite.py` | Local SQLite | Same migration SQL and store code; **not** remote D1. |
| `tests/test_sqlite_store.py` | Real local SQLite file | Durable reopen, migration idempotency, threaded claim, backend label. |
| `tests/test_autonomy.py` | None | Real service and memory store; background runner start/stop and conflict handling. |
| `tests/test_http_worker.py` | Real loopback HTTP | Real `http.client` and TCP to a local server, including DNS-pinning regression cases. |
| `tests/test_orchestrator.py` | Real loopback HTTP + in-process workers | End-to-end; failure/approval workers are labelled test doubles. |
| `tests/test_redaction_governance.py` | None | Secret redaction and approval policy. |
| `tests/test_cli.py` | None | Subprocess CLI smoke tests with the memory backend, including explicit plan + auto-run. |
| `tests/test_api_service.py` | None | Real store/orchestrator; doubles are a deterministic fake model gateway and a fake planning response. |
| `tests/test_api_http.py` | Real loopback HTTP | Real `ThreadingHTTPServer`, cookies, CSRF, SSE, static files, verified `http_probe`, duplicate `no_change`, plan creation, a plan that executes a real loopback probe, and owner cancel. |
| `tests/test_runtime_settings.py` | Real loopback HTTP | Atomic bounded settings, auth/CSRF, environment merge, and the capability ledger; no external service. |
| `tests/test_jarvis.py` | None | Real service/store/orchestrator; deterministic JARVIS commands, optional fake-gateway fallback, kill switch. |
| `tests/test_openapi_contract.py` | None | Validates the checked-in OpenAPI document and resolves every `$ref`. |
| `tests/test_capabilities.py` | None | Proves the ledger does not call a configured-but-unverified provider real. |
| `tests/test_prove.py` | Real loopback HTTP for the external proof; no provider | Re-checks chain, result hash, evaluator and auditor; rejects pending/blocked and reports `no_change`. |
| `tests/test_openalex_worker.py` | Real loopback HTTP fixture; not live OpenAlex | Validates the connector, non-2xx evidence, query/limit rejection and service validation. |
| `web/tests/lib.test.mjs` | None | Pure frontend helpers; no DOM or network. |

No test contacts a remote external service, and no test claims remote D1
coverage. The fake gateway is labelled and is not evidence that a real provider
works.

Manual verification (not part of the automated suite): a real `http_probe`
against `https://example.com` produced `verified`, `chain_ok: true`, and a
second identical mission produced `no_change` with one `verified_distinct`.
This end-to-end path was repeated on a real SQLite database: status `verified`,
`chain_ok: true`, external evidence (HTTP 200, 577 bytes), idempotent duplicate
reuse, and a second identical probe returned `no_change` with
`verified_distinct` staying at 1.

A live Groq free-tier call to `openai/gpt-oss-20b` returned `SAURON_OK` on
2026-12-19. Real `ai_answer` and `council` missions then ran through the same
SQLite store: both reached `verified` with `chain_ok: true` and evidence
`source_type: model`; `verified_distinct` stayed 0 because model evidence is not
external evidence. Remote D1 was not exercised.

## Known limitations

1. Remote D1 has not been exercised; only local SQLite with the same SQL.
2. `http_probe` resolves once, validates every A/AAAA answer, and connects to
   the pinned IP with Host/SNI preserved; no external penetration test has been
   performed.
3. Long worker calls are heartbeated in the background. If the process dies,
   the lease expires and another worker recovers the mission; a stale worker
   that resumes after losing its lease will fail its finalize guard rather than
   overwrite the new owner's result.
4. Model output quality is not independently fact-checked; `ai_answer` evidence
   is labelled `model`, not `external`.
5. Evaluation is deterministic and structural. It proves provenance and
   integrity, not semantic truth of arbitrary content.
6. The OpenAPI contract is checked in and validated, but generated clients and
   Sider integration are not tested.
7. Remote D1 concurrency, cloud deployment, sandbox isolation and autonomous
   evolution remain unverified or not implemented.
7a. The scientific engine currently has one real connector (OpenAlex). It does
   not yet provide hypothesis design, experiment execution, contradiction
   detection or a full research workflow.
8. Routing is deterministic by mission kind. The council worker performs three
   bounded model passes only when a provider is configured; the free Groq path
   was verified, with no paid fallback.
9. The Development and Evolution views are honest placeholders: there is no
   sandboxed code-execution worker, proposal store, rollback store, or
   self-modification path. They report "Not connected" rather than simulate.
10. `--backend auto` selects D1 only when all three D1 values are configured.
    `--backend sqlite` is a durable local fallback; it does not prove the remote
    D1 deployment works. SSE is single-process, there is no multi-user role
    model, and notifications are local to an open tab (no push service).
11. The auto-runner is bounded but process-local. It stops when `serve` stops;
    it is not a 24/7 scheduler and does not create missions on its own.
12. The model planner is optional and untrusted. Its output is structurally
    validated and governed, not fact-checked; without a provider only explicit
    steps work.
13. Frontend tests cover pure helpers; browser behavior was checked manually
    against a loopback server, not with an automated browser suite.
14. CI run `50530418738` passed, but the scheduled `sauron-cycle` job still needs
    D1 repository secrets and was not run. No merge, release or deployment was
    performed.

## Owner actions required

1. Apply migrations `001` and `002` to the production D1 database.
2. Add `CF_ACCOUNT_ID`, `CF_DATABASE_ID`, `CF_TOKEN_D1` (and `CF_TOKEN_AI` only
   if Cloudflare AI is used) as repository secrets.
3. Optionally set `SAURON_LLM_PROVIDER` / `SAURON_LLM_MODEL` variables and
   `SAURON_LLM_API_KEY` secret. Leave provider unset for deterministic mode.
4. Set `SAURON_OWNER_TOKEN` only where CLI approval is performed; never in
   ordinary agent runs.
5. Set `SAURON_API_TOKEN` and `SAURON_SESSION_SECRET` only on the operator host
   that serves the command app. Put it behind HTTPS and keep
   `SAURON_COOKIE_SECURE=true` outside local development.
6. Install the PWA from the browser menu ("Install app" / "Add to Home Screen")
   if a phone home-screen entry is wanted. There is no push service.
7. For a durable local run, set `SAURON_SQLITE_PATH` and start with
   `--backend sqlite`; for background queue execution set
   `SAURON_AUTO_CYCLE_SECONDS`. The runner stops with the server process.
8. Review and approve any merge, release or deployment. The owner-approved
   branch push was performed; `main` is unchanged.

## Next highest-value engineering step

Run one real `http_probe` mission against D1 in a staging Cloudflare account,
verify `verify-evidence` returns `chain_ok: true`, then add a second real data
source and an owner-approval workflow for a non-financial consequential action.
After that, run the same plan against `--backend sqlite` with the auto-runner
enabled to prove the process-local autonomy loop on the owner's chosen host.
