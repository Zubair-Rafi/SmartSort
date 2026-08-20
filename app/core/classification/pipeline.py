"""
Stage 5 — Classification pipeline orchestrator.

Runs the cheapest stages first and stops as soon as a result is confident
enough to auto-apply:

    Stage 1  extension        (always; definitive for media/archives/code)
    Stage 2  filename keywords (no I/O)
    Stage 3  bounded extraction (PDF/DOCX/EPUB/TXT/MD/RST)
    Stage 4  TF-IDF content   (metadata title + extracted body)
    Stage 5  confidence routing (Auto-apply / Suggest / Review)

Every result passes through ConfidenceEvaluator, which sets ``should_review``
and, below the suggestion threshold, clears the category so the file is routed
to the Review folder with no guess attached.
"""
from __future__ import annotations
import copy
from collections import OrderedDict
from pathlib import Path
from typing import Any, Optional

from app.core.classification.confidence import ConfidenceEvaluator
from app.core.classification.file_type import FileTypeClassifier
from app.core.classification.filename_analysis import FilenameClassifier
from app.core.classification.tfidf import TfidfClassifier
from app.core.extraction.extractor import TextExtractor
from app.database.models import Category, ClassificationResult
from app.utils.logging_setup import get_logger

logger = get_logger(__name__)


class ClassificationPipeline:
    """Coordinates all classification stages for a single file."""

    def __init__(
        self,
        categories: list[Category],
        settings: Optional[Any] = None,
        extractor: Optional[TextExtractor] = None,
        cache_size: int = 512,
    ) -> None:
        self._settings = settings
        self._stage1 = FileTypeClassifier()
        self._filename = FilenameClassifier(categories)
        self._tfidf = TfidfClassifier(categories)
        self._extractor = extractor or TextExtractor(settings)
        self._confidence = ConfidenceEvaluator()
        self._cache_size = max(0, int(cache_size))
        self._cache: OrderedDict[
            tuple[str, int, int, float, float], ClassificationResult
        ] = OrderedDict()
        self._cache_hits = 0
        self._cache_misses = 0

    # ── Public API ────────────────────────────────────────────────────────────

    def refresh(self, categories: list[Category]) -> None:
        """Rebuild the content models after the category tree changes."""
        self._filename = FilenameClassifier(categories)
        self._tfidf = TfidfClassifier(categories)
        self._cache.clear()

    def clear_cache(self) -> None:
        """Drop cached classification results (e.g. after config changes)."""
        self._cache.clear()

    def cache_stats(self) -> dict[str, int]:
        """Return cache diagnostics for profiling and tests."""
        return {
            "size": len(self._cache),
            "hits": self._cache_hits,
            "misses": self._cache_misses,
        }

    def classify(self, file_path: Path) -> ClassificationResult:
        auto = float(self._setting("auto_confirm_threshold", 0.72))
        suggest = float(self._setting("suggest_threshold", 0.45))
        key = self._cache_key(file_path, auto, suggest)

        if key is not None:
            cached = self._cache.get(key)
            if cached is not None:
                self._cache_hits += 1
                self._cache.move_to_end(key)
                return copy.deepcopy(cached)
            self._cache_misses += 1

        result = self._classify_uncached(file_path, auto, suggest)

        if key is not None and self._cache_size > 0:
            self._cache[key] = copy.deepcopy(result)
            while len(self._cache) > self._cache_size:
                self._cache.popitem(last=False)

        return result

    # ── Internals ─────────────────────────────────────────────────────────────

    def _cache_key(
        self, file_path: Path, auto: float, suggest: float
    ) -> Optional[tuple[str, int, int, float, float]]:
        try:
            stat = file_path.stat()
        except OSError:
            return None
        try:
            name = str(file_path.resolve())
        except OSError:
            name = str(file_path.absolute())
        return (name, stat.st_size, stat.st_mtime_ns, auto, suggest)

    def _classify_uncached(
        self, file_path: Path, auto: float, suggest: float
    ) -> ClassificationResult:
        # Stage 1 — extension (definitive for non-document formats).
        stage1 = self._stage1.classify(file_path)
        if stage1.confidence >= auto:
            return self._confidence.evaluate(stage1)

        # Stage 2 — filename keywords (no disk reads).
        filename_result = self._filename.classify(file_path)
        if filename_result is not None and filename_result.confidence >= auto:
            return self._confidence.evaluate(filename_result)

        # Stages 3 + 4 — bounded extraction then TF-IDF.
        content_result = self._classify_content(file_path)

        candidates = [
            result
            for result in (filename_result, content_result)
            if result is not None
        ]
        if candidates:
            best = max(candidates, key=lambda result: result.confidence)
            if best.confidence >= suggest:
                return self._confidence.evaluate(best)

        # Nothing specific enough — fall back to the extension's top-level hint.
        return self._confidence.evaluate(stage1)

    # ── Content stage ─────────────────────────────────────────────────────────

    def _classify_content(self, file_path: Path) -> Optional[ClassificationResult]:
        if not self._extractor.supports(file_path):
            return None

        extraction = self._extractor.extract(file_path)
        if extraction is None or not extraction.text:
            return None

        parts = [file_path.stem]
        title = extraction.metadata.get("title", "")
        if title:
            parts.append(title)
        parts.append(extraction.text)
        return self._tfidf.classify_text(" ".join(parts))

    def _setting(self, key: str, default: Any) -> Any:
        if self._settings is not None:
            return self._settings.get(key, default)
        from app.utils.config import AppConfig

        return AppConfig.instance().get(key, default)
