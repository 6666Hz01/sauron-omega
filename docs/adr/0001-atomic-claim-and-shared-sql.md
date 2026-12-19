# ADR 0001 — Atomic claim and shared SQL for SQLite/D1

Status: accepted.

## Context

Two workers must never execute the same mission. The system also needs a
zero-cost local backend and a production D1 backend without duplicating domain
logic.

## Decision

Use one conditional `UPDATE` that selects exactly one eligible mission and
stamps a unique claim token. SQLite and D1 share the same SQL and the same
`D1MissionStore` contract; SQLite implements a small D1-compatible client.

## Consequences

- Claiming is atomic at the database level; the worker only proceeds when one
  row changed.
- Local tests exercise the same SQL shape as D1.
- Remote D1 transaction/concurrency behavior still needs a staging test; this
  ADR does not claim it is verified.
