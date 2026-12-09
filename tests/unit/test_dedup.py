"""Unit tests for filesystem event deduplication and in-flight tracking."""
from __future__ import annotations
from pathlib import Path

from app.core.monitoring.dedup import EventDeduplicator


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, delta: float) -> None:
        self.now += delta


class TestBurstSuppression:

    def test_first_event_allowed(self) -> None:
        clock = FakeClock()
        d = EventDeduplicator(window=1.5, clock=clock)
        assert d.should_process_event(Path("/tmp/a.pdf")) is True

    def test_duplicate_inside_window_suppressed(self) -> None:
        clock = FakeClock()
        d = EventDeduplicator(window=1.5, clock=clock)
        p = Path("/tmp/a.pdf")
        assert d.should_process_event(p) is True
        clock.advance(0.5)
        assert d.should_process_event(p) is False
        clock.advance(0.5)
        assert d.should_process_event(p) is False

    def test_event_allowed_after_window(self) -> None:
        clock = FakeClock()
        d = EventDeduplicator(window=1.5, clock=clock)
        p = Path("/tmp/a.pdf")
        assert d.should_process_event(p) is True
        clock.advance(1.6)
        assert d.should_process_event(p) is True

    def test_different_paths_independent(self) -> None:
        clock = FakeClock()
        d = EventDeduplicator(window=1.5, clock=clock)
        assert d.should_process_event(Path("/tmp/a.pdf")) is True
        assert d.should_process_event(Path("/tmp/b.pdf")) is True


class TestInFlight:

    def test_begin_processing_claims_path(self) -> None:
        d = EventDeduplicator()
        p = Path("/tmp/a.pdf")
        assert d.begin_processing(p) is True
        assert d.is_inflight(p) is True
        assert d.begin_processing(p) is False

    def test_end_processing_releases_claim(self) -> None:
        d = EventDeduplicator()
        p = Path("/tmp/a.pdf")
        d.begin_processing(p)
        d.end_processing(p)
        assert d.is_inflight(p) is False
        assert d.begin_processing(p) is True

    def test_inflight_blocks_event_processing(self) -> None:
        d = EventDeduplicator(window=0.0)
        p = Path("/tmp/a.pdf")
        d.begin_processing(p)
        assert d.should_process_event(p) is False

    def test_processed_marked_recently(self) -> None:
        clock = FakeClock()
        d = EventDeduplicator(clock=clock, processed_ttl=10.0)
        p = Path("/tmp/a.pdf")
        d.begin_processing(p)
        d.end_processing(p)
        assert d.was_recently_processed(p) is True
        clock.advance(11.0)
        assert d.was_recently_processed(p) is False
