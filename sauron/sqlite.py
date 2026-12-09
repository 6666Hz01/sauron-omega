"""Durable local SQLite backend for single-host deployments.

Cloudflare D1 remains the production backend.  This adapter exists for a free,
credential-free deployment on a local machine, Termux, or a small VPS: it runs
the same migrations and the same ``D1MissionStore`` contract against a file.

The database is opened in WAL mode with a busy timeout.  Each thread gets its
own connection for a file-backed database; an in-memory database shares one
connection because SQLite creates a separate database per connection.
"""
from __future__ import annotations

import sqlite3
import threading
from collections import deque
from contextlib import nullcontext
from pathlib import Path

from .d1 import D1Result
from .errors import ConfigError
from .models import utcnow
from .store import D1MissionStore

MIGRATION_FILES = ("001_create_missions.sql", "002_mission_engine.sql")


class SqliteClient:
    """Small D1-compatible client over sqlite3."""

    def __init__(self, path: str | Path, *, migrations_dir: str | Path | None = None):
        raw = str(path).strip()
        if not raw:
            raise ConfigError("SQLite path must not be empty")
        self.path = raw
        self._migrations_dir = Path(migrations_dir) if migrations_dir else (
            Path(__file__).resolve().parents[1] / "migrations"
        )
        self._lock = threading.RLock()
        self._local = threading.local()
        self._connections: list[sqlite3.Connection] = []
        self._shared = raw == ":memory:"
        self._shared_connection: sqlite3.Connection | None = None
        self.statements: deque[str] = deque(maxlen=1000)
        if not self._shared:
            Path(raw).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
            self.path = str(Path(raw).expanduser())
        self._ensure_schema()

    def _new_connection(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.path,
            timeout=30.0,
            isolation_level=None,
            check_same_thread=not self._shared,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=30000")
        if not self._shared:
            connection.execute("PRAGMA journal_mode=WAL")
        with self._lock:
            self._connections.append(connection)
        return connection

    def _connection(self) -> sqlite3.Connection:
        if self._shared:
            with self._lock:
                if self._shared_connection is None:
                    self._shared_connection = self._new_connection()
                return self._shared_connection
        connection = getattr(self._local, "connection", None)
        if connection is None:
            connection = self._new_connection()
            self._local.connection = connection
        return connection

    def _read_migration(self, name: str) -> str:
        path = self._migrations_dir / name
        if not path.is_file():
            raise ConfigError(f"missing migration file: {path}")
        return path.read_text(encoding="utf-8")

    def _ensure_schema(self) -> None:
        connection = self._connection()
        connection.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "name TEXT PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT (datetime('now')))"
        )
        applied = {
            row["name"]
            for row in connection.execute("SELECT name FROM schema_migrations").fetchall()
        }
        tables = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        if "001_create_missions.sql" not in applied:
            if "missions" not in tables:
                self._apply_migration(connection, "001_create_missions.sql")
            else:
                connection.execute(
                    "INSERT INTO schema_migrations (name) VALUES (?)",
                    ("001_create_missions.sql",),
                )
        if "002_mission_engine.sql" not in applied:
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(missions)").fetchall()
            }
            if "kind" not in columns:
                self._apply_migration(connection, "002_mission_engine.sql")
            else:
                connection.execute(
                    "INSERT INTO schema_migrations (name) VALUES (?)",
                    ("002_mission_engine.sql",),
                )

    def _apply_migration(self, connection: sqlite3.Connection, name: str) -> None:
        sql = self._read_migration(name)
        try:
            connection.executescript("BEGIN IMMEDIATE;\n" + sql + "\nCOMMIT;")
        except sqlite3.Error:
            connection.rollback()
            raise
        connection.execute("INSERT INTO schema_migrations (name) VALUES (?)", (name,))

    def execute(self, sql: str, params: list | None = None) -> D1Result:
        params = list(params or [])
        placeholders = sql.count("?")
        if placeholders != len(params):
            raise ValueError(
                f"parameter count mismatch: {placeholders} placeholders, {len(params)} params"
            )
        context = self._lock if self._shared else nullcontext()
        with context:
            cursor = self._connection().execute(sql, params)
            rows: list[dict] = []
            if cursor.description:
                columns = [item[0] for item in cursor.description]
                rows = [dict(zip(columns, row)) for row in cursor.fetchall()]
            changes = cursor.rowcount if cursor.rowcount is not None else 0
            last_row_id = cursor.lastrowid
            self.statements.append(sql)
            return D1Result(
                rows=rows,
                changes=max(0, int(changes)),
                last_row_id=int(last_row_id) if last_row_id is not None else None,
            )

    def query(self, sql: str, params: list | None = None) -> list[dict]:
        return self.execute(sql, params).rows

    def close(self) -> None:
        with self._lock:
            for connection in self._connections:
                try:
                    connection.close()
                except sqlite3.Error:
                    pass
            self._connections.clear()
            self._shared_connection = None
            self._local = threading.local()


class SqliteMissionStore(D1MissionStore):
    """D1MissionStore backed by a durable local SQLite file."""

    def __init__(self, path: str | Path, *, migrations_dir: str | Path | None = None,
                 clock=utcnow):
        self._sqlite = SqliteClient(path, migrations_dir=migrations_dir)
        super().__init__(self._sqlite, clock=clock)

    @property
    def path(self) -> str:
        return self._sqlite.path

    def close(self) -> None:
        self._sqlite.close()
