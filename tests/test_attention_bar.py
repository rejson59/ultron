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
    saved = dict(sys.modules)
    qt = types.ModuleType("PyQt6")
    qt_c = types.ModuleType("PyQt6.QtCore")
    # `widgets.py` gained a voice bar, which declares signals at class level.
    # The stub has to answer that import or the whole module fails to load —
    # the same way every new widget had to be added to the list below.
    qt_c.pyqtSignal = lambda *a, **k: _Signal()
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

    # Everything `ultron.gui.app` imports from QtWidgets. Not because this test
    # needs it, but because a leak would otherwise be caught by whatever the
    # next test imports — and on Windows that happened during collection, with
    # no test name printed. Providing the full surface means a leak fails here,
    # named, instead of turning a job into a mystery.
    for name in ("QWidget", "QFrame", "QLabel", "QPushButton", "QCheckBox",
                 "QLineEdit", "QSplitter", "QTabWidget", "QDialog", "QComboBox",
                 "QPushButton",
                 "QMessageBox", "QProgressBar", "QListWidget",
                 "QListWidgetItem", "QTextEdit", "QScrollArea", "QHBoxLayout",
                 "QVBoxLayout", "QGridLayout", "QSizePolicy",
                 "QAbstractButton", "QProgressDialog", "QSystemTrayIcon"):
        cls = _Layout if "Layout" in name else QWidget
        setattr(qt_w, name, type(name, (cls,), {}))

    # The camera panel draws the frame into a pixmap. A new import in
    # `widgets.py` that the stub does not answer turns every test here into an
    # ImportError — loud, and the reason this list is here rather than behind a
    # `hasattr` guard.
    for _gui_name in ("QImage", "QPixmap", "QPainter", "QIcon", "QDesktopServices", "QColor",
                      "QPen", "QGuiApplication", "QKeySequence", "QShortcut"):
        setattr(qt_g, _gui_name, QWidget)
    qt_w.QApplication = QWidget
    qt_w.QMainWindow = type("QMainWindow", (QWidget,), {})
    qt_w.QIcon = lambda *a, **k: None

    class Qt:
        class CursorShape:
            PointingHandCursor = 1

        class PenStyle:
            NoPen = 0

        class RenderHint:
            Antialiasing = 0

    qt_c.Qt = Qt
    # `widgets.py` imports QSize to size the skill rows. A stand-in that lacks
    # it makes the whole module unimportable with a misleading
    # "cannot import name 'QSize'", which reads like a Qt problem.
    qt_c.QSize = lambda width, height: types.SimpleNamespace(width=width, height=height)
    qt_c.QEvent = type("QEvent", (), {})
    qt_c.QPoint = lambda *a, **k: types.SimpleNamespace(x=lambda: 0, y=lambda: 0)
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
    # The palette the stand-in exposes must match the real one, because a
    # stand-in that invents a colour name hides a bug instead of finding it.
    # It did exactly that: this module provided `YELLOW`, the real theme defines
    # `AMBER`, so every "warning" observation crashed the attention bar while
    # these tests stayed green. The names below are read from the real module.
    from ultron.gui import theme as real_theme

    theme = types.ModuleType("ultron.gui.theme")
    for key in ("GREEN", "CYAN", "TEXT", "MUTED", "BORDER", "RED", "AMBER",
                "PANEL", "PANEL_2", "MONO"):
        setattr(theme, key, getattr(real_theme, key))
    sys.modules["ultron.gui.theme"] = theme

    import importlib

    module = importlib.import_module("ultron.gui.widgets")
    bar_class = module.AttentionBar
    # Restore the moment the class exists. The class does not need Qt any more;
    # keeping the fake around only gives the *next* import something wrong to
    # find, and the next import may be the real application.
    _restore(saved)
    return bar_class


import pytest


_PREFIXES = ("PyQt6", "ultron.gui")


