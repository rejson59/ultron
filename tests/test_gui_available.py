"""The GUI tests must actually run, everywhere, or they protect nothing.

Every test in ``test_gui_smoke.py`` skips itself at import time when Qt cannot
load — eleven tests that never executed on any machine. That is how a consent
dialog taller than the screen, with its accept button below the bottom edge,
reached a user: the tests existed, the CI was green, and the interface had no
cover at all.

This file must therefore *not* skip. On the machines that run the suite, a GUI
that cannot load is a failing test with instructions, not a quiet pass.
"""

from __future__ import annotations

import pytest


def test_qt_can_load_so_the_gui_suite_is_real():
    try:
        from PyQt6.QtWidgets import QApplication  # noqa: F401
    except Exception as exc:
        pytest.fail(
            "the GUI tests cannot run, so nothing protects the interface: "
            f"{type(exc).__name__}: {exc}.\n"
            "Install PyQt6 (`pip install '.[dev]'`) and, on Linux, "
            "libxkbcommon-x11-0 libegl1 libgl1 libdbus-1-3 xvfb."
        )
