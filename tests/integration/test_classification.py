"""Integration tests for classification routing and the Review workflow."""
from __future__ import annotations
from pathlib import Path

import pytest

from app.database.models import OperationStatus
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
