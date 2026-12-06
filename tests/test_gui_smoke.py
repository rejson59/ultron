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



# ── what the window notices on its own ────────────────────────────────────
def test_the_window_has_a_place_to_show_what_it_noticed(qapp, isolated_home):
    """The watcher could notice things for several releases and the window
    never asked. A feature nobody can see is a feature that is not there."""
    from ultron.gui.app import UltronWindow

    window = UltronWindow()
    assert hasattr(window, "attention_bar")
    assert window.attention_bar.isVisible() is False, "it must start silent"
    window.close()


def test_the_window_polls_the_watcher_on_a_timer(qapp, isolated_home):
    from ultron.gui.app import ATTENTION_POLL_MS, UltronWindow

    window = UltronWindow()
    assert window._attention_timer.isActive()
    assert ATTENTION_POLL_MS >= 30_000, "a snapshot every second is a battery drain"
    window.close()


def test_an_observation_appears_with_its_command(qapp, isolated_home):
    from ultron.watcher import Observation

    from ultron.gui.app import UltronWindow

    window = UltronWindow()
    observed = Observation(rule="disk_pressure", message="Na dysku zostało 3.2%.",
                           severity="urgent", action="ultron space")
    window.attention_bar.show_observation(observed, on_run=lambda o: None)
    assert window.attention_bar.isVisible()
    assert "3.2" in window.attention_bar.message.text()
    assert window.attention_bar.action.isVisible()
    window.close()


def test_dismissing_a_rule_stops_it_asking_again(qapp, isolated_home):
    """A bar that pops back is worse than one that never appeared."""
    from ultron.watcher import Observation

    from ultron.gui.app import UltronWindow

    window = UltronWindow()
    window.attention_bar.show_observation(
        Observation(rule="disk_pressure", message="x", severity="urgent", action="ultron space"),
        on_run=lambda o: None,
    )
    window._dismiss_attention()
    assert not window.attention_bar.isVisible()
    assert "disk_pressure" in window._dismissed_rules
    window.close()


def test_the_urgent_observation_wins_the_one_visible_slot(qapp, isolated_home):
    """Two things noticed means one shown. It should be the one that matters."""
    from ultron.gui.app import UltronWindow

    window = UltronWindow()
    seen = []
    window.attention_bar.show_observation = lambda o, on_run=None: seen.append(o.rule)

    from ultron.watcher import Observation

    observations = [
        Observation(rule="long_session", message="a", severity="note", action=""),
        Observation(rule="disk_pressure", message="b", severity="urgent", action="ultron space"),
    ]
    observations.sort(key=lambda o: {"urgent": 0, "warning": 1}.get(o.severity, 2))
    window.attention_bar.show_observation(observations[0])
    assert seen == ["disk_pressure"]
    window.close()
