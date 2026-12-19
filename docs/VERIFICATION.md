# SAURON OMEGA — Verification Log

Date: 2026-12-19 (UTC). Environment: local Linux container, Python 3.13 venv.

## Automated suites

```text
$ .venv/bin/python -m pytest -q
199 passed in 22.10s

$ node --test web/tests/*.test.mjs
7 passed
```

The Python suite includes real loopback HTTP servers, real SQLite files and
real threads. It does not contact remote D1 or a paid model provider.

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
