# SAURON OMEGA — Security Notes

This is an engineering status document, not a certification. No security
certification or penetration-test claim is made.

## Authentication and authorization

- The owner token is exchanged for an HMAC-signed, `HttpOnly`,
  `SameSite=Strict` session cookie.
- Mutating requests require `X-Sauron-Request: 1`.
- API data is not served when `SAURON_API_TOKEN` is unset; the server fails
  closed with HTTP 503.
- Consequential, deployment, permission and financial operations are governed
  by `sauron/governance.py` and require owner approval. Financial actions are
  hard-blocked.
- Secrets are environment-only and are not accepted by the settings API.

## HTTP probe / SSRF

`HttpProbeWorker` now resolves a hostname exactly once, validates every A and
AAAA answer, and connects to the selected literal address. The original
hostname is retained for the HTTP `Host` header, TLS SNI and certificate
verification. Redirects are not followed. Proxy environment variables are not
used because the worker uses `http.client` with an explicitly opened socket.

Blocked destinations include private, loopback, link-local, multicast,
reserved, unspecified, IPv4-mapped IPv6 and shared/CGNAT (`100.64.0.0/10`)
ranges. `SAURON_ALLOW_PRIVATE_NETWORK=true` is an explicit local-testing
override and is not exposed through the settings API.

Regression tests cover mixed public/private answers, mapped IPv6, CGNAT,
link-local, multicast, documentation ranges, and proof that the worker opens
the socket to the pinned address.

## Residual risks

- TLS certificate validation and SNI are preserved, but no external
  penetration test has been performed.
- Remote D1 concurrency and transaction behavior have not been exercised.
- The HTTP probe still has no semantic content validation; it records bytes and
  hashes, not truth.
- The service is a single-process `ThreadingHTTPServer`; it is not a hardened
  multi-tenant edge service.
- No sandboxed code execution exists. The Development and Evolution surfaces
  must remain `NOT_IMPLEMENTED` until a real isolation boundary is added.
- Provider/model output is not independently fact-checked.

## Secret handling

- Never put `SAURON_API_TOKEN`, `SAURON_OWNER_TOKEN`, `SAURON_SESSION_SECRET`,
  `CF_TOKEN_D1`, `CF_TOKEN_AI` or `SAURON_LLM_API_KEY` in source, frontend
  JavaScript, logs, screenshots, tests or Git history.
- `GET /api/config` and `/api/system` expose redacted values only.
- Runtime settings accept only bounded non-secret operational knobs.
