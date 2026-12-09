"""
Integration tests for the background monitoring pipeline.

Two modes are exercised:

  1. Deterministic mode — the OS observer is disabled and events are injected
     via ``MonitoringService.push_event``.  This isolates the queue →
     stability → worker-pool → organizer pipeline from Watchdog timing.

  2. Real-observer mode — a real Watchdog observer watches a temp directory
     and a written file must be detected, stabilised, classified and moved.

No real user files or user config are touched: every test uses ``tmp_path``
and an in-memory stub configuration.
"""
from __future__ import annotations
import threading
import time
from pathlib import Path
from typing import Callable

import pytest

from app.core.monitoring.event_queue import EventKind, FileEvent
from app.core.monitoring.watcher import watchdog_available
from app.database.models import OperationStatus
from app.services.monitoring_service import MonitorEvent, MonitoringService
from app.services.organizer_service import OrganizerService


# ── Helpers ───────────────────────────────────────────────────────────────────

class StubConfig:
    """Minimal AppConfig-compatible object for deterministic tests."""

    def __init__(self, **values):
        self._values = dict(values)

    def get(self, key, default=None):
        return self._values.get(key, default)

    def set(self, key, value):
        self._values[key] = value


def _config(**overrides) -> StubConfig:
    base = {
        "min_stable_duration": 0.3,
        "stability_poll_interval": 0.05,
        "max_workers": 2,
        "temp_extensions": [".part", ".crdownload"],
    }
    base.update(overrides)
    return StubConfig(**base)


def _wait_for(predicate: Callable[[], bool], timeout: float = 8.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


class _Recorder:
    """Thread-safe collector for MonitorEvent objects."""

    def __init__(self) -> None:
        self.events: list[MonitorEvent] = []
        self._lock = threading.Lock()

    def __call__(self, event: MonitorEvent) -> None:
        with self._lock:
            self.events.append(event)

    def snapshot(self) -> list[MonitorEvent]:
        with self._lock:
            return list(self.events)


# ── Deterministic pipeline test ──────────────────────────────────────────────

class TestMonitoringPipeline:

    def test_stable_file_is_classified_and_moved(
        self, tmp_path: Path, tmp_db
    ) -> None:
        downloads = tmp_path / "Downloads"
        downloads.mkdir()

        organizer = OrganizerService(tmp_db)
        monitor = MonitoringService(
            organizer,
            config=_config(),
            lock_probe=lambda _p: False,
            event_dedup_window=0.01,
        )
        recorder = _Recorder()
        monitor.add_event_listener(recorder)

        monitor.start(watch_dirs=[downloads], start_watcher=False)
        try:
            photo = downloads / "holiday.jpg"
            photo.write_bytes(b"\xff\xd8\xff\xe0fake-jpeg")
            monitor.push_event(
                FileEvent(EventKind.CREATED, photo, downloads)
            )

            moved = _wait_for(lambda: not photo.exists())
            assert moved, "monitoring did not move the stable file in time"

            dest = downloads / "Images" / "holiday.jpg"
            assert dest.exists(), "file was not moved into the Images category"

            assert _wait_for(lambda: len(recorder.snapshot()) >= 1)
            event = recorder.snapshot()[0]
            assert event.success is True
            assert event.category_path == "Images"

            stats = organizer.get_history_stats()
            assert stats.get("success", 0) == 1
        finally:
            monitor.stop()
            organizer.shutdown()

    def test_growing_file_waits_until_stable(
        self, tmp_path: Path, tmp_db
    ) -> None:
        downloads = tmp_path / "Downloads"
        downloads.mkdir()

        organizer = OrganizerService(tmp_db)
        # Longer stability window so we can observe the "waiting" phase.
        monitor = MonitoringService(
            organizer,
            config=_config(min_stable_duration=0.6),
            lock_probe=lambda _p: False,
            event_dedup_window=0.01,
        )
        monitor.start(watch_dirs=[downloads], start_watcher=False)
        try:
            target = downloads / "big.jpg"
            target.write_bytes(b"\xff\xd8start")
            monitor.push_event(
                FileEvent(EventKind.CREATED, target, downloads)
            )

            # Keep "downloading" for ~1.2s, well past the stability window.
            for _ in range(6):
                time.sleep(0.2)
                with target.open("ab") as fh:
                    fh.write(b"chunk")
                monitor.push_event(
                    FileEvent(EventKind.MODIFIED, target, downloads)
                )
                assert target.exists(), "growing file must not be moved"

            # Stop writing; the file should eventually become stable and move.
            assert _wait_for(lambda: not target.exists(), timeout=8.0)
            assert (downloads / "Images" / "big.jpg").exists()
        finally:
            monitor.stop()
            organizer.shutdown()

    def test_temp_file_not_moved_until_renamed(
        self, tmp_path: Path, tmp_db
    ) -> None:
        downloads = tmp_path / "Downloads"
        downloads.mkdir()

        organizer = OrganizerService(tmp_db)
        monitor = MonitoringService(
            organizer,
            config=_config(),
            lock_probe=lambda _p: False,
            event_dedup_window=0.01,
        )
        monitor.start(watch_dirs=[downloads], start_watcher=False)
        try:
            part = downloads / "report.pdf.crdownload"
            part.write_bytes(b"%PDF partial")

            monitor.push_event(FileEvent(EventKind.CREATED, part, downloads))
            time.sleep(0.8)
            assert part.exists(), "temporary download file must not be moved"

            # Browser finishes and renames .crdownload → .pdf
            final = downloads / "report.pdf"
            part.rename(final)
            monitor.push_event(
                FileEvent(EventKind.MOVED, part, downloads, dest_path=final)
            )

            assert _wait_for(lambda: not final.exists(), timeout=8.0)
        finally:
            monitor.stop()
            organizer.shutdown()


# ── Real Watchdog observer test ──────────────────────────────────────────────

@pytest.mark.skipif(not watchdog_available(), reason="watchdog not installed")
class TestRealObserver:

    def test_dropped_file_detected_by_observer(
        self, tmp_path: Path, tmp_db
    ) -> None:
        downloads = tmp_path / "Downloads"
        downloads.mkdir()

        organizer = OrganizerService(tmp_db)
        monitor = MonitoringService(
            organizer,
            config=_config(min_stable_duration=0.3),
        )
        recorder = _Recorder()
        monitor.add_event_listener(recorder)

        monitor.start(watch_dirs=[downloads])   # real Watchdog observer
        try:
            audio = downloads / "song.mp3"
            audio.write_bytes(b"ID3fake-mp3-data")

            assert _wait_for(lambda: not audio.exists(), timeout=10.0), (
                "Watchdog observer did not detect the new file in time"
            )
            assert (downloads / "Audio" / "song.mp3").exists()
        finally:
            monitor.stop()
            organizer.shutdown()
