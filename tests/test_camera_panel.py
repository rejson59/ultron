"""The camera tab, executed rather than only imported.

The GUI suite skips where Qt is missing, and the camera panel is the one part of
this window whose whole job is a picture: a panel that reports "frame captured"
and draws nothing is indistinguishable, in a log, from one that shows black.
These tests run the real `CameraPanel` against a stand-in Qt that records what
was drawn, and a stand-in camera that fails on purpose.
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
    """Enough of a QWidget to construct the panel and read it back."""

    drawn: list = []

    def __init__(self, *a, **k) -> None:
        self._text = ""
        self._enabled = True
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

    def setAlignment(self, a) -> None:
        self._align = a

    def setToolTip(self, t) -> None:
        self._tip = t

    def setEnabled(self, b) -> None:
        self._enabled = bool(b)

    def isEnabled(self) -> bool:
        return self._enabled

    def setObjectName(self, n) -> None:
        self._name = n

    def objectName(self) -> str:
        return getattr(self, "_name", "")

    def setStyleSheet(self, s) -> None:
        pass

    def setMinimumHeight(self, h) -> None:
        pass

    def setPixmap(self, p) -> None:
        self._pixmap = p
        _Widget.drawn.append(p)

    def pixmap(self):
        return self._pixmap

    def size(self):
        return _Size(720, 420)

    def resizeEvent(self, event):  # noqa: N802 - Qt naming
        pass


class _Size:
    def __init__(self, w: int, h: int) -> None:
        self._w, self._h = w, h

    def width(self) -> int:
        return self._w

    def height(self) -> int:
        return self._h


class _Layout(_Widget):
    def setContentsMargins(self, *a) -> None:
        pass

    def setSpacing(self, *a) -> None:
        pass

    def addWidget(self, w, *a) -> None:
        pass

    def addLayout(self, l, *a) -> None:
        pass


class _Image:
    def __init__(self) -> None:
        self._data = b""

    def loadFromData(self, data) -> bool:
        self._data = data
        # A real QImage refuses an empty frame; the panel depends on that.
        return bool(data)

    def isNull(self) -> bool:
        return not self._data


class _Pixmap:
    def __init__(self, null: bool = False) -> None:
        self.null = null

    @staticmethod
    def fromImage(image: _Image) -> "_Pixmap":
        return _Pixmap(null=image.isNull())

    def scaled(self, *a) -> "_Pixmap":
        return self


@pytest.fixture()
def panel(monkeypatch):
    """The real CameraPanel, wired to fakes that record what it drew."""
    saved = dict(sys.modules)
    for mod in [m for m in sys.modules if m.startswith(("PyQt6", "ultron.gui"))]:
        del sys.modules[mod]

    qt = types.ModuleType("PyQt6")
    qt_c = types.ModuleType("PyQt6.QtCore")
    qt_w = types.ModuleType("PyQt6.QtWidgets")
    qt_g = types.ModuleType("PyQt6.QtGui")

    qt_c.pyqtSignal = lambda *a, **k: _Signal()
    qt_c.pyqtSlot = lambda *a, **k: (lambda fn: fn)

    class _QThread(_Widget):
        def start(self) -> None:
            self.run()

    qt_c.QThread = _QThread
    qt_c.QObject = _Widget

    class Qt:
        class AlignmentFlag:
            AlignCenter = 0x84

        class AspectRatioMode:
            KeepAspectRatio = 1

        class TransformationMode:
            SmoothTransformation = 0
            FastTransformation = 1

        class CursorShape:
            PointingHandCursor = 13

        class PenStyle:
            NoPen = 0

        class RenderHint:
            Antialiasing = 1

    qt_c.Qt = Qt
    qt_c.QSize = lambda width, height: types.SimpleNamespace(width=width, height=height)
    qt_c.QCoreApplication = types.SimpleNamespace(processEvents=lambda: None)

    for name in (
        "QWidget", "QFrame", "QLabel", "QPushButton", "QCheckBox", "QLineEdit",
        "QSplitter", "QTabWidget", "QDialog", "QComboBox", "QMessageBox",
        "QProgressBar", "QListWidget", "QListWidgetItem", "QTextEdit",
        "QScrollArea",
    ):
        setattr(qt_w, name, type(name, (_Widget,), {}))
    for name in ("QHBoxLayout", "QVBoxLayout", "QGridLayout"):
        setattr(qt_w, name, type(name, (_Layout,), {}))
    qt_w.QSizePolicy = _Widget
    qt_w.QApplication = _Widget

    qt_g.QImage = _Image
    qt_g.QPixmap = _Pixmap
    qt_g.QPainter = _Widget
    qt_g.QIcon = lambda *a, **k: None
    qt_g.QDesktopServices = _Widget
    qt_g.QColor = lambda *a, **k: None

    sys.modules.update({
        "PyQt6": qt, "PyQt6.QtCore": qt_c,
        "PyQt6.QtWidgets": qt_w, "PyQt6.QtGui": qt_g,
    })
    # `ultron.gui.__init__` must not drag the real window in behind the stub, but
    # `__path__` has to point at the real directory or `ultron.gui.widgets` is
    # unfindable and this test fails for its own scaffolding.
    gui = types.ModuleType("ultron.gui")
    gui.__path__ = [str(Path(__file__).resolve().parent.parent / "src" / "ultron" / "gui")]
    sys.modules["ultron.gui"] = gui
    import ultron

    ultron.gui = gui
    ultron.__dict__["gui"] = gui

    from ultron.gui import widgets

    # Hand the module over and put `sys.modules` back *before* yielding: the
    # suite's autouse `no_leaked_qt_stand_in` fixture asserts after every test,
    # so a stub that outlived the test would fail the check written for it.
    for mod in [m for m in sys.modules if m.startswith(("PyQt6", "ultron.gui"))]:
        del sys.modules[mod]
    for name, mod in saved.items():
        if name.startswith(("PyQt6", "ultron.gui")):
            sys.modules[name] = mod

    _Widget.drawn.clear()
    yield widgets


def _frame(data: bytes = b"\xff\xd8\xff\xe0jpeg-bytes"):
    from ultron import camera

    return camera.CameraFrame(data=data, backend="ffmpeg-dshow", width=640, height=480)


def test_the_panel_says_why_it_cannot_take_a_photo(panel, monkeypatch):
    """A disabled button with no reason is a bug report waiting to happen."""
    monkeypatch.setattr(panel, "camera_available", lambda: False)
    monkeypatch.setattr(panel, "camera_reason", lambda: "install ffmpeg")

    p = panel.CameraPanel()
    assert not p.btn_grab.isEnabled()
    assert "ffmpeg" in p.status.text()


def test_a_captured_frame_is_actually_drawn(panel, monkeypatch):
    """The picture is the point. A status line alone would pass without one."""
    monkeypatch.setattr(panel, "camera_available", lambda: True)
    monkeypatch.setattr(panel, "grab_frame", lambda: _frame())

    p = panel.CameraPanel()
    p._grab()

    assert _Widget.drawn, "nothing was drawn on the preview"
    assert p.preview.pixmap() is not None
    assert not p.preview.pixmap().null
    assert "640" in p.status.text() and "ffmpeg-dshow" in p.status.text()


def test_a_frame_that_is_not_an_image_is_reported_not_drawn(panel, monkeypatch):
    """A backend that returns HTML on error must not reach the preview."""
    monkeypatch.setattr(panel, "camera_available", lambda: True)
    monkeypatch.setattr(panel, "grab_frame", lambda: _frame(data=b""))

    p = panel.CameraPanel()
    p._grab()

    assert not _Widget.drawn
    assert not p.btn_ask.isEnabled()
    assert "could not be decoded" in p.status.text()


def test_a_refusal_during_capture_is_shown_verbatim(panel, monkeypatch):
    """The permission refusal names the grant. Swallowing it hides the fix."""
    def refuse():
        raise PermissionError('Brakuje zgody "Kamera (wizja)" — włącz w Ustawieniach')

    monkeypatch.setattr(panel, "camera_available", lambda: True)
    monkeypatch.setattr(panel, "grab_frame", refuse)

    p = panel.CameraPanel()
    p._grab()

    assert "Kamera (wizja)" in p.status.text()
    assert p.btn_grab.isEnabled(), "the button stayed dead after a refusal"


def test_asking_before_a_photo_does_nothing(panel, monkeypatch):
    """No frame, no question: sending `None` to a model is how money is burnt."""
    calls = []
    monkeypatch.setattr(panel, "ask_about", lambda *a, **k: calls.append(a))

    p = panel.CameraPanel()
    p._ask()

    assert calls == []
    assert not hasattr(p, "_task")


def test_the_answer_replaces_the_thinking_line(panel, monkeypatch):
    """The placeholder must not survive a successful answer."""
    monkeypatch.setattr(panel, "camera_available", lambda: True)
    monkeypatch.setattr(panel, "grab_frame", lambda: _frame())

    p = panel.CameraPanel()
    p._grab()
    p._on_answer({"ok": True, "answer": "To jest etykieta z sokiem pomidorowym."})

    assert "sokiem" in p.answer.text()
    assert "Patrzę" not in p.answer.text()


def test_a_failed_answer_says_what_went_wrong(panel):
    """`ok: False` carries the reason from the model; it must reach the screen."""
    p = panel.CameraPanel()
    p._on_answer({"ok": False, "error": "model cannot read images"})

    assert "model cannot read images" in p.answer.text()


def test_the_panel_hands_its_own_llm_to_the_worker(panel, monkeypatch):
    """The provider is passed in, not imported — a cycle here is a hang on import."""
    seen = {}

    def spy(llm, question, frame):
        seen["llm"] = llm
        seen["question"] = question
        return {"ok": True, "answer": "x"}

    monkeypatch.setattr(panel, "camera_available", lambda: True)
    monkeypatch.setattr(panel, "grab_frame", lambda: _frame())
    monkeypatch.setattr(panel, "ask_about", spy)

    # `worker.py` is imported inside `_ask`, after this fixture restored the real
    # `PyQt6` — so its real QThread cannot start here. The point of this test is
    # *which* provider reaches `ask_about`, not how the thread is scheduled.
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

    sentinel = object()
    p = panel.CameraPanel(llm=sentinel)
    p._grab()
    p.question.setText("co widzisz?")
    p._ask()

    assert seen["llm"] is sentinel
    assert seen["question"] == "co widzisz?"
    assert p.answer.text() == "x"


def test_the_captured_signal_carries_the_frame_facts(panel, monkeypatch):
    """The window records what happened; it needs numbers, not the pixels."""
    monkeypatch.setattr(panel, "camera_available", lambda: True)
    monkeypatch.setattr(panel, "grab_frame", lambda: _frame())

    seen = []
    p = panel.CameraPanel()
    p.captured.connect(lambda d: seen.append(d))
    p._grab()

    assert seen and seen[0]["width"] == 640 and seen[0]["backend"] == "ffmpeg-dshow"


def _widgets_source() -> str:
    return (Path(__file__).resolve().parent.parent / "src" / "ultron" / "gui" / "widgets.py").read_text(
        encoding="utf-8"
    )


def test_the_screenshot_script_draws_through_the_button_path():
    """A screenshot that draws its own picture photographs nothing a person can reach.

    `gui_render.py` cannot run without a display, so this reads it instead: the
    camera stage must hand the frame to `_show_frame`, the same call the button
    makes, and must fail the run when the preview is still empty.
    """
    script = (Path(__file__).resolve().parent.parent / "scripts" / "gui_render.py").read_text(
        encoding="utf-8"
    )
    assert "window.camera_panel._show_image(" in script
    assert "preview.pixmap() is None" in script, "the run can pass with a blank preview"
    # The demo image must not go through an encoder. `image.save(QBuffer,
    # "JPEG")` killed the renderer on CI — no exception, no traceback, exit 0 —
    # and the only way that stays fixed is if the script never encodes.
    assert 'save(buf, "JPEG"' not in script, "the demo path encodes again"
    assert "_show_image" in _widgets_source(), "the panel has no draw-an-image path"


def test_a_live_image_can_be_drawn_without_decoding_anything(panel, monkeypatch):
    """The CI renderer hands in a painted QImage; nothing is encoded or decoded.

    `image.save(buf, "JPEG")` killed the renderer on the runner — no exception,
    exit code 0 — so the screenshot path must never call an encoder. This is the
    seam that makes that possible, and it still refuses a null image.
    """
    monkeypatch.setattr(panel, "camera_available", lambda: True)

    p = panel.CameraPanel()
    image = _Image()
    image._data = b"already-decoded"

    assert p._show_image(image, _frame()) is True
    assert p.preview.pixmap() is not None
    assert "640" in p.status.text()

    empty = _Image()
    assert p._show_image(empty, _frame()) is False
    assert "could not be decoded" in p.status.text()


def test_the_screenshot_does_not_hard_code_a_language():
    """The English frame showed a Polish answer, because the script wrote it.

    The question and the answer the renderer photographs are text a person
    sees; text a person sees belongs in the dictionary. This reads the script
    for the two calls, so a literal cannot creep back in.
    """
    script = (Path(__file__).resolve().parent.parent / "scripts" / "gui_render.py").read_text(
        encoding="utf-8"
    )
    assert 'i18n.t("camera.screenshot.question")' in script
    assert 'i18n.t("camera.screenshot.answer")' in script
    # And the answer is not a Polish literal sitting next to the call.
    assert "Biała kartka" not in script


def test_the_preview_is_fitted_to_the_label_it_is_drawn_in(panel, monkeypatch):
    """A frame scaled to a constant is drawn small in a big empty box.

    The first camera screenshot was exactly that: a 1280x720 photo rendered at
    360px in the middle of a panel that was 720 wide, because the scale target
    was a number rather than the label.
    """
    monkeypatch.setattr(panel, "camera_available", lambda: True)

    p = panel.CameraPanel()
    image = _Image()
    image._data = b"decoded"
    p._show_image(image, _frame())

    calls = []
    real = panel.QPixmap.fromImage

    def recording_from_image(img):
        pix = real(img)

        def scaled(width, height, *rest):
            calls.append((width, height))
            return pix

        pix.scaled = scaled
        return pix

    monkeypatch.setattr(panel.QPixmap, "fromImage", staticmethod(recording_from_image))
    p._fit_preview()

    assert calls, "the preview was never fitted"
    assert calls[-1] == (720, 420), f"scaled to {calls[-1]}, not the label size"
