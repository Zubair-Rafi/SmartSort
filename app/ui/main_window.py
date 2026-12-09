"""
Main application window.

Layout:
  ┌──────────┬──────────────────────────────────┐
  │          │                                   │
  │ Sidebar  │      QStackedWidget               │
  │  nav     │      (6 views)                    │
  │          │                                   │
  │ [● Mon]  │                                   │
  └──────────┴──────────────────────────────────┘

Navigation is driven by QPushButton items in the sidebar; clicking
a button switches the QStackedWidget to the corresponding panel and
updates the active visual state on all nav buttons.
"""
from __future__ import annotations
from typing import Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton,
    QSizePolicy, QStackedWidget, QVBoxLayout, QWidget, QMainWindow,
)

from app.database.db import Database
from app.services.monitoring_service import MonitoringService
from app.services.organizer_service import OrganizerService
from app.ui.categories_view import CategoriesView
from app.ui.dashboard import DashboardView
from app.ui.history_view import HistoryView
from app.ui.review_queue import ReviewQueueView
from app.ui.rules_view import RulesView
from app.ui.settings_view import SettingsView
from app.ui.tray_icon import TrayIcon
from app.utils.config import AppConfig
from app.utils.logging_setup import get_logger

logger = get_logger(__name__)


# ── Nav item definition ───────────────────────────────────────────────────────

_NAV_ITEMS: list[tuple[str, str]] = [
    ("dashboard",  "⬛  Dashboard"),
    ("history",    "📋  History"),
    ("categories", "🗂  Categories"),
    ("rules",      "⚙️  Rules"),
    ("review",     "🔍  Review Queue"),
    ("settings",   "⚙  Settings"),
]


