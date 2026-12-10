import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from pydantic import SecretStr

from .models import AppSettings, SettingsUpdate


SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY NOT NULL,
    source_url TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    mode TEXT NOT NULL DEFAULT 'auto',
    max_clips INTEGER NOT NULL DEFAULT 3,
    duration_preset TEXT NOT NULL DEFAULT 'auto',
    language TEXT NOT NULL DEFAULT 'auto',
    title TEXT,
    channel_name TEXT,
    channel_handle TEXT,
    thumbnail TEXT,
    duration REAL,
    source_path TEXT,
    error TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS clips (
    id TEXT PRIMARY KEY NOT NULL,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    plan_json TEXT NOT NULL,
    output_path TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS clips_by_project ON clips(project_id);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY NOT NULL,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'queued',
    action TEXT NOT NULL DEFAULT 'full',
    payload_json TEXT,
    stage TEXT NOT NULL DEFAULT 'queued',
    progress INTEGER NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
    detail TEXT,
    error TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS jobs_by_project ON jobs(project_id);
CREATE UNIQUE INDEX IF NOT EXISTS active_job_by_project ON jobs(project_id)
    WHERE status IN ('queued', 'running');
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY NOT NULL,
    value TEXT NOT NULL
);
"""


class Database:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            with conn:
                yield conn
        finally:
            conn.close()

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(SCHEMA)
            project_columns = {row["name"] for row in conn.execute("PRAGMA table_info(projects)").fetchall()}
            if "mode" not in project_columns:
                conn.execute("ALTER TABLE projects ADD COLUMN mode TEXT NOT NULL DEFAULT 'auto'")
            if "max_clips" not in project_columns:
                conn.execute("ALTER TABLE projects ADD COLUMN max_clips INTEGER NOT NULL DEFAULT 3")
            if "duration_preset" not in project_columns:
                conn.execute("ALTER TABLE projects ADD COLUMN duration_preset TEXT NOT NULL DEFAULT 'auto'")
            if "language" not in project_columns:
                conn.execute("ALTER TABLE projects ADD COLUMN language TEXT NOT NULL DEFAULT 'auto'")
            if "channel_name" not in project_columns:
                conn.execute("ALTER TABLE projects ADD COLUMN channel_name TEXT")
            if "channel_handle" not in project_columns:
                conn.execute("ALTER TABLE projects ADD COLUMN channel_handle TEXT")
            if "thumbnail" not in project_columns:
                conn.execute("ALTER TABLE projects ADD COLUMN thumbnail TEXT")
            job_columns = {row["name"] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()}
            if "detail" not in job_columns:
                conn.execute("ALTER TABLE jobs ADD COLUMN detail TEXT")
            if "action" not in job_columns:
                conn.execute("ALTER TABLE jobs ADD COLUMN action TEXT NOT NULL DEFAULT 'full'")
            if "payload_json" not in job_columns:
                conn.execute("ALTER TABLE jobs ADD COLUMN payload_json TEXT")

    def get_settings(self) -> AppSettings:
        with self.connect() as conn:
            return self._get_settings(conn)

    def update_settings(self, settings: SettingsUpdate) -> AppSettings:
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            for name, value in settings.model_dump(exclude_unset=True).items():
                if isinstance(value, SecretStr):
                    value = value.get_secret_value().strip()
                if isinstance(value, bool):
                    conn.execute(
                        """INSERT INTO settings (key, value) VALUES (?, ?)
                        ON CONFLICT(key) DO UPDATE SET value = excluded.value""",
                        (name, "true" if value else "false"),
                    )
                elif isinstance(value, (int, float)):
                    conn.execute(
                        """INSERT INTO settings (key, value) VALUES (?, ?)
                        ON CONFLICT(key) DO UPDATE SET value = excluded.value""",
                        (name, str(value)),
                    )
                elif value:
                    conn.execute(
                        """INSERT INTO settings (key, value) VALUES (?, ?)
                        ON CONFLICT(key) DO UPDATE SET value = excluded.value""",
                        (name, value),
                    )
                else:
                    conn.execute("DELETE FROM settings WHERE key = ?", (name,))
            return self._get_settings(conn)

    @staticmethod
    def _get_settings(conn: sqlite3.Connection) -> AppSettings:
        return AppSettings.model_validate(dict(conn.execute("SELECT key, value FROM settings").fetchall()))
