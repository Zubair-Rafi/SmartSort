"""System tray integration for SmartSort.

Provides a tray icon with quick actions while the main window is hidden.
Monitoring and classification continue running in the background.
"""
from __future__ import annotations
from typing import Optional

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMenu, QStyle, QSystemTrayIcon

from app.utils.logging_setup import get_logger

logger = get_logger(__name__)


class TrayIcon(QObject):
    """Wraps QSystemTrayIcon with SmartSort's menu and notification actions."""

    show_requested = Signal()
    organize_requested = Signal()
    quit_requested = Signal()

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._tray = QSystemTrayIcon(self)
        self._tray.setIcon(self._build_icon())
        self._tray.setToolTip("SmartSort")

        self._menu = QMenu()
        open_action = self._menu.addAction("Open SmartSort")
        open_action.triggered.connect(
            lambda: self.show_requested.emit()
        )

        organize_action = self._menu.addAction("Organize Now")
        organize_action.triggered.connect(
            lambda: self.organize_requested.emit()
        )

        self._menu.addSeparator()
        quit_action = self._menu.addAction("Quit SmartSort")
        quit_action.triggered.connect(
            lambda: self.quit_requested.emit()
        )

        self._tray.setContextMenu(self._menu)
        self._tray.activated.connect(self._on_activated)

    @staticmethod
    def is_available() -> bool:
        """Return whether the desktop environment provides a tray area."""
        return QSystemTrayIcon.isSystemTrayAvailable()

    @staticmethod
    def _build_icon() -> QIcon:
        app = QApplication.instance()
        if app is not None:
            icon = app.windowIcon()
            if not icon.isNull():
                return icon
            style = app.style()
            if style is not None:
                return style.standardIcon(
                    QStyle.StandardPixmap.SP_ComputerIcon
                )
        return QIcon()

    def show(self) -> None:
        self._tray.show()

    def hide(self) -> None:
        self._tray.hide()

    def set_tooltip(self, text: str) -> None:
        self._tray.setToolTip(text)

    def notify(self, title: str, message: str, level: str = "info") -> None:
        """Show an OS notification through the tray icon."""
        icons = {
            "error": QSystemTrayIcon.MessageIcon.Critical,
            "warning": QSystemTrayIcon.MessageIcon.Warning,
        }
        icon = icons.get(level, QSystemTrayIcon.MessageIcon.Information)
        self._tray.showMessage(title, message, icon, 5000)

    def _on_activated(
        self, reason: QSystemTrayIcon.ActivationReason
    ) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.show_requested.emit()
