"""Tokenisation helpers shared by the filename and TF-IDF classifiers."""
from __future__ import annotations
import re

_WORD_RE = re.compile(r"[a-z][a-z0-9]+")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")

_STOPWORDS: frozenset[str] = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in",
    "into", "is", "it", "its", "of", "on", "or", "that", "the", "this",
    "to", "was", "were", "will", "with", "file", "files", "document",
    "documents", "copy", "final", "version", "new", "untitled",
})

_PLURAL_EXCEPTIONS = ("ss", "us", "is", "ics", "ous", "as")


def normalize_phrase(text: str) -> str:
    """Lowercase, strip punctuation and collapse whitespace."""
    return _NON_ALNUM_RE.sub(" ", text.lower()).strip()


def tokenize(text: str) -> list[str]:
    """Return normalised, lightly singularised word tokens."""
    tokens: list[str] = []
    for raw in _WORD_RE.findall(text.lower()):
        if len(raw) < 2 or raw in _STOPWORDS:
            continue
        tokens.append(_singularize(raw))
    return tokens


def _singularize(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith(("sses", "shes", "ches", "xes", "zes")):
        return word[:-2]
    if (
        len(word) > 3
        and word.endswith("s")
        and not word.endswith(_PLURAL_EXCEPTIONS)
    ):
        return word[:-1]
    return word
