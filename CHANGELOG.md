# Changelog

## 1.6.0 — 2026-12-19

### Added

- `sauron prove` end-to-end proof command and `POST`-free JARVIS `prove <id>`
  route.
- `sauron/prove.py`: chain, result-hash, evaluator and auditor re-checks with an
  explicit `accepted` flag and documented limitations.
- `tests/test_prove.py`: real loopback external proof, duplicate `no_change`,
  pending rejection, blocked-model rejection and CLI proof.
- `docs/PROVE.md`, this changelog and a `Mission Prover` registry entry.

### Changed

- Version bumped to `1.6.0`; OpenAPI, health, JARVIS status and tests aligned.
- `system.capabilities.prove` reports the proof path as implemented.

### Unchanged

- No cloud deployment, no D1 remote verification, no autonomous money movement,
  no sandboxed code execution and no merge to `main`.

## 1.5.0 — 2026-12-19

- JARVIS deterministic owner console, kill switch, OpenAPI 1.5 contract,
  evidence-based provider status, Groq `openai/gpt-oss-20b` default and
  architecture/recovery/resource ADRs.
