"""
User-defined rules engine.

A rule is an ordered list of conditions (AND semantics) plus a target
category.  Rules are evaluated by descending priority before the automatic
classification pipeline runs; the first matching rule overrides the pipeline
result.  Rules may also reference the pipeline result, in which case they are
evaluated a second time after classification.

Supported condition types (each ``{"type": ..., "value": ...}``):

    extension           file extension (``"pdf"`` or ``".pdf"``)
    filename_contains   case-insensitive substring of the file name
    filename_regex      regular expression searched in the file name
    size_min / size_max file size in bytes (inclusive bounds)
    content_contains    case-insensitive substring of extracted document text
    classifier_category pipeline category id or destination path
    classifier_method   pipeline method (``extension``/``filename``/…)
"""
from __future__ import annotations
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from app.core.extraction.extractor import TextExtractor
from app.database.models import Category, ClassificationResult, Rule
from app.utils.logging_setup import get_logger

logger = get_logger(__name__)

CLASSIFIER_CONDITIONS = frozenset({"classifier_category", "classifier_method"})


@dataclass
class RuleContext:
    """Facts about one file that rule conditions are evaluated against."""
    file_path: Path
    size: int = 0
    pipeline_result: Optional[ClassificationResult] = None
    text: Optional[str] = None


@dataclass
class RuleMatch:
    """The winning rule and the category it assigns."""
    rule: Rule
    category: Category
    explanation: str


class RuleEngine:
    """Priority-ordered evaluation of user rules."""

    def __init__(
        self,
        rules: list[Rule],
        categories: list[Category],
        settings: Optional[Any] = None,
        extractor: Optional[TextExtractor] = None,
    ) -> None:
        self._settings = settings
        self._extractor = extractor or TextExtractor(settings)
        self.refresh(rules, categories)

    def refresh(
        self, rules: list[Rule], categories: list[Category]
    ) -> None:
        self._categories = {cat.id: cat for cat in categories if cat.enabled}
        valid: list[Rule] = []
        for rule in rules:
            if not rule.enabled:
                continue
            if not rule.conditions:
                logger.warning(
                    "Rule '%s' has no conditions and is ignored.", rule.name
                )
                continue
            if rule.action_category_id not in self._categories:
                logger.warning(
                    "Rule '%s' targets unknown or disabled category '%s' — ignored.",
                    rule.name, rule.action_category_id,
                )
                continue
            valid.append(rule)
        self._rules = sorted(
            valid, key=lambda r: (-r.priority, r.name.lower())
        )
        logger.debug("RuleEngine loaded %d active rule(s).", len(self._rules))

    # ── Evaluation ────────────────────────────────────────────────────────────

    def evaluate(self, context: RuleContext) -> Optional[RuleMatch]:
        """Return the highest-priority matching rule, if any."""
        matches = [rule for rule in self._rules if self._matches(rule, context)]
        if not matches:
            return None

        chosen = matches[0]
        if len(matches) > 1:
            logger.info(
                "Rule conflict for '%s': applying '%s' (priority %d); "
                "also matched: %s",
                context.file_path.name, chosen.name, chosen.priority,
                ", ".join(f"'{r.name}'" for r in matches[1:]),
            )

        category = self._categories[chosen.action_category_id]
        return RuleMatch(chosen, category, self._explain(chosen))

    @staticmethod
    def rule_needs_classifier(rule: Rule) -> bool:
        return any(
            str(cond.get("type", "")).lower() in CLASSIFIER_CONDITIONS
            for cond in rule.conditions
        )

    # ── Matching ──────────────────────────────────────────────────────────────

    def _matches(self, rule: Rule, context: RuleContext) -> bool:
        return all(
            self._condition_matches(cond, context)
            for cond in rule.conditions
        )

    def _condition_matches(
        self, cond: dict, context: RuleContext
    ) -> bool:
        ctype = str(cond.get("type", "")).lower()
        value = cond.get("value")

        try:
            if ctype == "extension":
                actual = context.file_path.suffix.lower().lstrip(".")
                return any(
                    actual == str(v).lower().lstrip(".")
                    for v in _as_list(value)
                )

            if ctype == "filename_contains":
                name = context.file_path.name.lower()
                return any(
                    str(v).lower() in name for v in _as_list(value)
                )

            if ctype == "filename_regex":
                return (
                    re.search(str(value), context.file_path.name, re.IGNORECASE)
                    is not None
                )

            if ctype == "size_min":
                return context.size >= int(value)

            if ctype == "size_max":
                return context.size <= int(value)

            if ctype == "content_contains":
                text = self._extract_text(context)
                if text is None:
                    return False
                lowered = text.lower()
                return any(
                    str(v).lower() in lowered for v in _as_list(value)
                )

            if ctype == "classifier_category":
                result = context.pipeline_result
                if result is None:
                    return False
                wanted = {str(v).lower() for v in _as_list(value)}
                return (
                    str(result.category_id or "").lower() in wanted
                    or str(result.category_path or "").lower() in wanted
                )

            if ctype == "classifier_method":
                result = context.pipeline_result
                if result is None:
                    return False
                wanted = {str(v).lower() for v in _as_list(value)}
                return result.method.value.lower() in wanted
        except (TypeError, ValueError, re.error):
            logger.warning("Invalid rule condition: %r", cond)
            return False

        logger.debug("Unknown rule condition type '%s' — skipping.", ctype)
        return False

    def _extract_text(self, context: RuleContext) -> Optional[str]:
        if context.text is not None:
            return context.text or None
        if not self._extractor.supports(context.file_path):
            context.text = ""
            return None
        extraction = self._extractor.extract(context.file_path)
        context.text = extraction.text if extraction else ""
        return context.text or None

    @staticmethod
    def _explain(rule: Rule) -> str:
        parts = [_describe(cond) for cond in rule.conditions]
        return f"Rule '{rule.name}' matched ({'; '.join(parts)})"


def _as_list(value: Any) -> list:
    if isinstance(value, (list, tuple, set)):
        return list(value)
    if value is None:
        return []
    return [value]


def _describe(cond: dict) -> str:
    ctype = str(cond.get("type", "?"))
    value = cond.get("value")
    if isinstance(value, (list, tuple)):
        value = ", ".join(str(v) for v in value)
    labels = {
        "extension": "extension",
        "filename_contains": "filename contains",
        "filename_regex": "filename matches",
        "size_min": "size ≥",
        "size_max": "size ≤",
        "content_contains": "content contains",
        "classifier_category": "classifier category",
        "classifier_method": "classifier method",
    }
    return f"{labels.get(ctype, ctype)} {value}"
