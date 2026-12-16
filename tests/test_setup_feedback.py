"""Clicking setup must never end in silence.

The reported failure ("nothing happens when I click setup") is a family of
silent paths, not one bug: a windowed build has ``sys.stdin = None``, so asking
that stream whether a human is present crashed the launch outright in v0.4-era
builds; a crash report was printed into a console the build does not have; and
the installer's no-window fallback installed without ever saying so. Each path
is pinned here, and each pin is written so that removing its fix fails it.
"""

from __future__ import annotations

import argparse
import io
import runpy
import types
import sys
from pathlib import Path

from ultron import cli, install_wizard

ENTRYPOINT = Path(__file__).resolve().parents[1] / "packaging" / "entrypoint.py"


def _entrypoint_ns() -> dict:
    """Load the entry point's function defs without running its main()."""
    return runpy.run_path(str(ENTRYPOINT), run_name="entrypoint_defs")


# ── sys.stdin is None: the shape of a windowed build ────────────────────────


def test_interactive_is_false_when_stdin_is_none(monkeypatch):
    # This exact call raised AttributeError: 'NoneType' object has no attribute
    # 'isatty' in v0.4-era builds — the crash behind the bug report.
    monkeypatch.setattr(sys, "stdin", None)
    assert cli._interactive() is False


def test_first_run_onboarding_skips_its_question_when_stdin_is_none(monkeypatch):
    monkeypatch.setattr(sys, "stdin", None)
    called: list = []
    monkeypatch.setattr(cli, "_run_onboarding", lambda store: called.append(store))
    # Not only must this not raise — the permissions question must not fire,
    # because a question nobody can answer must not block the launch.
    cli._first_run_onboarding(argparse.Namespace(command="doctor"))
    assert called == []


def test_main_starts_a_real_command_with_stdin_none(monkeypatch):
    monkeypatch.setattr(sys, "stdin", None)
    # The shortcut and migration steps write outside any sandbox; keep them out
    # of this test. The onboarding step stays REAL — it is the crashing line.
    monkeypatch.setattr(cli, "_first_run_install_shortcut", lambda: None)
    monkeypatch.setattr(cli, "_migrate_data_out_of_the_install", lambda: None)
    # 'permissions' manages the onboarding question itself, so even a skip-logic
    # regression cannot leave this call blocked on input().
    assert cli.main(["permissions"]) == 0


# ── the crash dialog must reach a windowed user ─────────────────────────────


def test_crash_dialog_is_shown_even_with_no_stdin(monkeypatch):
    # A windowed build always has no stdin. Gating the dialog on stdin demoted
    # every real crash to a print into nowhere — "the program just does nothing".
    ns = _entrypoint_ns()
    shown: list = []
    monkeypatch.setattr(
        "ultron.dialogs.show_error",
        lambda message, title="Ultron": shown.append(message) or True,
    )
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setenv("DISPLAY", ":0")  # a Unix session with somewhere to draw
    monkeypatch.setattr(sys, "stdin", None)
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        ns["_explain_failure"](None)
    assert shown, "a crash must reach a dialog, not a console nobody has"
    assert "boom" in shown[0]


def test_crash_dialog_is_suppressed_under_pytest_to_protect_ci(monkeypatch):
    # The dialog is modal: tests that make the CLI crash on purpose would hang
    # the run waiting for a click nobody will ever give — that hung CI before.
    ns = _entrypoint_ns()
    shown: list = []
    monkeypatch.setattr(
        "ultron.dialogs.show_error",
        lambda message, title="Ultron": shown.append(message) or True,
    )
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "tests/test_x.py::test_y")
    monkeypatch.setattr(sys, "stdin", None)
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        ns["_explain_failure"](None)
    assert shown == []


# ── setup must say what happened ────────────────────────────────────────────


def test_wizard_title_names_the_version():
    from ultron import __version__

    # "Which build am I running?" belongs to the first thing the eyes land on.
    assert install_wizard.wizard_title() == f"Ultron {__version__} — instalacja"


def test_offer_install_reports_a_wizard_crash_in_a_dialog(monkeypatch):
    monkeypatch.setattr("ultron.installer.is_frozen", lambda: True)
    monkeypatch.setattr("ultron.installer.is_installed", lambda: False)
    monkeypatch.setattr(cli, "_can_show_a_window", lambda: True)
    monkeypatch.delenv("ULTRON_SKIP_INSTALL", raising=False)

    def explode():
        raise RuntimeError("tkinter padł")

    monkeypatch.setattr("ultron.install_wizard.run_wizard", explode)
    shown: list = []
    monkeypatch.setattr(
        "ultron.dialogs.show_error",
        lambda message, title="Ultron": shown.append(message) or True,
    )
    assert cli._offer_install() is False
    assert shown and "tkinter padł" in shown[0]


def test_headless_install_announces_itself_without_a_console(monkeypatch):
    # tkinter missing on Windows: the install runs with no window at all — the
    # OS message box is the only feedback left, and it must carry the outcome.
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "stdout", io.StringIO())  # has no tty
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    shown: list = []
    monkeypatch.setattr(
        "ultron.dialogs.show_info",
        lambda message, title="Ultron": shown.append(message) or True,
    )
    install_wizard._announce("Gotowe. Ultron jest w: C:\\Programy\\Ultron")
    assert shown == ["Gotowe. Ultron jest w: C:\\Programy\\Ultron"]


