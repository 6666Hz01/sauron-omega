# ADR 0002 — Evidence first, independent evaluation

Status: accepted.

## Context

A worker can return a success string without doing real work. A database insert
is not proof that a mission succeeded.

## Decision

Persist append-only, hash-chained evidence before evaluation. Evaluate only the
persisted evidence and the mission contract. Audit separately for secrets,
financial blocks and approval invariants. Require external evidence for
external mission kinds. Treat identical external evidence as `no_change`.

## Consequences

- A worker cannot certify its own result.
- A successful insert is not a verified mission.
- The evaluator is deterministic and structural; it does not prove semantic
  truth.
