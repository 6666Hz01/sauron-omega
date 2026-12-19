# SAURON OMEGA — Verification Log

Date: 2026-12-19 (UTC). Environment: local Linux container, Python 3.13 venv.

## Automated suites

```text
$ .venv/bin/python -m pytest -q
223 passed in 24.61s

$ node --test web/tests/*.test.mjs
7 passed
```

The Python suite includes real loopback HTTP servers, real SQLite files and
real threads. It does not contact remote D1 or a paid model provider. New
coverage includes JARVIS deterministic commands, kill-switch enforcement, the
public OpenAPI route, OpenAPI schema validation and `sauron prove` (including
tampered-result and tampered-evidence rejection).

## Real external mission path

A real `http_probe` was executed through `SauronService` with a fresh SQLite
database, not a mock:

```text
submitted 1 created True
run_state verified reason evidence chain valid and mission contract satisfied
mission_status verified
chain_ok True chain_reason ok
evidence [('external', 'https://example.com/', 200, 577)]
counts {'by_state': {'verified': 1}, 'verified_distinct': 1, 'evidence_entries': 1}
duplicate_created False same_id True
second_state no_change reason identical evidence was already verified; not a failure
second_status no_change
verified_distinct 1
```

This proves the external-data path, evidence provenance, hash-chain check,
idempotent dedupe, and unchanged-content `no_change` behavior on SQLite. It does
not prove remote D1, provider models, cloud deployment, or semantic truth.

## Browser smoke

A real Chromium session on the isolated loopback server logged in with the test
owner token, opened Settings, rendered 8 bounded fields, changed `http_timeout`
to 9, submitted the form, received the save toast, and wrote the atomic settings
file. No page errors were recorded. This was a test server on port 12001, not a
deployment.

## Real model path (Groq free tier)

A live Groq call using the locally supplied key (never printed or committed)
returned:

```text
gateway_ok 'SAURON_OK' len 9
```

Two real missions were then executed through `SauronService` and a fresh SQLite
database with provider `groq`, model `openai/gpt-oss-20b`:

```text
ai_answer state= verified chain= True evidence= [('model', 'ai_answer', 'groq')]
council  state= verified chain= True evidence= [('model', 'council', 'groq')]
counts {'by_state': {'verified': 2}, 'verified_distinct': 0, 'evidence_entries': 2}
```

This proves one real provider/model path and that model evidence is labelled
`model`, not `external`. It does not prove provider uptime, answer quality,
independent model consensus or remote D1.

## GitHub Actions

The pushed branch `omega/super-max-final` at commit `2efef3a` triggered CI run
[run 50530639403](https://github.com/6666Hz01/sauron-omega/actions/runs/50530639403) on 2026-12-19. Result: **success**.

```text
tests (3.11)  passed
tests (3.13)  passed
web-tests     passed
```

The run installed `requirements.txt` and executed the full Python and frontend
suites on GitHub-hosted runners. It does not prove remote D1 or the scheduled
`sauron-cycle` job; that job still requires D1 repository secrets and was not
run.

## Live preview check (not a deployment)

The local preview on port 12000 was restarted from this commit and checked over
HTTPS:

```text
GET /api/health          -> version 1.6.0, backend sqlite, auth_configured true
GET /api/openapi.json    -> info.version 1.6.0, 29 paths
POST /api/auth/login     -> authenticated true, role owner
POST /api/jarvis         -> intent status, provider groq/openai/gpt-oss-20b
POST /api/jarvis         -> "prove 8": accepted true, chain true, audit true
GET /api/capabilities    -> http_probe REAL_SERVICE_VERIFIED,
                            model_gateway REAL_SERVICE_VERIFIED,
                            jarvis_console TESTED, kill_switch TESTED
```

This is an isolated local preview, not a cloud deployment. The capability
statuses reflect evidence already in the local SQLite store, including the real
Groq run recorded above.

## `sauron prove` live external proof

A fresh SQLite database was used with a real `http_probe` mission:

```text
$ SAURON_SQLITE_PATH=/tmp/prove-live.db python -m sauron --backend sqlite prove \
    --kind http_probe --text "prove example.com" \
    --payload '{"url":"https://example.com/"}' --report /tmp/proof.json
exit=0

status verified
accepted true
verified_distinct true
chain true entries 1
result_integrity true
audit true
evidence [('external', 200, 577)]
run [('verified', 'verified')]
```

The proof re-read persisted evidence; it did not trust the worker's success
message. The `--report` file contains `mission_id`, `run` and `proof`.
