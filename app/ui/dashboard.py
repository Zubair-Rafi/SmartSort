"""
Dashboard panel — Milestone 1 implementation.

Shows:
  - Four stat cards (total, today, pending review, errors)
  - "Organize Now" button that runs organize_existing_files() in a QThread
  - Live progress bar during the organize run
  - Recent activity list (last 20 operations)

OS Concept: QThread wraps the organizer worker, preventing the
classification/move pipeline from blocking the GUI event loop.
Qt signals carry progress updates across the thread boundary safely.
"""
from __future__ import annotations
import threading
from datetime import date
from typing import Optional

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QMessageBox,
    QProgressBar, QPushButton, QScrollArea, QSizePolicy,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from app.database.models import OperationStatus
from app.services.monitoring_service import MonitorEvent, MonitoringService
from app.services.organizer_service import OrganizeProgress, OrganizerService
from app.utils.config import AppConfig
from app.utils.logging_setup import get_logger

logger = get_logger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Worker thread
# ─────────────────────────────────────────────────────────────────────────────

class _OrganizeWorker(QThread):
    """
    Runs organize_existing_files() in a background thread.
    Emits progress and completed signals that are automatically
    marshalled to the main thread by Qt's signal-slot mechanism.
    """
    progress_update = Signal(OrganizeProgress)
    completed       = Signal(int, int)  # success_count, total_count
    error_occurred  = Signal(str)

    def __init__(self, service: OrganizerService, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._service = service
        self._cancel = threading.Event()

    def run(self) -> None:
        watch_dirs = self._service.get_watched_directories()
        if not watch_dirs:
            self.error_occurred.emit(
                "No watched directories configured.\n"
                "Add a directory in the Settings panel first."
            )
            self.completed.emit(0, 0)
            return

        total_success = total_count = 0
        for watch_dir in watch_dirs:
            ok, cnt = self._service.organize_existing_files(
                watch_root=watch_dir,
                progress_callback=self.progress_update.emit,
                cancel_event=self._cancel,
            )
            total_success += ok
            total_count += cnt

        self.completed.emit(total_success, total_count)

    def cancel(self) -> None:
        self._cancel.set()


# ─────────────────────────────────────────────────────────────────────────────
# Category distribution chart
# ─────────────────────────────────────────────────────────────────────────────

class _CategoryBarChart(QWidget):
    """Lightweight painted horizontal bar chart (no charting dependency)."""

    _PALETTE = [
        "#58a6ff", "#3fb950", "#d29922", "#bc8cff",
        "#f778ba", "#39c5cf", "#ffa657", "#8b949e",
    ]
    _ROW_HEIGHT = 26

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._data: list[tuple[str, int]] = []
        self.setMinimumHeight(120)

    def set_data(self, data: list[tuple[str, int]]) -> None:
        self._data = list(data)
        self.setMinimumHeight(
            max(120, len(self._data) * self._ROW_HEIGHT + 12)
        )
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt naming)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        if not self._data:
            painter.setPen(QColor("#8b949e"))
            painter.drawText(
                self.rect(), Qt.AlignCenter, "No successful moves yet."
            )
            return

        width = self.width()
        label_width = min(190, max(90, int(width * 0.34)))
        count_width = 48
        bar_x = label_width + 10
        bar_width = max(20, width - bar_x - count_width - 8)
        max_value = max(value for _, value in self._data) or 1
        metrics = self.fontMetrics()

        for index, (name, value) in enumerate(self._data):
            y = 6 + index * self._ROW_HEIGHT
            label = metrics.elidedText(
                name, Qt.ElideRight, label_width
            )

            painter.setPen(QColor("#8b949e"))
            painter.drawText(
                0, y, label_width, self._ROW_HEIGHT,
                Qt.AlignVCenter | Qt.AlignLeft, label,
            )

            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#21262d"))
            painter.drawRoundedRect(
                bar_x, y + 6, bar_width, self._ROW_HEIGHT - 12, 4, 4
            )

            filled = int(bar_width * value / max_value)
            painter.setBrush(QColor(self._PALETTE[index % len(self._PALETTE)]))
            painter.drawRoundedRect(
                bar_x, y + 6, max(4, filled), self._ROW_HEIGHT - 12, 4, 4
            )

            painter.setPen(QColor("#e6edf3"))
            painter.drawText(
                bar_x + bar_width + 6, y, count_width, self._ROW_HEIGHT,
                Qt.AlignVCenter | Qt.AlignRight, str(value),
            )


