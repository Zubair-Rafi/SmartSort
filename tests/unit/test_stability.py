"""Unit tests for the download-completion (stability) checker.

A fake clock makes the timing logic fully deterministic — no sleeping.
"""
from __future__ import annotations
from pathlib import Path

from app.core.monitoring.stability import StabilityChecker


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, delta: float) -> None:
        self.now += delta


def _make_file(tmp_path: Path, name: str = "a.pdf", data: bytes = b"x") -> Path:
    p = tmp_path / name
    p.write_bytes(data)
    return p


class TestStabilityTiming:

    def test_not_stable_before_duration(self, tmp_path: Path) -> None:
        clock = FakeClock()
        chk = StabilityChecker(min_stable_duration=5.0, clock=clock)
        p = _make_file(tmp_path)
        chk.register(p, tmp_path)

        assert chk.evaluate() == []
        clock.advance(4.9)
        assert chk.evaluate() == []
        assert chk.pending_count() == 1

    def test_stable_after_duration(self, tmp_path: Path) -> None:
        clock = FakeClock()
        chk = StabilityChecker(min_stable_duration=5.0, clock=clock)
        p = _make_file(tmp_path)
        chk.register(p, tmp_path)

        clock.advance(5.1)
        stable = chk.evaluate()
        assert len(stable) == 1
        assert stable[0].path == p
        assert stable[0].watch_root == tmp_path
        assert chk.pending_count() == 0

    def test_growing_file_resets_timer(self, tmp_path: Path) -> None:
        clock = FakeClock()
        chk = StabilityChecker(min_stable_duration=5.0, clock=clock)
        p = _make_file(tmp_path, data=b"a")
        chk.register(p, tmp_path)

        clock.advance(4.0)
        p.write_bytes(b"aaaa")          # size changed while "downloading"
        assert chk.evaluate() == []     # detects growth, resets quiet timer

        clock.advance(4.9)              # 4.9s since last size change
        assert chk.evaluate() == []

        clock.advance(0.2)              # now quiet for 5.1s
        assert len(chk.evaluate()) == 1


class TestTempAndLock:

    def test_temp_extension_never_stable(self, tmp_path: Path) -> None:
        clock = FakeClock()
        chk = StabilityChecker(
            min_stable_duration=1.0,
            temp_extensions=[".part", ".crdownload"],
            clock=clock,
        )
        p = _make_file(tmp_path, "movie.mp4.part")
        chk.register(p, tmp_path)

        clock.advance(100.0)
        assert chk.evaluate() == []
        assert chk.pending_count() == 1

    def test_locked_file_not_stable(self, tmp_path: Path) -> None:
        clock = FakeClock()
        state = {"locked": True}
        chk = StabilityChecker(
            min_stable_duration=1.0,
            lock_probe=lambda _p: state["locked"],
            clock=clock,
        )
        p = _make_file(tmp_path)
        chk.register(p, tmp_path)

        clock.advance(10.0)
        assert chk.evaluate() == []      # locked → resets timer
        assert chk.pending_count() == 1

        state["locked"] = False
        clock.advance(5.0)
        assert len(chk.evaluate()) == 1


class TestLifecycle:

    def test_missing_file_dropped(self, tmp_path: Path) -> None:
        clock = FakeClock()
        chk = StabilityChecker(min_stable_duration=1.0, clock=clock)
        p = _make_file(tmp_path)
        chk.register(p, tmp_path)
        p.unlink()

        assert chk.evaluate() == []
        assert chk.pending_count() == 0

    def test_remove_stops_tracking(self, tmp_path: Path) -> None:
        chk = StabilityChecker(min_stable_duration=1.0)
        p = _make_file(tmp_path)
        chk.register(p, tmp_path)
        assert chk.is_pending(p) is True
        chk.remove(p)
        assert chk.is_pending(p) is False

    def test_update_settings_takes_effect(self, tmp_path: Path) -> None:
        clock = FakeClock()
        chk = StabilityChecker(min_stable_duration=10.0, clock=clock)
        p = _make_file(tmp_path)
        chk.register(p, tmp_path)

        clock.advance(5.0)
        assert chk.evaluate() == []

        chk.update_settings(min_stable_duration=1.0)
        clock.advance(0.1)
        assert len(chk.evaluate()) == 1
