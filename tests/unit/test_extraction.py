"""Unit tests for the bounded content-extraction subsystem."""
from __future__ import annotations
from pathlib import Path

import pytest

from app.core.extraction.extractor import TextExtractor
from tests.support import StubConfig, make_docx, make_epub, make_pdf


@pytest.fixture
def extractor() -> TextExtractor:
    return TextExtractor(settings=StubConfig())


class TestTextExtraction:
    def test_plain_text(self, extractor: TextExtractor, tmp_path: Path) -> None:
        path = tmp_path / "notes.txt"
        path.write_text("Operating systems schedule processes.", encoding="utf-8")
        result = extractor.extract(path)
        assert result.ok
        assert "schedule processes" in result.text

    def test_markdown_is_supported(self, extractor: TextExtractor, tmp_path: Path) -> None:
        path = tmp_path / "readme.md"
        path.write_text("# Title\nSome content", encoding="utf-8")
        assert extractor.supports(path)
        assert "Some content" in extractor.extract(path).text


class TestDocxExtraction:
    def test_text_and_metadata(self, extractor: TextExtractor, tmp_path: Path) -> None:
        path = make_docx(
            tmp_path / "homework.docx",
            ["Homework problem set", "Due next week"],
            title="Operating Systems Homework",
            author="Student",
        )
        result = extractor.extract(path)
        assert result.ok
        assert "Homework problem set" in result.text
        assert result.metadata["title"] == "Operating Systems Homework"
        assert result.metadata["author"] == "Student"

    def test_invalid_docx_reports_error(
        self, extractor: TextExtractor, tmp_path: Path
    ) -> None:
        path = tmp_path / "broken.docx"
        path.write_bytes(b"not a zip")
        result = extractor.extract(path)
        assert not result.ok
        assert "DOCX" in (result.error or "")


class TestEpubExtraction:
    def test_spine_text_and_title(
        self, extractor: TextExtractor, tmp_path: Path
    ) -> None:
        path = make_epub(
            tmp_path / "book.epub",
            "The dragon guarded the enchanted realm.",
            title="Fantasy Tales",
        )
        result = extractor.extract(path)
        assert result.ok
        assert "enchanted realm" in result.text
        assert result.metadata["title"] == "Fantasy Tales"


class TestPdfExtraction:
    def test_pdf_text_is_recovered(
        self, extractor: TextExtractor, tmp_path: Path
    ) -> None:
        path = make_pdf(tmp_path / "scan.pdf", "Invoice total amount due")
        result = extractor.extract(path)
        assert result.ok, result.error
        assert "Invoice total amount due" in result.text


class TestLimits:
    def test_size_limit_rejects_file(
        self, extractor: TextExtractor, tmp_path: Path
    ) -> None:
        path = tmp_path / "big.txt"
        path.write_text("x" * 100, encoding="utf-8")
        extractor.limits.max_bytes = 10
        result = extractor.extract(path)
        assert not result.ok
        assert "too large" in (result.error or "").lower()

    def test_char_limit_truncates(
        self, extractor: TextExtractor, tmp_path: Path
    ) -> None:
        path = tmp_path / "long.txt"
        path.write_text("abcdefghij" * 10, encoding="utf-8")
        extractor.limits.max_chars = 20
        result = extractor.extract(path)
        assert len(result.text) <= 20
        assert result.truncated

    def test_unsupported_extension(
        self, extractor: TextExtractor, tmp_path: Path
    ) -> None:
        path = tmp_path / "image.png"
        path.write_bytes(b"\x89PNG")
        assert not extractor.supports(path)
        result = extractor.extract(path)
        assert not result.ok

    def test_missing_file(self, extractor: TextExtractor, tmp_path: Path) -> None:
        result = extractor.extract(tmp_path / "gone.txt")
        assert not result.ok
