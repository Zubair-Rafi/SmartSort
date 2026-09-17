"""Packaging artifact checks for Milestone 7."""
from __future__ import annotations
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PACKAGING = ROOT / "packaging"

SPECS = [
    "smartsort_windows.spec",
    "smartsort_linux.spec",
    "smartsort_macos.spec",
]


@pytest.mark.parametrize("name", SPECS)
def test_spec_bundles_resources_and_watchdog(name: str) -> None:
    text = (PACKAGING / name).read_text(encoding="utf-8")
    assert "categories_default.json" in text
    assert 'collect_submodules("watchdog")' in text
    assert "COLLECT" in text


@pytest.mark.parametrize(
    "name",
    ["build_windows.ps1", "build_linux.sh", "build_macos.sh"],
)
def test_build_script_exists(name: str) -> None:
    script = PACKAGING / name
    assert script.is_file()
    assert "PyInstaller" in script.read_text(encoding="utf-8")


def test_default_categories_resource_exists() -> None:
    assert (ROOT / "resources" / "categories_default.json").is_file()


def test_build_requirements_include_pyinstaller() -> None:
    text = (ROOT / "requirements-build.txt").read_text(encoding="utf-8")
    assert "pyinstaller" in text.lower()
    assert "-r requirements.txt" in text
