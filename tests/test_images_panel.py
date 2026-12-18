"""The images tab, executed rather than only imported.

The gallery panel is the one part of the window whose whole job is showing
pictures; a panel that reports "saved: /path/x.png" and draws nothing is
indistinguishable, in a log, from one that shows blank rows. These tests run
the real `ImagesPanel` against a stand-in Qt that records what was listed and
opened, and a stand-in generator that fails on purpose.
"""

from __future__ import annotations

import sys
import time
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


class _Widget:
    """Enough of a QWidget to construct the panel and read it back."""

    drawn: list = []

    def __init__(self, text="", *a, **k) -> None:
        self._text = str(text)
        self._enabled = True
        self._visible = True
        self.clicked = _Signal()
        self._pixmap = None

    def setText(self, t) -> None:
        self._text = str(t)

    def text(self) -> str:
        return self._text

    def setPlaceholderText(self, t) -> None:
        self._placeholder = t

    def setWordWrap(self, w) -> None:
        self._wrap = w

    def setToolTip(self, t) -> None:
        self._tip = t

    def toolTip(self) -> str:
        return getattr(self, "_tip", "")

    def setEnabled(self, b) -> None:
        self._enabled = bool(b)

    def isEnabled(self) -> bool:
        return self._enabled

    def setVisible(self, v) -> None:
        self._visible = bool(v)

    def isVisible(self) -> bool:
        return self._visible

    def setObjectName(self, n) -> None:
        self._name = n

    def objectName(self) -> str:
        return getattr(self, "_name", "")

    def setStyleSheet(self, s) -> None:
        pass

    def setIcon(self, icon) -> None:
        self._icon = icon

    def icon(self):
        return getattr(self, "_icon", None)

    def setData(self, role, value) -> None:
        self._data = value

    def data(self, role):
        return getattr(self, "_data", None)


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
    def __init__(self, *a, **k) -> None:
        super().__init__(*a, **k)
        self._items: list = []
        self._current = None
        self.itemDoubleClicked = _Signal()

    def addItem(self, item) -> None:
        self._items.append(item)

    def clear(self) -> None:
        self._items.clear()
        self._current = None

    def count(self) -> int:
        return len(self._items)

    def item(self, index):
        return self._items[index]

    def setCurrentRow(self, row) -> None:
        self._current = self._items[row] if 0 <= row < len(self._items) else None

    def currentItem(self):
        return self._current


class _ComboBox(_Widget):
    def __init__(self, *a, **k) -> None:
        super().__init__(*a, **k)
        self._rows: list = []

    def addItem(self, label, data=None) -> None:
        self._rows.append((label, data))

    def currentData(self):
        return self._rows[0][1] if self._rows else None


class _Thread(_Widget):
    """Runs its job synchronously: the tests are about outcomes, not scheduling."""

    def __init__(self, *a, **k) -> None:
        super().__init__(*a, **k)
        self.finished = _Signal()

    def start(self) -> None:
        self.run()
        self.finished.emit()

    def run(self) -> None:
        pass


