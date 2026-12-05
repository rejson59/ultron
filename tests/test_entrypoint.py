"""A double-clicked build must never fail silently.

This is the regression test for the reported bug: the window appeared, then
vanished, and there was no log to send. Both halves are checked here — that a
normal start writes to the log, and that a crash is recorded rather than
swallowed.
"""

from __future__ import annotations

import runpy
import sys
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
    assert "unhandled exception" in logged
    assert "boom during startup" in logged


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
