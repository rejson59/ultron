"""The desktop preferences live in the same .env as everything else."""

from __future__ import annotations

from ultron.config import Settings


def test_the_defaults_describe_a_polished_desktop_app():
    settings = Settings.load(env_file=None) if False else Settings()
    assert settings.theme_mode == "system"
    assert settings.tray_enabled is True
    assert settings.close_to_tray is True
    assert settings.auto_check_updates is True


def test_every_editable_field_has_an_env_name():
    for field in ("theme_mode", "tray_enabled", "close_to_tray", "auto_check_updates"):
        assert field in Settings.ENV_KEYS, f"{field} cannot be saved by the settings screen"


def test_the_preferences_survive_a_restart(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    settings = Settings()
    settings.save_env(
        {
            "theme_mode": "light",
            "tray_enabled": "False",
            "close_to_tray": "False",
            "auto_check_updates": "False",
        },
        env_file=env_file,
    )
    loaded = Settings.load(env_file=env_file)
    assert loaded.theme_mode == "light"
    assert loaded.tray_enabled is False
    assert loaded.close_to_tray is False
    assert loaded.auto_check_updates is False


def test_an_impossible_theme_falls_back_to_the_system_default(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("ULTRON_THEME_MODE=hologram\n", encoding="utf-8")
    loaded = Settings.load(env_file=env_file)
    assert loaded.theme_mode == "system"
