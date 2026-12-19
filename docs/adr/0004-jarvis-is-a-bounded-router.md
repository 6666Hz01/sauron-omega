# ADR 0004 — JARVIS is a bounded router, not an autonomous shell

Status: accepted.

## Context

An owner console is useful, but natural-language access to arbitrary commands
would bypass governance and create prompt-injection risk.

## Decision

JARVIS maps a fixed vocabulary to existing service methods: status, missions,
evidence, probe, plan, run, approve, cancel and read-only views. It has no shell
and no file execution. Unknown text uses the optional model only for an
ephemeral answer. Consequential commands are refused with an explanation.

## Consequences

- JARVIS works without a model provider.
- It cannot create a mission that bypasses mission validation or owner approval.
- A model cannot turn a chat message into a shell command.
