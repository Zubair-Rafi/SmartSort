"""Unit tests for Stage 2 filename keyword classification."""
from __future__ import annotations
from pathlib import Path

import pytest

from app.core.classification.filename_analysis import FilenameClassifier
from app.database.models import ClassificationMethod
from app.services.category_loader import seed_categories


@pytest.fixture
def categories(tmp_db):
    seed_categories(tmp_db)
    return tmp_db.get_all_categories()


@pytest.fixture
def classifier(categories) -> FilenameClassifier:
    return FilenameClassifier(categories)


class TestFilenameMatches:
    def test_invoice_is_auto_confident(
        self, classifier: FilenameClassifier, tmp_path: Path
    ) -> None:
        result = classifier.classify(tmp_path / "invoice_october.pdf")
        assert result is not None
        assert result.category_path == "Documents/Invoices"
        assert result.method == ClassificationMethod.FILENAME
        assert result.confidence >= 0.72

    def test_assignment_and_homework(
        self, classifier: FilenameClassifier, tmp_path: Path
    ) -> None:
        result = classifier.classify(tmp_path / "assignment_homework.docx")
        assert result is not None
        assert result.category_path == "Academic/Assignments"
        assert result.confidence >= 0.72

    def test_keyword_prefix_match(
        self, classifier: FilenameClassifier, tmp_path: Path
    ) -> None:
        result = classifier.classify(tmp_path / "lec03_scheduling.pdf")
        assert result is not None
        assert result.category_path == "Academic/Lecture Notes"
        # A prefix match is weaker than an exact keyword.
        assert result.confidence < 0.72

    def test_ambiguous_keyword_lowers_confidence(
        self, classifier: FilenameClassifier, tmp_path: Path
    ) -> None:
        result = classifier.classify(tmp_path / "report.pdf")
        assert result is not None
        assert result.confidence < 0.72
        assert result.alternatives


class TestNoMatch:
    @pytest.mark.parametrize("name", [
        "random_word.docx",
        "holiday_photo.jpg",
        "book.pdf",           # "book" only belongs to the parent category
        "x.txt",
    ])
    def test_returns_none(
        self, classifier: FilenameClassifier, tmp_path: Path, name: str
    ) -> None:
        assert classifier.classify(tmp_path / name) is None
