# SAURON OMEGA — Deployment Notes

## Free-first local / single-host mode

```bash
python -m sauron --backend sqlite serve --host 0.0.0.0 --port 12000
```

Set `SAURON_API_TOKEN` and `SAURON_SESSION_SECRET` on the host. Keep
`SAURON_COOKIE_SECURE=true` behind HTTPS. SQLite is a durable single-host
fallback; it does not prove remote D1.

## D1 mode

Apply migrations in order:

```bash
wrangler d1 execute <DATABASE> --remote --file migrations/001_create_missions.sql
wrangler d1 execute <DATABASE> --remote --file migrations/002_mission_engine.sql
```

Set `CF_ACCOUNT_ID`, `CF_DATABASE_ID` and `CF_TOKEN_D1`. Then run with
`--backend d1`. D1 is not verified merely because configuration exists.

## Cloudflare Workers boundary

The current `ThreadingHTTPServer` is not a Cloudflare Workers runtime.
Python Workers run on Pyodide; `threading`/`multiprocessing` are not a practical
foundation, and free Workers CPU limits are strict. A future cloud adapter must
be event-driven and preserve the domain semantics and tests; do not port the
server unchanged.

## GitHub Actions

GitHub Actions is CI/automation, not a 24/7 server. The scheduled cycle is
bounded, uses `concurrency`, has a timeout, and uploads `artifacts/cycle.json`.
It fails fast when D1 secrets are absent.

## Zero-budget rule

No paid service, card requirement, paid trial, hidden fallback or automatic
billing may be introduced without owner approval. When a free-tier limit blocks
a capability, report `BLOCKED` and stop safely.

## Restart-required settings

`POST /api/settings` writes `data/runtime_settings.json` atomically. Restart the
process to apply. Only non-secret bounded operational knobs are accepted.

## Emergency stop and owner console

Set `SAURON_KILL_SWITCH=true` and restart to block mission execution and the
auto-runner. Queued missions remain intact. The switch is intentionally
environment-only and is not writable through `POST /api/settings`.

JARVIS is available at `POST /api/jarvis` after owner authentication. It works
without a model provider for deterministic commands such as `status`,
`missions`, `mission <id>`, `probe <url>` and `run 1`. It never exposes a shell.

The public API contract is at `/api/openapi.json`; no owner data is public.

## Optional free model provider

Groq is supported through the OpenAI-compatible adapter. The verified default is
`openai/gpt-oss-20b`:

```bash
export SAURON_LLM_PROVIDER=groq
export SAURON_LLM_API_KEY=<free-tier-key>
export SAURON_LLM_MODEL=openai/gpt-oss-20b
```

A configured provider is optional. Missing credentials produce `blocked`
missions, not fabricated answers. No paid fallback is configured.
