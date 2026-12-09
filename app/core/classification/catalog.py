"""
Category catalogue helpers shared by the filename and TF-IDF stages.

Only "assignable" leaf categories inside the content-oriented trees
(Books / Documents / Academic) are candidates for content-based
classification.  Media, code and archive categories are resolved by the
extension stage and are never guessed from document text.
"""
from __future__ import annotations

from app.database.models import Category

DOCUMENT_ROOTS: frozenset[str] = frozenset({"Books", "Documents", "Academic"})


def document_categories(categories: list[Category]) -> list[Category]:
    """Return enabled leaf categories that live under a document root."""
    child_ids = {cat.parent_id for cat in categories if cat.parent_id}
    candidates: list[Category] = []
    for cat in categories:
        if not cat.enabled:
            continue
        if cat.id in child_ids:          # has children → not assignable
            continue
        root = cat.destination.split("/", 1)[0]
        if root not in DOCUMENT_ROOTS:
            continue
        candidates.append(cat)
    return candidates


def category_destinations(categories: list[Category]) -> list[str]:
    """Sorted list of leaf destinations suitable for a Review-Queue dropdown."""
    destinations = {cat.destination for cat in document_categories(categories)}
    return sorted(destinations)