@pytest.fixture()
def panel(monkeypatch):
    """The real ImagesPanel, wired to fakes that record what it showed."""
    saved = dict(sys.modules)
    for mod in [m for m in sys.modules if m.startswith(("PyQt6", "ultron.gui"))]:
        del sys.modules[mod]

    qt = types.ModuleType("PyQt6")
    qt_c = types.ModuleType("PyQt6.QtCore")
    qt_w = types.ModuleType("PyQt6.QtWidgets")
    qt_g = types.ModuleType("PyQt6.QtGui")

    qt_c.pyqtSignal = lambda *a, **k: _Signal()
    qt_c.pyqtSlot = lambda *a, **k: (lambda fn: fn)
    qt_c.QThread = _Thread
    qt_c.QObject = _Widget

    class Qt:
        class ItemDataRole:
            UserRole = 32

        class AlignmentFlag:
            AlignCenter = 0x84

    qt_c.Qt = Qt
    qt_c.QSize = lambda width, height: types.SimpleNamespace(width=width, height=height)
    qt_c.QUrl = types.SimpleNamespace(fromLocalFile=lambda p: ("file", p))

    for name in (
        "QWidget", "QFrame", "QLabel", "QPushButton", "QCheckBox", "QLineEdit",
        "QTabWidget", "QDialog", "QMessageBox", "QProgressBar", "QTextEdit",
        "QScrollArea",
    ):
        setattr(qt_w, name, type(name, (_Widget,), {}))
    qt_w.QListWidget = _ListWidget
    qt_w.QListWidgetItem = _Widget
    qt_w.QComboBox = _ComboBox
    for name in ("QHBoxLayout", "QVBoxLayout", "QGridLayout"):
        setattr(qt_w, name, type(name, (_Layout,), {}))
    qt_w.QSizePolicy = _Widget
    qt_w.QApplication = _Widget

    opened: list = []
    qt_g.QIcon = lambda path=None: path
    qt_g.QDesktopServices = types.SimpleNamespace(openUrl=lambda url: opened.append(url) or True)
    qt_g.QColor = lambda *a, **k: None
    qt_g.QImage = _Widget
    qt_g.QPixmap = _Widget

    sys.modules.update({
        "PyQt6": qt, "PyQt6.QtCore": qt_c,
        "PyQt6.QtWidgets": qt_w, "PyQt6.QtGui": qt_g,
    })
    gui = types.ModuleType("ultron.gui")
    gui.__path__ = [str(Path(__file__).resolve().parent.parent / "src" / "ultron" / "gui")]
    sys.modules["ultron.gui"] = gui
    import ultron

    ultron.gui = gui
    ultron.__dict__["gui"] = gui

    from ultron.gui import widgets

    for mod in [m for m in sys.modules if m.startswith(("PyQt6", "ultron.gui"))]:
        del sys.modules[mod]
    for name, mod in saved.items():
        if name.startswith(("PyQt6", "ultron.gui")):
            sys.modules[name] = mod

    yield widgets


@pytest.fixture()
def opened(panel, monkeypatch):
    """What the panel tried to open, recorded instead of launched.

    Through the `open_with_system` seam, the same way the camera panel's tests
    stand in for `grab_frame`: reaching the real platform call here would open
    a viewer on someone's desktop mid-suite.
    """
    calls: list = []
    monkeypatch.setattr(panel, "open_with_system", lambda path: calls.append(str(path)) or True)
    return calls


@pytest.fixture()
def inline_task(monkeypatch):
    """BackgroundTask that runs now, on this thread: the tests are about what
    the panel did with the outcome, not about how a thread is scheduled."""
    from ultron.gui import worker

    class _Inline:
        def __init__(self, fn, *a, **k):
            self.done = _Signal()
            self.failed = _Signal()
            self.finished = _Signal()
            self._fn, self._a, self._k = fn, a, k

        def start(self):
            try:
                self.done.emit(self._fn(*self._a, **self._k))
            except Exception as exc:  # noqa: BLE001
                self.failed.emit(f"{type(exc).__name__}: {exc}")
            self.finished.emit()

    monkeypatch.setattr(worker, "BackgroundTask", _Inline)


def _seed(isolated_home, *names):
    root = isolated_home / "artifacts"
    root.mkdir(exist_ok=True)
    paths = []
    for index, name in enumerate(names):
        p = root / name
        p.write_bytes(b"\x89PNG\r\n")
        os_utime = (time.time() - 100 + index, time.time() - 100 + index)
        Path(p).touch()
        import os

        os.utime(p, os_utime)
        paths.append(p)
    return paths


def test_an_empty_gallery_says_so(panel, isolated_home):
    p = panel.ImagesPanel()

    assert p.gallery.count() == 0
    assert p.empty.isVisible(), "an empty gallery with no word about it is a broken panel"


