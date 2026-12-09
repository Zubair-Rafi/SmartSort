"""
Rules panel — create, edit, prioritise and toggle custom rules.

Each rule is an AND-combination of conditions plus a destination category.
Rules run before the classifier; the highest-priority match wins and can
override the automatic result.
"""
from __future__ import annotations
import re
from datetime import datetime
from typing import Optional
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton,
    QSizePolicy, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout,
    QWidget,
)

from app.database.db import Database
from app.database.models import Category, Rule
from app.services.organizer_service import OrganizerService

_COLUMNS = ["On", "Priority", "Name", "Conditions", "Destination"]
_COL_ON = 0
_COL_PRIORITY = 1
_COL_NAME = 2
_COL_CONDITIONS = 3
_COL_DESTINATION = 4

_CONDITION_TYPES: list[tuple[str, str]] = [
    ("File extension", "extension"),
    ("Filename contains", "filename_contains"),
    ("Filename regex", "filename_regex"),
    ("Minimum size (bytes)", "size_min"),
    ("Maximum size (bytes)", "size_max"),
    ("Content contains", "content_contains"),
    ("Classifier category", "classifier_category"),
    ("Classifier method", "classifier_method"),
]

_TYPE_LABELS = {ctype: label for label, ctype in _CONDITION_TYPES}


