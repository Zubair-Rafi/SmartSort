"""Milestone 6 logging configuration tests."""
from __future__ import annotations
import logging
import logging.handlers
from pathlib import Path

from app.utils.logging_setup import get_logger, setup_logging


def test_setup_logging_creates_rotating_file(tmp_path: Path) -> None:
    root = logging.getLogger()
    before = set(root.handlers)
    old_level = root.level
    try:
        setup_logging(tmp_path, logging.INFO)

        handler = next(
            h for h in root.handlers
            if isinstance(h, logging.handlers.RotatingFileHandler)
        )
        assert handler.maxBytes == 5 * 1024 * 1024
        assert handler.backupCount == 3

        get_logger("smartsort.test").info("rotation marker")
        handler.flush()

        log_file = tmp_path / "smartsort.log"
        assert log_file.exists()
        assert "rotation marker" in log_file.read_text(encoding="utf-8")
    finally:
        for handler in list(root.handlers):
            if handler not in before:
                root.removeHandler(handler)
                handler.close()
        root.setLevel(old_level)
