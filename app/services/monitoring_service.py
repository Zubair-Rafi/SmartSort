"""
Background filesystem monitoring coordinator (Milestone 2).

Threading model
---------------
    ┌────────────────────┐   events    ┌──────────────────────┐
    │ Watchdog Observer  │ ─────────▶  │     EventQueue       │
    │  (native thread)   │             │ (thread-safe, bounded)│
    └────────────────────┘             └──────────┬───────────┘
                                                   │ drain
                                      ┌────────────▼─────────────┐
                                      │  Monitoring consumer     │
                                      │  thread                  │
                                      │  · dedup bursts          │
                                      │  · track stability       │
                                      │  · promote stable files  │
                                      └────────────┬─────────────┘
                                                   │ submit
                                      ┌────────────▼─────────────┐
                                      │  ThreadPoolExecutor      │
                                      │  (bounded worker pool)   │
                                      └────────────┬─────────────┘
                                                   │
                                      OrganizerService.organize_file
                                      (classify → safe_move → history)

OS Concepts demonstrated:
  - Kernel event notification bridged to a userspace producer/consumer queue
  - Bounded worker pool preventing CPU/RAM spikes on simultaneous downloads
  - Single consumer thread → no lock contention on classification
  - Per-path locks (in OrganizerService) prevent duplicate processing
  - Graceful lifecycle: stop signal, sentinel wake-up, thread join
"""
from __future__ import annotations
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from app.core.monitoring.dedup import EventDeduplicator
from app.core.monitoring.event_queue import EventKind, EventQueue, FileEvent
from app.core.monitoring.stability import StabilityChecker, StableFile
from app.core.monitoring.watcher import WatcherManager
from app.services.organizer_service import OrganizerService
from app.utils.config import AppConfig
from app.utils.logging_setup import get_logger

logger = get_logger(__name__)


@dataclass
class MonitorEvent:
    """A single result emitted to the UI after a monitored file is handled."""
    filename: str
    watch_root: str
    success: bool
    skipped: bool
    category_path: Optional[str]
    detail: str
    should_review: bool = False
    timestamp: datetime = field(default_factory=datetime.now)


EventListener = Callable[[MonitorEvent], None]
StatusListener = Callable[[bool, int], None]


