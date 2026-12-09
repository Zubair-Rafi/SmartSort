"""Milestone 5 database statistics and category-refresh tests."""
from __future__ import annotations
from datetime import datetime
from pathlib import Path

from app.database.db import Database
from app.database.models import (
    Category, ClassificationMethod, FileOperation, OperationStatus, Rule,
)
from app.services.organizer_service import OrganizerService


def _record(
    db: Database,
    filename: str,
    category_path: str | None,
    status: OperationStatus = OperationStatus.SUCCESS,
) -> int:
    now = datetime.now()
    return db.record_operation(FileOperation(
        filename=filename,
        original_path=f"/downloads/{filename}",
        watch_path="/downloads",
        timestamp=now,
        status=status,
        category_path=category_path,
    ))


class TestCategoryCounts:
    def test_groups_only_successful_moves(self, tmp_db: Database) -> None:
        _record(tmp_db, "a.pdf", "Documents/Invoices")
        _record(tmp_db, "b.pdf", "Documents/Invoices")
        _record(tmp_db, "c.pdf", "Academic/Assignments")
        _record(tmp_db, "d.pdf", "Documents/Invoices", OperationStatus.FAILED)
        _record(tmp_db, "e.pdf", None)

        assert tmp_db.get_category_counts() == [
            ("Documents/Invoices", 2),
            ("Academic/Assignments", 1),
        ]

    def test_respects_limit_and_orders_by_count(self, tmp_db: Database) -> None:
        _record(tmp_db, "a.pdf", "Books/Fiction")
        _record(tmp_db, "b.pdf", "Books/Fiction")
        _record(tmp_db, "c.pdf", "Books/Fiction")
        _record(tmp_db, "d.pdf", "Academic/Assignments")
        _record(tmp_db, "e.pdf", "Documents/Invoices")

        assert tmp_db.get_category_counts(limit=2) == [
            ("Books/Fiction", 3),
            ("Academic/Assignments", 1),
        ]

    def test_empty_history_returns_empty(self, tmp_db: Database) -> None:
        assert tmp_db.get_category_counts() == []

    def test_service_delegates_to_database(
        self, tmp_db: Database, tmp_service: OrganizerService
    ) -> None:
        _record(tmp_db, "a.pdf", "Documents/Invoices")
        assert tmp_service.get_category_counts(5) == [
            ("Documents/Invoices", 1)
        ]


class TestRefreshCategories:
    def test_refresh_reloads_rules_for_new_category(
        self,
        tmp_db: Database,
        tmp_service: OrganizerService,
        tmp_downloads: Path,
    ) -> None:
        now = datetime.now()
        tmp_db.upsert_category(Category(
            id="documents-special",
            name="Special",
            parent_id=None,
            description="",
            keywords=[],
            extensions=[".special"],
            destination="Documents/Special",
        ))
        tmp_db.upsert_rule(Rule(
            id="refresh-rule",
            name="refresh-rule",
            priority=100,
            conditions=[{"type": "extension", "value": ".special"}],
            action_category_id="documents-special",
            created_at=now,
            updated_at=now,
        ))

        sample = tmp_downloads / "thing.special"
        sample.write_text("", encoding="utf-8")

        before = tmp_service.classify_file(sample)
        assert before.method != ClassificationMethod.RULE

        tmp_service.refresh_categories()
        after = tmp_service.classify_file(sample)
        assert after.method == ClassificationMethod.RULE
        assert after.category_path == "Documents/Special"
