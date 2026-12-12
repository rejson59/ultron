"""One crash, one record.

A user sent a crash dialog containing the same traceback twice. Two separate
mechanisms produced that, and both are checked here, because either one alone
puts a reader into the same place: looking for a second bug that is not there.

* `_report_crash` wrote the traceback to stderr *and* to `ultron.log`. In a
  packaged build those are the same file.
* The frozen entry point logged every exception it saw, including the ones
  `ultron.__main__` had already dealt with by returning 1.
"""

from __future__ import annotations

import runpy
import sys
from pathlib import Path

ENTRYPOINT = Path(__file__).resolve().parents[1] / "packaging" / "entrypoint.py"


def _crash_in_a_packaged_build(tmp_path, monkeypatch):
    """Run the real entry point with the CLI rigged to fail, as a .exe would."""
    from ultron import paths

    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ULTRON_HOME", str(home))
    monkeypatch.setattr(paths, "ultron_home", lambda: home)
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "tests/test_crash_report.py::x")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "argv", ["ultron.exe"], raising=False)
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "src"))

    import ultron.cli as cli

    def explode(*_a, **_k):
        raise RuntimeError("XXMARK")

    monkeypatch.setattr(cli, "main", explode)

    saved_out, saved_err = sys.stdout, sys.stderr
    try:
        sys.stdout, sys.stderr = sys.__stdout__, sys.__stderr__
        try:
            runpy.run_path(str(ENTRYPOINT), run_name="__main__")
        except SystemExit:
            pass
    finally:
        sys.stdout, sys.stderr = saved_out, saved_err

    log = home / "ultron.log"
    return log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""


def test_a_packaged_crash_lands_in_the_log_once(tmp_path, monkeypatch):
    """The screenshot, reproduced: two copies of one traceback.

    `_report_crash` traced to stderr (which the packaged build points at
    ultron.log) and then appended the same text to ultron.log. The second write
    was justified as "for when nobody saw the window" — but in the only build
    that *has* a window, stderr is already the log file.
    """
    logged = _crash_in_a_packaged_build(tmp_path, monkeypatch)
    # Count the traceback, not the marker: the marker also appears in the path
    # of the fatal log the report names, and a test that counts substrings
    # loosely would pass while the duplicate was still there.
    assert logged.count("RuntimeError: XXMARK") == 1, logged


def test_the_crash_survives_when_stderr_is_not_the_log(tmp_path, monkeypatch):
    """The reverse must not regress: a console run still records the crash.

    Suppressing the duplicate must not become suppressing the record. Here
    stderr is a terminal, so the log is the only surviving evidence.
    """
    from ultron import paths

    home = tmp_path / "home2"
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ULTRON_HOME", str(home))
    monkeypatch.setattr(paths, "ultron_home", lambda: home)
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "src"))
    from ultron import __main__ as entry

    try:
        raise RuntimeError("CONSOLE-MARKER")
    except RuntimeError as exc:
        entry._report_crash(exc)

    log = home / "ultron.log"
    assert log.is_file(), "a console crash must still reach the log"
    assert "CONSOLE-MARKER" in log.read_text(encoding="utf-8")


def test_a_crash_through_main_is_not_re_logged_by_the_entry_point(tmp_path, monkeypatch):
    """`ultron.__main__` returns 1; the entry point used to add a second copy.

    The attribute marker meant to prevent this never fired, because no exception
    reached that handler — `__main__` returns instead of re-raising, so what
    arrived was a SystemExit. The check is now on the *fact* of the return, not
    on a flag set by a code path that cannot reach it.
    """
    logged = _crash_in_a_packaged_build(tmp_path, monkeypatch)
    assert "=== unhandled exception ===" not in logged, logged


def test_the_boot_sentry_is_in_the_shipped_binary():
    """Not a behavioural test: a wiring one, and it was wrong for one release.

    The entry point called `ultron.cli.main` directly, so the boot sentry —
    which undoes a patch the previous run died on — was present in the source
    tree and absent from the .exe. Nothing failed, because no test asked which
    function the binary actually starts.
    """
    source = ENTRYPOINT.read_text(encoding="utf-8")
    assert "from ultron.__main__ import main" in source
    assert "from ultron.cli import main" not in source
