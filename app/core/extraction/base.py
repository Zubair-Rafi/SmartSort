"""Shared types for the bounded content-extraction subsystem."""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class ExtractionLimits:
    """
    Hard bounds applied to every extraction operation.

    These protect the application from:
      - huge files that would exhaust memory,
      - documents with thousands of pages,
      - runaway parsers (time budget),
      - unbounded text being fed into the similarity model.
    """
    max_bytes: int = 50 * 1024 * 1024
    max_pages: int = 10
    max_chars: int = 5000
    max_seconds: float = 10.0

    @classmethod
    def from_settings(cls, getter) -> "ExtractionLimits":
        max_mb = float(getter("max_file_size_mb", 50))
        return cls(
            max_bytes=int(max_mb * 1024 * 1024),
            max_pages=int(getter("max_pages_to_analyze", 10)),
            max_chars=int(getter("max_chars_to_extract", 5000)),
            max_seconds=float(getter("max_extraction_seconds", 10.0)),
        )


@dataclass
class ExtractionResult:
    """Text and metadata produced by an extractor."""
    text: str = ""
    metadata: dict[str, str] = field(default_factory=dict)
    error: Optional[str] = None
    truncated: bool = False

    @property
    def ok(self) -> bool:
        return self.error is None

    @property
    def title(self) -> str:
        return self.metadata.get("title", "")


def clean_text(value: Any) -> str:
    """Collapse whitespace and strip control characters from extracted text."""
    if not value:
        return ""
    text = str(value)
    return " ".join(text.split())
