"""Configuration defaults for application-level UI behavior."""
from app.utils.config import DEFAULT_SETTINGS


def test_tray_close_setting_defaults_to_enabled() -> None:
    assert DEFAULT_SETTINGS["minimize_to_tray"] is True
