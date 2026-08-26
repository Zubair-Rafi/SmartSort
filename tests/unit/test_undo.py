"""Milestone 6 undo, conflict handling, and history-persistence tests."""
from __future__ import annotations
from datetime import datetime
from pathlib import Path

from app.core.history.history_service import HistoryService
from app.database.db import Database
from app.database.models import FileOperation, OperationStatus


def _record_success(
    db: Database,
    original: Path,
    destination: Path,
    status: OperationStatus = OperationStatus.SUCCESS,
) -> int:
    return db.record_operation(FileOperation(
        filename=destination.name,
        original_path=str(original),
        watch_path=str(original.parent),
        timestamp=datetime.now(),
        status=status,
        destination_path=str(destination),
    ))


class TestUndo:
    def test_undo_restores_original_location(
        self, tmp_db: Database, tmp_path: Path
    ) -> None:
        original = tmp_path / "Downloads" / "report.pdf"
        original.parent.mkdir(parents=True)
        destination = tmp_path / "Documents" / "report.pdf"
        destination.parent.mkdir(parents=True)
        destination.write_text("moved content", encoding="utf-8")
        op_id = _record_success(tmp_db, original, destination)

        history = HistoryService(tmp_db)
        success, message = history.undo(op_id)

        assert success, message
        assert original.read_text(encoding="utf-8") == "moved content"
        assert not destination.exists()
        assert tmp_db.get_operation(op_id).status == OperationStatus.UNDONE

    def test_undo_conflict_is_renamed(
        self, tmp_db: Database, tmp_path: Path
    ) -> None:
        original = tmp_path / "Downloads" / "report.pdf"
        original.parent.mkdir(parents=True)
        destination = tmp_path / "Documents" / "report.pdf"
        destination.parent.mkdir(parents=True)
        destination.write_text("new version", encoding="utf-8")
        op_id = _record_success(tmp_db, original, destination)

        original.write_text("existing file", encoding="utf-8")

        history = HistoryService(tmp_db)
        success, message = history.undo(op_id)

        assert success, message
        assert "Renamed" in message
        assert original.read_text(encoding="utf-8") == "existing file"
        assert (original.parent / "report (1).pdf").read_text(
            encoding="utf-8"
        ) == "new version"
        assert not destination.exists()

    def test_undo_recreates_missing_original_directory(
        self, tmp_db: Database, tmp_path: Path
    ) -> None:
        original = tmp_path / "Gone" / "Nested" / "report.pdf"
        destination = tmp_path / "Documents" / "report.pdf"
        destination.parent.mkdir(parents=True)
        destination.write_text("data", encoding="utf-8")
        op_id = _record_success(tmp_db, original, destination)

        history = HistoryService(tmp_db)
        success, message = history.undo(op_id)

        assert success, message
        assert original.parent.is_dir()
        assert original.read_text(encoding="utf-8") == "data"

    def test_undo_fails_when_destination_missing(
        self, tmp_db: Database, tmp_path: Path
    ) -> None:
        original = tmp_path / "Downloads" / "report.pdf"
        original.parent.mkdir(parents=True)
        destination = tmp_path / "Documents" / "report.pdf"
        destination.parent.mkdir(parents=True)
        destination.write_text("data", encoding="utf-8")
        op_id = _record_success(tmp_db, original, destination)

        destination.unlink()

        history = HistoryService(tmp_db)
        success, message = history.undo(op_id)

        assert success is False
        assert "no longer exists" in message.lower()
        assert tmp_db.get_operation(op_id).status == OperationStatus.SUCCESS

    def test_only_successful_operations_can_be_undone(
        self, tmp_db: Database, tmp_path: Path
    ) -> None:
        original = tmp_path / "Downloads" / "report.pdf"
        destination = tmp_path / "Documents" / "report.pdf"
        destination.parent.mkdir(parents=True)
        destination.write_text("data", encoding="utf-8")
        op_id = _record_success(
            tmp_db, original, destination, status=OperationStatus.FAILED
        )

        history = HistoryService(tmp_db)
        success, message = history.undo(op_id)

        assert success is False
        assert "only 'success'" in message

    def test_second_undo_is_rejected(
        self, tmp_db: Database, tmp_path: Path
    ) -> None:
        original = tmp_path / "Downloads" / "report.pdf"
        original.parent.mkdir(parents=True)
        destination = tmp_path / "Documents" / "report.pdf"
        destination.parent.mkdir(parents=True)
        destination.write_text("data", encoding="utf-8")
        op_id = _record_success(tmp_db, original, destination)

        history = HistoryService(tmp_db)
        assert history.undo(op_id)[0] is True
        success, message = history.undo(op_id)

        assert success is False
        assert "undone" in message


class TestPersistentHistory:
    def test_operations_survive_database_reopen(self, tmp_path: Path) -> None:
        db_path = tmp_path / "persistent.db"
        destination = tmp_path / "Documents" / "report.pdf"
        destination.parent.mkdir(parents=True)
        destination.write_text("data", encoding="utf-8")

        db = Database(db_path)
        op_id = _record_success(
            db, tmp_path / "Downloads" / "report.pdf", destination
        )
        db.close()

        reopened = Database(db_path)
        try:
            op = reopened.get_operation(op_id)
            assert op is not None
            assert op.filename == "report.pdf"
            assert op.status == OperationStatus.SUCCESS
            assert op.destination_path == str(destination)
        finally:
            reopened.close()
