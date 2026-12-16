"""Frozen-build entry point.

Two things here exist because of a real bug: a double-clicked ``.exe`` showed a
console window for a moment and then nothing at all, with no log to read.

* The build is windowed (``console=False``), so ``sys.stdout`` and ``sys.stderr``
  are ``None`` and any stray ``print`` or traceback goes nowhere. They are
  pointed at a log file *before* anything else runs.
* An unhandled exception in a windowed build means a silent exit. It is caught
  and written down, and the path to that file is shown, so a bug report can
  include it instead of "it doesn't work".
"""

from __future__ import annotations

import multiprocessing
import sys
import traceback


class _Tee:
    """A stream that writes to the log and to the stream the launch gave us.

    ``close`` closes only the log: the other stream belongs to the console,
    the pipe, or the test runner, and closing it is not this class's business.
    """

    def __init__(self, log, real):
        self._log = log
        self._real = real

    def write(self, text):
        try:
            self._log.write(text)
        except Exception:
            pass
        if self._real is not None:
            try:
                self._real.write(text)
            except Exception:
                pass
        return len(text)

    def flush(self):
        for stream in (self._log, self._real):
            if stream is not None:
                try:
                    stream.flush()
                except Exception:
                    pass

    def close(self):
        try:
            self._log.close()
        except Exception:
            pass

    def isatty(self):
        if self._real is not None:
            try:
                return bool(self._real.isatty())
            except Exception:
                pass
        return False

    @property
    def name(self):
        # The crash reporter deduplicates by comparing stderr's file name with
        # ultron.log — this stream already writes there, and the name is how
        # that fact is recognised.
        return getattr(self._log, "name", "<ultron-log>")

    @property
    def encoding(self):
        return getattr(self._real, "encoding", None) or getattr(self._log, "encoding", None) or "utf-8"

    @property
    def errors(self):
        return "replace"

    def fileno(self):
        if self._real is not None:
            return self._real.fileno()
        raise OSError("the log file has no console handle")


def _open_log():
    """Point stdout/stderr at a file and return its path. Never raises.

    The home is tried first and the system temp folder last. A log in temp is
    a log the user is told the location of and cannot find next week — but it
    still beats a windowed build whose output goes nowhere at all, which is the
    failure this function exists to prevent. ``_explain_failure`` names whichever
    path was chosen, so "in temp" is visible rather than silent.
    """
    candidates = []
    try:
        from ultron.paths import ultron_home

        candidates.append(ultron_home() / "ultron.log")
    except Exception:
        pass
    # Reached when the home itself is unreadable — an install into a folder the
    # current user cannot write, or a roaming profile that is not there.
    try:
        import tempfile
        from pathlib import Path

        candidates.append(Path(tempfile.gettempdir()) / "ultron" / "ultron.log")
    except Exception:
        pass

    for path in candidates:
        try:
            # The shared rotating stream: one owner of the file, so the log
            # rolls over at a bounded size no matter who writes to it.
            from ultron.logging_setup import RotatingTextWriter

            stream = RotatingTextWriter(path)
            if not stream.ok:
                continue
        except Exception:
            continue
        # Keep the stream the launch gave us and add the log beside it.
        # Replacing a working stdout outright is what made every frozen CLI
        # command silent in a terminal: the v0.6.1 release smoke captured an
        # empty `skills list` on every platform because its output went to this
        # file instead of the pipe. A double-clicked .exe has no stream at all
        # (sys.stdout is None) and gets the log alone — the original reason
        # this function exists.
        sys.stdout = _Tee(stream, sys.stdout)
        sys.stderr = _Tee(stream, sys.stderr)
        return path
    return None


