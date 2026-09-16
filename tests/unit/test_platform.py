"""Cross-platform adapter and path-handling tests for Milestone 7."""
from __future__ import annotations
import sys
from pathlib import Path

from app.platform import get_platform_adapter
from app.platform.linux import LinuxAdapter
from app.platform.macos import MacOSAdapter
from app.platform.windows import WindowsAdapter
from app.utils.path_utils import (
    is_temp_file, normalize_extension, safe_resolve,
)


class TestPlatformFactory:
    def test_selects_windows(self, monkeypatch) -> None:
        monkeypatch.setattr(sys, "platform", "win32")
        assert isinstance(get_platform_adapter(), WindowsAdapter)

    def test_selects_linux(self, monkeypatch) -> None:
        monkeypatch.setattr(sys, "platform", "linux")
        assert isinstance(get_platform_adapter(), LinuxAdapter)

    def test_selects_macos(self, monkeypatch) -> None:
        monkeypatch.setattr(sys, "platform", "darwin")
        assert isinstance(get_platform_adapter(), MacOSAdapter)

    def test_platform_names(self) -> None:
        assert WindowsAdapter().get_platform_name() == "windows"
        assert LinuxAdapter().get_platform_name() == "linux"
        assert MacOSAdapter().get_platform_name() == "macos"


class TestAdapterPaths:
    def test_windows_downloads_dir(self, monkeypatch, tmp_path: Path) -> None:
        monkeypatch.setattr(
            Path, "home", classmethod(lambda cls: tmp_path)
        )
        assert WindowsAdapter().get_downloads_dir() == tmp_path / "Downloads"

    def test_macos_downloads_dir(self, monkeypatch, tmp_path: Path) -> None:
        monkeypatch.setattr(
            Path, "home", classmethod(lambda cls: tmp_path)
        )
        assert MacOSAdapter().get_downloads_dir() == tmp_path / "Downloads"

    def test_linux_downloads_dir_falls_back(
        self, monkeypatch, tmp_path: Path
    ) -> None:
        from app.platform import linux as linux_module

        monkeypatch.setattr(
            Path, "home", classmethod(lambda cls: tmp_path)
        )
        monkeypatch.setattr(
            linux_module.subprocess,
            "run",
            lambda *args, **kwargs: (_ for _ in ()).throw(
                FileNotFoundError()
            ),
        )
        assert LinuxAdapter().get_downloads_dir() == tmp_path / "Downloads"

    def test_unlocked_windows_file_is_not_locked(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "ready.txt"
        path.write_text("done", encoding="utf-8")
        assert WindowsAdapter().is_file_locked(path) is False


class TestPathUtils:
    def test_safe_resolve_allows_child(self, tmp_path: Path) -> None:
        assert safe_resolve(tmp_path, "Documents/Invoices") == (
            tmp_path / "Documents" / "Invoices"
        )

    def test_safe_resolve_rejects_parent_traversal(
        self, tmp_path: Path
    ) -> None:
        assert safe_resolve(tmp_path, "../outside") is None
        assert safe_resolve(tmp_path, "a/../b") is None

    def test_safe_resolve_rejects_absolute_path(
        self, tmp_path: Path
    ) -> None:
        assert safe_resolve(tmp_path, "/etc/passwd") is None

    def test_temp_extensions(self) -> None:
        temps = [".part", ".crdownload"]
        assert is_temp_file(Path("movie.mp4.part"), temps) is True
        assert is_temp_file(Path("archive.tar.gz.part"), temps) is True
        assert is_temp_file(Path("movie.mp4"), temps) is False

    def test_normalize_extension(self) -> None:
        assert normalize_extension(Path("Report.PDF")) == ".pdf"
