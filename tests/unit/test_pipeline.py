"""Unit tests for the Stage 5 classification pipeline."""
from __future__ import annotations
from pathlib import Path

import pytest

from app.core.classification.pipeline import ClassificationPipeline
from app.services.category_loader import seed_categories
from tests.support import StubConfig, make_docx, make_pdf


@pytest.fixture
def pipeline(tmp_db) -> ClassificationPipeline:
    seed_categories(tmp_db)
    return ClassificationPipeline(tmp_db.get_all_categories(), settings=StubConfig())


class TestExtensionStage:
    def test_media_is_auto_classified(
        self, pipeline: ClassificationPipeline, tmp_path: Path
    ) -> None:
        path = tmp_path / "holiday.jpg"
        path.write_bytes(b"\xff\xd8fake")
        result = pipeline.classify(path)
        assert result.category_path == "Images"
        assert result.confidence == 1.0
        assert result.should_review is False


class TestFilenameStage:
    def test_invoice_filename(
        self, pipeline: ClassificationPipeline, tmp_path: Path
    ) -> None:
        path = tmp_path / "invoice_october.txt"
        path.write_text("", encoding="utf-8")
        result = pipeline.classify(path)
        assert result.category_path == "Documents/Invoices"
        assert result.should_review is False

    def test_ambiguous_filename_is_flagged(
        self, pipeline: ClassificationPipeline, tmp_path: Path
    ) -> None:
        path = tmp_path / "report.txt"
        path.write_text("", encoding="utf-8")
        result = pipeline.classify(path)
        assert result.should_review is True
        assert result.category_path is not None
        assert result.confidence < 0.72


class TestContentStage:
    def test_pdf_content_is_used(
        self, pipeline: ClassificationPipeline, tmp_path: Path
    ) -> None:
        path = make_pdf(
            tmp_path / "scan_001.pdf",
            "Invoice total amount due payment receipt billing",
        )
        result = pipeline.classify(path)
        assert result.category_path == "Documents/Invoices"
        assert result.method.value in {"tfidf", "filename"}

    def test_docx_metadata_title_is_used(
        self, pipeline: ClassificationPipeline, tmp_path: Path
    ) -> None:
        path = make_docx(
            tmp_path / "scan.docx",
            ["The dragon flew over the enchanted realm."],
            title="Magic and the Wizard Quest",
        )
        result = pipeline.classify(path)
        assert result.category_path == "Books/Fiction/Fantasy"

    def test_no_content_falls_back_to_extension(
        self, pipeline: ClassificationPipeline, tmp_path: Path
    ) -> None:
        path = tmp_path / "random_thoughts.txt"
        path.write_text("nothing relevant at all here", encoding="utf-8")
        result = pipeline.classify(path)
        assert result.category_path == "Documents"
        assert result.should_review is True
        assert result.confidence == pytest.approx(0.5)


class TestEmptyCatalogue:
    def test_pipeline_works_without_categories(self, tmp_path: Path) -> None:
        pipeline = ClassificationPipeline([], settings=StubConfig())
        path = make_pdf(tmp_path / "scan.pdf", "invoice total due")
        result = pipeline.classify(path)
        assert result.category_path == "Documents"
        assert result.should_review is True


class TestClassificationCache:
    def test_repeat_classification_hits_cache(
        self, pipeline: ClassificationPipeline, tmp_path: Path, monkeypatch
    ) -> None:
        path = tmp_path / "photo.jpg"
        path.write_bytes(b"\xff\xd8fake")

        calls = {"count": 0}
        original = pipeline._stage1.classify

        def counted(file_path):
            calls["count"] += 1
            return original(file_path)

        monkeypatch.setattr(pipeline._stage1, "classify", counted)

        first = pipeline.classify(path)
        second = pipeline.classify(path)

        assert calls["count"] == 1
        assert second.category_path == first.category_path
        assert pipeline.cache_stats() == {"size": 1, "hits": 1, "misses": 1}

    def test_modified_file_misses_cache(
        self, pipeline: ClassificationPipeline, tmp_path: Path, monkeypatch
    ) -> None:
        path = tmp_path / "photo.jpg"
        path.write_bytes(b"\xff\xd8fake")

        calls = {"count": 0}
        original = pipeline._stage1.classify

        def counted(file_path):
            calls["count"] += 1
            return original(file_path)

        monkeypatch.setattr(pipeline._stage1, "classify", counted)

        pipeline.classify(path)
        path.write_bytes(b"\xff\xd8different")
        pipeline.classify(path)

        assert calls["count"] == 2
        assert pipeline.cache_stats()["misses"] == 2

    def test_refresh_invalidates_cache(
        self, pipeline: ClassificationPipeline, tmp_path: Path, monkeypatch
    ) -> None:
        path = tmp_path / "photo.jpg"
        path.write_bytes(b"\xff\xd8fake")

        calls = {"count": 0}
        original = pipeline._stage1.classify

        def counted(file_path):
            calls["count"] += 1
            return original(file_path)

        monkeypatch.setattr(pipeline._stage1, "classify", counted)

        pipeline.classify(path)
        pipeline.refresh([])
        pipeline.classify(path)

        assert calls["count"] == 2

    def test_cached_results_are_isolated(
        self, pipeline: ClassificationPipeline, tmp_path: Path
    ) -> None:
        path = tmp_path / "photo.jpg"
        path.write_bytes(b"\xff\xd8fake")

        first = pipeline.classify(path)
        first.alternatives.append(None)  # type: ignore[arg-type]
        second = pipeline.classify(path)

        assert first is not second
        assert second.alternatives == []

    def test_cache_is_bounded(self, tmp_db, tmp_path: Path) -> None:
        seed_categories(tmp_db)
        pipeline = ClassificationPipeline(
            tmp_db.get_all_categories(), settings=StubConfig(), cache_size=1,
        )
        for name in ("one.jpg", "two.jpg"):
            path = tmp_path / name
            path.write_bytes(b"\xff\xd8fake")
            pipeline.classify(path)

        assert pipeline.cache_stats()["size"] == 1
