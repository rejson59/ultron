"""A downloaded Ultron must never start and do nothing.

The reported bug was exactly that: run the ``.exe``, a window appears for a
moment, nothing else happens, no error. Three separate faults added up to it,
and each one alone was enough to produce the same silence:

1. The wizard and the error dialog both refused to open when ``sys.stdin`` was
   ``None`` — which is precisely how a windowed PyInstaller build is configured.
   So the installer never offered to install, and a build without the GUI never
   said it had no GUI. It printed to a log file nobody opens and exited 1.
2. ``[all]`` did not include PyQt6, so the release workflow built every
   download without the desktop shell.
3. PyQt6 *installed* but unloadable (a Linux box without libxkbcommon) was
   reported as "missing", with advice that would not fix it.

These tests pin the decision each fix depends on, without opening a window.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from ultron import cli


def test_no_stdin_is_not_the_same_as_no_screen(monkeypatch):
    """The core confusion. A windowed build has no stdin and a working desktop.

    CI runs headless, so the desktop is simulated the way a Windows box reports
    itself: the platform check wins regardless of DISPLAY.
    """
    monkeypatch.setattr(sys, "stdin", None, raising=False)
    monkeypatch.setattr(cli, "_has_display", lambda: True)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)

    assert cli._interactive() is False, "nobody can type at this process"
    assert cli._has_display() is True, "but a window can still be shown"


def test_a_headless_unix_box_has_no_screen(monkeypatch):
    """Linux without a display. macOS always has one, so it is not tested here.

    The platform branches are patched rather than the environment: on macOS
    `_has_display()` returns True regardless of DISPLAY, and a test that deleted
    the variable there was asserting a fact about the wrong operating system.
    """
    monkeypatch.setattr(cli.sys, "platform", "linux")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    assert cli._has_display() is False


def test_pytest_never_opens_a_window(monkeypatch):
    """The forty-minute CI hang. It stays forbidden."""
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "tests/test_startup.py::x")
    assert cli._can_show_a_window() is False


def test_the_installer_offers_itself_in_a_windowed_build(monkeypatch, tmp_path):
    """The bug in one assertion: with no stdin, the wizard was skipped."""
    from ultron import installer, install_wizard

    monkeypatch.setattr(sys, "stdin", None, raising=False)
    monkeypatch.setattr(cli, "_has_display", lambda: True)  # a real desktop
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv("ULTRON_SKIP_INSTALL", raising=False)
    monkeypatch.delenv("ULTRON_NO_ONBOARDING", raising=False)
    monkeypatch.setattr(installer, "is_frozen", lambda: True)
    monkeypatch.setattr(installer, "is_installed", lambda: False)

    shown = {"wizard": False}

    def fake_wizard():
        shown.update(wizard=True)
        # The contract: a wizard signals once its window is on screen, and the
        # launcher waits for that signal. A fake that never signals is a fake
        # of a wedged wizard, which is a different test entirely.
        install_wizard.WINDOW_UP.set()
        return 0

    monkeypatch.setattr(install_wizard, "run_wizard", fake_wizard)

    try:
        assert cli._offer_install() is True
    finally:
        install_wizard.WINDOW_UP.clear()
    assert shown["wizard"] is True, "a downloaded .exe must offer to install itself"


def test_the_installer_stays_quiet_when_it_is_already_installed(monkeypatch):
    from ultron import installer, install_wizard

    monkeypatch.setattr(installer, "is_frozen", lambda: True)
    monkeypatch.setattr(installer, "is_installed", lambda: True)
    monkeypatch.setattr(
        install_wizard, "run_wizard", lambda: pytest.fail("nothing to install")
    )
    assert cli._offer_install() is False


def test_a_build_without_a_window_says_so_instead_of_exiting(monkeypatch):
    """It must ask, and the dialog must be reachable with no stdin.

    The old code called `_show_message`, which gave up for the same stdin
    reason, so the explanation went to the log and the process returned 1.
    """
    from ultron import install_wizard

    monkeypatch.setattr(sys, "stdin", None, raising=False)
    monkeypatch.setattr(cli, "_has_display", lambda: True)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    asked = {"mode": None}

    def fake_choose() -> str:
        asked["mode"] = "chosen"
        return "quit"

    monkeypatch.setattr(install_wizard, "choose_start_mode", fake_choose)
    # Force the GUI import to fail the way a build without PyQt6 does.
    monkeypatch.setitem(sys.modules, "ultron.gui.app", None)
    messages = {"shown": False}
    monkeypatch.setattr(cli, "_show_message", lambda *a, **k: messages.update(shown=True))

    import argparse

    code = cli._launch_gui_or_help(argparse.ArgumentParser(prog="ultron"))

    assert asked["mode"] == "chosen", "the user must be asked how to start"
    assert messages["shown"] is True, "and the explanation must reach a dialog"
    assert code == 1


def test_choosing_the_browser_starts_the_server(monkeypatch):
    """A build without PyQt6 is not broken — the same agent serves over HTTP."""
    from ultron import install_wizard

    monkeypatch.setattr(install_wizard, "choose_start_mode", lambda: "browser")
    monkeypatch.setitem(sys.modules, "ultron.gui.app", None)
    monkeypatch.setattr(sys, "stdin", None, raising=False)
    monkeypatch.setattr(cli, "_has_display", lambda: True)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)

    started = {"serve": None}
    monkeypatch.setattr(
        cli, "cmd_serve", lambda args: started.update(serve=(args.host, args.port)) or 0
    )
    # No browser may be launched during a test.
    import webbrowser

    monkeypatch.setattr(webbrowser, "open", lambda *a, **k: True)

    assert cli._start_browser_ui() == 0
    assert started["serve"] == ("0.0.0.0", 8765), "bound to all interfaces, as `ultron serve` does"


def test_choosing_reinstall_runs_the_clean_install(monkeypatch):
    from ultron import install_wizard

    monkeypatch.setattr(install_wizard, "choose_start_mode", lambda: "reinstall")
    monkeypatch.setitem(sys.modules, "ultron.gui.app", None)

    called = {"reinstall": None}

    def fake_cmd(args):
        called["reinstall"] = args
        return 0

    monkeypatch.setattr(cli, "cmd_reinstall", fake_cmd)

    import argparse

    assert cli._launch_gui_or_help(argparse.ArgumentParser(prog="ultron")) == 0
    assert called["reinstall"] is not None


def test_doctor_distinguishes_a_missing_package_from_a_missing_library():
    """The two states need different fixes, so the report must not merge them.

    This machine has PyQt6 installed and (in CI) may not be able to load it.
    Both branches are exercised by asking the doctor for its own report and
    checking that whatever it says is one of the two specific sentences.
    """
    import argparse
    import io
    from contextlib import redirect_stdout

    buffer = io.StringIO()
    with redirect_stdout(buffer):
        cli.cmd_doctor(argparse.Namespace())
    report = buffer.getvalue()

    assert "gui:" in report, "a stuck user must be able to read the GUI state"
    gui_lines = [line for line in report.splitlines() if line.startswith("gui:")]
    assert gui_lines, report
    # The wizard (tkinter) probe is a separate gui: line with its own test;
    # this one pins the Qt package-vs-library distinction.
    qt_lines = [line for line in gui_lines if "tkinter" not in line]
    assert qt_lines, report
    line = qt_lines[0]
    assert ("yes" in line) or ("PyQt6 nie jest" in line) or ("nie da się otworzyć" in line), line


def test_gui_availability_is_checked_not_assumed(tmp_path):
    """A build without PyQt6 must answer False, not raise out of a windowed start.

    Run in a subprocess: replacing real Qt modules inside this session would
    leak stand-ins past the conftest guard that exists to catch exactly that.
    """
    import subprocess

    src = str(Path(__file__).resolve().parents[1] / "src")
    probe = (
        "import sys, types; sys.path.insert(0, {src!r});"
        "sys.modules['PyQt6'] = None; sys.modules['PyQt6.QtWidgets'] = None;"
        "from ultron import install_wizard as w;"
        "print(w.gui_available()); print(type(w.gui_import_error()).__name__)"
    ).format(src=src)
    out = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.split() == ["False", "str"]
