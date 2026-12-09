"""
Categories panel — browse and edit the category hierarchy.

Supports creating, editing, deleting, enabling/disabling categories and
re-seeding the defaults (from Settings).  Changes are persisted to SQLite
and immediately applied to the classification pipeline and rule engine.
"""
from __future__ import annotations
import re
from datetime import datetime
from typing import Optional
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
    QPushButton, QSizePolicy, QSpinBox, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget,
)

from app.database.db import Database
from app.database.models import Category
from app.services.organizer_service import OrganizerService
from app.utils.logging_setup import get_logger

logger = get_logger(__name__)


class CategoryDialog(QDialog):
    """Create or edit a category node."""

    def __init__(
        self,
        categories: list[Category],
        category: Optional[Category] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._categories = categories
        self._existing = category
        self._result: Optional[Category] = None
        self._id_manual = category is not None

        self.setWindowTitle("Edit Category" if category else "New Category")
        self.setMinimumWidth(520)
        self._build_ui()
        if category is not None:
            self._populate(category)
        else:
            self._parent_combo_changed()

    # ── Layout ────────────────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        form = QFormLayout()
        form.setSpacing(8)

        self._name_edit = QLineEdit()
        self._name_edit.setPlaceholderText("e.g. Screenshots")
        self._name_edit.textChanged.connect(self._on_name_changed)
        form.addRow("Name", self._name_edit)

        self._id_edit = QLineEdit()
        self._id_edit.setPlaceholderText("lowercase-unique-id")
        self._id_edit.textEdited.connect(lambda _text: setattr(
            self, "_id_manual", True
        ))
        if self._existing is not None:
            self._id_edit.setReadOnly(True)
        form.addRow("ID", self._id_edit)

        self._parent_combo = QComboBox()
        self._parent_combo.addItem("— none (top level) —", None)
        excluded = self._descendant_ids()
        for cat in sorted(categories, key=lambda c: c.destination):
            if self._existing is not None and cat.id == self._existing.id:
                continue
            if cat.id in excluded:
                continue
            self._parent_combo.addItem(cat.destination, cat.id)
        self._parent_combo.currentIndexChanged.connect(
            self._parent_combo_changed
        )
        form.addRow("Parent", self._parent_combo)

        self._destination_edit = QLineEdit()
        self._destination_edit.setPlaceholderText("e.g. Images/Screenshots")
        form.addRow("Destination", self._destination_edit)

        self._desc_edit = QLineEdit()
        self._desc_edit.setPlaceholderText("Optional description")
        form.addRow("Description", self._desc_edit)

        self._keywords_edit = QLineEdit()
        self._keywords_edit.setPlaceholderText("comma-separated, e.g. screenshot, capture")
        form.addRow("Keywords", self._keywords_edit)

        self._extensions_edit = QLineEdit()
        self._extensions_edit.setPlaceholderText("comma-separated, e.g. .png, .jpg")
        form.addRow("Extensions", self._extensions_edit)

        self._enabled_box = QCheckBox("Enabled")
        self._enabled_box.setChecked(True)
        form.addRow("", self._enabled_box)

        self._sort_spin = QSpinBox()
        self._sort_spin.setRange(0, 100000)
        self._sort_spin.setValue(
            max((cat.sort_order for cat in categories), default=0) + 1
        )
        form.addRow("Sort order", self._sort_spin)

        root.addLayout(form)

        hint = QLabel(
            "Destination is a folder path relative to the watched directory "
            "(e.g. 'Documents/Invoices'). Extensions must start with a dot."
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

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _descendant_ids(self) -> set[str]:
        if self._existing is None:
            return set()
        children: dict[str, list[str]] = {}
        for cat in self._categories:
            if cat.parent_id:
                children.setdefault(cat.parent_id, []).append(cat.id)
        found: set[str] = set()
        stack = list(children.get(self._existing.id, []))
        while stack:
            current = stack.pop()
            if current in found:
                continue
            found.add(current)
            stack.extend(children.get(current, []))
        return found

    def _populate(self, category: Category) -> None:
        self._name_edit.setText(category.name)
        self._id_edit.setText(category.id)
        self._destination_edit.setText(category.destination)
        self._desc_edit.setText(category.description)
        self._keywords_edit.setText(", ".join(category.keywords))
        self._extensions_edit.setText(", ".join(category.extensions))
        self._enabled_box.setChecked(category.enabled)
        self._sort_spin.setValue(category.sort_order)

        index = self._parent_combo.findData(category.parent_id)
        if index >= 0:
            self._parent_combo.setCurrentIndex(index)

    def _on_name_changed(self, text: str) -> None:
        if not self._id_manual:
            self._id_edit.setText(_slugify(text))
        if not self._destination_edit.text().strip():
            self._parent_combo_changed()

    def _parent_combo_changed(self) -> None:
        if self._destination_edit.text().strip():
            return
        base = ""
        parent_id = self._parent_combo.currentData()
        if parent_id:
            parent_cat = next(
                (c for c in self._categories if c.id == parent_id), None
            )
            if parent_cat is not None:
                base = parent_cat.destination
        name = self._name_edit.text().strip()
        if base and name:
            self._destination_edit.setText(f"{base}/{name}")
        elif name:
            self._destination_edit.setText(name)

    def _on_accept(self) -> None:
        name = self._name_edit.text().strip()
        cat_id = self._id_edit.text().strip()
        destination = self._destination_edit.text().strip().replace("\\", "/")

        if not name:
            QMessageBox.warning(self, "Missing Name", "Please enter a name.")
            return
        if not cat_id:
            QMessageBox.warning(self, "Missing ID", "Please enter an ID.")
            return
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", cat_id):
            QMessageBox.warning(
                self, "Invalid ID",
                "IDs may contain lowercase letters, digits, '-' and '_'.",
            )
            return
        if self._existing is None and any(
            cat.id == cat_id for cat in self._categories
        ):
            QMessageBox.warning(
                self, "Duplicate ID", f"Category ID '{cat_id}' already exists."
            )
            return
        if not destination:
            QMessageBox.warning(
                self, "Missing Destination", "Please enter a destination path."
            )
            return
        if destination.startswith("/") or ".." in destination.split("/"):
            QMessageBox.warning(
                self, "Invalid Destination",
                "Destination must be a relative path without '..'.",
            )
            return
        if any(part.strip() == "" for part in destination.split("/")):
            QMessageBox.warning(
                self, "Invalid Destination",
                "Destination cannot contain empty path segments.",
            )
            return

        keywords = [
            part.strip() for part in self._keywords_edit.text().split(",")
            if part.strip()
        ]
        extensions = []
        for part in self._extensions_edit.text().split(","):
            ext = part.strip().lower()
            if not ext:
                continue
            extensions.append(ext if ext.startswith(".") else f".{ext}")

        now = datetime.now()
        self._result = Category(
            id=cat_id,
            name=name,
            parent_id=self._parent_combo.currentData(),
            description=self._desc_edit.text().strip(),
            keywords=keywords,
            extensions=extensions,
            destination=destination,
            enabled=self._enabled_box.isChecked(),
            sort_order=self._sort_spin.value(),
            created_at=(
                self._existing.created_at if self._existing else now
            ),
            updated_at=now,
        )
        self.accept()

    def get_category(self) -> Optional[Category]:
        return self._result


class CategoriesView(QWidget):
    """Hierarchical category tree with edit controls."""

    def __init__(
        self,
        db: Database,
        service: Optional[OrganizerService] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._db = db
        self._service = service
        self._categories: list[Category] = []
        self._setup_ui()
        self.refresh()

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(32, 28, 32, 28)
        root.setSpacing(0)

        header = QHBoxLayout()
        col = QVBoxLayout()
        title = QLabel("Categories")
        title.setObjectName("page_title")
        sub = QLabel("Category hierarchy used for file organization")
        sub.setObjectName("page_subtitle")
        col.addWidget(title)
        col.addWidget(sub)
        header.addLayout(col)
        header.addStretch()

        new_btn = QPushButton("New Category")
        new_btn.setObjectName("primary_btn")
        new_btn.setFixedHeight(30)
        new_btn.clicked.connect(self._new_category)
        header.addWidget(new_btn)
        root.addLayout(header)
        root.addSpacing(12)

        notice = QLabel(
            "Edits are applied immediately to the classifier and rule engine. "
            "Deleting a parent leaves its children at the top level."
        )
        notice.setObjectName("muted_label")
        notice.setWordWrap(True)
        root.addWidget(notice)
        root.addSpacing(12)

        toolbar = QHBoxLayout()
        for label, object_name, handler in (
            ("Edit", "secondary_btn", self._edit_category),
            ("Enable / Disable", "secondary_btn", self._toggle_category),
            ("Delete", "danger_btn", self._delete_category),
            ("Expand All", "secondary_btn", self._tree_expand_all),
            ("Collapse All", "secondary_btn", self._tree_collapse_all),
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

        self._tree = QTreeWidget()
        self._tree.setHeaderLabels(
            ["Category", "Destination", "Extensions", "Enabled"]
        )
        hdr = self._tree.header()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self._tree.setAlternatingRowColors(True)
        self._tree.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self._tree.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._tree.itemDoubleClicked.connect(
            lambda _item, _col: self._edit_category()
        )
        root.addWidget(self._tree)

    # ── Data ──────────────────────────────────────────────────────────────────

    def refresh(self) -> None:
        self._categories = self._db.get_all_categories()
        self._tree.clear()
        node_map: dict[str, QTreeWidgetItem] = {}

        for cat in self._categories:
            item = QTreeWidgetItem([
                cat.name,
                cat.destination,
                ", ".join(cat.extensions) if cat.extensions else "—",
                "Yes" if cat.enabled else "No",
            ])
            item.setData(0, Qt.UserRole, cat.id)
            if not cat.enabled:
                for column in range(4):
                    item.setForeground(column, QColor("#484f58"))
            node_map[cat.id] = item

        for cat in self._categories:
            item = node_map[cat.id]
            if cat.parent_id and cat.parent_id in node_map:
                node_map[cat.parent_id].addChild(item)
            else:
                self._tree.addTopLevelItem(item)

        self._tree.expandAll()

    def _selected_category(self) -> Optional[Category]:
        item = self._tree.currentItem()
        if item is None:
            QMessageBox.information(
                self, "No Selection", "Select a category first."
            )
            return None
        cat_id = item.data(0, Qt.UserRole)
        return next(
            (cat for cat in self._categories if cat.id == cat_id), None
        )

    def _apply_change(self) -> None:
        if self._service is not None:
            self._service.refresh_categories()
        self.refresh()

    # ── Actions ───────────────────────────────────────────────────────────────

    def _new_category(self) -> None:
        dialog = CategoryDialog(self._categories, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        category = dialog.get_category()
        if category is not None:
            self._db.upsert_category(category)
            self._apply_change()

    def _edit_category(self) -> None:
        selected = self._selected_category()
        if selected is None:
            return
        dialog = CategoryDialog(
            self._categories, category=selected, parent=self
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        updated = dialog.get_category()
        if updated is not None:
            self._db.upsert_category(updated)
            self._apply_change()

    def _toggle_category(self) -> None:
        selected = self._selected_category()
        if selected is None:
            return
        selected.enabled = not selected.enabled
        selected.updated_at = datetime.now()
        self._db.upsert_category(selected)
        self._apply_change()

    def _delete_category(self) -> None:
        selected = self._selected_category()
        if selected is None:
            return
        has_children = any(
            cat.parent_id == selected.id for cat in self._categories
        )
        extra = (
            "\n\nChild categories will become top-level entries."
            if has_children else ""
        )
        reply = QMessageBox.question(
            self, "Delete Category",
            f"Delete category '{selected.name}' ({selected.destination})?"
            f"{extra}",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        self._db.delete_category(selected.id)
        self._apply_change()

    def _tree_expand_all(self) -> None:
        self._tree.expandAll()

    def _tree_collapse_all(self) -> None:
        self._tree.collapseAll()


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.strip().lower()).strip("-")
    return slug or f"category-{uuid4().hex[:6]}"
