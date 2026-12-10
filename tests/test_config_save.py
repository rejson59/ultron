"""Saving settings must be a real save, not a change to one process.

The settings screen calls `Settings.save_env`. If it only updated the running
object, the user would configure a model, see it work, restart, and find
nothing. These tests are about the file on disk.
"""
from __future__ import annotations

from pathlib import Path

from ultron.config import Settings


def test_a_saved_setting_comes_back_on_the_next_load(tmp_path: Path):
    env = tmp_path / ".env"
    settings = Settings()
    settings.save_env({"openai_api_key": "sk-test-123", "openai_model": "gpt-test"}, env_file=env)

    loaded = Settings.load(env_file=env)
    assert loaded.openai_api_key == "sk-test-123"
    assert loaded.openai_model == "gpt-test"


def test_saving_keeps_the_comments_and_settings_it_does_not_own(tmp_path: Path):
    env = tmp_path / ".env"
    env.write_text(
        "# my own note\n"
        "ULTRON_OPENAI_MODEL=gpt-old\n"
        "SOMETHING_I_SET_MYSELF=keep-me\n",
        encoding="utf-8",
    )
    Settings().save_env({"openai_model": "gpt-new"}, env_file=env)

    text = env.read_text(encoding="utf-8")
    assert "# my own note" in text, "the writer ate the user's comment"
    assert "SOMETHING_I_SET_MYSELF=keep-me" in text, "the writer dropped a setting it does not know"
    assert "ULTRON_OPENAI_MODEL=gpt-new" in text
    assert "gpt-old" not in text, "the old value survived alongside the new one"


def test_a_setting_that_is_not_in_the_table_is_not_written(tmp_path: Path):
    env = tmp_path / ".env"
    Settings().save_env({"not_a_setting": "x"}, env_file=env)
    assert "not_a_setting" not in env.read_text(encoding="utf-8")


def test_the_secret_list_names_only_secret_fields():
    """The screen masks these. A model name in this list would be hidden for
    no reason; an api_key missing from it would be printed in full."""
    secrets = Settings.SECRET_FIELDS
    assert all("api_key" in name for name in secrets), secrets
    assert "openai_model" not in secrets


def test_the_env_table_covers_every_editable_setting():
    editable = set(Settings.SECRET_FIELDS) | {
        "openai_base_url", "openai_model", "openrouter_model",
        "gemini_model", "anthropic_model", "ollama_base_url",
        "ollama_model", "ollama_enabled", "autonomy",
    }
    assert editable <= set(Settings.ENV_KEYS), (
        f"editable settings with no env name: {editable - set(Settings.ENV_KEYS)}"
    )