class NotificationBanner(QFrame):
    """Dismissible in-app banner for monitoring results and errors."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("notification_banner")
        self.setProperty("level", "info")
        self.setVisible(False)

        row = QHBoxLayout(self)
        row.setContentsMargins(14, 9, 10, 9)
        row.setSpacing(10)

        self._label = QLabel()
        self._label.setObjectName("notification_text")
        self._label.setWordWrap(True)
        row.addWidget(self._label, 1)

        close_btn = QPushButton("✕")
        close_btn.setObjectName("notification_close")
        close_btn.setFixedSize(24, 24)
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.clicked.connect(self.hide)
        row.addWidget(close_btn, 0, Qt.AlignTop)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def show_message(
        self, text: str, level: str = "info", timeout: int = 6000
    ) -> None:
        self.setProperty("level", level or "info")
        self._label.setText(text)
        self.style().unpolish(self)
        self.style().polish(self)
        self.setVisible(True)
        if timeout > 0:
            self._timer.start(timeout)
        else:
            self._timer.stop()

    def clear(self) -> None:
        self._timer.stop()
        self.hide()


class MainWindow(QMainWindow):
    """Primary application window."""

    notification_requested = Signal(str, str)

    def __init__(
        self,
        db: Database,
        service: OrganizerService,
        monitoring: Optional[MonitoringService] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._db = db
        self._service = service
        self._monitoring = monitoring
        self._nav_buttons: list[QPushButton] = []
        self._tray: Optional[TrayIcon] = None
        self._tray_hint_shown = False
        self._force_quit = False

        self.setWindowTitle("SmartSort — Intelligent Download Organizer")
        self.setMinimumSize(980, 660)
        self.resize(1160, 740)

        self._build_ui()
        self._setup_tray()
        self._navigate_to(0)   # Start on Dashboard

        self.notification_requested.connect(self._show_notification)
        self._setup_monitoring()
        self._maybe_startup_organize()

    # ── Layout construction ───────────────────────────────────────────────────

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        main_row = QHBoxLayout(central)
        main_row.setContentsMargins(0, 0, 0, 0)
        main_row.setSpacing(0)

        # Left sidebar
        sidebar = self._build_sidebar()
        main_row.addWidget(sidebar)

        # Vertical divider
        divider = QFrame()
        divider.setObjectName("h_divider")
        divider.setFrameShape(QFrame.VLine)
        divider.setFixedWidth(1)
        # Divider styling comes from the stylesheet
        main_row.addWidget(divider)

        # Right: stacked views
        self._stack = QStackedWidget()
        self._stack.setObjectName("content_area")
        self._stack.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        # Instantiate all views
        self._dashboard_view  = DashboardView(self._service, self._monitoring)
        self._history_view    = HistoryView(self._service)
        self._categories_view = CategoriesView(self._db, self._service)
        self._rules_view      = RulesView(self._db, self._service)
        self._review_view     = ReviewQueueView(self._service)
        self._settings_view   = SettingsView(self._db)

        for view in (
            self._dashboard_view,
            self._history_view,
            self._categories_view,
            self._rules_view,
            self._review_view,
            self._settings_view,
        ):
            self._stack.addWidget(view)

        # Right column: notification banner above the stacked views
        self._banner = NotificationBanner()
        right_column = QWidget()
        right_layout = QVBoxLayout(right_column)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)
        right_layout.addWidget(self._banner)
        right_layout.addWidget(self._stack, 1)
        main_row.addWidget(right_column, 1)

        # Cross-view signals
        self._history_view.undo_performed.connect(self._dashboard_view.refresh_stats)
        self._review_view.review_resolved.connect(self._dashboard_view.refresh_stats)
        self._review_view.review_resolved.connect(self._history_view.refresh)
        self._settings_view.watched_dirs_changed.connect(self._on_dirs_changed)

    def _build_sidebar(self) -> QFrame:
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(220)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(12, 20, 12, 12)
        layout.setSpacing(2)

        # Logo / app title
        logo_area = QVBoxLayout()
        logo_area.setSpacing(2)
        app_name = QLabel("SmartSort")
        app_name.setObjectName("app_title")
        tagline = QLabel("Intelligent Organizer")
        tagline.setObjectName("app_subtitle")
        logo_area.addWidget(app_name)
        logo_area.addWidget(tagline)
        layout.addLayout(logo_area)
        layout.addSpacing(20)

        # Divider
        div = QFrame()
        div.setObjectName("h_divider")
        div.setFrameShape(QFrame.HLine)
        div.setFixedHeight(1)
        layout.addWidget(div)
        layout.addSpacing(8)

        # Nav buttons
        for idx, (_, label) in enumerate(_NAV_ITEMS):
            btn = QPushButton(label)
            btn.setObjectName("nav_btn")
            btn.setCheckable(False)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            btn.setFixedHeight(38)
            btn.setProperty("active", "false")
            btn.clicked.connect(lambda checked=False, i=idx: self._navigate_to(i))
            layout.addWidget(btn)
            self._nav_buttons.append(btn)

        layout.addStretch()

        # Status indicator
        self._status_label = QLabel("⬛  Monitoring: Off")
        self._status_label.setObjectName("status_badge")
        self._status_label.setWordWrap(True)
        layout.addWidget(self._status_label)

        return sidebar

    # ── Navigation ────────────────────────────────────────────────────────────

    def _setup_tray(self) -> None:
        if not TrayIcon.is_available():
            logger.info("System tray unavailable; closing will exit.")
            return
        try:
            self._tray = TrayIcon(self)
        except Exception:
            logger.exception("Failed to initialise system tray icon.")
            self._tray = None
            return
        self._tray.show_requested.connect(self._restore_window)
        self._tray.organize_requested.connect(self._organize_from_tray)
        self._tray.quit_requested.connect(self._quit_from_tray)
        self._tray.set_tooltip("SmartSort - Intelligent Download Organizer")
        self._tray.show()

    def _restore_window(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _organize_from_tray(self) -> None:
        self._restore_window()
        self._navigate_to(0)
        QTimer.singleShot(
            0, lambda: self._dashboard_view.start_organize(confirm=True)
        )

    def _quit_from_tray(self) -> None:
        self._force_quit = True
        self.close()

    def _navigate_to(self, index: int) -> None:
        self._stack.setCurrentIndex(index)
        for i, btn in enumerate(self._nav_buttons):
            is_active = (i == index)
            btn.setProperty("active", "true" if is_active else "false")
            # Force Qt to re-evaluate the property-based stylesheet rule
            btn.style().unpolish(btn)
            btn.style().polish(btn)

        # Refresh the active view when switching to it
        view = self._stack.currentWidget()
        if hasattr(view, "refresh"):
            view.refresh()  # type: ignore[union-attr]

    # ── Monitoring ────────────────────────────────────────────────────────────

    def _setup_monitoring(self) -> None:
        """Register for status updates and auto-start if configured."""
        if self._monitoring is None:
            return

        self._monitoring.add_status_listener(self._on_monitor_status)
        self._monitoring.add_event_listener(self._on_monitor_event_notification)
        self._on_monitor_status(
            self._monitoring.is_running, self._monitoring.watched_count
        )

        cfg = AppConfig.instance()
        if cfg.get("monitoring_enabled", True):
            if self._service.get_watched_directories():
                self._monitoring.start()

    def _on_monitor_status(self, running: bool, watched: int) -> None:
        if not hasattr(self, "_status_label"):
            return
        if running:
            self._status_label.setText(
                f"⬤  Monitoring: On\n{watched} folder(s) watched"
            )
            self._status_label.setObjectName("status_dot_on")
        else:
            self._status_label.setText("⬤  Monitoring: Off")
            self._status_label.setObjectName("status_dot_off")
        self._status_label.style().unpolish(self._status_label)
        self._status_label.style().polish(self._status_label)
        if self._tray is not None:
            state = "On" if running else "Off"
            self._tray.set_tooltip(f"SmartSort - Monitoring: {state}")

    # ── Signal handlers ───────────────────────────────────────────────────────

    def _on_dirs_changed(self) -> None:
        """Called when watched directories are added/removed in Settings."""
        logger.info("Watched directories changed — refreshing service.")
        if self._monitoring is not None and self._monitoring.is_running:
            if self._service.get_watched_directories():
                self._monitoring.restart()
            else:
                self._monitoring.stop()
        self._dashboard_view.refresh_stats()

    def _on_monitor_event_notification(self, event) -> None:
        """Turn a MonitorEvent into a banner request (if enabled)."""
        try:
            cfg = AppConfig.instance()
            if not cfg.get("notifications_enabled", True):
                return
            if event.skipped:
                return
            if not event.success:
                if cfg.get("notify_on_error", True):
                    self.notification_requested.emit(
                        f"Could not organize '{event.filename}': {event.detail}",
                        "error",
                    )
                return
            if event.should_review:
                if cfg.get("notify_on_review", True):
                    destination = event.category_path or "the review queue"
                    self.notification_requested.emit(
                        f"'{event.filename}' needs review — suggested "
                        f"{destination}.",
                        "warning",
                    )
                return
            if cfg.get("notify_on_success", False):
                destination = event.category_path or "its destination"
                self.notification_requested.emit(
                    f"Moved '{event.filename}' to {destination}.", "info"
                )
        except Exception:  # pragma: no cover - defensive
            logger.exception("Failed to raise notification for monitor event.")

    def _show_notification(self, text: str, level: str) -> None:
        if hasattr(self, "_banner"):
            self._banner.show_message(text, level)
        if self._tray is not None and not self.isVisible():
            self._tray.notify("SmartSort", text, level)

    def _maybe_startup_organize(self) -> None:
        cfg = AppConfig.instance()
        if not cfg.get("organize_existing_on_startup", False):
            return
        if not self._service.get_watched_directories():
            return
        QTimer.singleShot(
            800,
            lambda: self._dashboard_view.start_organize(confirm=False),
        )

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def closeEvent(self, event: QCloseEvent) -> None:
        if (
            not self._force_quit
            and self._tray is not None
            and bool(AppConfig.instance().get("minimize_to_tray", True))
        ):
            event.ignore()
            self.hide()
            if not self._tray_hint_shown:
                self._tray.notify(
                    "SmartSort",
                    "SmartSort is still running. Use the tray icon to reopen "
                    "or quit.",
                )
                self._tray_hint_shown = True
            logger.info("Window hidden to system tray.")
            return

        logger.info("MainWindow closing — shutting down services.")
        if self._monitoring is not None:
            self._monitoring.stop()
        self._service.shutdown()
        if self._tray is not None:
            self._tray.hide()
        event.accept()
