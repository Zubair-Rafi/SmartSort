"""
Optional starter rules.

These are not seeded automatically; the Rules panel offers a "Load Defaults"
action so users can begin with a few useful, editable examples.
"""
from __future__ import annotations
from datetime import datetime

from app.database.models import Rule


def default_rules() -> list[Rule]:
    """Return a fresh list of built-in starter rules."""
    now = datetime.now()

    def rule(
        rule_id: str,
        name: str,
        priority: int,
        conditions: list[dict],
        category_id: str,
        description: str = "",
    ) -> Rule:
        return Rule(
            id=rule_id,
            name=name,
            priority=priority,
            conditions=conditions,
            action_category_id=category_id,
            description=description,
            enabled=True,
            created_at=now,
            updated_at=now,
        )

    return [
        rule(
            "builtin-invoice",
            "Invoices & receipts",
            100,
            [{
                "type": "filename_contains",
                "value": ["invoice", "receipt", "billing", "payment"],
            }],
            "documents-invoices",
            "Route financial documents by filename keyword.",
        ),
        rule(
            "builtin-resume",
            "Resumes & CVs",
            90,
            [{
                "type": "filename_contains",
                "value": ["resume", "curriculum vitae", "cover letter"],
            }],
            "documents-resumes",
            "Route job-application documents by filename keyword.",
        ),
        rule(
            "builtin-assignment",
            "Assignments & homework",
            80,
            [{
                "type": "filename_contains",
                "value": ["assignment", "homework"],
            }],
            "academic-assignments",
            "Route coursework submissions by filename keyword.",
        ),
        rule(
            "builtin-lecture",
            "Lecture notes",
            70,
            [{
                "type": "filename_regex",
                "value": r"^(lec|lecture)[\s_-]*\d+",
            }],
            "academic-lecture-notes",
            "Route files named like 'lec03 …' to lecture notes.",
        ),
    ]
