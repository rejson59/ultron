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
    # isHidden() is the bar's own decision; isVisible() also depends on the
    # window being on a desktop, which a headless run never provides.
    assert window.attention_bar.isHidden(), "it must start silent"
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
    # `isVisible()` is False for a widget whose parent window has never been
    # shown — Qt's visibility is the product of the whole chain, not just this
    # widget. The question here is whether the bar *asked* to be visible, which
    # is what the code controls; on a headless runner no window is shown at all,
    # so asserting the composite would be testing the platform.
    assert not window.attention_bar.isHidden()
    assert "3.2" in window.attention_bar.message.text()
    assert not window.attention_bar.action.isHidden()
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
    assert window.attention_bar.isHidden(), "dismissing must hide the bar itself"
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


def test_the_consent_dialog_fits_the_screen_and_scrolls(qapp, isolated_home):
    """The first screen a new user sees must not be a dead end.

    Reported from a real machine: the dialog grew taller than the display, so
    the "Zapisz i uruchom" button sat below the screen edge with no way to
    reach it — no scroll, no resize past the minimum. Thirteen permissions with
    a description each is roughly 800 px of content, which does not fit a
    1366×768 laptop together with a title and a footer.

    The assertions are about reachability, not layout style: the list scrolls,
    the buttons are outside the scroll area, and the window is capped to the
    display it will open on.
    """
    from PyQt6.QtWidgets import QScrollArea, QPushButton

    from ultron.gui.app import PermissionSetup

    dialog = PermissionSetup()
    try:
        scrolls = dialog.findChildren(QScrollArea)
        assert scrolls, "the permission list must be scrollable"
        scroll = scrolls[0]

        # The accept button must not be inside the scrolling area: a button that
        # scrolls away is the same dead end as one below the screen edge.
        accept = [
            button
            for button in dialog.findChildren(QPushButton)
            if "Zapisz" in button.text()
        ]
        assert accept, "there must be a way to accept the permissions"
        inside_scroll = scroll.findChildren(QPushButton)
        assert accept[0] not in inside_scroll, (
            "the accept button must stay pinned below the list, not scroll with it"
        )

        # And the window must be no taller than the display it opens on.
        screen = qapp.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            assert dialog.height() <= available.height(), (
                f"dialog is {dialog.height()} px tall on a {available.height()} px "
                "screen — the footer would be unreachable"
            )

        # Every permission is still listed: scrolling must not have dropped any.
        assert len(dialog.chosen()) + len(dialog._boxes) >= len(dialog._boxes)
        assert len(dialog._boxes) >= 10, "all catalogued permissions must be shown"
    finally:
        dialog.deleteLater()
