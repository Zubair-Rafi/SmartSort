"""
Filesystem event deduplication and in-flight tracking.

A single logical operation (e.g. a browser finishing a download) can generate
many raw filesystem events — created, modified, modified, moved.  Without
deduplication the same file would be classified and moved several times.

This module provides two safeguards:

  1. **Burst suppression** — ignore repeated events for the same path that
     arrive within a short time window.

  2. **In-flight tracking** — guarantee that a path currently being classified
     or moved is never submitted to the worker pool a second time.

OS Concept: User-space critical section (threading.Lock) protecting a shared
registry, analogous to a per-inode "busy" flag in a kernel filesystem.
"""
from __future__ import annotations
import threading
import time
from pathlib import Path
from typing import Callable, Optional


class EventDeduplicator:
    """Thread-safe deduplication cache for filesystem events."""

    def __init__(
        self,
        window: float = 1.5,
        clock: Callable[[], float] = time.monotonic,
        processed_ttl: float = 30.0,
        max_entries: int = 8_192,
    ) -> None:
        self._window = window
        self._clock = clock
        self._processed_ttl = processed_ttl
        self._max_entries = max_entries
        self._lock = threading.Lock()
        self._last_event: dict[str, float] = {}
        self._inflight: set[str] = set()
        self._processed: dict[str, float] = {}

    @staticmethod
    def _key(path: Path) -> str:
        try:
            return str(Path(path).resolve())
        except OSError:
            return str(path)

    # ── Burst suppression ─────────────────────────────────────────────────────

    def should_process_event(self, path: Path, now: Optional[float] = None) -> bool:
        """
        Return True if this event is the first for *path* inside the current
        dedup window (and the path is not in-flight).  Always records the
        event timestamp, so subsequent calls within the window return False.
        """
        key = self._key(path)
        ts = self._clock() if now is None else now
        with self._lock:
            self._prune(ts)
            last = self._last_event.get(key)
            self._last_event[key] = ts
            if key in self._inflight:
                return False
            if last is not None and (ts - last) < self._window:
                return False
            return True

    # ── In-flight tracking ────────────────────────────────────────────────────

    def begin_processing(
        self, path: Path, now: Optional[float] = None
    ) -> bool:
        """
        Atomically claim *path* for processing.
        Returns False if it is already being processed.
        """
        key = self._key(path)
        with self._lock:
            if key in self._inflight:
                return False
            self._inflight.add(key)
            return True

    def end_processing(self, path: Path, now: Optional[float] = None) -> None:
        """Release the in-flight claim and record completion time."""
        key = self._key(path)
        ts = self._clock() if now is None else now
        with self._lock:
            self._inflight.discard(key)
            self._processed[key] = ts

    def is_inflight(self, path: Path) -> bool:
        with self._lock:
            return self._key(path) in self._inflight

    def was_recently_processed(self, path: Path) -> bool:
        key = self._key(path)
        with self._lock:
            return self._was_recently_processed(key, self._clock())

    # ── Internal ──────────────────────────────────────────────────────────────

    def _was_recently_processed(self, key: str, now: float) -> bool:
        ts = self._processed.get(key)
        return ts is not None and (now - ts) < self._processed_ttl

    def _prune(self, now: float) -> None:
        """Drop stale bookkeeping entries so the caches stay bounded."""
        if (len(self._last_event) + len(self._processed)) <= self._max_entries:
            return

        horizon = max(self._window, self._processed_ttl)
        for table in (self._last_event, self._processed):
            stale = [k for k, ts in table.items() if (now - ts) > horizon]
            for k in stale:
                del table[k]