# ─────────────────────────────────────────────────────────────────────────────
# Dashboard widget
# ─────────────────────────────────────────────────────────────────────────────

class DashboardView(QWidget):
    """Main dashboard panel."""

    # Emitted from background monitoring threads; Qt marshals these to the
    # GUI thread automatically (queued connection), so widget updates are safe.
    monitor_event_received = Signal(object)     # MonitorEvent
    monitor_status_changed = Signal(bool, int)  # running, watched_count

    def __init__(
        self,
        service: OrganizerService,
        monitoring: Optional[MonitoringService] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._service = service
        self._monitoring = monitoring
        self._worker: Optional[_OrganizeWorker] = None
        self._cfg = AppConfig.instance()
        self._setup_ui()
        self._setup_monitoring()
        self.refresh_stats()

    # ── UI construction ───────────────────────────────────────────────────────

    def _setup_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        content = QWidget()
        root = QVBoxLayout(content)
        root.setContentsMargins(32, 28, 32, 28)
        root.setSpacing(0)

        # Header
        header = QHBoxLayout()
        title_col = QVBoxLayout()
        title = QLabel("Dashboard")
        title.setObjectName("page_title")
        subtitle = QLabel("Overview of your file organization activity")
        subtitle.setObjectName("page_subtitle")
        title_col.addWidget(title)
        title_col.addWidget(subtitle)
        header.addLayout(title_col)
        header.addStretch()

        self._organize_btn = QPushButton("⚡  Organize Now")
        self._organize_btn.setObjectName("primary_btn")
        self._organize_btn.setFixedHeight(36)
        self._organize_btn.setCursor(Qt.PointingHandCursor)
        self._organize_btn.clicked.connect(self._on_organize_clicked)
        header.addWidget(self._organize_btn)

        root.addLayout(header)
        root.addSpacing(20)

        # Monitoring status strip
        self._monitor_card = self._build_monitor_card()
        if self._monitor_card is not None:
            root.addWidget(self._monitor_card)
            root.addSpacing(16)

        # Stat cards
        cards_row = QHBoxLayout()
        cards_row.setSpacing(16)
        self._card_total   = self._make_stat_card("0", "Files Organized")
        self._card_today   = self._make_stat_card("0", "Today")
        self._card_review  = self._make_stat_card("0", "Awaiting Review")
        self._card_errors  = self._make_stat_card("0", "Errors")
        for card in (self._card_total, self._card_today, self._card_review, self._card_errors):
            cards_row.addWidget(card)
        root.addLayout(cards_row)
        root.addSpacing(24)

        # Category distribution
        dist_header = QLabel("CATEGORY DISTRIBUTION")
        dist_header.setObjectName("section_header")
        root.addWidget(dist_header)
        root.addSpacing(8)

        chart_card = QFrame()
        chart_card.setObjectName("stat_card")
        chart_layout = QVBoxLayout(chart_card)
        chart_layout.setContentsMargins(16, 12, 16, 12)
        self._chart = _CategoryBarChart()
        chart_layout.addWidget(self._chart)
        root.addWidget(chart_card)
        root.addSpacing(24)

        # Progress area (hidden while idle)
        self._progress_frame = QFrame()
        self._progress_frame.setObjectName("stat_card")
        prog_layout = QVBoxLayout(self._progress_frame)
        prog_layout.setContentsMargins(16, 12, 16, 12)
        prog_layout.setSpacing(8)

        prog_header = QHBoxLayout()
        self._prog_label = QLabel("Organizing files…")
        self._prog_label.setObjectName("muted_label")
        self._cancel_btn = QPushButton("Cancel")
        self._cancel_btn.setObjectName("secondary_btn")
        self._cancel_btn.setFixedHeight(28)
        self._cancel_btn.clicked.connect(self._on_cancel_clicked)
        prog_header.addWidget(self._prog_label)
        prog_header.addStretch()
        prog_header.addWidget(self._cancel_btn)
        prog_layout.addLayout(prog_header)

        self._progress_bar = QProgressBar()
        self._progress_bar.setTextVisible(False)
        self._progress_bar.setFixedHeight(6)
        prog_layout.addWidget(self._progress_bar)

        self._progress_frame.setVisible(False)
        root.addWidget(self._progress_frame)

        # Live monitoring log
        root.addSpacing(20)
        live_header = QHBoxLayout()
        live_lbl = QLabel("LIVE MONITORING LOG")
        live_lbl.setObjectName("section_header")
        self._live_count_lbl = QLabel("Waiting for new downloads…")
        self._live_count_lbl.setObjectName("muted_label")
        live_header.addWidget(live_lbl)
        live_header.addStretch()
        live_header.addWidget(self._live_count_lbl)
        root.addLayout(live_header)
        root.addSpacing(8)

        self._live_table = QTableWidget()
        self._live_table.setColumnCount(4)
        self._live_table.setHorizontalHeaderLabels(
            ["Time", "File", "Result", "Category"]
        )
        self._live_table.horizontalHeader().setSectionResizeMode(
            0, self._live_table.horizontalHeader().ResizeMode.ResizeToContents
        )
        self._live_table.horizontalHeader().setSectionResizeMode(
            1, self._live_table.horizontalHeader().ResizeMode.Stretch
        )
        self._live_table.horizontalHeader().setSectionResizeMode(
            2, self._live_table.horizontalHeader().ResizeMode.ResizeToContents
        )
        self._live_table.horizontalHeader().setSectionResizeMode(
            3, self._live_table.horizontalHeader().ResizeMode.ResizeToContents
        )
        self._live_table.setAlternatingRowColors(True)
        self._live_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._live_table.verticalHeader().setVisible(False)
        self._live_table.setFixedHeight(150)
        root.addWidget(self._live_table)

        # Recent activity header
        act_header = QHBoxLayout()
        section_lbl = QLabel("RECENT ACTIVITY")
        section_lbl.setObjectName("section_header")
        act_header.addWidget(section_lbl)
        act_header.addStretch()
        self._refresh_btn = QPushButton("Refresh")
        self._refresh_btn.setObjectName("secondary_btn")
        self._refresh_btn.setFixedHeight(28)
        self._refresh_btn.clicked.connect(self.refresh_stats)
        act_header.addWidget(self._refresh_btn)
        root.addLayout(act_header)
        root.addSpacing(10)

        # Activity table
        self._activity_table = QTableWidget()
        self._activity_table.setColumnCount(4)
        self._activity_table.setHorizontalHeaderLabels(
            ["File", "Category", "Status", "Time"]
        )
        self._activity_table.horizontalHeader().setStretchLastSection(False)
        self._activity_table.horizontalHeader().setSectionResizeMode(
            0, self._activity_table.horizontalHeader().ResizeMode.Stretch
        )
        self._activity_table.horizontalHeader().setSectionResizeMode(
            1, self._activity_table.horizontalHeader().ResizeMode.ResizeToContents
        )
        self._activity_table.horizontalHeader().setSectionResizeMode(
            2, self._activity_table.horizontalHeader().ResizeMode.ResizeToContents
        )
        self._activity_table.horizontalHeader().setSectionResizeMode(
            3, self._activity_table.horizontalHeader().ResizeMode.ResizeToContents
        )
        self._activity_table.setAlternatingRowColors(True)
        self._activity_table.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows
        )
        self._activity_table.setEditTriggers(
            QTableWidget.EditTrigger.NoEditTriggers
        )
        self._activity_table.verticalHeader().setVisible(False)
        self._activity_table.setMinimumHeight(240)
        self._activity_table.setSizePolicy(
            QSizePolicy.Expanding, QSizePolicy.Expanding
        )
        root.addWidget(self._activity_table)

        root.addStretch()
        scroll.setWidget(content)
        outer.addWidget(scroll)

    @staticmethod
    def _make_stat_card(value: str, label: str) -> QFrame:
        card = QFrame()
        card.setObjectName("stat_card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(4)

        val_lbl = QLabel(value)
        val_lbl.setObjectName("stat_value")
        val_lbl.setProperty("_value_label", True)

        lbl_lbl = QLabel(label)
        lbl_lbl.setObjectName("stat_label")

        layout.addWidget(val_lbl)
        layout.addWidget(lbl_lbl)
        return card

    def _get_value_label(self, card: QFrame) -> Optional[QLabel]:
        for child in card.findChildren(QLabel):
            if child.property("_value_label"):
                return child
        return None

    # ── Monitoring ────────────────────────────────────────────────────────────

    def _build_monitor_card(self) -> Optional[QFrame]:
        if self._monitoring is None:
            return None

        card = QFrame()
        card.setObjectName("stat_card")
        layout = QHBoxLayout(card)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(12)

        self._monitor_dot = QLabel("⬤")
        self._monitor_dot.setObjectName("status_dot_off")

        col = QVBoxLayout()
        col.setSpacing(2)
        self._monitor_status_lbl = QLabel("Monitoring: Off")
        self._monitor_status_lbl.setObjectName("stat_value")
        self._monitor_pending_lbl = QLabel("Automatic organization of new downloads")
        self._monitor_pending_lbl.setObjectName("muted_label")
        col.addWidget(self._monitor_status_lbl)
        col.addWidget(self._monitor_pending_lbl)

        self._monitor_toggle_btn = QPushButton("Start Monitoring")
        self._monitor_toggle_btn.setObjectName("secondary_btn")
        self._monitor_toggle_btn.setFixedHeight(32)
        self._monitor_toggle_btn.setCursor(Qt.PointingHandCursor)
        self._monitor_toggle_btn.clicked.connect(self._toggle_monitoring)

        layout.addWidget(self._monitor_dot)
        layout.addLayout(col)
        layout.addStretch()
        layout.addWidget(self._monitor_toggle_btn)
        return card

    def _setup_monitoring(self) -> None:
        if self._monitoring is None:
            return
        self.monitor_event_received.connect(self._on_monitor_event)
        self.monitor_status_changed.connect(self._on_monitor_status)
        self._monitoring.add_event_listener(self._relay_monitor_event)
        self._monitoring.add_status_listener(self._relay_monitor_status)
        self._on_monitor_status(
            self._monitoring.is_running, self._monitoring.watched_count
        )

    def _relay_monitor_event(self, event: MonitorEvent) -> None:
        # Called from a background thread — re-emit as a Qt signal.
        self.monitor_event_received.emit(event)

    def _relay_monitor_status(self, running: bool, watched: int) -> None:
        self.monitor_status_changed.emit(running, watched)

    def _on_monitor_status(self, running: bool, watched: int) -> None:
        dot = getattr(self, "_monitor_dot", None)
        if dot is None:
            return
        if running:
            self._monitor_status_lbl.setText(
                f"Monitoring: On — {watched} folder(s)"
            )
            dot.setObjectName("status_dot_on")
            self._monitor_toggle_btn.setText("Stop Monitoring")
            self._monitor_toggle_btn.setObjectName("danger_btn")
        else:
            self._monitor_status_lbl.setText("Monitoring: Off")
            dot.setObjectName("status_dot_off")
            self._monitor_toggle_btn.setText("Start Monitoring")
            self._monitor_toggle_btn.setObjectName("secondary_btn")

        for widget in (dot, self._monitor_toggle_btn):
            widget.style().unpolish(widget)
            widget.style().polish(widget)
        self._update_pending_label()

    def _on_monitor_event(self, event: MonitorEvent) -> None:
        if event.success and event.should_review:
            status, colour = "Review", "#d29922"
        elif event.success and not event.skipped:
            status, colour = "Moved", "#3fb950"
        elif event.skipped:
            status, colour = "Skipped", "#d29922"
        else:
            status, colour = "Failed", "#f85149"

        self._live_table.insertRow(0)
        values = [
            event.timestamp.strftime("%H:%M:%S"),
            event.filename,
            status,
            event.category_path or "—",
        ]
        for col, text in enumerate(values):
            item = QTableWidgetItem(text)
            item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            if col == 2:
                item.setForeground(QColor(colour))
            if col == 1:
                item.setToolTip(f"{event.watch_root} — {event.detail}")
            self._live_table.setItem(0, col, item)

        while self._live_table.rowCount() > 100:
            self._live_table.removeRow(self._live_table.rowCount() - 1)

        self._live_count_lbl.setText(
            f"{self._live_table.rowCount()} event(s) this session"
        )
        self.refresh_stats()

    def _update_pending_label(self) -> None:
        if self._monitoring is None or not hasattr(self, "_monitor_pending_lbl"):
            return
        if self._monitoring.is_running:
            pending = self._monitoring.pending_count()
            self._monitor_pending_lbl.setText(
                f"Watching • {pending} file(s) stabilizing"
            )
        else:
            self._monitor_pending_lbl.setText(
                "Automatic organization of new downloads"
            )

    def _toggle_monitoring(self) -> None:
        if self._monitoring is None:
            return
        if self._monitoring.is_running:
            self._monitoring.stop()
            self._cfg.set("monitoring_enabled", False)
            return

        if not self._service.get_watched_directories():
            QMessageBox.warning(
                self, "No Watched Directories",
                "Add a directory to watch in Settings before starting monitoring.",
            )
            return
        self._monitoring.start()
        self._cfg.set("monitoring_enabled", True)

    # ── Data refresh ──────────────────────────────────────────────────────────

    def refresh_stats(self) -> None:
        stats = self._service.get_history_stats()
        total   = stats.get("success", 0)
        errors  = stats.get("failed",  0)
        review  = self._service.get_review_count()

        # Count today's successes
        today_count = 0
        for op in self._service.get_recent_history(500):
            if (
                op.status == OperationStatus.SUCCESS
                and op.timestamp.date() == date.today()
            ):
                today_count += 1

        def _set(card: QFrame, v: str) -> None:
            lbl = self._get_value_label(card)
            if lbl:
                lbl.setText(v)

        _set(self._card_total,  str(total))
        _set(self._card_today,  str(today_count))
        _set(self._card_review, str(review))
        _set(self._card_errors, str(errors))

        self._populate_activity_table()
        self._chart.set_data(self._service.get_category_counts(8))
        self._update_pending_label()

    def _populate_activity_table(self) -> None:
        recent = self._service.get_recent_history(20)
        self._activity_table.setRowCount(len(recent))

        STATUS_COLOURS = {
            "success": "#3fb950",
            "failed":  "#f85149",
            "skipped": "#d29922",
            "undone":  "#8b949e",
            "pending": "#8b949e",
        }

        for row, op in enumerate(recent):
            items = [
                op.filename,
                op.category_path or "—",
                op.status.value.capitalize(),
                op.timestamp.strftime("%H:%M  %d %b"),
            ]
            for col, text in enumerate(items):
                item = QTableWidgetItem(text)
                item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                if col == 2:  # Status column — coloured
                    colour = STATUS_COLOURS.get(op.status.value, "#8b949e")
                    item.setForeground(
                        __import__("PySide6.QtGui", fromlist=["QColor"]).QColor(colour)
                    )
                self._activity_table.setItem(row, col, item)

    # ── Organize workflow ─────────────────────────────────────────────────────

    def _on_organize_clicked(self) -> None:
        self.start_organize(confirm=True)

    def start_organize(self, confirm: bool = True) -> None:
        watch_dirs = self._service.get_watched_directories()
        if not watch_dirs:
            if confirm:
                QMessageBox.warning(
                    self, "No Watched Directories",
                    "No directories are being monitored.\n\n"
                    "Go to Settings → Watched Directories and add a folder.",
                )
            return

        if confirm:
            dir_list = "\n".join(f"  • {d}" for d in watch_dirs)
            reply = QMessageBox.question(
                self, "Organize Existing Files",
                f"SmartSort will organize files in:\n\n{dir_list}\n\n"
                "Files already in subfolders will not be touched.\n"
                "Continue?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return

        self._start_worker()

    def _start_worker(self) -> None:
        self._organize_btn.setEnabled(False)
        self._progress_frame.setVisible(True)
        self._progress_bar.setValue(0)
        self._prog_label.setText("Starting…")

        self._worker = _OrganizeWorker(self._service, self)
        self._worker.progress_update.connect(self._on_progress)
        self._worker.completed.connect(self._on_completed)
        self._worker.error_occurred.connect(self._on_worker_error)
        self._worker.start()

    def _on_progress(self, prog: OrganizeProgress) -> None:
        pct = int(prog.files_processed / max(prog.files_total, 1) * 100)
        self._progress_bar.setValue(pct)
        status = "✓" if prog.success else "✗"
        self._prog_label.setText(
            f"{status}  {prog.filename}  "
            f"({prog.files_processed}/{prog.files_total})"
        )

    def _on_completed(self, success: int, total: int) -> None:
        self._organize_btn.setEnabled(True)
        self._progress_frame.setVisible(False)
        self._progress_bar.setValue(100)
        self.refresh_stats()

        if total == 0:
            QMessageBox.information(
                self, "Nothing to Organize",
                "No files were found in the watched directories\n"
                "(or all files are in subfolders already).",
            )
        else:
            QMessageBox.information(
                self, "Done",
                f"Organized {success} of {total} file(s) successfully.",
            )

    def _on_worker_error(self, msg: str) -> None:
        self._organize_btn.setEnabled(True)
        self._progress_frame.setVisible(False)
        QMessageBox.warning(self, "Organization Error", msg)

    def _on_cancel_clicked(self) -> None:
        if self._worker and self._worker.isRunning():
            self._worker.cancel()
            self._prog_label.setText("Cancelling…")
            self._cancel_btn.setEnabled(False)
