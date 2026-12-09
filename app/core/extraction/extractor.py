"""
Bounded content extractor factory.

Dispatches to a format-specific extractor based on the file extension and
enforces the configured size / page / character / time limits.  The extractor
is deliberately dependency-light:

    .pdf   pypdf (optional) with a stdlib content-stream fallback
    .docx  stdlib zipfile + xml.etree
    .epub  stdlib zipfile + html.parser
    .txt   stdlib text reader
    .md    stdlib text reader
    .rst   stdlib text reader
"""
from __future__ import annotations
from pathlib import Path
from typing import Any, Optional

from app.core.extraction import (
    docx_extractor,
    epub_extractor,
    pdf_extractor,
    txt_extractor,
)
from app.core.extraction.base import ExtractionLimits, ExtractionResult

_SUPPORTED: dict[str, Any] = {
    ".pdf": pdf_extractor.extract,
    ".docx": docx_extractor.extract,
    ".epub": epub_extractor.extract,
    ".txt": txt_extractor.extract,
    ".text": txt_extractor.extract,
    ".md": txt_extractor.extract,
    ".markdown": txt_extractor.extract,
    ".rst": txt_extractor.extract,
}

SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(_SUPPORTED)


class TextExtractor:
    """Format-dispatching, limit-enforcing text extractor."""

    def __init__(self, settings: Optional[Any] = None) -> None:
        getter = settings.get if settings is not None else _default_getter()
        self._limits = ExtractionLimits.from_settings(getter)

    @property
    def limits(self) -> ExtractionLimits:
        return self._limits

    def supports(self, file_path: Path) -> bool:
        return file_path.suffix.lower() in _SUPPORTED

    def extract(self, file_path: Path) -> ExtractionResult:
        ext = file_path.suffix.lower()
        handler = _SUPPORTED.get(ext)
        if handler is None:
            return ExtractionResult(
                error=f"No text extractor for extension '{ext}'."
            )

        if not file_path.exists():
            return ExtractionResult(error=f"File does not exist: {file_path}")

        try:
            size = file_path.stat().st_size
        except OSError as exc:
            return ExtractionResult(error=f"Cannot stat file: {exc}")

        if size > self._limits.max_bytes:
            return ExtractionResult(
                error=(
                    f"File is too large to analyze "
                    f"({size / (1024 * 1024):.1f} MB > "
                    f"{self._limits.max_bytes / (1024 * 1024):.0f} MB)."
                )
            )

        try:
            result = handler(file_path, self._limits)
        except Exception as exc:  # defensive: parsers must never crash the app
            return ExtractionResult(error=f"Extraction failed: {exc}")

        if len(result.text) > self._limits.max_chars:
            result.text = result.text[: self._limits.max_chars]
            result.truncated = True
        return result


def _default_getter():
    from app.utils.config import AppConfig

    return AppConfig.instance().get
