-- SAURON OMEGA mission engine schema (apply after 001_create_missions.sql).
-- Apply with: wrangler d1 execute <DB> --remote --file migrations/002_mission_engine.sql

ALTER TABLE missions ADD COLUMN kind TEXT NOT NULL DEFAULT 'ai_answer';
ALTER TABLE missions ADD COLUMN payload TEXT;
ALTER TABLE missions ADD COLUMN dedupe_key TEXT;
ALTER TABLE missions ADD COLUMN priority INTEGER NOT NULL DEFAULT 0;
ALTER TABLE missions ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0;
ALTER TABLE missions ADD COLUMN max_attempts INTEGER NOT NULL DEFAULT 3;
ALTER TABLE missions ADD COLUMN claim_token TEXT;
ALTER TABLE missions ADD COLUMN lease_expires_at TEXT;
ALTER TABLE missions ADD COLUMN next_attempt_at TEXT;
ALTER TABLE missions ADD COLUMN worker_id TEXT;
ALTER TABLE missions ADD COLUMN result_hash TEXT;
ALTER TABLE missions ADD COLUMN outcome TEXT;
ALTER TABLE missions ADD COLUMN requires_approval INTEGER NOT NULL DEFAULT 0;
ALTER TABLE missions ADD COLUMN approved_by TEXT;
ALTER TABLE missions ADD COLUMN approved_at TEXT;
ALTER TABLE missions ADD COLUMN updated_at TEXT;
ALTER TABLE missions ADD COLUMN started_at TEXT;

CREATE UNIQUE INDEX IF NOT EXISTS idx_missions_dedupe
    ON missions (dedupe_key) WHERE dedupe_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_missions_claim
    ON missions (status, priority, next_attempt_at);
CREATE INDEX IF NOT EXISTS idx_missions_lease
    ON missions (status, lease_expires_at);
CREATE INDEX IF NOT EXISTS idx_missions_kind
    ON missions (kind);

-- Append-only evidence ledger.  One hash chain per mission.
CREATE TABLE IF NOT EXISTS evidence (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mission_id INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    kind TEXT NOT NULL,
    source_type TEXT NOT NULL,
    source TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    content TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    entry_hash TEXT NOT NULL,
    meta TEXT,
    UNIQUE (mission_id, seq),
    FOREIGN KEY (mission_id) REFERENCES missions (id)
);
CREATE INDEX IF NOT EXISTS idx_evidence_hash ON evidence (kind, content_hash);
CREATE INDEX IF NOT EXISTS idx_evidence_mission ON evidence (mission_id, seq);

CREATE TRIGGER IF NOT EXISTS evidence_no_update
BEFORE UPDATE ON evidence
BEGIN
    SELECT RAISE(ABORT, 'evidence is append-only');
END;

CREATE TRIGGER IF NOT EXISTS evidence_no_delete
BEFORE DELETE ON evidence
BEGIN
    SELECT RAISE(ABORT, 'evidence is append-only');
END;

-- Auditable lifecycle log.
CREATE TABLE IF NOT EXISTS mission_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mission_id INTEGER NOT NULL,
    event TEXT NOT NULL,
    detail TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_mission ON mission_events (mission_id, id);

CREATE TRIGGER IF NOT EXISTS mission_events_no_update
BEFORE UPDATE ON mission_events
BEGIN
    SELECT RAISE(ABORT, 'mission_events is append-only');
END;

CREATE TRIGGER IF NOT EXISTS mission_events_no_delete
BEFORE DELETE ON mission_events
BEGIN
    SELECT RAISE(ABORT, 'mission_events is append-only');
END;
