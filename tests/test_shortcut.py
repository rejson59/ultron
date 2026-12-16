"""Shortcut tests: the code that writes into the user's application list.

These run on whatever platform CI is on, so they assert the *shape* of what
would be written rather than the Windows registry. The Linux branch is fully
exercised, because that is the one that can run here.
"""

from __future__ import annotations

import types

import platform

import pytest

from ultron import shortcut


def test_icon_exists_inside_the_package():
    # A frozen build looks this up relative to the package, so it must be
    # committed, not generated at install time.
    icon = shortcut.icon_path()
    assert icon.is_file()
    # .ico, not .png: a Windows shortcut icon must carry its sizes
    # (16 px menus -> 256 px taskbar) in the one file, or every menu
    # shows a blurry upscale.
    assert icon.suffix == ".ico"
    assert icon.stat().st_size > 1000


def test_shortcut_paths_are_absolute_and_platform_specific():
    paths = shortcut.shortcut_paths()
    if platform.system() not in ("Windows", "Linux", "Darwin"):
        assert paths == []
        return
    assert paths, "a supported platform must describe at least one path"
    for path in paths:
        assert path.is_absolute()


@pytest.mark.skipif(platform.system() != "Linux", reason="Linux .desktop entry")
def test_linux_entry_is_a_valid_desktop_file():
    result = shortcut.install_shortcuts()
    try:
        assert result["ok"] == "true"
        entry = shortcut.shortcut_paths()[0]
        text = entry.read_text(encoding="utf-8")
        # The minimum a desktop environment needs to show and launch the app.
        assert text.startswith("[Desktop Entry]")
        assert "Type=Application" in text
        assert "Name=Ultron" in text
        assert "Exec=" in text and "ultron" in text
        assert "Icon=" in text
        assert "Terminal=false" in text
        assert shortcut.shortcuts_installed() is True
    finally:
        shortcut.uninstall_shortcuts()
    assert shortcut.shortcuts_installed() is False


@pytest.mark.skipif(platform.system() != "Linux", reason="Linux .desktop entry")
def test_install_is_idempotent_and_remove_cleans_up():
    try:
        shortcut.install_shortcuts()
        first = shortcut.shortcut_paths()[0].read_text(encoding="utf-8")
        shortcut.install_shortcuts()   # second run must not fail or duplicate
        assert shortcut.shortcut_paths()[0].read_text(encoding="utf-8") == first
    finally:
        removed = shortcut.uninstall_shortcuts()
    assert removed >= 1
    for path in shortcut.shortcut_paths():
        assert not path.exists()


def test_uninstall_is_safe_when_nothing_was_installed():
    # Must not raise even if the shortcut never existed.
    shortcut.uninstall_shortcuts()
    assert shortcut.uninstall_shortcuts() == 0


def test_windows_shortcut_creation_never_flashes_a_console(monkeypatch, tmp_path):
    # The visible PowerShell window made a routine shortcut write look like
    # malware doing something. The work stays invisible, so the window must.
    from ultron import shortcut

    monkeypatch.setattr(shortcut.platform, "system", lambda: "Windows")
    monkeypatch.setattr(shortcut.sys, "frozen", True, raising=False)
    monkeypatch.setattr(shortcut.sys, "executable", str(tmp_path / "ultron.exe"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    (tmp_path / "ultron.exe").write_text("x", encoding="utf-8")

    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        return types.SimpleNamespace(returncode=0, stdout="created", stderr="")

    monkeypatch.setattr(shortcut.subprocess, "run", fake_run)
    result = shortcut._install_windows()
    assert result["ok"] == "true"
    assert captured["cmd"][0] == "powershell"
    flags = captured["kwargs"]["creationflags"]
    import subprocess as sp

    assert flags == getattr(sp, "CREATE_NO_WINDOW", 0)