class RuleDialog(QDialog):
    """Create or edit a single rule."""

    def __init__(
        self,
        categories: list[Category],
        rule: Optional[Rule] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._categories = categories
        self._existing = rule
        self._rule: Optional[Rule] = None

        self.setWindowTitle("Edit Rule" if rule else "New Rule")
        self.setMinimumWidth(560)
        self._build_ui()
        if rule is not None:
            self._populate(rule)

    # ── Layout ────────────────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        form = QFormLayout()
        form.setSpacing(8)

        self._name_edit = QLineEdit()
        self._name_edit.setPlaceholderText("e.g. Invoices from my bank")
        form.addRow("Name", self._name_edit)

        self._desc_edit = QLineEdit()
        self._desc_edit.setPlaceholderText("Optional description")
        form.addRow("Description", self._desc_edit)

        self._priority_spin = QSpinBox()
        self._priority_spin.setRange(0, 10000)
        self._priority_spin.setValue(100)
        self._priority_spin.setToolTip("Higher priority rules are evaluated first.")
        form.addRow("Priority", self._priority_spin)

        self._enabled_box = QCheckBox("Enabled")
        self._enabled_box.setChecked(True)
        form.addRow("", self._enabled_box)

        self._category_combo = QComboBox()
        for cat in sorted(categories, key=lambda c: c.destination):
            self._category_combo.addItem(
                f"{cat.destination}  ({cat.name})", cat.id
            )
        form.addRow("Move to", self._category_combo)

        root.addLayout(form)

        cond_header = QLabel("Conditions (all must match)")
        cond_header.setObjectName("section_header")
        root.addWidget(cond_header)

        self._condition_table = QTableWidget()
        self._condition_table.setColumnCount(2)
        self._condition_table.setHorizontalHeaderLabels(["Condition", "Value"])
        header = self._condition_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self._condition_table.verticalHeader().setVisible(False)
        self._condition_table.setMinimumHeight(170)
        self._condition_table.setSizePolicy(
            QSizePolicy.Expanding, QSizePolicy.Expanding
        )
        root.addWidget(self._condition_table)

        cond_buttons = QHBoxLayout()
        add_btn = QPushButton("Add Condition")
        add_btn.setObjectName("secondary_btn")
        add_btn.setFixedHeight(28)
        add_btn.clicked.connect(self._add_condition_row)
        remove_btn = QPushButton("Remove Selected")
        remove_btn.setObjectName("danger_btn")
        remove_btn.setFixedHeight(28)
        remove_btn.clicked.connect(self._remove_selected_condition)
        cond_buttons.addWidget(add_btn)
        cond_buttons.addWidget(remove_btn)
        cond_buttons.addStretch()
        root.addLayout(cond_buttons)

        hint = QLabel(
            "Multiple values can be separated by commas. "
            "Regex uses Python syntax. Size values are bytes."
        )
        hint.setObjectName("muted_label")
        hint.setWordWrap(True)
        root.addWidget(hint)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    # ── Data ──────────────────────────────────────────────────────────────────

    def _populate(self, rule: Rule) -> None:
        self._name_edit.setText(rule.name)
        self._desc_edit.setText(rule.description)
        self._priority_spin.setValue(rule.priority)
        self._enabled_box.setChecked(rule.enabled)

        index = self._category_combo.findData(rule.action_category_id)
        if index >= 0:
            self._category_combo.setCurrentIndex(index)

        for cond in rule.conditions:
            ctype = str(cond.get("type", "filename_contains"))
            value = cond.get("value", "")
            if isinstance(value, (list, tuple)):
                value = ", ".join(str(v) for v in value)
            self._add_condition_row(str(ctype), str(value))

    def _add_condition_row(
        self, ctype: str = "filename_contains", value: str = ""
    ) -> None:
        row = self._condition_table.rowCount()
        self._condition_table.insertRow(row)

        combo = QComboBox()
        for label, type_id in _CONDITION_TYPES:
            combo.addItem(label, type_id)
        index = combo.findData(ctype)
        if index >= 0:
            combo.setCurrentIndex(index)
        self._condition_table.setCellWidget(row, 0, combo)

        edit = QLineEdit()
        edit.setText(value)
        edit.setPlaceholderText("Value")
        self._condition_table.setCellWidget(row, 1, edit)

    def _remove_selected_condition(self) -> None:
        row = self._condition_table.currentRow()
        if row < 0:
            return
        self._condition_table.removeRow(row)

    def _collect_conditions(self) -> list[dict]:
        conditions: list[dict] = []
        for row in range(self._condition_table.rowCount()):
            combo = self._condition_table.cellWidget(row, 0)
            edit = self._condition_table.cellWidget(row, 1)
            if not isinstance(combo, QComboBox) or not isinstance(edit, QLineEdit):
                continue
            ctype = combo.currentData()
            text = edit.text().strip()
            if not text:
                raise ValueError("Every condition needs a value.")
            conditions.append(
                {"type": ctype, "value": _parse_value(ctype, text)}
            )
        return conditions

    def _on_accept(self) -> None:
        name = self._name_edit.text().strip()
        if not name:
            QMessageBox.warning(self, "Missing Name", "Please enter a rule name.")
            return
        if self._category_combo.currentData() is None:
            QMessageBox.warning(
                self, "Missing Category", "Please choose a destination category."
            )
            return
        if self._condition_table.rowCount() == 0:
            QMessageBox.warning(
                self, "No Conditions",
                "Add at least one condition so the rule is not a catch-all.",
            )
            return

        try:
            conditions = self._collect_conditions()
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid Condition", str(exc))
            return

        for cond in conditions:
            if cond["type"] == "filename_regex":
                try:
                    re.compile(str(cond["value"]))
                except re.error as exc:
                    QMessageBox.warning(
                        self, "Invalid Regex",
                        f"Regex is not valid: {exc}",
                    )
                    return

        now = datetime.now()
        existing = self._existing
        self._rule = Rule(
            id=existing.id if existing else str(uuid4()),
            name=name,
            priority=self._priority_spin.value(),
            conditions=conditions,
            action_category_id=self._category_combo.currentData(),
            description=self._desc_edit.text().strip(),
            enabled=self._enabled_box.isChecked(),
            created_at=existing.created_at if existing else now,
            updated_at=now,
        )
        self.accept()

    def get_rule(self) -> Optional[Rule]:
        return self._rule


class RulesView(QWidget):
    """Panel listing and editing user rules."""

    def __init__(
        self,
        db: Database,
        service: OrganizerService,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._db = db
        self._service = service
        self._rules: list[Rule] = []
        self._setup_ui()
        self.refresh()

    # ── UI construction ───────────────────────────────────────────────────────

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(32, 28, 32, 28)
        root.setSpacing(0)

        header = QHBoxLayout()
        col = QVBoxLayout()
        title = QLabel("Rules")
        title.setObjectName("page_title")
        sub = QLabel(
            "User-defined rules override automatic classification by priority"
        )
        sub.setObjectName("page_subtitle")
        col.addWidget(title)
        col.addWidget(sub)
        header.addLayout(col)
        header.addStretch()

        new_btn = QPushButton("New Rule")
        new_btn.setObjectName("primary_btn")
        new_btn.setFixedHeight(30)
        new_btn.clicked.connect(self._new_rule)
        header.addWidget(new_btn)
        root.addLayout(header)
        root.addSpacing(12)

        notice = QLabel(
            "Rules are evaluated highest-priority first. All conditions in a "
            "rule must match; the first matching rule assigns its category "
            "regardless of what the classifier would have chosen."
        )
        notice.setObjectName("muted_label")
        notice.setWordWrap(True)
        root.addWidget(notice)
        root.addSpacing(16)

        toolbar = QHBoxLayout()
        for label, object_name, handler in (
            ("Edit", "secondary_btn", self._edit_rule),
            ("Enable / Disable", "secondary_btn", self._toggle_rule),
            ("Delete", "danger_btn", self._delete_rule),
            ("Load Defaults", "secondary_btn", self._load_defaults),
            ("Refresh", "secondary_btn", self.refresh),
        ):
            btn = QPushButton(label)
            btn.setObjectName(object_name)
            btn.setFixedHeight(28)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(handler)
            toolbar.addWidget(btn)
        toolbar.addStretch()
        root.addLayout(toolbar)
        root.addSpacing(10)

        self._count_label = QLabel("0 rules")
        self._count_label.setObjectName("section_header")
        root.addWidget(self._count_label)
        root.addSpacing(10)

        self._table = QTableWidget()
        self._table.setColumnCount(len(_COLUMNS))
        self._table.setHorizontalHeaderLabels(_COLUMNS)
        hdr = self._table.horizontalHeader()
        hdr.setSectionResizeMode(_COL_ON, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(_COL_PRIORITY, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(_COL_NAME, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(_COL_CONDITIONS, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(_COL_DESTINATION, QHeaderView.ResizeMode.ResizeToContents)
        self._table.verticalHeader().setVisible(False)
        self._table.setAlternatingRowColors(True)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows
        )
        self._table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._table.doubleClicked.connect(lambda _index: self._edit_rule())
        root.addWidget(self._table)

    # ── Data ──────────────────────────────────────────────────────────────────

    def refresh(self) -> None:
        self._rules = self._service.get_rules()
        self._count_label.setText(f"{len(self._rules)} rule(s)")
        self._table.setRowCount(len(self._rules))

        for row, rule in enumerate(self._rules):
            self._table.setItem(
                row, _COL_ON, _item("Yes" if rule.enabled else "No")
            )
            self._table.setItem(row, _COL_PRIORITY, _item(str(rule.priority)))
            self._table.setItem(
                row, _COL_NAME, _item(rule.name, rule.description or None)
            )
            self._table.setItem(
                row, _COL_CONDITIONS, _item(_describe_conditions(rule))
            )
            destination = self._destination(rule.action_category_id)
            self._table.setItem(
                row, _COL_DESTINATION, _item(destination)
            )

    def _destination(self, category_id: str) -> str:
        for cat in self._db.get_all_categories():
            if cat.id == category_id:
                return cat.destination
        return f"⚠ unknown ({category_id})"

    def _selected_rule(self) -> Optional[Rule]:
        row = self._table.currentRow()
        if row < 0 or row >= len(self._rules):
            QMessageBox.information(
                self, "No Selection", "Select a rule first."
            )
            return None
        return self._rules[row]

    # ── Actions ───────────────────────────────────────────────────────────────

    def _new_rule(self) -> None:
        dialog = RuleDialog(self._db.get_all_categories(), parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        rule = dialog.get_rule()
        if rule is not None:
            self._service.save_rule(rule)
            self.refresh()

    def _edit_rule(self) -> None:
        rule = self._selected_rule()
        if rule is None:
            return
        dialog = RuleDialog(
            self._db.get_all_categories(), rule=rule, parent=self
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        updated = dialog.get_rule()
        if updated is not None:
            self._service.save_rule(updated)
            self.refresh()

    def _toggle_rule(self) -> None:
        rule = self._selected_rule()
        if rule is None:
            return
        self._service.set_rule_enabled(rule.id, not rule.enabled)
        self.refresh()

    def _delete_rule(self) -> None:
        rule = self._selected_rule()
        if rule is None:
            return
        reply = QMessageBox.question(
            self, "Delete Rule",
            f"Delete rule '{rule.name}'?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        self._service.delete_rule(rule.id)
        self.refresh()

    def _load_defaults(self) -> None:
        reply = QMessageBox.question(
            self, "Load Default Rules",
            "Add the built-in starter rules (existing rules are kept)?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes,
        )
        if reply != QMessageBox.Yes:
            return
        count = self._service.load_default_rules()
        QMessageBox.information(
            self, "Default Rules",
            f"Loaded {count} built-in rule(s).",
        )
        self.refresh()


def _parse_value(ctype: str, text: str):
    if ctype in ("size_min", "size_max"):
        try:
            return int(text)
        except ValueError as exc:
            raise ValueError(
                "Size conditions require an integer number of bytes."
            ) from exc
    if ctype in (
        "extension", "filename_contains", "content_contains",
        "classifier_category", "classifier_method",
    ):
        parts = [part.strip() for part in text.split(",") if part.strip()]
        if not parts:
            raise ValueError("A value is required.")
        return parts[0] if len(parts) == 1 else parts
    return text


def _describe_conditions(rule: Rule) -> str:
    parts = []
    for cond in rule.conditions:
        ctype = str(cond.get("type", ""))
        value = cond.get("value", "")
        if isinstance(value, (list, tuple)):
            value = ", ".join(str(v) for v in value)
        label = _TYPE_LABELS.get(ctype, ctype)
        parts.append(f"{label}: {value}")
    return "; ".join(parts) if parts else "—"


def _item(text: str, tooltip: Optional[str] = None) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    item.setFlags(item.flags() & ~Qt.ItemIsEditable)
    if tooltip:
        item.setToolTip(tooltip)
    return item
