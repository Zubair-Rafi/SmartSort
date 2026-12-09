"""
SQLite schema definition and idempotent initialisation / migration.

OS Concept: WAL (Write-Ahead Logging) mode allows concurrent readers while
a write is in progress — important when background worker threads query
history while the main thread is displaying the UI.

Migrations are applied in order based on the recorded schema_version so that
databases created by earlier milestones are upgraded in place.
"""
from __future__ import annotations
import sqlite3

SCHEMA_VERSION = 2

_DDL: list[str] = [
    """
    CREATE TABLE IF NOT EXISTS schema_version (
        version    INTEGER NOT NULL,
        applied_at TEXT    NOT NULL DEFAULT (datetime('now'))
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS categories (
        id          TEXT PRIMARY KEY,
        name        TEXT NOT NULL,
        parent_id   TEXT REFERENCES categories(id) ON DELETE SET NULL,
        description TEXT NOT NULL DEFAULT '',
        keywords    TEXT NOT NULL DEFAULT '[]',
        extensions  TEXT NOT NULL DEFAULT '[]',
        destination TEXT NOT NULL,
        enabled     INTEGER NOT NULL DEFAULT 1,
        sort_order  INTEGER NOT NULL DEFAULT 0,
        created_at  TEXT NOT NULL DEFAULT (datetime('now')),
        updated_at  TEXT NOT NULL DEFAULT (datetime('now'))
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS watched_directories (
        id       INTEGER PRIMARY KEY AUTOINCREMENT,
        path     TEXT    NOT NULL UNIQUE,
        enabled  INTEGER NOT NULL DEFAULT 1,
        added_at TEXT    NOT NULL DEFAULT (datetime('now'))
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rules (
        id                 TEXT PRIMARY KEY,
        name               TEXT NOT NULL,
        description        TEXT NOT NULL DEFAULT '',
        priority           INTEGER NOT NULL DEFAULT 0,
        enabled            INTEGER NOT NULL DEFAULT 1,
        conditions         TEXT NOT NULL DEFAULT '[]',
        action_category_id TEXT REFERENCES categories(id) ON DELETE SET NULL,
        created_at         TEXT NOT NULL DEFAULT (datetime('now')),
        updated_at         TEXT NOT NULL DEFAULT (datetime('now'))
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS file_history (
        id                    INTEGER PRIMARY KEY AUTOINCREMENT,
        filename              TEXT NOT NULL,
        original_path         TEXT NOT NULL,
        destination_path      TEXT,
        category_id           TEXT,
        category_path         TEXT,
        watch_path            TEXT NOT NULL,
        timestamp             TEXT NOT NULL DEFAULT (datetime('now')),
        status                TEXT NOT NULL DEFAULT 'pending',
        classification_method TEXT NOT NULL DEFAULT 'unknown',
        confidence            REAL NOT NULL DEFAULT 0.0,
        explanation           TEXT NOT NULL DEFAULT '',
        error_details         TEXT,
        undone_at             TEXT,
        should_review         INTEGER NOT NULL DEFAULT 0
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_history_timestamp ON file_history (timestamp DESC)",
    "CREATE INDEX IF NOT EXISTS idx_history_status    ON file_history (status)",
    "CREATE INDEX IF NOT EXISTS idx_history_review    ON file_history (should_review)",
    "CREATE INDEX IF NOT EXISTS idx_categories_parent ON categories  (parent_id)",
]


def initialize_schema(conn: sqlite3.Connection) -> None:
    """
    Create all tables and indices idempotently, then run pending migrations.
    Safe to call on every application startup.
    """
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")

    for stmt in _DDL:
        try:
            conn.execute(stmt)
        except sqlite3.OperationalError:
            # An index may reference a column added by a later migration;
            # it is created again after migrations run.
            pass

    row = conn.execute("SELECT version FROM schema_version").fetchone()
    if row is None:
        conn.execute(
            "INSERT INTO schema_version (version) VALUES (?)",
            (SCHEMA_VERSION,),
        )
    else:
        _migrate(conn, int(row[0]))

    # Ensure all indices exist after migrations (e.g. should_review).
    for stmt in _DDL:
        if stmt.lstrip().upper().startswith("CREATE INDEX"):
            conn.execute(stmt)

    conn.commit()


def _migrate(conn: sqlite3.Connection, current_version: int) -> None:
    if current_version < 2:
        columns = {
            row[1] for row in conn.execute("PRAGMA table_info(file_history)")
        }
        if "should_review" not in columns:
            conn.execute(
                "ALTER TABLE file_history "
                "ADD COLUMN should_review INTEGER NOT NULL DEFAULT 0"
            )

    if current_version != SCHEMA_VERSION:
        conn.execute(
            "UPDATE schema_version SET version = ?, applied_at = datetime('now')",
            (SCHEMA_VERSION,),
        )