def _explain_failure(log_path) -> None:
    """Tell the user something, by whatever means this environment allows."""
    tail = ""
    try:
        if log_path and log_path.is_file():
            tail = "\n".join(log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-15:])
    except Exception:
        pass
    version = ""
    try:
        from ultron import __version__ as _v

        version = f" (wersja {_v})"
    except Exception:
        pass
    # With no readable log the dialog used to fall back to "Brak szczegółów." —
    # dropping the very traceback it was standing in. The live exception is the
    # one detail that is always available at this point in the failure path.
    live = ""
    try:
        exc = sys.exc_info()
        if exc[0] is not None:
            live = "".join(traceback.format_exception(*exc))
    except Exception:
        pass
    message = (
        f"Ultron{version} zakończył się błędem.\n\n"
        + (tail or live or "Brak szczegółów.")
        + ("\n\nPełny log: " + str(log_path) if log_path else "")
    )
    # A message box is a modal window, and a modal window in a session with
    # nobody at the keyboard waits forever. That is not hypothetical: it is
    # what hung the Windows and macOS CI jobs for forty minutes apiece, because
    # this function runs in tests that deliberately make the CLI crash. Under
    # pytest, or on a Unix box with no display at all, write it down instead.
    #
    # "sys.stdin is None" must NOT count as headless: a windowed build always
    # has no stdin, and the person double-clicking an .exe is exactly who this
    # dialog exists for. Gating on stdin silently demoted every real crash to a
    # print into nowhere — the user saw a program that "just does nothing".
    import os

    headless = os.environ.get("PYTEST_CURRENT_TEST") or (
        os.name != "nt" and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY")
    )
    if headless:
        try:
            print(message, file=sys.__stderr__ or sys.stderr)
        except Exception:
            pass
        return
    # One tested dialog chain — tkinter, then the OS message box, then stderr —
    # instead of a private copy here that can drift from the rest of the app.
    try:
        from ultron.dialogs import show_error

        if show_error(message, "Ultron"):
            return
    except Exception:
        pass  # a broken dialogs module must not erase the message itself
    try:
        print(message, file=sys.__stderr__ or sys.stderr)
    except Exception:
        pass  # the stream itself is gone; nothing left to report to


def _close_splash() -> None:
    """Dismiss the build's loading splash once our own code is running.

    The splash exists to cover the one-file extraction — keeping it up past
    that point would be a loading screen over a loaded app. ``pyi_splash`` is
    injected by PyInstaller and exists only inside a frozen build.
    """
    try:
        import pyi_splash  # type: ignore[import-not-found]  # frozen builds only

        pyi_splash.close()
    except Exception:
        pass  # not frozen, or no splash in this build: nothing to close


def main() -> int:
    # Required on Windows: without this, frozen processes that spawn children
    # (MCP servers, transcription workers) re-launch the whole app.
    multiprocessing.freeze_support()
    _close_splash()
    log_path = _open_log() if getattr(sys, "frozen", False) else None

    try:
        argv = sys.argv[1:]
        if not argv:
            # A double-clicked .exe opens the window; every other launch passes
            # its own arguments through. Set on sys.argv because `__main__`
            # reads it, and the reason to go through __main__ rather than
            # cli.main directly is the boot sentry it runs first.
            argv = ["gui"]
        sys.argv = [sys.argv[0] if sys.argv else "ultron", *argv]
        # `ultron.__main__`, not `ultron.cli.main`. The two differ: __main__ runs
        # the boot sentry first (undo a patch the previous run died on, record
        # that this one started), logs a crash before attempting the rescue, and
        # retries once with the patch rolled back. Calling cli.main directly —
        # which this did until now — skipped all of it, so the released .exe
        # shipped with self-repair present in the source tree and absent from
        # the binary. The import is inside the try so a broken __main__ is
        # reported like any other crash rather than vanishing.
        from ultron.__main__ import main as app_main

        return app_main()
    except SystemExit:
        raise
    except BaseException as exc:
        # There is no crash to log here in the ordinary case. `ultron.__main__`
        # catches its own exceptions, traces them to stderr — which is this log
        # file — writes the fatal record and returns 1. Reaching this handler is
        # the *other* case: something failed outside that safety net, such as the
        # import of __main__ itself. Only then is there anything to add.
        #
        # It used to add it unconditionally, and the attribute marker below
        # never fired: __main__ returns 1 rather than re-raising, so this code
        # had no exception to inspect and Python handed it the SystemExit. One
        # crash, two identical tracebacks — the report in the screenshot.
        already_reported = getattr(exc, "_ultron_reported", False) or isinstance(exc, SystemExit)
        if not already_reported:
            try:
                if sys.stderr:
                    sys.stderr.write("\n=== unhandled exception ===\n")
                    traceback.print_exc()
                    sys.stderr.flush()
            except Exception:
                pass
            _explain_failure(log_path)
        return 1


if __name__ == "__main__":
    sys.exit(main())
