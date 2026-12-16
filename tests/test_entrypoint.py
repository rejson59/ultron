"""A double-clicked build must never fail silently.

This is the regression test for the reported bug: the window appeared, then
vanished, and there was no log to send. Both halves are checked here — that a
normal start writes to the log, and that a crash is recorded rather than
swallowed.
"""

from __future__ import annotations

import runpy
import sys
import types
from pathlib import Path

import pytest

ENTRYPOINT = Path(__file__).resolve().parents[1] / "packaging" / "entrypoint.py"


@pytest.fixture()
def frozen_env(tmp_path, monkeypatch):
    monkeypatch.setenv("ULTRON_HOME", str(tmp_path))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "argv", ["ultron.exe"], raising=False)
    # entrypoint adds the package to the path only when installed; point it here.
    src = str(Path(__file__).resolve().parents[1] / "src")
    monkeypatch.syspath_prepend(src)
    return tmp_path


def _log_file(home: Path) -> Path:
    """The log lives under the resolved home, which appends 'ultron_home'."""
    for candidate in sorted(home.rglob("ultron.log")):
        return candidate
    return home / "ultron.log"


def _run(monkeypatch, argv, frozen_env):
    """Run the entry point with a clean, unredirected stdout — as a fresh process."""
    monkeypatch.setattr(sys, "argv", ["ultron.exe", *argv], raising=False)
    # Not via monkeypatch: the entry point replaces and closes these itself, and
    # pytest later needs a working stream to report with.
    saved_out, saved_err = sys.stdout, sys.stderr
    try:
        sys.stdout = sys.__stdout__
        sys.stderr = sys.__stderr__
        return runpy.run_path(str(ENTRYPOINT), run_name="__main__")
    finally:
        sys.stdout, sys.stderr = saved_out, saved_err


def test_a_normal_start_writes_its_output_to_the_log(frozen_env, monkeypatch):
    with pytest.raises(SystemExit) as exit_info:
        _run(monkeypatch, ["--version"], frozen_env)
    assert exit_info.value.code == 0

    log = _log_file(frozen_env)
    assert log.is_file(), "a windowed build has no console — the log is the only evidence"
    # Read the version from the package rather than pinning it here: a hard-coded
    # string turns every release into a failing test, and the point of this
    # assertion is that output reaches the log at all.
    from ultron import __version__

    assert __version__ in log.read_text(encoding="utf-8")


def test_a_crash_is_written_down_instead_of_vanishing(frozen_env, monkeypatch):
    """Simulate the real failure: the CLI raises before it can print anything."""
    import ultron.cli as cli

    def explode(*_args, **_kwargs):
        raise RuntimeError("boom during startup")

    monkeypatch.setattr(cli, "main", explode)

    with pytest.raises(SystemExit) as exit_info:
        _run(monkeypatch, [], frozen_env)
    assert exit_info.value.code == 1

    logged = _log_file(frozen_env).read_text(encoding="utf-8")
    # The heading comes from `ultron.__main__`, which is now the code that sees
    # the crash first. The old assertion looked for the entry point's heading,
    # and passed only because the entry point called `cli.main` directly and
    # skipped the boot sentry entirely — the bug that made this fail.
    assert "Ultron crashed while starting" in logged
    assert "boom during startup" in logged
    # How many times it appears is `test_crash_report`'s subject, not this
    # one's: counting it in both places means fixing one file breaks the other
    # for no reason, and the duplicate check belongs next to the two writers.


def test_a_startup_crash_never_opens_a_message_box(monkeypatch):
    """The real cause of the forty-minute CI hang.

    `_explain_failure` opened a tkinter error box to report a crash. In a
    headless runner the box exists and waits for a click, so the very code that
    reported failures could not finish reporting one.
    """
    import types

    opened = {"dialog": False}

    class FakeTk:
        def __init__(self):
            opened["dialog"] = True

        def __getattr__(self, _name):
            return lambda *a, **k: None

    fake = types.ModuleType("tkinter")
    fake.Tk = FakeTk
    box = types.ModuleType("tkinter.messagebox")
    box.showerror = lambda *a, **k: opened.update(dialog=True)
    box.showinfo = box.showerror
    monkeypatch.setitem(sys.modules, "tkinter", fake)
    monkeypatch.setitem(sys.modules, "tkinter.messagebox", box)

    import ultron.cli as cli

    def boom(*_a, **_k):
        raise RuntimeError("boom")

    monkeypatch.setattr(cli, "main", boom)
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "tests/test_entrypoint.py::x")

    with pytest.raises(SystemExit):
        runpy.run_path(str(ENTRYPOINT), run_name="__main__")

    assert opened["dialog"] is False, "a crash report must not wait for a click"


def test_a_crash_is_written_down_once_not_twice(tmp_path, monkeypatch):
    """The dialog in the bug report showed the same traceback twice.

    `ultron/__main__.py` records the crash and marks the exception; the frozen
    entry point used to record every exception it saw, including the marked
    ones, so one crash produced two identical blocks. A log that shows a crash
    twice looks like a crash loop, and the person reading it starts looking for
    the second bug instead of the first.
    """
    monkeypatch.setenv("ULTRON_HOME", str(tmp_path))
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "tests/test_entrypoint.py::x")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "argv", ["ultron.exe"], raising=False)
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "src"))

    import ultron.cli as cli

    def marked_boom(*_a, **_k):
        raise RuntimeError("boom") from None

    def run():
        # The crash arrives already reported, the way it does through __main__.
        try:
            raise RuntimeError("boom") from None
        except RuntimeError as exc:
            exc._ultron_reported = True
            raise

    monkeypatch.setattr(cli, "main", lambda *a, **k: run())
    with pytest.raises(SystemExit):
        runpy.run_path(str(ENTRYPOINT), run_name="__main__")

    log = _log_file(tmp_path)
    text = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
    assert "=== unhandled exception ===" not in text, "the entry point logged a crash it was told about"


