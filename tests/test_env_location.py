"""Where the .env with the user's API keys lives.

Keys are data. The migration from the old install moved `.env` into the data
folder and the README promises it survives reinstalling — but readers and
writers still pointed at `project_root()`, which in an installed build resolves
inside PyInstaller's *temp* folder. Migrated keys were never found, keys typed
into the settings screen vanished at the next start, and the no-model banner
told the user to put the key "next to the app", where nothing looks. The
installed app could not be configured at all, which is what it looked like.
"""

from __future__ import annotations

import sys

from ultron import config
from ultron.config import Settings


def _fake_layout(tmp_path, monkeypatch):
    """A data folder and a program folder, both real, both empty."""
    data = tmp_path / "home"
    code = tmp_path / "code"
    data.mkdir()
    code.mkdir()
    monkeypatch.setattr(config, "ultron_home", lambda: data)
    monkeypatch.setattr(config, "project_root", lambda: code)
    for key in ("ULTRON_OPENAI_API_KEY",):
        monkeypatch.delenv(key, raising=False)
    return data, code


def test_a_frozen_install_reads_keys_from_the_data_folder(tmp_path, monkeypatch):
    """The migrated .env must be the one the app sees.

    A decoy in the program folder settles the priority: the data folder is the
    user's, the other one is where a reinstall wipes.
    """
    data, code = _fake_layout(tmp_path, monkeypatch)
    (data / ".env").write_text("ULTRON_OPENAI_API_KEY=sk-data\n", encoding="utf-8")
    (code / ".env").write_text("ULTRON_OPENAI_API_KEY=sk-decoy\n", encoding="utf-8")
    monkeypatch.setattr(sys, "frozen", True, raising=False)

    settings = Settings.load()

    assert settings.openai_api_key == "sk-data", (
        "keys migrated to the data folder are invisible to the app — "
        "the fix that reads as total data loss, again"
    )


def test_the_settings_screen_writes_keys_where_they_survive_a_reinstall(tmp_path, monkeypatch):
    """A key saved from the window must outlive the program folder."""
    data, code = _fake_layout(tmp_path, monkeypatch)

    Settings().save_env({"openai_api_key": "sk-saved"})

    assert (data / ".env").is_file(), "the settings screen must write to the data folder"
    assert "sk-saved" in (data / ".env").read_text(encoding="utf-8")
    assert not (code / ".env").exists(), "a reinstallable folder must never hold keys"
    # And what was written is what is read back.
    assert Settings.load().openai_api_key == "sk-saved"


def test_a_source_checkout_keeps_reading_its_repo_root_env(tmp_path, monkeypatch):
    """`cp .env.example .env` is the documented developer flow; keep it working.

    This one guards the fallback rather than a fix: the old code read the
    repo root too, and losing it would break every contributor's setup.
    """
    data, code = _fake_layout(tmp_path, monkeypatch)
    (code / ".env").write_text("ULTRON_OPENAI_API_KEY=sk-dev\n", encoding="utf-8")

    assert Settings.load().openai_api_key == "sk-dev"


def test_the_no_model_banner_points_at_the_data_folder():
    """The banner named the one place the app does not read.

    "Put it in .env next to the app" sent users to the install folder while the
    reader looked in the data folder. The status bar already shows the data
    path; the banner now points at it and at the settings screen.
    """
    from ultron.gui.i18n import STRINGS

    pl = STRINGS["nomodel.detail"]["pl"]
    en = STRINGS["nomodel.detail"]["en"]
    assert "obok aplikacji" not in pl
    assert "next to the app" not in en
    assert "folder" in pl and ".env" in pl
    assert "folder" in en and ".env" in en
