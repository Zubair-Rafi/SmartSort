"""Bounded text extraction for classification (Milestone 3)."""
from app.core.extraction.base import ExtractionLimits, ExtractionResult
from app.core.extraction.extractor import (
    SUPPORTED_EXTENSIONS,
    TextExtractor,
)

__all__ = [
    "ExtractionLimits",
    "ExtractionResult",
    "SUPPORTED_EXTENSIONS",
    "TextExtractor",
]
