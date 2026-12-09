"""
Stage 2 — Filename keyword analysis.

Matches the filename against the keyword lists of the leaf document
categories.  This is cheap (no file I/O) and catches many real-world files
whose names are descriptive, e.g. ``invoice_october.pdf`` or
``lec03_operating_systems.pdf``.

Confidence is deliberately reduced when several categories match the same
filename (ambiguity), so such files are routed to the Review Queue instead of
being moved on a guess.
"""
from __future__ import annotations
import math
from pathlib import Path

from app.core.classification.base import BaseClassifier
from app.core.classification.catalog import document_categories
from app.core.classification.text_tokens import tokenize
from app.database.models import Category, ClassificationMethod, ClassificationResult


class FilenameClassifier(BaseClassifier):
    """Stage 2 classifier: keyword matching on the filename stem."""

    def __init__(self, categories: list[Category]) -> None:
        self._categories = document_categories(categories)

    @property
    def stage_name(self) -> str:
        return "filename"

    def classify(self, file_path: Path) -> ClassificationResult | None:
        if not self._categories:
            return None

        tokens = set(tokenize(file_path.stem))
        if not tokens:
            return None

        scored: list[tuple[float, Category, list[str]]] = []
        for category in self._categories:
            total = 0.0
            matched: list[str] = []
            for keyword in category.keywords:
                weight = _keyword_weight(keyword, tokens)
                if weight > 0:
                    total += weight
                    matched.append(keyword)
            if total > 0:
                scored.append((total, category, matched))

        if not scored:
            return None

        # Prefer a higher score, then the more specific (deeper) category.
        scored.sort(
            key=lambda item: (-item[0], -item[1].destination.count("/"))
        )
        best_score, best_category, best_keywords = scored[0]
        second_score = scored[1][0] if len(scored) > 1 else 0.0

        confidence = _confidence(best_score, second_score)
        alternatives = [
            (category.destination, round(min(1.0, score), 3))
            for score, category, _ in scored[1:4]
        ]
        return ClassificationResult(
            category_id=best_category.id,
            category_path=best_category.destination,
            confidence=confidence,
            method=ClassificationMethod.FILENAME,
            explanation=(
                f"Filename keywords match '{best_category.destination}': "
                f"{', '.join(best_keywords[:6])}."
            ),
            alternatives=alternatives,
        )


def _keyword_weight(keyword: str, filename_tokens: set[str]) -> float:
    """Return a match weight (0.0–1.0) for one category keyword."""
    keyword_tokens = tokenize(keyword)
    if not keyword_tokens:
        return 0.0

    if len(keyword_tokens) == 1:
        token = keyword_tokens[0]
        if token in filename_tokens:
            return 1.0
        if len(token) >= 3 and any(
            candidate.startswith(token) for candidate in filename_tokens
        ):
            return 0.8
        return 0.0

    # Multi-word keyword: every component must be present.
    if all(token in filename_tokens for token in keyword_tokens):
        return 1.0
    return 0.0


def _confidence(best_score: float, second_score: float) -> float:
    if best_score <= 0:
        return 0.0
    base = 1.0 - math.exp(-1.5 * best_score)
    dominance = (
        best_score / (best_score + second_score) if second_score > 0 else 1.0
    )
    return round(min(1.0, base * (0.5 + 0.5 * dominance)), 4)
