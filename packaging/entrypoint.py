"""Frozen-build entry point.

PyInstaller runs this instead of the console script, so it must be importable
without the package being installed.
"""
from __future__ import annotations

import multiprocessing
import sys


def _log_to_file() -> None:
    """A windowed build has no stdout/stderr; route crashes somewhere readable."""
    if not getattr(sys, "frozen", False):
        return
    try:
        from ultron.paths import ultron_home

        log_dir = ultron_home()
        log_dir.mkdir(parents=True, exist_ok=True)
        stream = open(log_dir / "ultron.log", "a", buffering=1, encoding="utf-8")
        sys.stdout = sys.stdout or stream
        sys.stderr = sys.stderr or stream
    except Exception:
        pass


def main() -> int:
    # Required on Windows: without this, frozen processes that spawn children
    # (MCP servers, transcription workers) re-launch the whole app.
    multiprocessing.freeze_support()
    _log_to_file()

    argv = sys.argv[1:]
    # Double-clicking the exe starts the GUI; the CLI still works from a
    # terminal because arguments are passed through unchanged.
    if not argv:
        argv = ["gui"]
    from ultron.cli import main as cli_main

    return cli_main(argv)


if __name__ == "__main__":
    sys.exit(main())
