"""
Thread-safe event queue for filesystem notifications.

OS Concept: Producer/consumer decoupling.  The Watchdog observer thread is a
producer; the monitoring consumer thread is the single consumer.  A bounded
`queue.Queue` gives us both thread safety (internal mutex) and backpressure —
if events arrive faster than we can process them, the queue blocks producers
rather than growing without bound and exhausting memory.
"""
from __future__ import annotations
import queue
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Optional


class EventKind(str, Enum):
    """The kind of filesystem change that occurred."""
    CREATED = "created"
    MODIFIED = "modified"
    MOVED = "moved"
    DELETED = "deleted"


@dataclass(frozen=True)
class FileEvent:
    """
    A single filesystem event, normalised away from Watchdog's concrete types.

    Fields:
        kind       - what happened
        path       - the affected path (for MOVED this is the *source*)
        watch_root - the watched directory this event belongs to
        dest_path  - destination path, only set for MOVED events
    """
    kind: EventKind
    path: Path
    watch_root: Path
    dest_path: Optional[Path] = None


class EventQueue:
    """
    Bounded, thread-safe queue of FileEvent objects.

    `put()` is called from the Watchdog observer thread.
    `get()` / `drain()` are called from the monitoring consumer thread.
    `stop()` injects a sentinel that unblocks a waiting consumer.
    """

    _SENTINEL = None

    def __init__(self, maxsize: int = 10_000) -> None:
        self._queue: "queue.Queue[Optional[FileEvent]]" = queue.Queue(maxsize=maxsize)

    def put(self, event: FileEvent, timeout: Optional[float] = None) -> bool:
        """
        Enqueue *event*.  Returns False if the queue is full and *timeout*
        elapsed (backpressure signal) instead of blocking forever.
        """
        try:
            self._queue.put(event, timeout=timeout)
            return True
        except queue.Full:
            return False

    def get(self, timeout: Optional[float] = None) -> Optional[FileEvent]:
        """Block up to *timeout* seconds for the next event, or return None."""
        try:
            return self._queue.get(timeout=timeout)
        except queue.Empty:
            return None

    def drain(self, max_items: int = 1_000) -> list[FileEvent]:
        """Return up to *max_items* queued events without blocking."""
        events: list[FileEvent] = []
        for _ in range(max_items):
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                break
            if item is not None:
                events.append(item)
        return events

    def stop(self) -> None:
        """Wake any blocked consumer.  Safe to call multiple times."""
        try:
            self._queue.put_nowait(self._SENTINEL)
        except queue.Full:
            pass

    def empty(self) -> bool:
        return self._queue.empty()

    def qsize(self) -> int:
        return self._queue.qsize()
