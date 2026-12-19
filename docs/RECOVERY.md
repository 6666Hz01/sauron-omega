# SAURON OMEGA — Recovery and Rollback

## Mission recovery

1. `claim_next` gives a mission a unique `claim_token` and a lease.
2. The orchestrator heartbeats while a worker is running.
3. If the process dies, the lease expires. The next cycle requeues the mission
   if attempts remain; otherwise it becomes `failed`.
4. A stale worker that resumes after losing its lease cannot finalize: the
   store checks the claim token and rejects the write.
5. Evidence is append-only; recovery never rewrites earlier evidence.

## Operational recovery

```bash
# inspect a mission and verify its evidence chain
python -m sauron --backend sqlite verify-evidence --id <id>

# list queue counters
python -m sauron --backend sqlite status

# run one bounded cycle
python -m sauron --backend sqlite run --cycles 1
```

If the API is misbehaving, set `SAURON_KILL_SWITCH=true` and restart. This
blocks execution and the auto-runner but leaves queued missions intact.

## SQLite backup

Use SQLite's online backup or copy while the service is stopped:

```bash
sqlite3 data/sauron.db ".backup 'backup/sauron-$(date +%Y%m%dT%H%M%S).db'"
```

Backups contain mission text and evidence. Treat them as sensitive data; do not
commit them or upload them to a public location.

## D1 recovery

Apply `migrations/001_create_missions.sql` then
`migrations/002_mission_engine.sql`. Test on a staging database before pointing
the engine at production. Remote D1 recovery is not verified in this
environment.

## Rollback

There is no autonomous rollback of code, deployments or external accounts.
Consequential actions require owner approval. A code rollback is a Git operation
performed by the owner; this repository does not merge or deploy on its own.

## Not measured

RPO, RTO, cross-region failover, point-in-time restore for D1, and backup
encryption are not measured. Do not claim them as available.
