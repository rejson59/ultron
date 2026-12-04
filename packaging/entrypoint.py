"""Frozen-build entry point.

PyInstaller runs this instead of the console script, so it must be importable
without the package being installed.
"""
from __future__ import annotations

import multiprocessing
import sys


def main() -> int:
    # Required on Windows: without this, frozen processes that spawn children
    # (MCP servers, transcription workers) re-launch the whole app.
    multiprocessing.freeze_support()
    from ultron.cli import main as cli_main

    return cli_main()


if __name__ == "__main__":
    sys.exit(main())