class MonitoringService:
    """
    Watches configured directories and automatically organizes files once
    they finish downloading.
    """

    def __init__(
        self,
        organizer_service: OrganizerService,
        config: Optional[AppConfig] = None,
        *,
        lock_probe: Optional[Callable[[Path], bool]] = None,
        clock: Callable[[], float] = time.monotonic,
        event_dedup_window: float = 1.5,
    ) -> None:
        self._organizer = organizer_service
        self._cfg = config or AppConfig.instance()
        self._lock_probe = lock_probe
        self._clock = clock
        self._event_dedup_window = event_dedup_window

        self._state_lock = threading.RLock()
        self._event_listeners: list[EventListener] = []
        self._status_listeners: list[StatusListener] = []

        self._thread: Optional[threading.Thread] = None
        self._executor: Optional[ThreadPoolExecutor] = None
        self._queue: Optional[EventQueue] = None
        self._dedup: Optional[EventDeduplicator] = None
        self._stability: Optional[StabilityChecker] = None
        self._watcher: Optional[WatcherManager] = None

        self._stop = threading.Event()
        self._running = False
        self._watched: list[Path] = []
        self._poll_interval = float(self._cfg.get("stability_poll_interval", 2.0))

    # ── Listeners ─────────────────────────────────────────────────────────────

    def add_event_listener(self, callback: EventListener) -> None:
        with self._state_lock:
            self._event_listeners.append(callback)

    def add_status_listener(self, callback: StatusListener) -> None:
        with self._state_lock:
            self._status_listeners.append(callback)

    # ── Introspection ─────────────────────────────────────────────────────────

    @property
    def is_running(self) -> bool:
        with self._state_lock:
            return self._running

    @property
    def watched_count(self) -> int:
        with self._state_lock:
            return len(self._watched)

    def pending_count(self) -> int:
        stability = self._stability
        return stability.pending_count() if stability is not None else 0

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def start(
        self,
        watch_dirs: Optional[list[Path]] = None,
        *,
        start_watcher: bool = True,
    ) -> bool:
        """
        Begin monitoring.  Returns False if already running.

        *start_watcher* can be disabled to run the consumer/stability pipeline
        without a real OS observer (used by deterministic tests that inject
        events via push_event()).
        """
        with self._state_lock:
            if self._running:
                return False
            dirs = (
                list(watch_dirs)
                if watch_dirs is not None
                else self._organizer.get_watched_directories()
            )
            self._build_runtime()
            self._watched = [Path(d) for d in dirs]
            self._stop.clear()
            self._running = True
            self._thread = threading.Thread(
                target=self._run, name="smartsort-monitor", daemon=True
            )

            if start_watcher and self._watched and self._watcher is not None:
                try:
                    self._watcher.start(self._watched)
                except Exception as exc:  # pragma: no cover - environment dependent
                    logger.error("Failed to start filesystem watcher: %s", exc)

            self._thread.start()

        logger.info(
            "Monitoring started — %d director%s.",
            len(self._watched), "y" if len(self._watched) == 1 else "ies",
        )
        self._notify_status()
        return True

    def stop(self) -> None:
        """Stop monitoring, join the consumer thread, and shut the pool down."""
        with self._state_lock:
            if not self._running:
                return
            self._running = False
            self._stop.set()
            thread = self._thread
            watcher = self._watcher
            queue = self._queue
            executor = self._executor

        if watcher is not None:
            watcher.stop()
        if queue is not None:
            queue.stop()
        if thread is not None:
            thread.join(timeout=5.0)
        if executor is not None:
            executor.shutdown(wait=False)

        with self._state_lock:
            self._thread = None
            self._executor = None

        logger.info("Monitoring stopped.")
        self._notify_status()

    def restart(self) -> None:
        """Re-read watched directories and configuration, then restart."""
        was_running = self.is_running
        if was_running:
            self.stop()
            self.start()
        else:
            self.stop()  # no-op safeguard

    # ── Runtime construction ──────────────────────────────────────────────────

    def _build_runtime(self) -> None:
        lock_probe = self._lock_probe
        if lock_probe is None:
            from app.platform import platform

            lock_probe = platform().is_file_locked

        self._queue = EventQueue()
        self._dedup = EventDeduplicator(
            window=self._event_dedup_window, clock=self._clock
        )
        self._stability = StabilityChecker(
            min_stable_duration=float(self._cfg.get("min_stable_duration", 5.0)),
            temp_extensions=self._cfg.get("temp_extensions", []),
            lock_probe=lock_probe,
            clock=self._clock,
        )
        self._watcher = WatcherManager(self._queue)
        self._executor = ThreadPoolExecutor(
            max_workers=int(self._cfg.get("max_workers", 2)),
            thread_name_prefix="smartsort-monitor",
        )
        self._poll_interval = max(
            0.05, float(self._cfg.get("stability_poll_interval", 2.0))
        )

    # ── Consumer loop ─────────────────────────────────────────────────────────

    def _run(self) -> None:
        queue = self._queue
        assert queue is not None

        last_poll = self._clock()
        while not self._stop.is_set():
            event = queue.get(timeout=0.1)
            if event is not None:
                self._handle_event(event)
                for extra in queue.drain():
                    self._handle_event(extra)

            self._refresh_settings()

            now = self._clock()
            if now - last_poll >= self._poll_interval:
                last_poll = now
                stable = self._stability.evaluate(now) if self._stability else []
                for stable_file in stable:
                    self._submit(stable_file)

    def _refresh_settings(self) -> None:
        """Apply live configuration changes (settings panel) each cycle."""
        stability = self._stability
        if stability is not None:
            stability.update_settings(
                min_stable_duration=float(
                    self._cfg.get("min_stable_duration", 5.0)
                ),
                temp_extensions=self._cfg.get("temp_extensions", []),
            )
        self._poll_interval = max(
            0.05, float(self._cfg.get("stability_poll_interval", 2.0))
        )

    def _handle_event(self, event: FileEvent) -> None:
        if self._stability is None or self._dedup is None:
            return

        if event.kind == EventKind.DELETED:
            self._stability.remove(event.path)
            return

        if event.kind == EventKind.MOVED:
            # A temp file renamed to its final name (e.g. .crdownload → .pdf):
            # stop tracking the old name and register the new one.
            self._stability.remove(event.path)
            dest = event.dest_path
            if dest is None or not self._is_top_level(dest, event.watch_root):
                return
            if not self._dedup.should_process_event(dest):
                return
            self._stability.register(dest, event.watch_root)
            return

        # CREATED / MODIFIED
        path = event.path
        if not self._is_top_level(path, event.watch_root):
            return
        try:
            if not path.is_file():
                return
        except OSError:
            return

        if not self._dedup.should_process_event(path):
            # Still allow a size update so the stability timer stays accurate.
            self._stability.refresh(path)
            return
        self._stability.register(path, event.watch_root)

    @staticmethod
    def _is_top_level(path: Path, root: Path) -> bool:
        try:
            return Path(path).resolve().parent == Path(root).resolve()
        except OSError:
            return Path(path).parent == Path(root)

    def _submit(self, stable_file: StableFile) -> None:
        if self._stop.is_set():
            return
        dedup = self._dedup
        executor = self._executor
        stability = self._stability
        if dedup is None or executor is None:
            return
        if not dedup.begin_processing(stable_file.path):
            return
        try:
            executor.submit(self._process, stable_file, dedup, stability)
        except RuntimeError:  # executor already shut down
            dedup.end_processing(stable_file.path)

    # ── Per-file processing (worker thread) ───────────────────────────────────

    def _process(
        self,
        stable_file: StableFile,
        dedup: EventDeduplicator,
        stability: Optional[StabilityChecker],
    ) -> None:
        captured: dict[str, object] = {}

        def _capture(progress) -> None:  # OrganizeProgress
            captured["progress"] = progress

        success = skipped = False
        category_path: Optional[str] = None
        should_review = False
        detail = ""

        try:
            self._organizer.organize_file(
                stable_file.path,
                stable_file.watch_root,
                progress_callback=_capture,
            )
        except Exception as exc:  # pragma: no cover - defensive
            logger.exception("Error while organizing '%s'", stable_file.path)
            detail = f"Error: {exc}"
        else:
            progress = captured.get("progress")
            if progress is None:
                detail = "File disappeared before it could be processed."
            else:
                success = bool(getattr(progress, "success", False))
                skipped = bool(getattr(progress, "skipped", False))
                category_path = getattr(progress, "category_path", None)
                should_review = bool(getattr(progress, "should_review", False))
                error = getattr(progress, "error", None)
                if error:
                    detail = str(error)
                elif skipped:
                    detail = "Already present at destination — skipped."
                elif success:
                    detail = "Moved"
                else:
                    detail = "Processing failed."
        finally:
            dedup.end_processing(stable_file.path)
            if stability is not None:
                stability.remove(stable_file.path)

        self._notify_event(
            MonitorEvent(
                filename=stable_file.path.name,
                watch_root=str(stable_file.watch_root),
                success=success,
                skipped=skipped,
                category_path=category_path,
                detail=detail,
                should_review=should_review,
            )
        )

    # ── Manual injection (testing / advanced) ─────────────────────────────────

    def push_event(self, event: FileEvent) -> bool:
        """Inject an event directly (used by deterministic integration tests)."""
        with self._state_lock:
            queue = self._queue
        if queue is None:
            return False
        return queue.put(event)

    # ── Notifications ─────────────────────────────────────────────────────────

    def _notify_event(self, event: MonitorEvent) -> None:
        with self._state_lock:
            listeners = list(self._event_listeners)
        for callback in listeners:
            try:
                callback(event)
            except Exception:  # pragma: no cover - listener must not crash us
                logger.exception("Monitor event listener raised an exception")

    def _notify_status(self) -> None:
        with self._state_lock:
            running = self._running
            count = len(self._watched)
            listeners = list(self._status_listeners)
        for callback in listeners:
            try:
                callback(running, count)
            except Exception:  # pragma: no cover
                logger.exception("Monitor status listener raised an exception")
