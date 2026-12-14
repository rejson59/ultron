"""The update section of Settings, executed against a stand-in Qt.

The window already had a header button that appears when GitHub reports a newer
release — and hides on *every* other outcome, including "this is a source
checkout, update with git". So a person running from a checkout had a screen
that never mentioned updating at all.

This is the section that answers it, and the behaviour under test is the one
that matters: the text has to match the install method, because telling someone
to press UPDATE on a git checkout would be advice that corrupts their tree.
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
        pass

    def setEnabled(self, b) -> None:
        self._enabled = b

    def isEnabled(self) -> bool:
        return getattr(self, "_enabled", True)

    def setChecked(self, b) -> None:
        self._checked = b

    def setMinimumHeight(self, h) -> None:
        pass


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
    qt_c.QCoreApplication = types.SimpleNamespace(processEvents=lambda: None)

    class Qt:
        class AlignmentFlag:
            AlignCenter = 0

        class ItemDataRole:
            UserRole = 256

        class CursorShape:
            PointingHandCursor = 13

    qt_c.Qt = Qt
    qt_c.QSize = lambda w, h: types.SimpleNamespace(width=w, height=h)

    for name in ("QWidget", "QFrame", "QLabel", "QPushButton", "QCheckBox", "QLineEdit",
                 "QSplitter", "QTabWidget", "QDialog", "QComboBox", "QMessageBox",
                 "QProgressBar", "QTextEdit", "QScrollArea", "QListWidget",
                 "QListWidgetItem", "QSizePolicy"):
        setattr(qt_w, name, type(name, (_Widget,), {}))
    for name in ("QHBoxLayout", "QVBoxLayout", "QGridLayout"):
        setattr(qt_w, name, type(name, (_Layout,), {}))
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


def _dialog(widgets, monkeypatch, *, mode="git", info=None):
    """A SettingsDialog with the update section, and the updater stubbed."""
    import ultron.updater as updater_module

    monkeypatch.setattr(updater_module, "update_mode", lambda: mode)
    if info is not None:
        monkeypatch.setattr(updater_module, "check_for_update", lambda *a, **k: info)
    dialog = widgets.SettingsDialog.__new__(widgets.SettingsDialog)
    # The section is built inside __init__ among a dozen others; these tests run
    # the two methods that own it, on an object with only what they touch.
    dialog._update_state = {}
    dialog.update_version = _Widget()
    dialog.update_hint = _Widget()
    dialog.btn_check_update = _Widget()
    return dialog


def test_the_section_names_the_version_and_the_mode(widgets, monkeypatch):
    dialog = _dialog(widgets, monkeypatch, mode="git")
    dialog._show_update_state()
    assert "git" in dialog.update_version.text()
    # The real version, not a hardcoded fragment: a pin like "0.5" fails on
    # every bump and makes the release look broken when it is only this test.
    from ultron import __version__

    assert __version__ in dialog.update_version.text() or "?" in dialog.update_version.text()


def test_a_git_checkout_is_told_to_use_git(widgets, monkeypatch):
    """The failure that matters: telling a checkout to swap its own files."""
    dialog = _dialog(widgets, monkeypatch, mode="git")
    dialog._show_update_state()
    hint = dialog.update_hint.text()
    assert "git pull" in hint
    assert "SHA256" not in hint, "a checkout was offered the binary swap path"


def test_an_installed_copy_is_told_about_the_swap(widgets, monkeypatch):
    dialog = _dialog(widgets, monkeypatch, mode="binary")
    dialog._show_update_state()
    assert "SHA256" in dialog.update_hint.text()


def test_a_pip_install_is_told_to_use_pip(widgets, monkeypatch):
    dialog = _dialog(widgets, monkeypatch, mode="pip")
    dialog._show_update_state()
    assert "pip install" in dialog.update_hint.text()


def test_an_unknown_mode_says_so_instead_of_offering_a_swap(widgets, monkeypatch):
    """The Polish sentence says it; so must the English one.

    The default language is Polish, so a test that only looked for the English
    word was checking a language the window was not in.
    """
    dialog = _dialog(widgets, monkeypatch, mode="")
    dialog._show_update_state()
    text = dialog.update_hint.text()
    # Polish is the default language; the English text says "unknown", the
    # Polish one says it is not known how this copy was installed.
    assert "nie wiem" in text.lower() or "unknown" in text.lower()
    # The important half: it does not offer a swap it cannot perform.
    assert "SHA256" not in text


def test_checking_now_shows_the_newer_version(widgets, monkeypatch):
    dialog = _dialog(
        widgets, monkeypatch, mode="binary",
        info={"available": True, "latest": "9.9.9", "current": "0.5.0", "mode": "binary"},
    )
    dialog._check_update_now()
    assert "9.9.9" in dialog.update_hint.text()
    assert dialog.update_report()["latest"] == "9.9.9"
    assert dialog.btn_check_update.isEnabled(), "the button stayed dead after a check"


def test_checking_now_with_nothing_newer_says_so(widgets, monkeypatch):
    dialog = _dialog(
        widgets, monkeypatch, mode="git",
        info={"available": False, "latest": "0.5.0", "current": "0.5.0", "mode": "git"},
    )
    dialog._check_update_now()
    text = dialog.update_hint.text().lower()
    assert "latest" in text or "najnowsza" in text


def test_an_offline_check_is_an_answer_not_a_crash(widgets, monkeypatch):
    """This machine has no route to GitHub; the section must still work."""
    import ultron.updater as updater_module

    def explode(*a, **k):
        raise OSError("network is unreachable")

    monkeypatch.setattr(updater_module, "update_mode", lambda: "git")
    monkeypatch.setattr(updater_module, "check_for_update", explode)
    dialog = _dialog(widgets, monkeypatch, mode="git")

    dialog._check_update_now()

    assert "network is unreachable" in dialog.update_hint.text() or "OSError" in dialog.update_hint.text()
    assert dialog.btn_check_update.isEnabled(), "the button stayed dead after a failure"


def test_the_report_is_empty_before_any_check(widgets, monkeypatch):
    """An empty dict means 'not asked', which is different from 'nothing new'."""
    dialog = _dialog(widgets, monkeypatch, mode="git")
    assert dialog.update_report() == {}
