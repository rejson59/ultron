"""Missing-library advice must match the installation it lands on.

A frozen app cannot pip install anything: "pip install pycaw" shown by a
downloaded installer is a dead end dressed as help. A source install can fix
it in one command, so that is where the command belongs.
"""

from __future__ import annotations

import sys

from ultron import hardware

BLOCKED = ("comtypes", "pycaw", "pycaw.pycaw", "screen_brightness_control")


def _block_imports(monkeypatch) -> None:
    # A None entry in sys.modules makes `import` raise, so the missing-library
    # path runs identically on machines that happen to have the packages.
    for name in BLOCKED:
        monkeypatch.setitem(sys.modules, name, None)


def test_a_frozen_build_never_says_pip_install(monkeypatch):
    _block_imports(monkeypatch)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    for result in (hardware._volume_windows(None), hardware.toggle_mute(), hardware._brightness_windows(None)):
        assert result["ok"] is False
        assert "pip install" not in result["error"], result["error"]
        assert "niedostępna w tej wersji aplikacji" in result["error"]


def test_a_source_install_keeps_the_one_command_that_fixes_it(monkeypatch):
    _block_imports(monkeypatch)
    monkeypatch.delattr(sys, "frozen", raising=False)
    volume = hardware._volume_windows(None)
    assert "pip install pycaw comtypes" in volume["error"]
    brightness = hardware._brightness_windows(None)
    assert "pip install screen-brightness-control" in brightness["error"]
