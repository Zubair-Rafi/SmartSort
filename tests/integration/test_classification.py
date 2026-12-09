"""Integration tests for classification routing and the Review workflow."""
from __future__ import annotations
from datetime import datetime
from pathlib import Path

import pytest

from app.database.models import ClassificationMethod, OperationStatus, Rule
from app.services.category_loader import seed_categories
from app.services.organizer_service import OrganizerService
from tests.support import StubConfig


@pytest.fixture
def service(tmp_db):
    seed_categories(tmp_db)
    organizer = OrganizerService(tmp_db, config=StubConfig())
    yield organizer
    organizer.shutdown()


@pytest.fixture
def downloads(tmp_path: Path) -> Path:
    directory = tmp_path / "Downloads"
    directory.mkdir()
    return directory


def _latest(tmp_db):
    return tmp_db.get_recent_history(1)[0]


class TestAutoClassification:
    def test_filename_match_is_moved_automatically(
        self, service: OrganizerService, tmp_db, downloads: Path
    ) -> None:
        source = downloads / "invoice_october.txt"
        source.write_text("invoice total due", encoding="utf-8")

        assert service.organize_file(source, downloads) is True

        assert (downloads / "Documents" / "Invoices" / "invoice_october.txt").exists()
        op = _latest(tmp_db)
        assert op.status == OperationStatus.SUCCESS
        assert op.should_review is False
        assert op.category_path == "Documents/Invoices"


class TestReviewWorkflow:
    def test_ambiguous_file_routes_to_review(
        self, service: OrganizerService, tmp_db, downloads: Path
    ) -> None:
        source = downloads / "report.txt"
        source.write_text("", encoding="utf-8")

        assert service.organize_file(source, downloads) is True

        review_file = downloads / "Review" / "report.txt"
        assert review_file.exists()
        op = _latest(tmp_db)
        assert op.should_review is True
        assert op.category_path is not None       # a suggestion is recorded
        assert service.get_review_count() == 1

        items = service.get_review_items()
        assert len(items) == 1
        assert items[0].id == op.id

    def test_accepting_suggestion_moves_file(
        self, service: OrganizerService, tmp_db, downloads: Path
    ) -> None:
        source = downloads / "report.txt"
        source.write_text("", encoding="utf-8")
        service.organize_file(source, downloads)
        op = _latest(tmp_db)

        success, message = service.resolve_review(op.id, "Documents/Reports")

        assert success, message
        assert (downloads / "Documents" / "Reports" / "report.txt").exists()
        assert not (downloads / "Review" / "report.txt").exists()
        assert service.get_review_count() == 0

        resolved = tmp_db.get_operation(op.id)
        assert resolved is not None
        assert resolved.should_review is False
        assert resolved.category_path == "Documents/Reports"
        assert resolved.destination_path is not None
        assert "Documents" in resolved.destination_path

    def test_dismissing_review_keeps_file_in_review_folder(
        self, service: OrganizerService, tmp_db, downloads: Path
    ) -> None:
        source = downloads / "report2.txt"
        source.write_text("", encoding="utf-8")
        service.organize_file(source, downloads)
        op = _latest(tmp_db)

        success, message = service.dismiss_review(op.id)

        assert success, message
        assert service.get_review_count() == 0
        assert (downloads / "Review" / "report2.txt").exists()

    def test_traversal_destination_is_rejected(
        self, service: OrganizerService, tmp_db, downloads: Path
    ) -> None:
        source = downloads / "report.txt"
        source.write_text("", encoding="utf-8")
        service.organize_file(source, downloads)
        op = _latest(tmp_db)

        success, _ = service.resolve_review(op.id, "../escape")
        assert success is False
        assert (downloads / "Review" / "report.txt").exists()


class TestCategoryDestinations:
    def test_leaf_destinations_only(
        self, service: OrganizerService
    ) -> None:
        destinations = service.get_category_destinations()
        assert "Documents/Invoices" in destinations
        assert "Books/Fiction/Fantasy" in destinations
        # Parent categories are not assignable directly.
        assert "Documents" not in destinations
        assert "Books" not in destinations
        assert "Images" not in destinations


