"""
Watchdog integration.

Watchdog transparently selects the correct native backend per OS:
  - Windows : ReadDirectoryChangesW (WindowsApiObserver)
  - Linux   : inotify (InotifyObserver)
  - macOS   : FSEvents / kqueue

We wrap a single Observer that can watch several directories (non-recursive).
Raw events are normalised into FileEvent objects and pushed onto an
EventQueue; no classification work happens on the Watchdog thread.

OS Concept: kernel event notification.  Rather than polling directories for
changes (wasteful), the OS notifies us when the directory's state changes —
this is the same mechanism behind inotify/ReadDirectoryChangesW/FSEvents.
"""
from __future__ import annotations
import threading
from pathlib import Path
from typing import Iterable, Optional

from app.core.monitoring.event_queue import EventKind, EventQueue, FileEvent
from app.utils.logging_setup import get_logger

logger = get_logger(__name__)

try:  # pragma: no cover - import guard
    from watchdog.events import FileSystemEvent, FileSystemEventHandler
    from watchdog.observers import Observer

    _WATCHDOG_AVAILABLE = True
except ImportError:  # pragma: no cover - watchdog is a runtime dependency
    _WATCHDOG_AVAILABLE = False
    FileSystemEventHandler = object  # type: ignore[assignment,misc]
    FileSystemEvent = object  # type: ignore[assignment,misc]
    Observer = None  # type: ignore[assignment]


def watchdog_available() -> bool:
    return _WATCHDOG_AVAILABLE


class _SmartSortEventHandler(FileSystemEventHandler):
    """Translates Watchdog events into normalised FileEvents."""

    def __init__(self, watch_root: Path, event_queue: EventQueue) -> None:
        super().__init__()
        self._root = watch_root
        self._queue = event_queue

    def on_created(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._emit(EventKind.CREATED, event.src_path)

    def on_modified(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._emit(EventKind.MODIFIED, event.src_path)

    def on_moved(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._emit(
                EventKind.MOVED,
                event.src_path,
                dest_path=getattr(event, "dest_path", None),
            )

    def on_deleted(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._emit(EventKind.DELETED, event.src_path)

    def _emit(
        self,
        kind: EventKind,
        src_path: str,
        dest_path: Optional[str] = None,
    ) -> None:
        try:
            event = FileEvent(
                kind=kind,
                path=Path(src_path),
                watch_root=self._root,
                dest_path=Path(dest_path) if dest_path else None,
            )
            self._queue.put(event)
        except Exception as exc:  # pragma: no cover - defensive
            logger.error("Failed to queue filesystem event: %s", exc)


class WatcherManager:
    """
    Owns a single Watchdog Observer and schedules non-recursive watches for
    one or more directories on it.
    """

    def __init__(self, event_queue: EventQueue) -> None:
        self._queue = event_queue
        self._lock = threading.Lock()
        self._observer = None
        self._watched: set[str] = set()

    @property
    def watched_paths(self) -> list[Path]:
        with self._lock:
            return [Path(p) for p in self._watched]

    def start(self, paths: Iterable[Path]) -> list[Path]:
        """
        Begin watching *paths*.  Returns the list of directories actually
        watched (non-existent paths are skipped with a warning).
        """
        if not _WATCHDOG_AVAILABLE:
            raise RuntimeError(
                "The 'watchdog' package is not installed. "
                "Install it with: pip install watchdog"
            )

        scheduled: list[Path] = []
        with self._lock:
            if self._observer is None:
                self._observer = Observer()

            for raw in paths:
                path = Path(raw)
                try:
                    key = str(path.resolve())
                except OSError:
                    key = str(path)

                if key in self._watched:
                    scheduled.append(path)
                    continue

                if not path.is_dir():
                    logger.warning("Skipping watch path (not a directory): %s", path)
                    continue

                handler = _SmartSortEventHandler(path, self._queue)
                self._observer.schedule(handler, str(path), recursive=False)
                self._watched.add(key)
                scheduled.append(path)
                logger.info("Watching directory: %s", path)

            if not self._observer.is_alive():
                self._observer.start()

        return scheduled

    def stop(self) -> None:
        """Stop the observer and clear the watched set."""
        with self._lock:
            observer = self._observer
            self._observer = None
            self._watched.clear()

        if observer is not None:
            try:
                observer.stop()
                observer.join(timeout=5.0)
            except Exception as exc:  # pragma: no cover - defensive
                logger.warning("Error stopping filesystem observer: %s", exc)

    def is_running(self) -> bool:
        with self._lock:
            return self._observer is not None and self._observer.is_alive()