def test_an_unwritable_home_still_leaves_a_log(tmp_path, monkeypatch):
    """Falling back to temp is worse, but silence is worst.

    v0.4.0 wrote its log into the folder the executable was unpacked to. That
    is why a user's crash report pointed at `AppData\\Local\\Temp\\ultron\\...`:
    the path worked, and it told them nothing they could act on. The fallback
    stays — a windowed build with nowhere to write has no evidence at all — but
    it must only be reached when the real home cannot be written.
    """
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "src"))

    import ultron.paths as paths

    # A home that cannot exist: its parent is a regular file.
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("", encoding="utf-8")
    monkeypatch.setattr(paths, "ultron_home", lambda: blocker / "home")

    namespace = runpy.run_path(str(ENTRYPOINT), run_name="not_main")
    path = namespace["_open_log"]()
    try:
        assert path is not None, "a build with no console must still write somewhere"
        assert path.is_file()
        # And it says so rather than pretending this is the usual location.
        assert path.parent != blocker / "home"
    finally:
        try:
            sys.stdout.close()
        except Exception:
            pass
        sys.stdout, sys.stderr = sys.__stdout__, sys.__stderr__


def test_the_real_home_is_preferred_to_temp(tmp_path, monkeypatch):
    """The temp folder is a fallback, not a destination.

    If it were tried first, every report would name a path Windows empties.
    """
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "src"))

    import ultron.paths as paths

    monkeypatch.setattr(paths, "ultron_home", lambda: tmp_path / "real-home")
    namespace = runpy.run_path(str(ENTRYPOINT), run_name="not_main")
    path = namespace["_open_log"]()
    try:
        assert path.parent == tmp_path / "real-home", path
    finally:
        try:
            sys.stdout.close()
        except Exception:
            pass
        sys.stdout, sys.stderr = sys.__stdout__, sys.__stderr__


def test_the_crash_message_says_which_version_crashed(tmp_path, monkeypatch):
    """Without a version number the first reply to every bug report is
    'what do you have installed?' — a round trip the report can make itself."""
    from ultron import __version__

    monkeypatch.setenv("ULTRON_HOME", str(tmp_path))
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "tests/test_entrypoint.py::x")
    monkeypatch.setattr(sys, "frozen", True, raising=False)

    namespace = runpy.run_path(str(ENTRYPOINT), run_name="not_main")
    log = tmp_path / "ultron.log"
    log.write_text("something broke\n", encoding="utf-8")

    shown = {}

    class FakeTk:
        def __init__(self):
            pass

        def withdraw(self):
            pass

        def destroy(self):
            pass

    fake = types.ModuleType("tkinter")
    fake.Tk = FakeTk
    box = types.ModuleType("tkinter.messagebox")
    box.showerror = lambda _title, message: shown.update(message=message)
    monkeypatch.setitem(sys.modules, "tkinter", fake)
    monkeypatch.setitem(sys.modules, "tkinter.messagebox", box)
    monkeypatch.delenv("PYTEST_CURRENT_TEST")
    # The function writes to the log instead of a dialog when there is no
    # display, which is right and hides the message under test.
    monkeypatch.setenv("DISPLAY", ":99")
    #  writes to the log instead of a dialog when there is no
    # display, which is the right behaviour and hides the message under test.
    monkeypatch.setenv("DISPLAY", ":99")

    namespace["_explain_failure"](log)
    assert f"wersja {__version__}" in shown.get("message", ""), shown

def test_a_console_or_pipe_keeps_the_output_it_can_see(frozen_env, monkeypatch):
    """The log is a copy of the output, not a black hole for it.

    A frozen build redirected its stdout into the log unconditionally, so a
    terminal user saw nothing and the release smoke captured an empty
    `skills list` — the v0.6.1 release failed on both platforms because the
    output never reached the pipe. When the launch provides a stream, the
    output must reach that stream too, with the log kept as the copy that a
    windowed double-click still depends on.
    """
    import io

    monkeypatch.setattr(sys, "argv", ["ultron.exe", "--version"], raising=False)
    real_out = io.StringIO()
    saved_out, saved_err = sys.stdout, sys.stderr
    try:
        sys.stdout = real_out
        sys.stderr = real_out
        with pytest.raises(SystemExit) as exit_info:
            runpy.run_path(str(ENTRYPOINT), run_name="__main__")
    finally:
        sys.stdout, sys.stderr = saved_out, saved_err

    assert exit_info.value.code == 0
    from ultron import __version__

    assert __version__ in real_out.getvalue(), "the stream the launch gave us must see the output"
    assert __version__ in _log_file(frozen_env).read_text(encoding="utf-8"), "and the log must keep its copy"


def test_the_loading_splash_is_closed_once_the_app_is_running(frozen_env, monkeypatch):
    # The splash covers the extraction. Left open past that it would be a
    # loading screen over a loaded app — and the wizard would hide behind it.
    import types

    closed = []
    splash = types.ModuleType("pyi_splash")
    splash.close = lambda: closed.append(True)
    monkeypatch.setitem(sys.modules, "pyi_splash", splash)
    with pytest.raises(SystemExit) as exit_info:
        _run(monkeypatch, ["--version"], frozen_env)
    assert exit_info.value.code == 0
    assert closed, "the splash must be dismissed once our code starts"
