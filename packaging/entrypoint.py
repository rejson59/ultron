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


def _open_log():
    """Point stdout/stderr at a file and return its path. Never raises."""
    try:
        from ultron.paths import ultron_home

        log_dir = ultron_home()
        log_dir.mkdir(parents=True, exist_ok=True)
        path = log_dir / "ultron.log"
        stream = open(path, "a", buffering=1, encoding="utf-8", errors="replace")
        sys.stdout = stream
        sys.stderr = stream
        return path
    except Exception:
        return None


def _explain_failure(log_path) -> None:
    """Tell the user something, by whatever means this environment allows."""
    tail = ""
    try:
        if log_path and log_path.is_file():
            tail = "\n".join(log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-15:])
    except Exception:
        pass
    message = (
        "Ultron zakończył się błędem.\n\n"
        + (tail or "Brak szczegółów.")
        + ("\n\nPełny log: " + str(log_path) if log_path else "")
    )
    # A message box is a modal window, and a modal window in a session with
    # nobody at the keyboard waits forever. That is not hypothetical: it is
    # what hung the Windows and macOS CI jobs for forty minutes apiece, because
    # this function runs in tests that deliberately make the CLI crash. Under
    # pytest, or with no console and no display, write it down instead.
    import os

    headless = (
        os.environ.get("PYTEST_CURRENT_TEST")
        or not sys.stdin
        or (os.name != "nt" and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"))
    )
    if headless:
        try:
            print(message, file=sys.__stderr__ or sys.stderr)
        except Exception:
            pass
        return
    # Tk is not guaranteed: a slim Python or a headless Linux box has no
    # tkinter. The failure must still be visible, so try each route in turn.
    try:
        import tkinter
        from tkinter import messagebox

        root = tkinter.Tk()
        root.withdraw()
        messagebox.showerror("Ultron", message)
        root.destroy()
        return
    except Exception:
        pass
    # Windows fallback: a native message box with no extra dependency.
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(0, message, "Ultron", 0x10)  # type: ignore[attr-defined]
        return
    except Exception:
        pass
    try:
        print(message, file=sys.__stderr__ or sys.stderr)
    except Exception:
        pass


def main() -> int:
    # Required on Windows: without this, frozen processes that spawn children
    # (MCP servers, transcription workers) re-launch the whole app.
    multiprocessing.freeze_support()
    log_path = _open_log() if getattr(sys, "frozen", False) else None

    try:
        argv = sys.argv[1:]
        if not argv:
            argv = ["gui"]
        from ultron.cli import main as cli_main

        return cli_main(argv)
    except SystemExit:
        raise
    except BaseException:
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
