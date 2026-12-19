# SAURON PROVE

`sauron prove` is the end-to-end proof path for one mission. It is deliberately
conservative: a worker's success claim and the stored mission status are not
enough.

## What it does

1. Loads the mission and every persisted evidence entry.
2. Recomputes the evidence hash chain, including sequence, links and content
   hashes.
3. Recomputes the stored result hash.
4. Re-runs the deterministic evaluator against the mission contract.
5. Re-runs the deterministic auditor (secrets, financial blocks, owner approval
   and external-evidence requirements).
6. Emits a JSON report with hashes, verdicts, limitations and an explicit
   `accepted` flag.

It does **not** prove semantic truth, provider uptime, remote D1 or cloud
deployment. Model evidence is labelled `model` and never counted as
`verified_distinct`.

## Usage

```bash
# Submit, execute and prove a real external mission
python -m sauron --backend sqlite prove \
  --kind http_probe \
  --text "prove example.com" \
  --payload '{"url":"https://example.com/"}' \
  --report artifacts/proof.json

# Re-check an existing mission without executing anything
python -m sauron --backend sqlite prove --id 42

# Execute an existing pending mission first, then prove it
python -m sauron --backend sqlite prove --id 42 --run
```

Exit code is `0` only when the proof is accepted. A queued-but-not-executed
mission, a blocked mission, a failed mission, a broken chain or a failed audit
returns `1`.

JARVIS exposes the same check as `prove <id>`.

## Report shape

The `--report` file wraps the proof object:

```json
{
  "mission_id": 42,
  "run": {"reports": []},
  "proof": {
    "mission_id": 42,
    "mission": {"kind": "http_probe", "status": "verified"},
    "chain": {"ok": true, "entries": 1, "head": "..."},
    "result_integrity": {"ok": true, "reason": "result hash matches"},
    "evidence": [
      {
        "seq": 1,
        "source_type": "external",
        "source": "https://example.com/",
        "content_hash": "...",
        "entry_hash": "..."
      }
    ],
    "evaluation": {
      "verdict": "verified",
      "external_evidence": true,
      "distinct": true
    },
    "audit": {"ok": true, "reason": "ok"},
    "accepted": true,
    "verified_distinct": true,
    "status": "verified",
    "limitations": ["..."]
  }
}
```

## Boundaries

- `accepted` requires a terminal `verified` or `no_change` mission, a valid
  chain, matching result hash, a passing audit and a non-rejected evaluation.
- `no_change` is a valid unchanged outcome, but `verified_distinct` stays
  `false`.
- `pending`, `running`, `executed`, `failed`, `blocked`, `rejected` and
  `cancelled` missions are not proofable.
- The command never calls a shell, never deploys and never changes `main`.
