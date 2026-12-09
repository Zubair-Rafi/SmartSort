"""Schema-migration tests: M1 databases must upgrade in place."""
from __future__ import annotations
import sqlite3
from datetime import datetime
from pathlib import Path

from app.database.db import Database
from app.database.migrations import SCHEMA_VERSION
from app.database.models import FileOperation, OperationStatus


def _create_m1_database(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    conn.execute(
        "CREATE TABLE schema_version ("
        "  version INTEGER NOT NULL,"
        "  applied_at TEXT NOT NULL DEFAULT (datetime('now'))"
        ")"
    )
    conn.execute("INSERT INTO schema_version (version) VALUES (1)")
    conn.execute(
        """
        CREATE TABLE file_history (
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
            undone_at             TEXT
        )
        """
    )
    conn.commit()
    conn.close()


def test_m1_database_is_upgraded(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    _create_m1_database(db_path)

    db = Database(db_path)

    columns = {
        row[1] for row in db.conn.execute("PRAGMA table_info(file_history)")
    }
    assert "should_review" in columns

    version = db.conn.execute("SELECT version FROM schema_version").fetchone()[0]
    assert version == SCHEMA_VERSION

    op_id = db.record_operation(
        FileOperation(
            filename="x.txt",
            original_path=str(tmp_path / "x.txt"),
            watch_path=str(tmp_path),
            timestamp=datetime.now(),
            status=OperationStatus.SUCCESS,
            should_review=True,
        )
    )
    stored = db.get_operation(op_id)
    assert stored is not None
    assert stored.should_review is True


def test_review_queries_and_resolution(tmp_path: Path) -> None:
    db = Database(tmp_path / "fresh.db")
    now = datetime.now()
    op_id = db.record_operation(
        FileOperation(
            filename="report.txt",
            original_path=str(tmp_path / "report.txt"),
            watch_path=str(tmp_path),
            timestamp=now,
            status=OperationStatus.SUCCESS,
            destination_path=str(tmp_path / "Review" / "report.txt"),
            category_path="Documents/Reports",
            confidence=0.55,
            should_review=True,
        )
    )

    assert db.count_review_items() == 1
    items = db.get_review_items()
    assert len(items) == 1
    assert items[0].category_path == "Documents/Reports"

    db.resolve_review(
        op_id,
        str(tmp_path / "Documents" / "Reports" / "report.txt"),
        "documents-reports",
        "Documents/Reports",
    )
    assert db.count_review_items() == 0
    resolved = db.get_operation(op_id)
    assert resolved is not None
    assert resolved.should_review is False
    assert resolved.category_path == "Documents/Reports"
