"""
Download-completion detection ("stability checker").

A file appearing in a watched directory is *not* necessarily ready to move:
browsers write downloads incrementally.  Moving a partially-written file
corrupts it.  A file is considered ready only when all of the following hold:

  * its size has not changed for at least ``min_stable_duration`` seconds;
  * it has existed for at least ``min_stable_duration`` seconds;
  * it does not have a known temporary-download extension
    (``.part``, ``.crdownload``, …);
  * no other process currently holds the file open (platform lock probe).

Temporary-extension files are tracked but never promoted.  When the browser
renames ``file.crdownload`` → ``file.pdf`` the watcher emits a MOVED event,
the temp entry is removed and the final name is registered afresh.

OS Concept: Polling file metadata (stat → size) is a cheap userspace way to
observe an in-progress write; the lock probe uses OS-level semantics
(Windows mandatory locking, POSIX advisory /proc fd inspection) to detect a
held-open file.
"""
from __future__ import annotations
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from app.utils.path_utils import is_temp_file


@dataclass
class PendingFile:
    """A file being watched for stability."""
    path: Path
    watch_root: Path
    first_seen: float
    last_change: float
    last_size: int
    is_temp: bool


@dataclass(frozen=True)
class StableFile:
    """A file that has finished being written and is ready to process."""
    path: Path
    watch_root: Path
    size: int


class StabilityChecker:
    """
    Tracks pending files and promotes them to stable once fully written.

    All public methods are thread-safe, although in normal operation the
    checker is only touched by the single monitoring consumer thread.
    """

    def __init__(
        self,
        min_stable_duration: float = 5.0,
        temp_extensions: Optional[list[str]] = None,
        lock_probe: Optional[Callable[[Path], bool]] = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._min_stable_duration = max(0.0, float(min_stable_duration))
        self._temp_extensions = [e.lower() for e in (temp_extensions or [])]
        self._lock_probe = lock_probe
        self._clock = clock
        self._lock = threading.RLock()
        self._pending: dict[str, PendingFile] = {}

    # ── Configuration ─────────────────────────────────────────────────────────

    def update_settings(
        self,
        min_stable_duration: Optional[float] = None,
        temp_extensions: Optional[list[str]] = None,
    ) -> None:
        """Apply live configuration changes from the Settings panel."""
        with self._lock:
            if min_stable_duration is not None:
                self._min_stable_duration = max(0.0, float(min_stable_duration))
            if temp_extensions is not None:
                self._temp_extensions = [e.lower() for e in temp_extensions]

    @property
    def min_stable_duration(self) -> float:
        return self._min_stable_duration

    # ── Registration ──────────────────────────────────────────────────────────

    @staticmethod
    def _key(path: Path) -> str:
        try:
            return str(Path(path).resolve())
        except OSError:
            return str(path)

    def _size_of(self, path: Path) -> Optional[int]:
        try:
            return path.stat().st_size
        except OSError:
            return None

    def register(self, path: Path, watch_root: Path) -> None:
        """Begin (or refresh) tracking a newly observed file."""
        key = self._key(path)
        now = self._clock()
        size = self._size_of(path)
        if size is None:
            return
        with self._lock:
            existing = self._pending.get(key)
            if existing is None:
                self._pending[key] = PendingFile(
                    path=Path(path),
                    watch_root=Path(watch_root),
                    first_seen=now,
                    last_change=now,
                    last_size=size,
                    is_temp=is_temp_file(Path(path), self._temp_extensions),
                )
            else:
                existing.watch_root = Path(watch_root)
                existing.is_temp = is_temp_file(Path(path), self._temp_extensions)
                if size != existing.last_size:
                    existing.last_size = size
                    existing.last_change = now

    def refresh(self, path: Path) -> None:
        """
        Re-stat a known pending file after a modified event, resetting its
        stability timer if the size changed.
        """
        key = self._key(path)
        now = self._clock()
        with self._lock:
            pending = self._pending.get(key)
            if pending is None:
                return
            size = self._size_of(path)
            if size is None:
                del self._pending[key]
                return
            if size != pending.last_size:
                pending.last_size = size
                pending.last_change = now

    def remove(self, path: Path) -> None:
        """Stop tracking a file (e.g. it was deleted or renamed away)."""
        key = self._key(path)
        with self._lock:
            self._pending.pop(key, None)

    def is_pending(self, path: Path) -> bool:
        with self._lock:
            return self._key(path) in self._pending

    def pending_count(self) -> int:
        with self._lock:
            return len(self._pending)

    # ── Evaluation ────────────────────────────────────────────────────────────

    def evaluate(self, now: Optional[float] = None) -> list[StableFile]:
        """
        Return every pending file that has become stable, removing them from
        the pending set.  Called periodically by the monitoring loop.
        """
        ts = self._clock() if now is None else now
        stable: list[StableFile] = []
        with self._lock:
            for key, pending in list(self._pending.items()):
                size = self._size_of(pending.path)
                if size is None:
                    # File vanished while pending — drop it.
                    del self._pending[key]
                    continue

                # Temporary download files are never promoted; the rename
                # to the final name will be registered as a fresh entry.
                if pending.is_temp:
                    pending.last_size = size
                    continue

                # Still growing — reset the stable timer.
                if size != pending.last_size:
                    pending.last_size = size
                    pending.last_change = ts
                    continue

                # Held open by another process — not finished yet.
                if self._lock_probe is not None and self._lock_probe(pending.path):
                    pending.last_change = ts
                    continue

                quiet_for = ts - pending.last_change
                lived_for = ts - pending.first_seen
                if (
                    quiet_for >= self._min_stable_duration
                    and lived_for >= self._min_stable_duration
                ):
                    stable.append(
                        StableFile(
                            path=pending.path,
                            watch_root=pending.watch_root,
                            size=size,
                        )
                    )
                    del self._pending[key]

        return stable
