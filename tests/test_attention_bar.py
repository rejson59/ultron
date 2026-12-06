"""The attention bar, executed rather than only imported.

The GUI tests skip on machines without Qt — which is most CI containers — so
the bar added for unprompted observations would be verified by nothing but an
import. This module runs the real class against a minimal stand-in for the Qt
widgets it touches. It is not a substitute for the offscreen test; it is what
is left when the offscreen test cannot run.
"""

from __future__ import annotations

import sys
import types


def _load_bar():
    """Import the real AttentionBar, with a stand-in Qt in front of it."""
    qt = types.ModuleType("PyQt6")
    qt_c = types.ModuleType("PyQt6.QtCore")
    qt_w = types.ModuleType("PyQt6.QtWidgets")
    qt_g = types.ModuleType("PyQt6.QtGui")

    class _Signal:
        def __init__(self):
            self._fns = []

        def connect(self, fn):
            self._fns.append(fn)

        def disconnect(self):
            if not self._fns:
                raise TypeError("nothing connected")
            self._fns.clear()

        def emit(self, *a):
            for fn in list(self._fns):
                fn(*a)

    class QWidget:
        def __init__(self, *a, **k):
            self._vis = False
            self._t = ""
            self.clicked = _Signal()

        def setVisible(self, v):
            self._vis = bool(v)

        def isVisible(self):
            return self._vis

        def setObjectName(self, n):
            pass

        def setStyleSheet(self, s):
            pass

        def setCursor(self, c):
            pass

        def setFixedSize(self, *a):
            pass

        def setWordWrap(self, w):
            pass

        def setText(self, t):
            self._t = t

        def text(self):
            return self._t

        def setReadOnly(self, b):
            pass

        def append(self, x):
            pass

        def verticalScrollBar(self):
            return types.SimpleNamespace(setValue=lambda v: None, maximum=lambda: 0)

    class _Layout(QWidget):
        def setContentsMargins(self, *a):
            pass

        def setSpacing(self, *a):
            pass

        def addWidget(self, w, *a):
            pass

    for name in ("QWidget", "QFrame", "QLabel", "QPushButton",
                 "QListWidget", "QListWidgetItem", "QProgressBar",
                 "QTextEdit", "QHBoxLayout", "QVBoxLayout"):
        cls = _Layout if "Layout" in name else QWidget
        setattr(qt_w, name, type(name, (cls,), {}))

    class Qt:
        class CursorShape:
            PointingHandCursor = 1

        class PenStyle:
            NoPen = 0

        class RenderHint:
            Antialiasing = 0

    qt_c.Qt = Qt
    qt_w.QApplication = object

    from pathlib import Path as _Path

    real = _Path(__file__).resolve().parent.parent / "src" / "ultron" / "gui"
    pkg = types.ModuleType("ultron.gui")
    # Point at the real directory: an empty __path__ makes `ultron.gui.widgets`
    # unfindable, which is a test that fails for its own scaffolding.
    pkg.__path__ = [str(real)]
    sys.modules.update({
        "PyQt6": qt, "PyQt6.QtCore": qt_c, "PyQt6.QtWidgets": qt_w,
        "PyQt6.QtGui": qt_g, "ultron.gui": pkg,
    })
    theme = types.ModuleType("ultron.gui.theme")
    for key in ("GREEN", "CYAN", "TEXT", "MUTED", "BORDER", "RED",
                "YELLOW", "PANEL", "PANEL_2", "MONO"):
        setattr(theme, key, "#fff")
    sys.modules["ultron.gui.theme"] = theme

    import importlib

    module = importlib.import_module("ultron.gui.widgets")
    return module.AttentionBar


import pytest


@pytest.fixture(autouse=True)
def _restore_modules():
    """Put sys.modules back the way it was.

    The stand-in Qt has to be installed before the import, and leaving it there
    poisons every later test that wants the real one — `test_gui_colours` read
    a fake `ultron.gui.widgets` and failed in the full suite while passing on
    its own. A test that breaks its neighbours is a bug in the test.
    """
    saved = dict(sys.modules)
    yield
    for name in list(sys.modules):
        if name.startswith("PyQt6") or name == "ultron.gui" or name.startswith("ultron.gui."):
            sys.modules.pop(name, None)
    for name, module in saved.items():
        if name.startswith("PyQt6") or name.startswith("ultron.gui"):
            sys.modules[name] = module


def test_the_bar_shows_an_observation_and_its_command():
    AttentionBar = _load_bar()
    from ultron.watcher import Observation

    bar = AttentionBar()
    observation = Observation(
        rule="disk_pressure", message="Na dysku zostało 3.2%.", severity="urgent",
        action="ultron space",
    )
    bar.show_observation(observation, on_run=lambda o: None)
    assert bar.isVisible()
    assert "3.2" in bar.message.text()
    assert bar.action.isVisible()


def test_the_bar_runs_the_observation_it_is_showing():
    AttentionBar = _load_bar()
    from ultron.watcher import Observation

    bar = AttentionBar()
    ran = []
    bar.show_observation(
        Observation(rule="r", message="m", severity="warning", action="ultron space"),
        on_run=ran.append,
    )
    bar.action.clicked.emit()
    assert [o.rule for o in ran] == ["r"]


def test_the_bar_is_silent_when_there_is_nothing_to_offer():
    AttentionBar = _load_bar()
    from ultron.watcher import Observation

    bar = AttentionBar()
    bar.show_observation(Observation(rule="r", message="m", severity="note", action=""),
                         on_run=lambda o: None)
    assert not bar.action.isVisible(), "an empty command must not render a button"


def test_closing_the_bar_hides_it():
    AttentionBar = _load_bar()
    from ultron.watcher import Observation

    bar = AttentionBar()
    bar.show_observation(Observation(rule="r", message="m", severity="note", action=""),
                         on_run=lambda o: None)
    bar.clear()
    assert not bar.isVisible()
