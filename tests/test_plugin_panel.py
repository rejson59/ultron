"""The plugins tab, executed rather than only imported.

The GUI suite skips where Qt is missing, and this panel is the only screen that
can switch a skill off. A switch that exists in the code and not on the screen
is the exact failure this project keeps producing, so the panel runs here against
a stand-in Qt that records what it drew and what it said.
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest


class _Signal:
    def __init__(self) -> None:
        self._fns: list = []

    def connect(self, fn) -> None:
        self._fns.append(fn)

    def emit(self, *a) -> None:
        for fn in list(self._fns):
            fn(*a)


class _Item:
    def __init__(self, text: str = "") -> None:
        self._text = text
        self._data = {}
        self._hidden = False
        self._fg = None
        self._tip = ""

    def setData(self, role, value) -> None:
        self._data[role] = value

    def data(self, role):
        return self._data.get(role)

    def setToolTip(self, text) -> None:
        self._tip = text

    def toolTip(self) -> str:
        return self._tip

    def setForeground(self, colour) -> None:
        self._fg = colour

    def setHidden(self, hidden) -> None:
        self._hidden = bool(hidden)

    def isHidden(self) -> bool:
        return self._hidden

    def text(self) -> str:
        return self._text


class _Widget:
    def __init__(self, *a, **k) -> None:
        self._text = ""
        self.clicked = _Signal()
        self.textChanged = _Signal()

    def setText(self, t) -> None:
        self._text = str(t)

    def text(self) -> str:
        return self._text

    def setWordWrap(self, w) -> None:
        pass

    def setStyleSheet(self, s) -> None:
        pass

    def setObjectName(self, n) -> None:
        self._name = n

    def setPlaceholderText(self, t) -> None:
        self._placeholder = t

    def setEnabled(self, b) -> None:
        self._enabled = b

    def isEnabled(self) -> bool:
        return getattr(self, "_enabled", True)


class _Layout(_Widget):
    def setContentsMargins(self, *a) -> None:
        pass

    def setSpacing(self, *a) -> None:
        pass

    def addWidget(self, w, *a) -> None:
        pass

    def addLayout(self, l, *a) -> None:
        pass

    def addStretch(self, *a) -> None:
        pass


class _ListWidget(_Widget):
    def __init__(self) -> None:
        super().__init__()
        self._items: list[_Item] = []
        self._row = -1

    def clear(self) -> None:
        self._items = []

    def addItem(self, item) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def item(self, index):
        return self._items[index]

    def setCurrentRow(self, row) -> None:
        self._row = row

    def currentRow(self) -> int:
        return self._row

    def currentItem(self):
        if 0 <= self._row < len(self._items):
            return self._items[self._row]
        return None


@pytest.fixture()
def widgets(monkeypatch):
    saved = dict(sys.modules)
    for mod in [m for m in sys.modules if m.startswith(("PyQt6", "ultron.gui"))]:
        del sys.modules[mod]

    qt = types.ModuleType("PyQt6")
    qt_c = types.ModuleType("PyQt6.QtCore")
    qt_w = types.ModuleType("PyQt6.QtWidgets")
    qt_g = types.ModuleType("PyQt6.QtGui")

    qt_c.pyqtSignal = lambda *a, **k: _Signal()
    qt_c.pyqtSlot = lambda *a, **k: (lambda fn: fn)

    class Qt:
        class AlignmentFlag:
            AlignCenter = 0

        class AspectRatioMode:
            KeepAspectRatio = 1

        class TransformationMode:
            FastTransformation = 1

        class ItemDataRole:
            UserRole = 256

        class CursorShape:
            PointingHandCursor = 13

        class PenStyle:
            NoPen = 0

        class RenderHint:
            Antialiasing = 1

    qt_c.Qt = Qt
    qt_c.QSize = lambda w, h: types.SimpleNamespace(width=w, height=h)
    qt_c.QObject = _Widget
    qt_c.QThread = _Widget
    qt_c.QCoreApplication = types.SimpleNamespace(processEvents=lambda: None)

    for name in ("QWidget", "QFrame", "QLabel", "QPushButton", "QCheckBox", "QLineEdit",
                 "QSplitter", "QTabWidget", "QDialog", "QComboBox", "QMessageBox",
                 "QProgressBar", "QTextEdit", "QScrollArea"):
        setattr(qt_w, name, type(name, (_Widget,), {}))
    for name in ("QHBoxLayout", "QVBoxLayout", "QGridLayout"):
        setattr(qt_w, name, type(name, (_Layout,), {}))
    qt_w.QListWidget = _ListWidget
    qt_w.QListWidgetItem = _Item
    qt_w.QSizePolicy = _Widget
    qt_w.QApplication = _Widget

    for name in ("QImage", "QPixmap", "QPainter", "QIcon", "QDesktopServices"):
        setattr(qt_g, name, _Widget)
    qt_g.QColor = lambda *a, **k: "#000"

    sys.modules.update({"PyQt6": qt, "PyQt6.QtCore": qt_c,
                        "PyQt6.QtWidgets": qt_w, "PyQt6.QtGui": qt_g})
    gui = types.ModuleType("ultron.gui")
    gui.__path__ = [str(Path(__file__).resolve().parent.parent / "src" / "ultron" / "gui")]
    sys.modules["ultron.gui"] = gui
    import ultron

    ultron.gui = gui
    ultron.__dict__["gui"] = gui
    from ultron.gui import widgets as module

    for mod in [m for m in sys.modules if m.startswith(("PyQt6", "ultron.gui"))]:
        del sys.modules[mod]
    for name, mod in saved.items():
        if name.startswith(("PyQt6", "ultron.gui")):
            sys.modules[name] = mod
    yield module


def _fake_plugins(enabled: bool = True):
    return [
        {
            "name": "weather",
            "version": "1.0.0",
            "description": "the weather skill",
            "kind": "builtin",
            "enabled": enabled,
            "removed": False,
            "path": "/tmp/weather",
        },
        {
            "name": "my_skill",
            "version": "2.0.0",
            "description": "mine",
            "kind": "user",
            "enabled": True,
            "removed": False,
            "path": "/tmp/my_skill",
        },
    ]


def test_the_panel_lists_every_plugin(widgets, monkeypatch):
    monkeypatch.setattr(widgets, "plugin_list", lambda: _fake_plugins())
    panel = widgets.PluginPanel()
    assert panel.list.count() == 2
    assert "weather" in panel.list.item(0).text()


def test_a_disabled_row_looks_disabled(widgets, monkeypatch):
    """A switch whose two states look alike is not a switch."""
    monkeypatch.setattr(widgets, "plugin_list", lambda: _fake_plugins(enabled=False))
    panel = widgets.PluginPanel()
    assert panel.list.item(0).text().startswith("○")
    assert panel.list.item(0)._fg is not None


def test_toggling_calls_through_and_reloads(widgets, monkeypatch):
    calls = []
    monkeypatch.setattr(widgets, "plugin_list", lambda: _fake_plugins())
    monkeypatch.setattr(
        widgets,
        "set_plugin_enabled",
        lambda name, enabled: calls.append((name, enabled)) or {"ok": True, "enabled": enabled},
    )
    panel = widgets.PluginPanel()
    seen = []
    panel.changed.connect(seen.append)
    panel.list.setCurrentRow(0)
    panel._toggle()

    assert calls == [("weather", False)], calls
    assert seen and seen[0]["enabled"] is False


def test_a_failed_toggle_shows_the_reason_not_a_generic_word(widgets, monkeypatch):
    monkeypatch.setattr(widgets, "plugin_list", lambda: _fake_plugins())
    monkeypatch.setattr(
        widgets,
        "set_plugin_enabled",
        lambda name, enabled: {"ok": False, "error": "no such plugin: weather"},
    )
    panel = widgets.PluginPanel()
    panel.list.setCurrentRow(0)
    panel._toggle()
    assert "no such plugin" in panel.status.text()


def test_removing_a_builtin_explains_what_to_do_instead(widgets, monkeypatch):
    """The refusal names the alternative. 'failed' would hide the useful half."""
    monkeypatch.setattr(widgets, "plugin_list", lambda: _fake_plugins())
    monkeypatch.setattr(
        widgets,
        "remove_plugin",
        lambda name: {"ok": False, "builtin": True, "error": "weather cannot be deleted — switch it off instead"},
    )
    panel = widgets.PluginPanel()
    panel.list.setCurrentRow(0)
    panel._remove()
    assert "switch it off" in panel.status.text()


def test_the_filter_hides_rows_that_do_not_match(widgets, monkeypatch):
    monkeypatch.setattr(widgets, "plugin_list", lambda: _fake_plugins())
    panel = widgets.PluginPanel()
    panel._apply_filter("weather")
    assert panel.list.item(1).isHidden()
    assert not panel.list.item(0).isHidden()


def test_the_status_says_what_off_means(widgets, monkeypatch):
    """'Off' in a list can mean a great many things. This one means 'not loaded'."""
    monkeypatch.setattr(widgets, "plugin_list", lambda: _fake_plugins(enabled=False))
    panel = widgets.PluginPanel()
    assert "1" in panel.status.text() and "2" in panel.status.text()


def test_the_screenshot_script_photographs_the_plugins_tab():
    script = (Path(__file__).resolve().parent.parent / "scripts" / "gui_render.py").read_text(
        encoding="utf-8"
    )
    assert "tab.plugins" in script, "the screenshot script has no plugins stage"
    assert "-plugins.png" in script
