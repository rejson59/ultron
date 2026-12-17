"""The failure-path dialogs: a message must reach the user by any layer left.

These pins exist because every layer below the app window is invisible when it
breaks: a frozen build with no tkinter can only be saved by the operating
system's own message box, and a bug report that says "nothing happens" is what
this module is here to make impossible.
"""

from __future__ import annotations

import io
import sys

from ultron import dialogs


def test_windows_puts_the_os_message_box_first(monkeypatch):
    # Tcl can wedge — a real machine showed alive processes with no window.
    # A failure reporter that hangs is silence in a costume; MessageBoxW has
    # no toolkit to wedge, so on Windows it leads the chain.
    monkeypatch.setattr(sys, "platform", "win32")
    assert dialogs._backends() == [
        dialogs._try_native,
        dialogs._try_tk,
        dialogs._try_console,
    ]


def test_unix_uses_toolkit_then_console(monkeypatch):
    # There is no MessageBoxW on Unix; tkinter is the only window layer.
    monkeypatch.setattr(sys, "platform", "linux")
    assert dialogs._backends() == [
        dialogs._try_tk,
        dialogs._try_console,
    ]


def test_show_error_never_raises_and_reports_whether_any_backend_showed():
    def broken(message, title, icon):
        raise RuntimeError("even the fallback exploded")

    monkey_chain = [broken, lambda m, t, i: False, lambda m, t, i: True]
    original = dialogs._backends
    dialogs._backends = lambda: monkey_chain  # type: ignore[assignment]
    try:
        # None of the exceptions escape, and the first backend that shows wins.
        assert dialogs.show_error("ping") is True
        monkey_chain[-1] = lambda m, t, i: False
        assert dialogs.show_error("ping") is False
    finally:
        dialogs._backends = original  # type: ignore[assignment]


def test_native_backend_is_windows_only_and_swallows_its_own_failures(monkeypatch):
    if sys.platform == "win32":
        monkeypatch.setattr(
            "ctypes.windll.user32.MessageBoxW",
            lambda *a, **k: (_ for _ in ()).throw(OSError("no desktop")),
            raising=False,
        )
        # The dialog failing to appear must not raise into the failure path.
        assert dialogs._try_native("m", "t", dialogs._MB_ICONERROR) is False
    else:
        # A POSIX box has no MessageBoxW — the layer must decline, not crash.
        assert dialogs._try_native("m", "t", dialogs._MB_ICONERROR) is False


def test_console_backend_writes_to_stderr(capsys):
    assert dialogs._try_console("co nie działa", "Ultron", dialogs._MB_ICONERROR) is True
    captured = capsys.readouterr()
    assert "co nie działa" in captured.err
    assert "Ultron" in captured.err


def test_announce_stays_silent_under_pytest_so_ci_cannot_hang(monkeypatch):
    # A modal dialog nobody clicks is a hung CI job, not a test. The guard is
    # what lets the announce path exist at all in code tests run through.
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "tests/test_x.py::test_y")
    shown = []
    monkeypatch.setattr(dialogs, "show_info", lambda m, title="Ultron": shown.append(m) or True)
    assert dialogs.announce("gotowe") is False
    assert shown == []


def test_announce_uses_the_dialog_only_when_no_console_is_watching(monkeypatch):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    shown = []
    monkeypatch.setattr(dialogs, "show_info", lambda m, title="Ultron": shown.append(m) or True)

    monkeypatch.setattr(sys, "stdout", io.StringIO())  # no tty: the windowed case
    assert dialogs.announce("gotowe") is True
    assert shown == ["gotowe"]

    class Tty(io.StringIO):
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr(sys, "stdout", Tty())  # a terminal already reported
    assert dialogs.announce("gotowe") is False, "a console that saw the prints needs no dialog"
    assert shown == ["gotowe"], "...so nothing new is shown"
