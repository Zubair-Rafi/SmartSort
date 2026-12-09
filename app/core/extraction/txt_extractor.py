"""Plain-text extraction for .txt, .md and .rst files."""
from __future__ import annotations
from pathlib import Path

from app.core.extraction.base import ExtractionLimits, ExtractionResult


def extract(path: Path, limits: ExtractionLimits) -> ExtractionResult:
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as handle:
            text = handle.read(limits.max_chars + 1)
    except OSError as exc:
        return ExtractionResult(error=f"Cannot read text file: {exc}")

    truncated = len(text) > limits.max_chars
    return ExtractionResult(text=text[: limits.max_chars], truncated=truncated)
