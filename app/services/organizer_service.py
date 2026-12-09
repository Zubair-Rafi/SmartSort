"""
Top-level file organization coordinator.

OS Concepts demonstrated:
  - Directory traversal with os.scandir (returns DirEntry with cached stat)
  - Concurrent processing via ThreadPoolExecutor (bounded worker pool)
  - Thread-safe queuing and per-path locking
  - File permission checks before any operation
"""
from __future__ import annotations
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional
from uuid import uuid4

from app.core.classification.catalog import category_destinations
from app.core.classification.pipeline import ClassificationPipeline
from app.core.file_ops.conflict import ConflictStrategy
from app.core.file_ops.mover import MoveResult, safe_move
from app.core.history.history_service import HistoryService
from app.core.rules.built_in_rules import default_rules
from app.core.rules.rule_engine import RuleContext, RuleEngine, RuleMatch
from app.core.sync.locks import global_path_locks
from app.database.db import Database
from app.database.models import (
    ClassificationMethod, ClassificationResult, FileOperation, Rule,
)
from app.utils.config import AppConfig
from app.utils.logging_setup import get_logger
from app.utils.path_utils import is_temp_file, safe_resolve

logger = get_logger(__name__)


@dataclass
class OrganizeProgress:
    """Emitted to the UI after each file is processed."""
    filename: str
    category_path: Optional[str]
    success: bool
    skipped: bool
    error: Optional[str]
    files_processed: int
    files_total: int
    should_review: bool = False


