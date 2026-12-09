CREATE TABLE IF NOT EXISTS missions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    status TEXT NOT NULL DEFAULT 'pending',
    mission_text TEXT NOT NULL,
    result TEXT,
    error TEXT,
    execution_time_ms INTEGER,
    completed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_missions_status ON missions (status);