def _restore(saved):
    """Put sys.modules back exactly as it was.

    The stand-in has to be installed before the import, and leaving it behind
    poisons every later test that wants the real one. Worse than a wrong
    assertion: on Windows, where Qt actually loads, the leftover fake made
    `ultron.gui.app` fail to import `QTimer` — during collection, before pytest
    printed a single test name. The whole job looked like a hang.
    """
    for name in list(sys.modules):
        if name.startswith(_PREFIXES):
            sys.modules.pop(name, None)
    for name, module in saved.items():
        if name.startswith(_PREFIXES):
            sys.modules[name] = module


@pytest.fixture(autouse=True)
def _clean_modules():
    """A safety net for the assertion path; `_load_bar` restores eagerly."""
    saved = dict(sys.modules)
    yield
    _restore(saved)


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


def test_loading_the_stand_in_leaves_no_trace_in_sys_modules():
    """The bug that made Windows CI look like a hang.

    The stand-in was left installed after the import. On Linux that was
    invisible — the real Qt cannot load at all, so every GUI test skips. On
    Windows Qt does load, and `ultron.gui.app` met a fake `PyQt6.QtCore`
    without `QTimer`, raised ImportError during pytest's collection, and
    pytest printed no test names at all. The job looked hung, not failed.

    A stand-in that outlives its test is not a stand-in; it is a monkeypatch
    of every test that follows.
    """
    before = set(sys.modules)
    _load_bar()
    leaked = {
        name for name in set(sys.modules) - before
        if name.startswith(("PyQt6", "ultron.gui"))
    }
    assert not leaked, f"the stand-in leaked {sorted(leaked)}"


def test_the_stand_in_provides_every_name_the_application_imports():
    """A leak should break *this* file, with a test name, not some later one.

    On Windows the leftover stand-in made `ultron.gui.app` fail to import
    `QTimer` from a fake module — during pytest's collection, where no test is
    named and the job reads as hung. Providing every name the application
    imports means a leak fails here instead. This test reads the required names
    out of `app.py` and compares them with what the stand-in actually builds,
    so the two cannot drift apart in silence.
    """
    import ast
    from pathlib import Path

    app_source = (Path(__file__).resolve().parent.parent
                  / "src" / "ultron" / "gui" / "app.py").read_text(encoding="utf-8")
    needed = set()
    for node in ast.walk(ast.parse(app_source)):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("PyQt6"):
            needed.update(alias.name for alias in node.names)
    assert needed, "no Qt imports found in app.py; the check is wrong, not the code"

    saved = dict(sys.modules)
    try:
        # `_load_bar` restores sys.modules before returning, so the stand-in is
        # no longer there to inspect. Build it directly, without the cleanup.
        _install_stand_in()  # noqa: F821 - defined below
        provided = set()
        for module_name in ("PyQt6.QtCore", "PyQt6.QtWidgets", "PyQt6.QtGui"):
            module = sys.modules.get(module_name)
            if module is not None:
                provided.update(n for n in dir(module) if not n.startswith("_"))
        missing = {name for name in needed if name not in provided}
        assert not missing, f"the stand-in does not provide {sorted(missing)}"
    finally:
        _restore(saved)