def test_drawn_pictures_are_listed_newest_first_with_their_files(panel, isolated_home):
    _seed(isolated_home, "20260101-000000-stary.png", "20261217-000000-nowy.png")

    p = panel.ImagesPanel()

    assert p.gallery.count() == 2
    assert p.gallery.item(0).text() == "20261217-000000-nowy.png"
    assert p.gallery.item(0).data(None).endswith("20261217-000000-nowy.png")
    assert not p.empty.isVisible()
    assert "20261217" in p.gallery.item(0).toolTip()


def test_a_successful_draw_says_where_it_landed_and_shows_the_picture(panel, isolated_home, monkeypatch, inline_task):
    import ultron.images as images

    _seed(isolated_home, "20261217-000000-stary.png")
    made = []

    def fake_generate(*a, **k):
        # A real generate writes the file it reports; the gallery reads disk,
        # so a fake that only returns a path is a fake of a liar.
        target = isolated_home / "artifacts" / "20261217-000100-kot.png"
        target.write_bytes(b"\x89PNG\r\n")
        return images.ImageResult(
            True, target,
            "kot", provider="openai", model="gpt-image-1", size="1024x1024", seconds=1.5,
        )

    monkeypatch.setattr(images, "generate", fake_generate)

    p = panel.ImagesPanel()
    p.made.connect(made.append)
    p.prompt.setText("kot")
    p._draw()

    assert "20261217-000100-kot.png" in p.result.text()
    assert "openai" in p.result.text()
    assert p.gallery.count() == 2, "the new picture is not in the gallery"
    assert made and made[0]["path"].endswith("20261217-000100-kot.png")
    assert p.btn_draw.isEnabled(), "the button stayed dead after a draw"


def test_a_failed_draw_shows_the_reason_verbatim(panel, isolated_home, monkeypatch, inline_task):
    import ultron.images as images

    monkeypatch.setattr(
        images, "generate",
        lambda *a, **k: images.ImageResult(False, None, "kot", error="lokalny serwer: połączenie odrzucone"),
    )

    p = panel.ImagesPanel()
    p.prompt.setText("kot")
    p._draw()

    assert "połączenie odrzucone" in p.result.text()
    assert p.btn_draw.isEnabled(), "the button stayed dead after a failure"


def test_an_empty_prompt_is_refused_before_any_provider_is_called(panel, monkeypatch, inline_task):
    import ultron.images as images

    calls = []
    monkeypatch.setattr(images, "generate", lambda *a, **k: calls.append(a))

    p = panel.ImagesPanel()
    p._draw()

    assert calls == []
    assert p.result.text() != ""


def test_double_clicking_a_picture_opens_that_file(panel, isolated_home, opened):
    _seed(isolated_home, "20261217-000000-kot.png")

    p = panel.ImagesPanel()
    p._open_item(p.gallery.item(0))

    assert opened and opened[0].endswith("20261217-000000-kot.png")


def test_deleting_the_selected_picture_takes_it_off_disk_and_screen(panel, isolated_home):
    (isolated_home / "artifacts").mkdir(exist_ok=True)
    victim = isolated_home / "artifacts" / "20261217-000000-kot.png"
    victim.write_bytes(b"\x89PNG")

    p = panel.ImagesPanel()
    p.gallery.setCurrentRow(0)
    p._delete_selected()

    assert not victim.exists()
    assert p.gallery.count() == 0
    assert "20261217-000000-kot.png" in p.result.text()


def test_a_delete_outside_the_folder_is_refused_out_loud(panel, isolated_home, monkeypatch):
    import ultron.images as images

    _seed(isolated_home, "20261217-000000-kot.png")
    monkeypatch.setattr(images, "delete_generated", lambda path: False)

    p = panel.ImagesPanel()
    p.gallery.setCurrentRow(0)
    p._delete_selected()

    assert p.result.text() != "", "a refused delete must say so, not sit silent"
    assert p.gallery.count() == 1, "a refused delete must not empty the gallery"