class OrganizerService:
    """
    Coordinates classification → safe_move → history for a set of files.

    In Milestone 1 this is driven manually via organize_existing_files().
    In Milestone 2 it will also consume events from the Watchdog monitor.
    """

    def __init__(self, db: Database, config: Optional[Any] = None) -> None:
        self._db = db
        self._history = HistoryService(db)
        cfg = config or AppConfig.instance()
        self._cfg = cfg
        categories = db.get_all_categories()
        self._pipeline = ClassificationPipeline(categories, settings=cfg)
        self._rules = RuleEngine(
            db.get_all_rules(), categories, settings=cfg
        )
        max_workers: int = cfg.get("max_workers", 2)
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="smartsort-worker",
        )

    # ── Queries ────────────────────────────────────────────────────────────────

    def get_watched_directories(self) -> list[Path]:
        return [Path(wd.path) for wd in self._db.get_all_watched_directories()]

    def get_history_stats(self) -> dict[str, int]:
        return self._history.get_stats()

    def get_category_counts(self, limit: int = 12) -> list[tuple[str, int]]:
        return self._db.get_category_counts(limit)

    def get_recent_history(self, limit: int = 100):
        return self._history.get_recent(limit)

    def undo(self, op_id: int) -> tuple[bool, str]:
        return self._history.undo(op_id)

    # ── Review queue ──────────────────────────────────────────────────────────

    def get_review_items(self, limit: int = 200) -> list[FileOperation]:
        return self._history.get_review_items(limit)

    def get_review_count(self) -> int:
        return self._history.count_review()

    def get_category_destinations(self) -> list[str]:
        """Leaf category destinations offered when re-classifying a file."""
        return category_destinations(self._db.get_all_categories())

    def resolve_review(
        self, op_id: int, category_path: str
    ) -> tuple[bool, str]:
        """
        Move a file out of the Review folder into *category_path* and clear
        its review flag.  The move is conflict-safe and confined to the
        original watched root.
        """
        op = self._db.get_operation(op_id)
        if op is None:
            return False, f"Operation ID {op_id} not found."
        if op.destination_path is None:
            return False, "This operation has no recorded file location."

        src = Path(op.destination_path)
        if not src.exists():
            return False, (
                f"File no longer exists at '{src}'.\n"
                "It may have been moved or deleted externally."
            )

        watch_root = Path(op.watch_path)
        dst_dir = safe_resolve(watch_root, category_path)
        if dst_dir is None:
            return False, f"Invalid category destination: {category_path}"

        category = self._db.get_category_by_destination(category_path)
        category_id = category.id if category else None

        with global_path_locks.lock(src):
            move = safe_move(
                src=src,
                dst_dir=dst_dir,
                conflict_strategy=ConflictStrategy.RENAME,
                base_dir=watch_root,
            )

        if not move.success:
            return False, f"Move failed: {move.error}"

        final_path = move.destination or (dst_dir / src.name)
        self._history.resolve_review(
            op_id, final_path, category_id, category_path
        )
        logger.info(
            "Review resolved [op=%d]: '%s' → '%s'",
            op_id, op.filename, category_path,
        )
        return True, f"Moved '{op.filename}' to '{category_path}'."

    def dismiss_review(self, op_id: int) -> tuple[bool, str]:
        op = self._db.get_operation(op_id)
        if op is None:
            return False, f"Operation ID {op_id} not found."
        self._history.dismiss_review(op_id)
        return True, f"Review dismissed for '{op.filename}'."

    # ── Custom rules ──────────────────────────────────────────────────────────

    def get_rules(self) -> list[Rule]:
        return self._db.get_all_rules()

    def save_rule(self, rule: Rule) -> None:
        self._db.upsert_rule(rule)
        self.refresh_rules()

    def delete_rule(self, rule_id: str) -> None:
        self._db.delete_rule(rule_id)
        self.refresh_rules()

    def set_rule_enabled(self, rule_id: str, enabled: bool) -> None:
        self._db.set_rule_enabled(rule_id, enabled)
        self.refresh_rules()

    def load_default_rules(self) -> int:
        """Insert the built-in starter rules (idempotent) and reload the engine."""
        rules = default_rules()
        for rule in rules:
            if self._db.get_rule(rule.id) is None:
                self._db.upsert_rule(rule)
        self.refresh_rules()
        return len(rules)

    def refresh_rules(self) -> None:
        self._rules.refresh(
            self._db.get_all_rules(), self._db.get_all_categories()
        )

    def refresh_categories(self) -> None:
        """Rebuild classifier models after the category tree is edited."""
        categories = self._db.get_all_categories()
        self._pipeline.refresh(categories)
        self._rules.refresh(self._db.get_all_rules(), categories)

    def create_filename_rule(
        self,
        keyword: str,
        category_path: str,
        name: Optional[str] = None,
        priority: int = 100,
    ) -> tuple[bool, str]:
        """Create a ``filename_contains`` rule learned from a correction."""
        keyword = keyword.strip()
        if not keyword:
            return False, "A keyword is required."

        category = self._db.get_category_by_destination(category_path)
        if category is None:
            return False, f"Unknown category destination: {category_path}"

        now = datetime.now()
        rule = Rule(
            id=str(uuid4()),
            name=name or f"{category.name}: contains '{keyword}'",
            priority=priority,
            conditions=[{"type": "filename_contains", "value": keyword}],
            action_category_id=category.id,
            description=(
                f"Created from a Review Queue correction so files whose name "
                f"contains '{keyword}' go to {category_path}."
            ),
            enabled=True,
            created_at=now,
            updated_at=now,
        )
        self.save_rule(rule)
        return True, (
            f"Rule created: filename contains '{keyword}' → {category_path}."
        )

    # ── Classification ─────────────────────────────────────────────────────────

    def classify_file(self, file_path: Path) -> ClassificationResult:
        """
        Classify a file, letting user rules override the automatic pipeline.

        Rules that do not depend on the classifier run first (cheap, no disk
        I/O beyond a stat).  The pipeline then runs, and rules that reference
        its result are evaluated a second time.
        """
        try:
            size = file_path.stat().st_size
        except OSError:
            size = 0

        context = RuleContext(file_path=file_path, size=size)

        early = self._rules.evaluate(context)
        if early is not None:
            return self._rule_result(early)

        result = self._pipeline.classify(file_path)
        context.pipeline_result = result

        late = self._rules.evaluate(context)
        if late is not None:
            return self._rule_result(late)

        return result

    @staticmethod
    def _rule_result(match: RuleMatch) -> ClassificationResult:
        return ClassificationResult(
            category_id=match.category.id,
            category_path=match.category.destination,
            confidence=1.0,
            method=ClassificationMethod.RULE,
            explanation=match.explanation,
            alternatives=[],
            should_review=False,
        )

    def get_destination(self, category_path: str, watch_root: Path) -> Path:
        """Resolve the absolute destination directory for a category."""
        return watch_root / category_path

    # ── Single-file organize ───────────────────────────────────────────────────

    def organize_file(
        self,
        file_path: Path,
        watch_root: Path,
        index: int = 0,
        total: int = 1,
        progress_callback: Optional[Callable[[OrganizeProgress], None]] = None,
    ) -> bool:
        """
        Classify and move one file.  Thread-safe via per-path lock.
        Returns True if the file was successfully moved or skipped.
        """
        with global_path_locks.lock(file_path):
            return self._organize_locked(
                file_path, watch_root, index, total, progress_callback
            )

    def _organize_locked(
        self,
        file_path: Path,
        watch_root: Path,
        index: int,
        total: int,
        progress_callback: Optional[Callable[[OrganizeProgress], None]],
    ) -> bool:
        cfg = self._cfg
        temp_exts: list[str] = cfg.get("temp_extensions", [])

        # Skip temp and missing files
        if is_temp_file(file_path, temp_exts):
            logger.debug("Skipping temp file: %s", file_path.name)
            return False
        if not file_path.exists():
            logger.debug("File gone before processing: %s", file_path)
            return False

        # Classify
        result = self.classify_file(file_path)
        logger.debug(
            "Classified '%s' → %s  (conf=%.2f method=%s)",
            file_path.name, result.category_path, result.confidence, result.method.value,
        )

        # Record pending
        op_id = self._history.record_pending(file_path, watch_root, result)

        # Determine destination. Anything flagged for review is placed in the
        # Review folder so the user can confirm or reclassify it.
        if result.should_review or not result.category_path:
            dst_dir = watch_root / "Review"
        else:
            dst_dir = self.get_destination(result.category_path, watch_root)

        # Move
        move_result = safe_move(
            src=file_path,
            dst_dir=dst_dir,
            conflict_strategy=ConflictStrategy.RENAME,
            base_dir=watch_root,
        )

        # Update history
        progress = OrganizeProgress(
            filename=file_path.name,
            category_path=result.category_path,
            success=False,
            skipped=move_result.skipped,
            error=move_result.error,
            files_processed=index + 1,
            files_total=total,
            should_review=result.should_review or not result.category_path,
        )

        if move_result.success and not move_result.skipped:
            assert move_result.destination is not None
            self._history.mark_success(op_id, move_result.destination)
            progress.success = True
        elif move_result.skipped:
            self._history.mark_skipped(op_id)
            progress.success = True
        else:
            self._history.mark_failed(op_id, move_result.error or "Unknown error")

        if progress_callback:
            progress_callback(progress)

        return progress.success

    # ── Batch organize ─────────────────────────────────────────────────────────

    def organize_existing_files(
        self,
        watch_root: Path,
        progress_callback: Optional[Callable[[OrganizeProgress], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> tuple[int, int]:
        """
        Scan *watch_root* (top-level files only) and organize each file.

        Returns: (success_count, total_count)

        OS Concept: os.scandir() is used instead of Path.iterdir() because
        it returns DirEntry objects that cache stat() results from the OS,
        avoiding an extra system call per entry.
        """
        if not watch_root.exists():
            logger.error("Watch root does not exist: %s", watch_root)
            return 0, 0

        cfg = self._cfg
        temp_exts: list[str] = cfg.get("temp_extensions", [])
        files: list[Path] = []

        try:
            with os.scandir(watch_root) as entries:
                for entry in entries:
                    # DirEntry.is_file() uses the cached type from the OS readdir call
                    if entry.is_file(follow_symlinks=False):
                        p = Path(entry.path)
                        if not is_temp_file(p, temp_exts):
                            files.append(p)
        except PermissionError as exc:
            logger.error("Cannot scan %s: %s", watch_root, exc)
            return 0, 0

        total = len(files)
        if total == 0:
            return 0, 0

        logger.info("Organizing %d file(s) in '%s'", total, watch_root)
        success_count = 0

        for i, file_path in enumerate(files):
            if cancel_event and cancel_event.is_set():
                logger.info("Organization cancelled by user.")
                break
            if self.organize_file(
                file_path, watch_root, i, total, progress_callback
            ):
                success_count += 1

        return success_count, total

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def shutdown(self) -> None:
        self._executor.shutdown(wait=True)
