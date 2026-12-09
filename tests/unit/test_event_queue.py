"""Unit tests for the thread-safe filesystem EventQueue."""
from __future__ import annotations
from pathlib import Path

from app.core.monitoring.event_queue import EventKind, EventQueue, FileEvent


def _event(name: str = "a.pdf") -> FileEvent:
    return FileEvent(
        kind=EventKind.CREATED,
        path=Path("/tmp") / name,
        watch_root=Path("/tmp"),
    )


class TestEventQueue:

    def test_put_then_get_roundtrip(self) -> None:
        q = EventQueue()
        ev = _event()
        assert q.put(ev) is True
        assert q.get(timeout=0.1) == ev

    def test_get_timeout_returns_none(self) -> None:
        q = EventQueue()
        assert q.get(timeout=0.05) is None

    def test_drain_returns_all_and_empties(self) -> None:
        q = EventQueue()
        for i in range(3):
            q.put(_event(f"f{i}.pdf"))
        drained = q.drain()
        assert len(drained) == 3
        assert q.empty()

    def test_bounded_queue_reports_full(self) -> None:
        q = EventQueue(maxsize=1)
        assert q.put(_event()) is True
        assert q.put(_event("b.pdf"), timeout=0) is False

    def test_stop_wakes_consumer(self) -> None:
        q = EventQueue()
        q.stop()
        # The sentinel unblocks get(), which returns None.
        assert q.get(timeout=0.1) is None

    def test_moved_event_keeps_dest(self) -> None:
        ev = FileEvent(
            kind=EventKind.MOVED,
            path=Path("/tmp/a.part"),
            watch_root=Path("/tmp"),
            dest_path=Path("/tmp/a.pdf"),
        )
        assert ev.dest_path == Path("/tmp/a.pdf")
