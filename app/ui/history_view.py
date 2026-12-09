"""
Activity History panel.

Shows all recorded file operations with:
  - Filename, category, status, confidence, original/destination paths, time
  - Free-text search plus status and category filters
  - Undo button for each successful, un-undone operation
  - Colour-coded status column
"""
from __future__ import annotations
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QMessageBox, QPushButton, QSizePolicy,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from app.database.models import FileOperation, OperationStatus
from app.services.organizer_service import OrganizerService
from app.utils.logging_setup import get_logger

logger = get_logger(__name__)

_STATUS_COLOUR: dict[str, str] = {
    "success": "#3fb950",
    "failed":  "#f85149",
    "skipped": "#d29922",
    "undone":  "#8b949e",
    "pending": "#8b949e",
}

_COLUMNS = [
    "File", "Category", "Status", "Confidence",
    "Original Path", "Destination", "Time", "Action",
]
_COL_FILE       = 0
_COL_CAT        = 1
_COL_STATUS     = 2
_COL_CONF       = 3
_COL_ORIGINAL   = 4
_COL_DEST       = 5
_COL_TIME       = 6
_COL_ACTION     = 7


class HistoryView(QWidget):
    """Activity history panel with filtering and inline undo support."""

    undo_performed = Signal()   # Tells the dashboard to refresh stats

    def __init__(self, service: OrganizerService, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._service = service
        self._all_ops: list[FileOperation] = []
        self._ops: list[FileOperation] = []
        self._setup_ui()
        self.refresh()

    # ── UI construction ───────────────────────────────────────────────────────

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(32, 28, 32, 28)
        root.setSpacing(0)

        header = QHBoxLayout()
        title_col = QVBoxLayout()
        title = QLabel("Activity History")
        title.setObjectName("page_title")
        sub = QLabel("All file operations recorded by SmartSort")
        sub.setObjectName("page_subtitle")
        title_col.addWidget(title)
        title_col.addWidget(sub)
        header.addLayout(title_col)
        header.addStretch()

        refresh_btn = QPushButton("Refresh")
        refresh_btn.setObjectName("secondary_btn")
        refresh_btn.setFixedHeight(30)
        refresh_btn.clicked.connect(self.refresh)
        header.addWidget(refresh_btn)
        root.addLayout(header)
        root.addSpacing(16)

        # Filter bar
        filters = QHBoxLayout()
        filters.setSpacing(8)

        self._search = QLineEdit()
        self._search.setPlaceholderText(
            "Search filename, path or category…"
        )
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(self._apply_filters)
        filters.addWidget(self._search, 2)

        self._status_combo = QComboBox()
        self._status_combo.addItem("All statuses", None)
        for status in OperationStatus:
            self._status_combo.addItem(status.value.capitalize(), status.value)
        self._status_combo.currentIndexChanged.connect(self._apply_filters)
        filters.addWidget(self._status_combo, 1)

        self._category_combo = QComboBox()
        self._category_combo.addItem("All categories", None)
        self._category_combo.currentIndexChanged.connect(self._apply_filters)
        filters.addWidget(self._category_combo, 1)

        clear_btn = QPushButton("Clear")
        clear_btn.setObjectName("secondary_btn")
        clear_btn.setFixedHeight(30)
        clear_btn.clicked.connect(self._clear_filters)
        filters.addWidget(clear_btn)
        root.addLayout(filters)
        root.addSpacing(10)

        self._summary_label = QLabel("")
        self._summary_label.setObjectName("muted_label")
        root.addWidget(self._summary_label)
        root.addSpacing(12)

        self._table = QTableWidget()
        self._table.setColumnCount(len(_COLUMNS))
        self._table.setHorizontalHeaderLabels(_COLUMNS)
        hdr = self._table.horizontalHeader()
        hdr.setSectionResizeMode(_COL_FILE,     QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(_COL_CAT,      QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(_COL_STATUS,   QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(_COL_CONF,     QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(_COL_ORIGINAL, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(_COL_DEST,     QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(_COL_TIME,     QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(_COL_ACTION,   QHeaderView.ResizeMode.ResizeToContents)
        self._table.verticalHeader().setVisible(False)
        self._table.setAlternatingRowColors(True)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        root.addWidget(self._table)

    # ── Data ──────────────────────────────────────────────────────────────────

    def refresh(self) -> None:
        self._all_ops = self._service.get_recent_history(1000)
        self._populate_category_filter()
        self._apply_filters()

    def _populate_category_filter(self) -> None:
        current = self._category_combo.currentData()
        self._category_combo.blockSignals(True)
        self._category_combo.clear()
        self._category_combo.addItem("All categories", None)
        categories = sorted({
            op.category_path for op in self._all_ops if op.category_path
        })
        for category in categories:
            self._category_combo.addItem(category, category)

        index = self._category_combo.findData(current)
        self._category_combo.setCurrentIndex(index if index >= 0 else 0)
        self._category_combo.blockSignals(False)

    def _clear_filters(self) -> None:
        self._search.clear()
        self._status_combo.setCurrentIndex(0)
        self._category_combo.setCurrentIndex(0)

    def _apply_filters(self) -> None:
        term = self._search.text().strip().lower()
        status = self._status_combo.currentData()
        category = self._category_combo.currentData()

        filtered: list[FileOperation] = []
        for op in self._all_ops:
            if status is not None and op.status.value != status:
                continue
            if category is not None and op.category_path != category:
                continue
            if term:
                haystack = " ".join([
                    op.filename,
                    op.original_path,
                    op.destination_path or "",
                    op.category_path or "",
                ]).lower()
                if term not in haystack:
                    continue
            filtered.append(op)

        self._ops = filtered
        self._rebuild_table()

    def _rebuild_table(self) -> None:
        stats = self._service.get_history_stats()
        total = sum(stats.values())
        success = stats.get("success", 0)
        failed = stats.get("failed", 0)

        shown = len(self._ops)
        if shown == len(self._all_ops):
            count_text = f"{shown} operation(s)"
        else:
            count_text = f"{shown} of {len(self._all_ops)} operation(s)"
        self._summary_label.setText(
            f"{count_text}  ·  {total} recorded  ·  "
            f"{success} succeeded  ·  {failed} failed"
        )

        self._table.setRowCount(len(self._ops))
        for row, op in enumerate(self._ops):
            self._set_row(row, op)

    def _set_row(self, row: int, op: FileOperation) -> None:
        colour = QColor(_STATUS_COLOUR.get(op.status.value, "#8b949e"))

        file_item = _item(op.filename, op.original_path)
        self._table.setItem(row, _COL_FILE, file_item)

        self._table.setItem(row, _COL_CAT, _item(op.category_path or "—"))

        status_item = _item(op.status.value.capitalize(), op.error_details)
        status_item.setForeground(colour)
        self._table.setItem(row, _COL_STATUS, status_item)

        conf_text = f"{op.confidence:.0%}" if op.confidence > 0 else "—"
        self._table.setItem(row, _COL_CONF, _item(conf_text))

        self._table.setItem(
            row, _COL_ORIGINAL, _item(op.original_path, op.original_path)
        )
        self._table.setItem(
            row, _COL_DEST,
            _item(op.destination_path or "—", op.destination_path),
        )

        self._table.setItem(
            row, _COL_TIME,
            _item(op.timestamp.strftime("%d %b %Y  %H:%M"))
        )

        if op.status == OperationStatus.SUCCESS and op.destination_path:
            undo_btn = QPushButton("Undo")
            undo_btn.setObjectName("secondary_btn")
            undo_btn.setFixedHeight(26)
            undo_btn.setCursor(Qt.PointingHandCursor)
            op_id = op.id
            undo_btn.clicked.connect(
                lambda checked=False, oid=op_id: self._undo(oid)
            )
            self._table.setCellWidget(row, _COL_ACTION, undo_btn)
        else:
            self._table.setItem(row, _COL_ACTION, _item(""))

    # ── Undo ──────────────────────────────────────────────────────────────────

    def _undo(self, op_id: int) -> None:
        op = next((o for o in self._all_ops if o.id == op_id), None)
        if op is None:
            return

        reply = QMessageBox.question(
            self, "Confirm Undo",
            f"Restore '{op.filename}' to its original location?\n\n"
            f"From: {op.destination_path}\n"
            f"To:   {op.original_path}",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return

        success, msg = self._service.undo(op_id)
        if success:
            QMessageBox.information(self, "Undo Successful", msg)
            self.undo_performed.emit()
        else:
            QMessageBox.warning(self, "Undo Failed", msg)

        self.refresh()


def _item(text: str, tooltip: Optional[str] = None) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    item.setFlags(item.flags() & ~Qt.ItemIsEditable)
    if tooltip:
        item.setToolTip(tooltip)
    return item
