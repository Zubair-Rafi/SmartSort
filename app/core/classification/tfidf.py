"""
Stage 4 — TF-IDF content classification (pure Python).

Implements the classic TF-IDF + cosine-similarity retrieval model without
scikit-learn or numpy:

    tf(t, d)  = 1 + log(count(t, d))          (sublinear term frequency)
    idf(t)    = log((1 + N) / (1 + df(t))) + 1 (smoothed inverse document freq)
    weight    = tf * idf, vectors L2-normalised
    score(q,d)= dot(q, d)  == cosine similarity

Each leaf document category is a "document" built from its description and
keywords.  The query is the filename plus extracted metadata/title and body
text.  Raw cosine similarity is converted to a bounded confidence by combining
absolute strength with dominance over the runner-up.
"""
from __future__ import annotations
import math
from collections import Counter
from pathlib import Path

from app.core.classification.base import BaseClassifier
from app.core.classification.catalog import document_categories
from app.core.classification.text_tokens import tokenize
from app.database.models import Category, ClassificationMethod, ClassificationResult

_ABS_SCALE = 0.15   # cosine at which absolute strength saturates (~0.63)


class TfidfClassifier(BaseClassifier):
    """Stage 4 classifier: TF-IDF similarity over document categories."""

    def __init__(self, categories: list[Category]) -> None:
        self._categories = document_categories(categories)
        self._idf: dict[str, float] = {}
        self._vectors: list[dict[str, float]] = []
        self._build()

    @property
    def stage_name(self) -> str:
        return "tfidf"

    @property
    def ready(self) -> bool:
        return bool(self._vectors)

    def classify(self, file_path: Path) -> ClassificationResult | None:
        # The filename alone gives a usable TF-IDF query (lightweight path).
        return self.classify_text(file_path.stem)

    def classify_text(self, text: str) -> ClassificationResult | None:
        if not self._vectors or not text:
            return None

        tokens = tokenize(text)
        if not tokens:
            return None

        query = self._normalise(self._vectorize(tokens))
        if not query:
            return None

        scores: list[tuple[float, Category]] = []
        for category, vector in zip(self._categories, self._vectors):
            if not vector:
                continue
            dot = sum(weight * vector.get(term, 0.0) for term, weight in query.items())
            if dot > 0:
                scores.append((dot, category))

        if not scores:
            return None

        scores.sort(key=lambda item: item[0], reverse=True)
        top_score, top_category = scores[0]
        second_score = scores[1][0] if len(scores) > 1 else 0.0

        return ClassificationResult(
            category_id=top_category.id,
            category_path=top_category.destination,
            confidence=_calibrate(top_score, second_score),
            method=ClassificationMethod.TFIDF,
            explanation=(
                f"Content resembles '{top_category.destination}' "
                f"(cosine {top_score:.3f})."
            ),
            alternatives=[
                (category.destination, round(score, 4))
                for score, category in scores[1:4]
            ],
        )

    # ── Model construction ────────────────────────────────────────────────────

    def _build(self) -> None:
        documents = [
            tokenize(f"{category.description} {' '.join(category.keywords)}")
            for category in self._categories
        ]
        if not documents:
            return

        document_frequency: Counter[str] = Counter()
        for tokens in documents:
            document_frequency.update(set(tokens))

        total = len(documents)
        self._idf = {
            term: math.log((1 + total) / (1 + freq)) + 1.0
            for term, freq in document_frequency.items()
        }

        self._vectors = [
            self._normalise(self._vectorize(tokens)) for tokens in documents
        ]

    def _vectorize(self, tokens: list[str]) -> dict[str, float]:
        counts = Counter(tokens)
        return {
            term: (1.0 + math.log(count)) * self._idf[term]
            for term, count in counts.items()
            if term in self._idf
        }

    @staticmethod
    def _normalise(vector: dict[str, float]) -> dict[str, float]:
        norm = math.sqrt(sum(weight * weight for weight in vector.values()))
        if norm == 0:
            return {}
        return {term: weight / norm for term, weight in vector.items()}


def _calibrate(top_score: float, second_score: float) -> float:
    if top_score <= 0:
        return 0.0
    dominance = (
        top_score / (top_score + second_score) if second_score > 0 else 1.0
    )
    absolute = 1.0 - math.exp(-top_score / _ABS_SCALE)
    return round(min(1.0, dominance * absolute), 4)
