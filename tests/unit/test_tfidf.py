"""Unit tests for Stage 4 pure-Python TF-IDF classification."""
from __future__ import annotations
from pathlib import Path

import pytest

from app.core.classification.tfidf import TfidfClassifier
from app.database.models import ClassificationMethod
from app.services.category_loader import seed_categories


@pytest.fixture
def classifier(tmp_db) -> TfidfClassifier:
    seed_categories(tmp_db)
    return TfidfClassifier(tmp_db.get_all_categories())


class TestContentMatching:
    def test_invoice_content(self, classifier: TfidfClassifier) -> None:
        result = classifier.classify_text(
            "Invoice total amount due payment receipt billing tax purchase order"
        )
        assert result is not None
        assert result.category_path == "Documents/Invoices"
        assert result.method == ClassificationMethod.TFIDF
        assert result.confidence >= 0.45

    def test_fantasy_content(self, classifier: TfidfClassifier) -> None:
        result = classifier.classify_text(
            "The dragon wizard cast magic on an epic quest through the "
            "enchanted realm of sorcery and elves."
        )
        assert result is not None
        assert result.category_path == "Books/Fiction/Fantasy"

    def test_self_help_content(self, classifier: TfidfClassifier) -> None:
        result = classifier.classify_text(
            "Build better habits, productivity and motivation through "
            "personal development, mindset and discipline."
        )
        assert result is not None
        assert result.category_path == "Books/Non-Fiction/Self-Help"


class TestEdgeCases:
    def test_ready(self, classifier: TfidfClassifier) -> None:
        assert classifier.ready

    def test_empty_text_returns_none(self, classifier: TfidfClassifier) -> None:
        assert classifier.classify_text("") is None

    def test_media_terms_do_not_match_document_categories(
        self, classifier: TfidfClassifier
    ) -> None:
        # Media categories are intentionally excluded from the content model.
        assert classifier.classify_text("music album track sound recording") is None

    def test_classify_from_filename(
        self, classifier: TfidfClassifier, tmp_path: Path
    ) -> None:
        result = classifier.classify(tmp_path / "habits_productivity.pdf")
        assert result is not None
        assert result.category_path == "Books/Non-Fiction/Self-Help"
