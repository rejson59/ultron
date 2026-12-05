"""GUI smoke test: import, build the window offscreen, close cleanly.

Skipped automatically on machines where Qt cannot load its platform
libraries (e.g. a headless container without libxkbcommon) or where PyQt6
is not installed at all.
"""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _qt():
    """Import Qt or skip the whole module with a readable reason."""
    try:
        from PyQt6.QtWidgets import QApplication  # noqa: F401
    except ImportError as exc:  # missing PyQt6 or a missing system library
        pytest.skip(f"Qt unavailable: {exc}", allow_module_level=True)


_qt()


@pytest.fixture(scope="module")
def qapp():
    from PyQt6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_window_builds(qapp, isolated_home):
    from ultron.gui.app import UltronWindow

    window = UltronWindow()
    assert window.windowTitle().startswith("ULTRON")
    assert window.tabs.count() == 4
    assert [window.tabs.tabText(i) for i in range(4)] == ["CONSOLE", "FORGE", "SELF-HEAL", "REVERSE"]
    assert window.tile_skills._value.text() == "0"
    window.close()


def test_transcript_escapes_html(qapp, isolated_home):
    from ultron.gui.widgets import Transcript

    widget = Transcript()
    widget.add_user("<script>alert(1)</script> & text")
    widget.add_ultron("```python\nprint('hi')\n```")
    html = widget.toHtml()
    assert "&lt;script&gt;" in html
    assert "print" in html


def test_event_trace_colours_known_kinds(qapp, isolated_home):
    from ultron.gui.widgets import ActivityTrace

    trace = ActivityTrace()
    trace.add_event({"kind": "tool_call", "tool": "ultron_forge_skill"})
    trace.add_event({"kind": "unknown_kind"})
    assert "ultron_forge_skill" in trace.toPlainText()

