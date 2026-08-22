"""
SmartSort application entry point.

Bootstrap sequence:
  1. Determine platform-appropriate directories
  2. Initialise logging
  3. Initialise SQLite database
  4. Seed default categories (idempotent)
  5. Register default Downloads directory if no watched dirs exist
  6. Construct OrganizerService
  7. Launch QApplication + MainWindow
"""
from __future__ import annotations
import logging
import sys
import threading

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QMessageBox

from app.database.db import Database
from app.platform import platform
from app.services.category_loader import seed_categories
from app.services.monitoring_service import MonitoringService
from app.services.organizer_service import OrganizerService
from app.ui.main_window import MainWindow
from app.ui.stylesheet import APP_STYLESHEET
from app.utils.config import AppConfig
from app.utils.logging_setup import get_logger, setup_logging


def _bootstrap() -> tuple[Database, OrganizerService, MonitoringService]:
    """
    Set up all application services before any UI is shown.
    Returns the Database, OrganizerService, and MonitoringService instances.
    """
    adapter = platform()

    # Directories
    data_dir   = adapter.get_data_dir()
    log_dir    = adapter.get_log_dir()
    data_dir.mkdir(parents=True, exist_ok=True)

    # Logging
    setup_logging(log_dir)
    logger = get_logger("smartsort.main")
    logger.info("SmartSort starting — platform: %s", adapter.get_platform_name())
    logger.info("Data directory: %s", data_dir)
    logger.info("Config directory: %s", adapter.get_config_dir())

    # Database
    db_path = data_dir / "smartsort.db"
    db = Database(db_path)

    # Seed categories (no-op if already seeded)
    n = seed_categories(db)
    if n:
        logger.info("Seeded %d categories from default JSON.", n)

    # Register default Downloads directory on first run
    cfg = AppConfig.instance()
    if cfg.get("first_run", True):
        downloads = adapter.get_downloads_dir()
        if downloads.exists():
            db.add_watched_directory(str(downloads))
            logger.info("First run — added default watch: %s", downloads)
        cfg.set("first_run", False)

    service = OrganizerService(db)
    monitoring = MonitoringService(service)
    return db, service, monitoring


def _install_exception_hooks() -> None:
    """
    Log unhandled exceptions and keep the UI alive instead of crashing.

    The first unhandled error raises a single modal dialog; later errors are
    written to the rotating log so repeated failures cannot spam the user.
    """
    dialog_shown = False

    def _handle(exc_type, exc, tb) -> None:
        nonlocal dialog_shown
        logging.getLogger("smartsort.crash").critical(
            "Unhandled exception", exc_info=(exc_type, exc, tb)
        )
        if dialog_shown:
            return
        dialog_shown = True
        try:
            QMessageBox.critical(
                None, "Unexpected Error",
                f"SmartSort encountered an unexpected error:\n\n{exc}\n\n"
                "The application will keep running. See the log file for "
                "full details.",
            )
        except Exception:  # pragma: no cover - never crash the handler
            pass

    def _thread_handle(args) -> None:
        name = args.thread.name if args.thread is not None else "unknown"
        logging.getLogger("smartsort.thread").critical(
            "Unhandled exception in thread '%s'", name,
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )

    sys.excepthook = _handle
    threading.excepthook = _thread_handle


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("SmartSort")
    app.setOrganizationName("SmartSort")
    app.setApplicationVersion("0.1.0")

    _install_exception_hooks()

    # Apply stylesheet before any window appears
    app.setStyleSheet(APP_STYLESHEET)

    # Use system default font with a readable size
    font = app.font()
    font.setPointSize(10)
    app.setFont(font)

    try:
        db, service, monitoring = _bootstrap()
    except Exception as exc:
        QMessageBox.critical(
            None, "Startup Error",
            f"SmartSort failed to start:\n\n{exc}\n\n"
            "Please check the log files for details.",
        )
        sys.exit(1)

    window = MainWindow(db, service, monitoring)
    window.show()

    exit_code = app.exec()
    db.close()
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