def test_headless_install_stays_quiet_when_a_real_console_is_watching(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)

    class Tty(io.StringIO):
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr(sys, "stdout", Tty())
    shown: list = []
    monkeypatch.setattr(
        "ultron.dialogs.show_info",
        lambda message, title="Ultron": shown.append(message) or True,
    )
    install_wizard._announce("Gotowe.")
    assert shown == [], "a console that can show the prints needs no dialog"


def test_headless_install_launches_the_app_it_just_installed(monkeypatch, tmp_path):
    # Ending a clicked setup with "it is installed, go find it" is how a user
    # concludes nothing happened. The setup starts what it installed.
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)  # the guard, not the flow
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(install_wizard.installer, "default_install_dir", lambda: tmp_path)
    monkeypatch.setattr(
        install_wizard.installer, "install", lambda *a, **k: {"ok": "true", "path": str(tmp_path)}
    )
    launched = []
    monkeypatch.setattr(install_wizard, "_launch_installed", lambda t: launched.append(t) or object())
    announced = []
    monkeypatch.setattr(install_wizard, "_announce", lambda text: announced.append(text))
    assert install_wizard._run_headless() == 0
    assert launched == [tmp_path]
    assert announced and "Uruchamiam go teraz" in announced[0]


def test_headless_install_still_reports_when_the_launch_fails(monkeypatch, tmp_path):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(install_wizard.installer, "default_install_dir", lambda: tmp_path)
    monkeypatch.setattr(
        install_wizard.installer, "install", lambda *a, **k: {"ok": "true", "path": str(tmp_path)}
    )
    monkeypatch.setattr(install_wizard, "_launch_installed", lambda t: None)
    announced = []
    monkeypatch.setattr(install_wizard, "_announce", lambda text: announced.append(text))
    assert install_wizard._run_headless() == 0
    assert announced and "menu Start" in announced[0]


# ── the doctor's window probe: imports cannot prove a window opens ──────────


def test_window_probe_reports_the_qt_platform_that_actually_loaded(monkeypatch):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setenv("DISPLAY", ":0")

    class FakeApp:
        def __init__(self, argv=None):
            pass

        @staticmethod
        def instance():
            return None

        def platformName(self):
            return "windows"

    fake = types.SimpleNamespace(QApplication=FakeApp)
    monkeypatch.setitem(sys.modules, "PyQt6.QtWidgets", fake)
    try:
        lines = cli._gui_window_probe()
    finally:
        # The conftest guard treats a __file__-less PyQt6 module as a leaked
        # stand-in, and it checks before monkeypatch restores — clean up here.
        sys.modules.pop("PyQt6.QtWidgets", None)
    assert any("platforma Qt: windows" in line for line in lines)


def test_window_probe_warns_when_the_platform_plugin_refuses_to_load(monkeypatch):
    # This is the reported bug's shape: Qt imports, the window does not open,
    # and the user sees a program that "just does nothing".
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setenv("DISPLAY", ":0")

    class BrokenApp:
        def __init__(self, argv=None):
            raise RuntimeError("Could not load the Qt platform plugin \"windows\"")

        @staticmethod
        def instance():
            return None

    fake = types.SimpleNamespace(QApplication=BrokenApp)
    monkeypatch.setitem(sys.modules, "PyQt6.QtWidgets", fake)
    try:
        lines = cli._gui_window_probe()
    finally:
        sys.modules.pop("PyQt6.QtWidgets", None)
    assert any("OSTRZEŻENIE" in line for line in lines)


def test_window_probe_is_skipped_under_pytest_and_without_a_screen(monkeypatch):
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "tests/test_x.py::test_y")
    assert cli._gui_window_probe() == []
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr("os.name", "posix")
    lines = cli._gui_window_probe()
    assert any("pominięte" in line for line in lines)


def test_uninstall_from_settings_reports_itself_in_a_dialog(monkeypatch):
    # Windows runs the UninstallString with no console attached. Without a
    # dialog the person who just uninstalled sees nothing — silence again.
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "tests/test_x.py::test_y")  # announce patched below
    monkeypatch.setattr(
        "ultron.installer.uninstall",
        lambda remove_files=True: {
            "shortcuts": 1,
            "files": False,
            "blocked_by_running_copy": True,
            "self_clean": ["cmd"],
            "kept_data": True,
        },
    )
    announced = []
    monkeypatch.setattr("ultron.dialogs.announce", lambda text: announced.append(text) or True)
    args = argparse.Namespace(keep_files=False, quiet=False)
    assert cli.cmd_uninstall(args) == 0
    assert announced and "zamknięciu tej aplikacji" in announced[0]

    # --quiet is what the Settings entry uses when it wants no UI at all.
    announced.clear()
    assert cli.cmd_uninstall(argparse.Namespace(keep_files=False, quiet=True)) == 0
    assert announced == []


def test_wizard_probe_says_whether_the_installer_can_open_a_window():
    # The wizard is tkinter on purpose (it must work when Qt is what broke),
    # so the build's tkinter is the difference between a setup that talks and
    # a setup that shows nothing at all.
    fake = types.ModuleType("tkinter")
    monkeypatch_target = sys.modules
    monkeypatch_target["tkinter"] = fake
    try:
        assert cli._tk_wizard_probe() == ["gui:       kreator (tkinter): OK"]
    finally:
        monkeypatch_target.pop("tkinter", None)

    sys.modules["tkinter"] = None  # a None entry makes `import` raise
    try:
        lines = cli._tk_wizard_probe()
    finally:
        sys.modules.pop("tkinter", None)
    assert any("BRAK" in line for line in lines)
