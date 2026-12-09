"""Unit tests for the user-defined rule engine."""
from __future__ import annotations
from datetime import datetime
from pathlib import Path

import pytest

from app.core.rules.built_in_rules import default_rules
from app.core.rules.rule_engine import RuleContext, RuleEngine
from app.database.models import Category, ClassificationMethod, ClassificationResult, Rule
from app.services.category_loader import seed_categories
from tests.support import StubConfig


def _category(cat_id: str, destination: str) -> Category:
    return Category(
        id=cat_id,
        name=destination.rsplit("/", 1)[-1],
        parent_id=None,
        description="",
        keywords=[],
        extensions=[],
        destination=destination,
    )


def _rule(
    rule_id: str,
    conditions: list[dict],
    category_id: str,
    priority: int = 0,
    enabled: bool = True,
) -> Rule:
    now = datetime.now()
    return Rule(
        id=rule_id,
        name=rule_id,
        priority=priority,
        conditions=conditions,
        action_category_id=category_id,
        enabled=enabled,
        created_at=now,
        updated_at=now,
    )


@pytest.fixture
def categories() -> list[Category]:
    return [
        _category("invoices", "Documents/Invoices"),
        _category("reports", "Documents/Reports"),
        _category("lectures", "Academic/Lecture Notes"),
    ]


@pytest.fixture
def engine(categories):
    def _make(rules: list[Rule]) -> RuleEngine:
        return RuleEngine(rules, categories, settings=StubConfig())
    return _make


def _ctx(path: Path, size: int = 0, **kwargs) -> RuleContext:
    return RuleContext(file_path=path, size=size, **kwargs)


class TestConditions:
    def test_extension_matches_case_insensitively(self, engine, tmp_path):
        rule = _rule("r", [{"type": "extension", "value": ".PDF"}], "invoices")
        eng = engine([rule])
        assert eng.evaluate(_ctx(tmp_path / "a.pdf")) is not None
        assert eng.evaluate(_ctx(tmp_path / "a.txt")) is None

    def test_filename_contains_accepts_list(self, engine, tmp_path):
        rule = _rule(
            "r",
            [{"type": "filename_contains", "value": ["invoice", "Receipt"]}],
            "invoices",
        )
        eng = engine([rule])
        assert eng.evaluate(_ctx(tmp_path / "My-RECEIPT-2024.pdf")) is not None
        assert eng.evaluate(_ctx(tmp_path / "notes.pdf")) is None

    def test_filename_regex(self, engine, tmp_path):
        rule = _rule(
            "r",
            [{"type": "filename_regex", "value": r"^(lec|lecture)[\s_-]*\d+"}],
            "lectures",
        )
        eng = engine([rule])
        assert eng.evaluate(_ctx(tmp_path / "lec03_os.txt")) is not None
        assert eng.evaluate(_ctx(tmp_path / "mylec03.txt")) is None

    def test_size_bounds_are_inclusive(self, engine, tmp_path):
        rule = _rule(
            "r",
            [
                {"type": "size_min", "value": 100},
                {"type": "size_max", "value": 200},
            ],
            "invoices",
        )
        eng = engine([rule])
        assert eng.evaluate(_ctx(tmp_path / "a.bin", size=100)) is not None
        assert eng.evaluate(_ctx(tmp_path / "a.bin", size=200)) is not None
        assert eng.evaluate(_ctx(tmp_path / "a.bin", size=99)) is None

    def test_content_contains_reads_text(self, engine, tmp_path):
        sample = tmp_path / "scan.txt"
        sample.write_text("Invoice total due: 42.00", encoding="utf-8")
        rule = _rule(
            "r",
            [{"type": "content_contains", "value": "total due"}],
            "invoices",
        )
        eng = engine([rule])
        assert eng.evaluate(_ctx(sample, size=sample.stat().st_size)) is not None

    def test_all_conditions_must_match(self, engine, tmp_path):
        rule = _rule(
            "r",
            [
                {"type": "extension", "value": "pdf"},
                {"type": "filename_contains", "value": "invoice"},
            ],
            "invoices",
        )
        eng = engine([rule])
        assert eng.evaluate(_ctx(tmp_path / "invoice.pdf")) is not None
        assert eng.evaluate(_ctx(tmp_path / "invoice.txt")) is None


class TestPriorityAndValidity:
    def test_higher_priority_wins(self, engine, tmp_path):
        low = _rule(
            "low", [{"type": "extension", "value": "txt"}], "reports", priority=1
        )
        high = _rule(
            "high", [{"type": "filename_contains", "value": "invoice"}],
            "invoices", priority=10,
        )
        eng = engine([low, high])
        match = eng.evaluate(_ctx(tmp_path / "invoice.txt"))
        assert match is not None
        assert match.rule.id == "high"
        assert match.category.destination == "Documents/Invoices"

    def test_disabled_rule_is_ignored(self, engine, tmp_path):
        rule = _rule(
            "r", [{"type": "extension", "value": "txt"}], "reports",
            enabled=False,
        )
        assert engine([rule]).evaluate(_ctx(tmp_path / "a.txt")) is None

    def test_rule_without_conditions_is_ignored(self, engine, tmp_path):
        rule = _rule("r", [], "reports")
        assert engine([rule]).evaluate(_ctx(tmp_path / "a.txt")) is None

    def test_unknown_target_category_is_ignored(self, engine, tmp_path):
        rule = _rule(
            "r", [{"type": "extension", "value": "txt"}], "does-not-exist"
        )
        assert engine([rule]).evaluate(_ctx(tmp_path / "a.txt")) is None


class TestClassifierConditions:
    def test_requires_pipeline_result(self, engine, tmp_path):
        rule = _rule(
            "r",
            [{"type": "classifier_method", "value": "extension"}],
            "invoices",
        )
        eng = engine([rule])
        assert eng.evaluate(_ctx(tmp_path / "a.txt")) is None

        result = ClassificationResult(
            category_id="reports",
            category_path="Documents/Reports",
            confidence=0.9,
            method=ClassificationMethod.EXTENSION,
            explanation="",
        )
        match = eng.evaluate(_ctx(tmp_path / "a.txt", pipeline_result=result))
        assert match is not None
        assert match.category.destination == "Documents/Invoices"

    def test_category_condition_matches_destination(self, engine, tmp_path):
        rule = _rule(
            "r",
            [{"type": "classifier_category", "value": "Documents/Reports"}],
            "invoices",
        )
        result = ClassificationResult(
            category_id="reports",
            category_path="Documents/Reports",
            confidence=0.9,
            method=ClassificationMethod.TFIDF,
            explanation="",
        )
        eng = engine([rule])
        assert eng.evaluate(_ctx(tmp_path / "a.txt", pipeline_result=result)) is not None


class TestBuiltInRules:
    def test_default_rules_are_unique(self):
        rules = default_rules()
        assert rules
        assert len({rule.id for rule in rules}) == len(rules)
        for rule in rules:
            assert rule.conditions
            assert rule.enabled

    def test_default_rules_target_seeded_categories(self, tmp_db):
        seed_categories(tmp_db)
        category_ids = {cat.id for cat in tmp_db.get_all_categories()}
        for rule in default_rules():
            assert rule.action_category_id in category_ids