def _rule(
    conditions: list[dict],
    category_id: str,
    rule_id: str = "test-rule",
    priority: int = 100,
    enabled: bool = True,
) -> Rule:
    now = datetime.now()
    return Rule(
        id=rule_id,
        name=rule_id,
        priority=priority,
        conditions=conditions,
        action_category_id=category_id,
        enabled=enabled,
        created_at=now,
        updated_at=now,
    )


class TestCustomRules:
    def test_rule_overrides_classifier(
        self, service: OrganizerService, tmp_db, downloads: Path
    ) -> None:
        service.save_rule(_rule(
            [{"type": "filename_contains", "value": "scan"}],
            "documents-invoices",
        ))
        source = downloads / "scan_2024.txt"
        source.write_text("", encoding="utf-8")

        assert service.organize_file(source, downloads) is True

        moved = downloads / "Documents" / "Invoices" / "scan_2024.txt"
        assert moved.exists()
        op = _latest(tmp_db)
        assert op.classification_method == ClassificationMethod.RULE
        assert op.should_review is False
        assert "Rule" in op.explanation

    def test_disabled_rule_is_not_applied(
        self, service: OrganizerService, tmp_db, downloads: Path
    ) -> None:
        service.save_rule(_rule(
            [{"type": "filename_contains", "value": "report"}],
            "documents-invoices",
            enabled=False,
        ))
        source = downloads / "report.txt"
        source.write_text("", encoding="utf-8")

        service.organize_file(source, downloads)

        assert (downloads / "Review" / "report.txt").exists()
        op = _latest(tmp_db)
        assert op.classification_method != ClassificationMethod.RULE

    def test_classifier_condition_runs_after_pipeline(
        self, service: OrganizerService, tmp_db, downloads: Path
    ) -> None:
        service.save_rule(_rule(
            [{"type": "classifier_method", "value": "filename"}],
            "documents-invoices",
        ))
        source = downloads / "my_resume.txt"
        source.write_text("", encoding="utf-8")

        service.organize_file(source, downloads)

        assert (downloads / "Documents" / "Invoices" / "my_resume.txt").exists()
        op = _latest(tmp_db)
        assert op.classification_method == ClassificationMethod.RULE

    def test_enable_disable_and_delete(
        self, service: OrganizerService, downloads: Path
    ) -> None:
        rule = _rule(
            [{"type": "filename_contains", "value": "scan"}],
            "documents-invoices",
        )
        service.save_rule(rule)
        sample = downloads / "scan.txt"
        sample.write_text("", encoding="utf-8")

        assert service.classify_file(sample).method == ClassificationMethod.RULE

        service.set_rule_enabled(rule.id, False)
        assert service.classify_file(sample).method != ClassificationMethod.RULE

        service.set_rule_enabled(rule.id, True)
        assert service.classify_file(sample).method == ClassificationMethod.RULE

        service.delete_rule(rule.id)
        assert service.get_rules() == []
        assert service.classify_file(sample).method != ClassificationMethod.RULE

    def test_load_default_rules_is_idempotent(
        self, service: OrganizerService
    ) -> None:
        assert service.load_default_rules() > 0
        first = len(service.get_rules())
        assert first > 0

        service.load_default_rules()
        assert len(service.get_rules()) == first

    def test_create_filename_rule_from_correction(
        self, service: OrganizerService, downloads: Path
    ) -> None:
        success, message = service.create_filename_rule(
            "scan", "Documents/Invoices"
        )
        assert success, message

        sample = downloads / "scan_again.txt"
        sample.write_text("", encoding="utf-8")
        assert service.classify_file(sample).method == ClassificationMethod.RULE

    def test_create_rule_rejects_unknown_category(
        self, service: OrganizerService
    ) -> None:
        success, _ = service.create_filename_rule("scan", "Not/A/Real/Category")
        assert success is False