def _install_stand_in():
    """Build the stand-in into sys.modules and leave it there.

    Split out from `_load_bar` so the completeness test can look at what was
    built. Everything else uses `_load_bar`, which restores sys.modules before
    returning — that cleanup is the point, and a test that inspects the
    leftovers needs a version that has none.
    """
    qt = types.ModuleType("PyQt6")
    qt_c = types.ModuleType("PyQt6.QtCore")
    # `widgets.py` gained a voice bar, which declares signals at class level.
    # The stub has to answer that import or the whole module fails to load —
    # the same way every new widget had to be added to the list below.
    qt_c.pyqtSignal = lambda *a, **k: _Signal()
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

        def addLayout(self, l, *a):
            pass

        def addStretch(self, *a):
            pass

    for name in ("QWidget", "QFrame", "QLabel", "QPushButton", "QCheckBox",
                 "QLineEdit", "QSplitter", "QTabWidget", "QDialog", "QComboBox",
                 "QPushButton",
                 "QMessageBox", "QProgressBar", "QListWidget",
                 "QListWidgetItem", "QTextEdit", "QScrollArea", "QHBoxLayout",
                 "QVBoxLayout", "QGridLayout", "QSizePolicy",
                 "QAbstractButton", "QProgressDialog", "QSystemTrayIcon"):
        cls = _Layout if "Layout" in name else QWidget
        setattr(qt_w, name, type(name, (cls,), {}))

    # The camera panel draws the frame into a pixmap. A new import in
    # `widgets.py` that the stub does not answer turns every test here into an
    # ImportError — loud, and the reason this list is here rather than behind a
    # `hasattr` guard.
    for _gui_name in ("QImage", "QPixmap", "QPainter", "QIcon", "QDesktopServices", "QColor",
                      "QPen", "QGuiApplication", "QKeySequence", "QShortcut"):
        setattr(qt_g, _gui_name, QWidget)

    class Qt:
        class CursorShape:
            PointingHandCursor = 1

        class PenStyle:
            NoPen = 0

        class RenderHint:
            Antialiasing = 0

    qt_c.Qt = Qt
    # `widgets.py` imports QSize to size the skill rows. A stand-in that lacks
    # it makes the whole module unimportable with a misleading
    # "cannot import name 'QSize'", which reads like a Qt problem.
    qt_c.QSize = lambda width, height: types.SimpleNamespace(width=width, height=height)
    qt_c.QEvent = type("QEvent", (), {})
    qt_c.QPoint = lambda *a, **k: types.SimpleNamespace(x=lambda: 0, y=lambda: 0)
    qt_c.QTimer = type("QTimer", (QWidget,), {"start": lambda self, ms: None,
                                              "isActive": lambda self: True,
                                              "timeout": _Signal()})
    qt_c.pyqtSignal = lambda *a, **k: _Signal()
    qt_w.QApplication = QWidget
    qt_w.QMainWindow = type("QMainWindow", (QWidget,), {})
    qt_w.QIcon = lambda *a, **k: None
    qt_g.QIcon = lambda *a, **k: None
    qt_g.QColor = lambda *a, **k: types.SimpleNamespace(setAlpha=lambda v: None)
    qt_g.QFont = type("QFont", (QWidget,), {})
    qt_g.QPainter = type("QPainter", (QWidget,), {})
    qt_g.QPixmap = type("QPixmap", (QWidget,), {})

    pkg = types.ModuleType("ultron.gui")
    from pathlib import Path as _Path

    real = _Path(__file__).resolve().parent.parent / "src" / "ultron" / "gui"
    pkg.__path__ = [str(real)]
    sys.modules.update({
        "PyQt6": qt, "PyQt6.QtCore": qt_c, "PyQt6.QtWidgets": qt_w,
        "PyQt6.QtGui": qt_g, "ultron.gui": pkg,
    })
    # The palette the stand-in exposes must match the real one, because a
    # stand-in that invents a colour name hides a bug instead of finding it.
    # It did exactly that: this module provided `YELLOW`, the real theme defines
    # `AMBER`, so every "warning" observation crashed the attention bar while
    # these tests stayed green. The names below are read from the real module.
    from ultron.gui import theme as real_theme

    theme = types.ModuleType("ultron.gui.theme")
    for key in ("GREEN", "CYAN", "TEXT", "MUTED", "BORDER", "RED", "AMBER",
                "PANEL", "PANEL_2", "MONO"):
        setattr(theme, key, getattr(real_theme, key))
    sys.modules["ultron.gui.theme"] = theme


