# ADR 0003 — No code execution without a real isolation boundary

Status: accepted.

## Context

The product vision includes development and controlled evolution. Running
arbitrary code in the API process would be an unacceptable security boundary.

## Decision

Do not expose shell, file, package-manager or code-execution tools until a
sandbox with a documented isolation boundary is available and tested. Keep the
Development and Evolution surfaces `NOT_IMPLEMENTED` and return an honest
reason.

## Consequences

- The product cannot autonomously modify its own code yet.
- Sider must not design UI that implies code execution is available.
- A future sandbox requires resource limits, network policy, artifact capture,
  tests, audit and owner approval.
