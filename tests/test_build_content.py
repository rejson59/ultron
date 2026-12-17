"""What the shipped build must carry.

A downloaded install is not the source tree. v0.6.0 shipped without
`skills/builtin`, so the sidebar — the whole "CO POTRAFI" list in every
screenshot in docs/gui — came up empty: "Nic nie zainstalowano". The build
config is the only place that decides this, so the build config is what the
test reads.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SPEC = REPO / "packaging" / "ultron.spec"


def test_the_build_ships_the_builtin_skills():
    """The 35 bundled skills travel with the binary, or the app installs empty."""
    text = SPEC.read_text(encoding="utf-8")
    block = re.search(r"datas = \[(.*?)\]", text, re.S)
    assert block, "ultron.spec no longer defines datas"
    shipped = block.group(1)
    assert "builtin" in shipped and "skills" in shipped, (
        "the frozen build does not ship skills/builtin — the sidebar will be "
        "empty for every download"
    )


def test_the_cli_lists_the_bundled_skills_too(monkeypatch, capsys, tmp_path):
    """`ultron skills` must show what the agent can actually call.

    It listed only user skills, so a fresh install showed nothing while the
    agent had 35 abilities. The release smoke test greps this output for a
    bundled skill name — a build that forgot them must fail there.
    """
    from ultron import cli

    empty = tmp_path / "no-user-skills"
    empty.mkdir()
    monkeypatch.setattr(cli, "user_skills_dir", lambda: empty)

    assert cli.cmd_skills(_Args(action="list")) == 0

    out = capsys.readouterr().out
    assert "daily_briefing" in out, "bundled skills missing from the skills listing"


class _Args:
    def __init__(self, action, name=None):
        self.action = action
        self.name = name


def test_the_icon_ships_in_every_size_and_reaches_the_exe():
    """The .exe must not wear the packer's default icon.

    A multi-size .ico is embedded in the binary by the spec and shipped in the
    package for the tray and the Start-menu shortcut. Windows picks the size
    it wants from the same file: 16 px for menus, 256 px for the taskbar.
    """
    import re

    from PIL import Image

    ico = REPO / "src" / "ultron" / "gui" / "assets" / "ultron.ico"
    assert ico.is_file(), "no .ico — the .exe falls back to the builder's icon"

    sizes = Image.open(ico).info.get("sizes", set())
    for needed in ((16, 16), (32, 32), (48, 48), (256, 256)):
        assert needed in sizes, f"icon is missing the {needed} size"

    spec = SPEC.read_text(encoding="utf-8")
    assert "ultron.ico" in spec, "the spec never embeds the icon"
    assert re.search(r'icon=.*ultron\.ico', spec), "the exe icon is not the .ico"


def test_the_windows_build_opens_with_a_loading_splash():
    # A one-file build spends its first 10-30 seconds unpacking itself. With
    # no splash that blank screen reads as "the program is broken" — which is
    # exactly the bug report this pins against.
    spec = SPEC.read_text(encoding="utf-8")
    assert "Splash(" in spec, "the spec must draw something while the exe unpacks"
    # The Splash has two outputs and both must reach EXE, per PyInstaller's
    # own template — wiring only one of them silently ships no splash.
    assert "splash.binaries" in spec
    assert "sys.platform == \"win32\"" in spec, "macOS has no splash support; the guard keeps builds green"
    # The wizard is tkinter: the splash must carry the full toolkit, or the
    # wizard's own Tk() trips over a minimal one (processes alive, no window).
    assert "full_tk=True" in spec


def test_the_windows_build_ships_the_volume_and_brightness_libraries():
    # A commercial desktop app changes the volume and the backlight. These are
    # marked per-platform: the Linux build and CI stay untouched, the Windows
    # release bundles them and the hardware skills just work.
    text = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    for package in ("pycaw", "comtypes", "screen-brightness-control"):
        assert f'"{package}; sys_platform == \'win32\'"' in text, package