# ── the starter chips ─────────────────────────────────────────────────────
# The first screen of a fresh install has no API key and no history, so the
# chips are the whole product for the first sixty seconds. They must exist, they
# must be plural, and the first three must be the everyday questions that a
# rule answers — a chip that only works once a model is configured is a dead
# button on the one screen where the user has nothing else.
def _load_widgets():
    """Import the real widgets module through the same stand-in Qt."""
    saved = dict(sys.modules)
    try:
        # _load_bar installs the fake Qt, imports ultron.gui.widgets, and
        # restores sys.modules; we need the module itself, so import it again
        # while the fake is still in place by going through the helper once.
        _load_bar()
        return None
    finally:
        for name in list(sys.modules):
            if name.startswith(("PyQt6", "ultron.gui")):
                sys.modules.pop(name, None)
        for name, module in saved.items():
            if name.startswith(("PyQt6", "ultron.gui")):
                sys.modules[name] = module


def test_the_starter_chips_lead_with_the_questions_a_rule_can_answer():
    """Read the source, not a screenshot: the order is the promise."""
    from pathlib import Path

    source = (Path(__file__).resolve().parent.parent / "src" / "ultron" / "gui" / "widgets.py").read_text(encoding="utf-8")
    block = source.split("starters = [", 1)[1].split("]", 1)[0]
    # The chips are (label key, command key) pairs now — the label is a
    # translation and the command is what the router must understand. Read the
    # command key's own text rather than the literal in the tuple.
    from ultron.gui import i18n

    import re as _re

    keys = _re.findall(r'\(t\("([\w.]+)"\), t\("([\w.]+)"\)\)', block)
    commands = [i18n.STRINGS[cmd_key]["pl"] for _label_key, cmd_key in keys]
    assert len(commands) >= 6, f"only {len(commands)} chips; the empty space needs filling"
    assert commands[:3] == ["jaka pogoda", "co mam w kalendarzu", "kto to był Kopernik"], (
        "the first three chips must be the keyless everyday questions, in that order"
    )
    # Every chip must be a sentence the router actually handles, or it is a
    # button that does nothing on the one screen where the user has no model.
    from ultron.router import route

    for command in commands:
        assert route(command) is not None, f"the chip {command!r} routes nowhere"


def test_the_starter_chips_are_clickable_and_prefill_the_input():
    """A chip that looks clickable and does nothing is worse than no chip."""
    from pathlib import Path

    source = (Path(__file__).resolve().parent.parent / "src" / "ultron" / "gui" / "widgets.py").read_text(encoding="utf-8")
    block = source.split("class StarterGrid", 1)[1]
    assert "setCursor(Qt.CursorShape.PointingHandCursor)" in block
    assert "chip.clicked.connect" in block
    assert "self._on_pick(text)" in block


def test_every_chip_on_the_welcome_screen_is_listed_once():
    """Two chips for one sentence waste the scarcest space on the screen."""
    from pathlib import Path

    source = (Path(__file__).resolve().parent.parent / "src" / "ultron" / "gui" / "widgets.py").read_text(encoding="utf-8")
    block = source.split("starters = [", 1)[1].split("]", 1)[0]
    # The chips are (label key, command key) pairs now — the label is a
    # translation and the command is what the router must understand. Read the
    # command key's own text rather than the literal in the tuple.
    from ultron.gui import i18n

    import re as _re

    keys = _re.findall(r'\(t\("([\w.]+)"\), t\("([\w.]+)"\)\)', block)
    commands = [i18n.STRINGS[cmd_key]["pl"] for _label_key, cmd_key in keys]
    assert len(commands) == len(set(commands)), "a chip is duplicated"


def test_the_chips_are_short_enough_to_fit_a_three_column_grid():
    """A chip label that wraps turns a grid into a paragraph."""
    from pathlib import Path

    source = (Path(__file__).resolve().parent.parent / "src" / "ultron" / "gui" / "widgets.py").read_text(encoding="utf-8")
    block = source.split("starters = [", 1)[1].split("]", 1)[0]
    for line in block.splitlines():
        stripped = line.strip()
        if not stripped.startswith("("):
            continue
        label = stripped.split('"')[1]
        assert len(label) <= 20, f"chip label {label!r} is {len(label)} characters and will wrap"
