"""
Review Queue panel — confirms or reclassifies ambiguous files.

Files that the classification pipeline is not confident about are moved into
a ``Review`` subfolder of the watched directory and recorded with
``should_review = 1``.  This panel lets the user:

  - Accept the suggested category (one click),
  - Move the file to any other category,
  - Dismiss the item and leave it in the Review folder.
"""
from __future__ import annotations
import re
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout, QHeaderView, QInputDialog, QLabel, QMessageBox,
    QPushButton, QSizePolicy, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from app.database.models import FileOperation
from app.services.organizer_service import OrganizerService


_COLUMNS = ["File", "Suggested Category", "Confidence", "Current Location", "Actions"]
_COL_FILE = 0
_COL_SUGGESTION = 1
_COL_CONFIDENCE = 2
_COL_LOCATION = 3
_COL_ACTIONS = 4


class ReviewQueueView(QWidget):
    """Panel listing files that need human classification."""

    review_resolved = Signal()   # asks the dashboard to refresh its counters

    def __init__(self, service: OrganizerService, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._service = service
        self._ops: list[FileOperation] = []
        self._setup_ui()
        self.refresh()

    # ── UI construction ───────────────────────────────────────────────────────

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(32, 28, 32, 28)
        root.setSpacing(0)

        header = QHBoxLayout()
        col = QVBoxLayout()
        title = QLabel("Review Queue")
        title.setObjectName("page_title")
        sub = QLabel("Files with uncertain classifications that need your attention")
        sub.setObjectName("page_subtitle")
        col.addWidget(title)
        col.addWidget(sub)
        header.addLayout(col)
        header.addStretch()

        refresh_btn = QPushButton("Refresh")
        refresh_btn.setObjectName("secondary_btn")
        refresh_btn.setFixedHeight(30)
        refresh_btn.clicked.connect(self.refresh)
        header.addWidget(refresh_btn)
        root.addLayout(header)
        root.addSpacing(12)

        notice = QLabel(
            "Files the classifier was unsure about are placed in the 'Review' "
            "subfolder. Accept the suggestion, choose a different category, or "
            "dismiss the item to leave it where it is."
        )
        notice.setObjectName("muted_label")
        notice.setWordWrap(True)
        root.addWidget(notice)
        root.addSpacing(16)

        self._count_label = QLabel("0 files awaiting review")
        self._count_label.setObjectName("section_header")
        root.addWidget(self._count_label)
        root.addSpacing(10)

        self._table = QTableWidget()
        self._table.setColumnCount(len(_COLUMNS))
        self._table.setHorizontalHeaderLabels(_COLUMNS)
        hdr = self._table.horizontalHeader()
        hdr.setSectionResizeMode(_COL_FILE, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(_COL_SUGGESTION, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(_COL_CONFIDENCE, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(_COL_LOCATION, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(_COL_ACTIONS, QHeaderView.ResizeMode.ResizeToContents)
        self._table.verticalHeader().setVisible(False)
        self._table.setAlternatingRowColors(True)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        root.addWidget(self._table)

    # ── Data ──────────────────────────────────────────────────────────────────

    def refresh(self) -> None:
        self._ops = self._service.get_review_items(200)
        self._count_label.setText(f"{len(self._ops)} file(s) awaiting review")
        self._table.setRowCount(len(self._ops))

        for row, op in enumerate(self._ops):
            self._table.setItem(row, _COL_FILE, _item(op.filename, op.original_path))
            self._table.setItem(
                row, _COL_SUGGESTION, _item(op.category_path or "—")
            )
            conf = f"{op.confidence:.0%}" if op.confidence > 0 else "—"
            self._table.setItem(row, _COL_CONFIDENCE, _item(conf, op.explanation))
            self._table.setItem(
                row, _COL_LOCATION, _item(op.destination_path or "—", op.destination_path)
            )
            self._table.setCellWidget(row, _COL_ACTIONS, self._build_actions(op))

    def _build_actions(self, op: FileOperation) -> QWidget:
        container = QWidget()
        layout = QHBoxLayout(container)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(6)

        if op.category_path:
            accept = QPushButton("Accept")
            accept.setObjectName("primary_btn")
            accept.setFixedHeight(26)
            accept.setCursor(Qt.PointingHandCursor)
            accept.clicked.connect(
                lambda checked=False, o=op: self._accept_suggestion(o)
            )
            layout.addWidget(accept)

        move = QPushButton("Move…")
        move.setObjectName("secondary_btn")
        move.setFixedHeight(26)
        move.setCursor(Qt.PointingHandCursor)
        move.clicked.connect(lambda checked=False, o=op: self._choose_category(o))
        layout.addWidget(move)

        dismiss = QPushButton("Dismiss")
        dismiss.setObjectName("danger_btn")
        dismiss.setFixedHeight(26)
        dismiss.setCursor(Qt.PointingHandCursor)
        dismiss.clicked.connect(lambda checked=False, o=op: self._dismiss(o))
        layout.addWidget(dismiss)

        layout.addStretch()
        return container

    # ── Actions ───────────────────────────────────────────────────────────────

    def _accept_suggestion(self, op: FileOperation) -> None:
        if not op.category_path:
            return
        reply = QMessageBox.question(
            self, "Accept Suggestion",
            f"Move '{op.filename}' to:\n{op.category_path}",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes,
        )
        if reply != QMessageBox.Yes:
            return
        self._resolve(op, op.category_path)

    def _choose_category(self, op: FileOperation) -> None:
        destinations = self._service.get_category_destinations()
        if not destinations:
            QMessageBox.warning(
                self, "No Categories",
                "No assignable categories are available. Re-seed the default "
                "categories in Settings.",
            )
            return

        current = destinations.index(op.category_path) if (
            op.category_path in destinations
        ) else 0
        choice, accepted = QInputDialog.getItem(
            self, "Move File", "Choose a category:",
            destinations, current, False,
        )
        if not accepted or not choice:
            return

        reply = QMessageBox.question(
            self, "Confirm Move",
            f"Move '{op.filename}' to:\n{choice}",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes,
        )
        if reply != QMessageBox.Yes:
            return
        self._resolve(op, choice)

    def _resolve(self, op: FileOperation, category_path: str) -> None:
        success, message = self._service.resolve_review(op.id, category_path)
        if success:
            QMessageBox.information(self, "File Moved", message)
            self.review_resolved.emit()
            self._offer_rule(op, category_path)
        else:
            QMessageBox.warning(self, "Move Failed", message)
        self.refresh()

    def _offer_rule(self, op: FileOperation, category_path: str) -> None:
        """Learning prompt: offer to encode a correction as a reusable rule."""
        if op.category_path == category_path:
            return
        reply = QMessageBox.question(
            self, "Create a Rule?",
            f"Create a rule so similar files are sorted to:\n{category_path}\n"
            "automatically next time?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes,
        )
        if reply != QMessageBox.Yes:
            return

        keyword, accepted = QInputDialog.getText(
            self, "Create Rule", "Filename contains:",
            text=_default_keyword(op.filename),
        )
        if not accepted:
            return
        success, message = self._service.create_filename_rule(
            keyword, category_path
        )
        if success:
            QMessageBox.information(self, "Rule Created", message)
        else:
            QMessageBox.warning(self, "Rule Not Created", message)

    def _dismiss(self, op: FileOperation) -> None:
        reply = QMessageBox.question(
            self, "Dismiss Review",
            f"Leave '{op.filename}' where it is and remove it from the queue?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        success, message = self._service.dismiss_review(op.id)
        if success:
            self.review_resolved.emit()
        else:
            QMessageBox.warning(self, "Dismiss Failed", message)
        self.refresh()


def _item(text: str, tooltip: Optional[str] = None) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    item.setFlags(item.flags() & ~Qt.ItemIsEditable)
    if tooltip:
        item.setToolTip(tooltip)
    return item


def _default_keyword(filename: str) -> str:
    """Pick a plausible filename keyword for a newly created rule."""
    stem = Path(filename).stem
    for token in re.split(r"[^A-Za-z0-9]+", stem):
        if len(token) >= 3 and token.isalpha():
            return token.lower()
    return stem.lower()
