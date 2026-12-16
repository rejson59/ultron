"""The window's own title bar: drag, double-click, snap, three buttons.

A frameless window that cannot be dragged, resized or snapped is a downgrade
from the native frame, not an upgrade. Two mechanisms keep the behaviour:

* ``hit_test`` answers the question Windows asks its windows (WM_NCHITTEST):
  which part of the client area is caption, which is a resize border, which
  is a button. It is pure geometry — no Qt, no platform — so the answers can
  be tested on any machine, and the thin ``nativeEvent`` glue in the window
  only relays them.
* The buttons and the drag handle are ordinary Qt, so the bar also works on
  platforms with no Windows message loop: press-drag calls the system move
  (which engages Aero Snap on Windows), double-click toggles maximisation.
"""

from __future__ import annotations

# WM_NCHITTEST return codes, spelled out so the glue has no magic numbers.
HT_CODES = {
    "client": 1,
    "caption": 2,
    "minimize": 8,
    "maximize": 9,
    "left": 10,
    "right": 11,
    "top": 12,
    "topleft": 13,
    "topright": 14,
    "bottom": 15,
    "bottomleft": 16,
    "bottomright": 17,
    "close": 20,
}

#: Layout constants, shared by the geometry answer and the real widget.
EDGE = 6          # resize border thickness
TITLE_H = 36      # height of the drag row
BUTTONS_W = 138   # three buttons at 46 px each


def hit_test(x: int, y: int, width: int, height: int, *, edge: int = EDGE,
             title_h: int = TITLE_H, buttons_w: int = BUTTONS_W):
    """Which part of a frameless `width`×`height` window owns point (x, y).

    Returns one of the HT_CODES keys or None for ordinary client area.
    Order matters and mirrors Windows: the resize border wins over the title
    row (grabbing the top 6 px always resizes), the buttons win over the
    caption, and everything below the row is the app's own business.
    """
    if x < 0 or y < 0 or x >= width or y >= height:
        return "client"

    on_left = x < edge
    on_right = x >= width - edge
    on_top = y < edge
    on_bottom = y >= height - edge
    if on_top and on_left:
        return "topleft"
    if on_top and on_right:
        return "topright"
    if on_bottom and on_left:
        return "bottomleft"
    if on_bottom and on_right:
        return "bottomright"
    if on_left:
        return "left"
    if on_right:
        return "right"
    if on_top:
        return "top"
    if on_bottom:
        return "bottom"

    if y < title_h:
        if x >= width - buttons_w:
            # Rightmost cell is Close — the position Windows puts it in.
            cell = (x - (width - buttons_w)) * 3 // buttons_w
            return ("minimize", "maximize", "close")[cell]
        return "caption"
    return None


# ── the widget itself ────────────────────────────────────────────────────
# The geometry above is pure Python — the tests exercise it on a machine with
# no Qt library at all. Everything below needs Qt to import, so a missing Qt
# shrinks this module to the geometry instead of breaking the import.

try:
    from PyQt6.QtCore import QSize, Qt
    from PyQt6.QtGui import QColor, QPainter, QPen, QPixmap
    from PyQt6.QtWidgets import QAbstractButton, QFrame, QHBoxLayout, QLabel

    _HAVE_QT = True
except ImportError:  # pragma: no cover - only on machines without Qt
    _HAVE_QT = False


if _HAVE_QT:
    class GlyphButton(QAbstractButton):
        """One window control: no text, no icon file — a drawn glyph.

        Drawn rather than shipped as images so the three controls stay one
        pixel sharp at every scale and follow the palette's text colour, hover
        and pressed states through ordinary QSS properties.
        """

        def __init__(self, glyph: str, name: str, parent=None):
            super().__init__(parent)
            self.glyph = glyph
            self.setObjectName(name)
            self.setFixedSize(QSize(BUTTONS_W // 3, TITLE_H - 4))
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        def paintEvent(self, event) -> None:  # noqa: N802 (Qt naming)
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            colour = self.palette().color(self.foregroundRole())
            if self.isDown():
                colour = QColor(colour)
                colour.setAlpha(160)
            pen = QPen(colour, 1.4)
            pen.setCosmetic(True)
            painter.setPen(pen)
            w, h = self.width(), self.height()
            cx, cy = w / 2, h / 2
            if self.glyph == "minimize":
                painter.drawLine(int(cx - 5), int(cy), int(cx + 5), int(cy))
            elif self.glyph == "maximize":
                painter.drawRect(int(cx - 5), int(cy - 5), 10, 10)
            elif self.glyph == "restore":
                painter.drawRect(int(cx - 5), int(cy - 2), 8, 8)
                painter.drawLine(int(cx - 2), int(cy - 5), int(cx + 5), int(cy - 5))
                painter.drawLine(int(cx + 3), int(cy - 5), int(cx + 3), int(cy - 3))
            elif self.glyph == "close":
                painter.drawLine(int(cx - 5), int(cy - 5), int(cx + 5), int(cy + 5))
                painter.drawLine(int(cx - 5), int(cy + 5), int(cx + 5), int(cy - 5))
            painter.end()

    class TitleBar(QFrame):
        """Icon, name, and the three controls — on a row that drags the window."""

        def __init__(self, window, parent=None):
            super().__init__(parent or window)
            self.setObjectName("titleBar")
            self.setFixedHeight(TITLE_H)

            row = QHBoxLayout(self)
            row.setContentsMargins(12, 0, 0, 0)
            row.setSpacing(8)

            icon = QLabel()
            pixmap: QPixmap = window.windowIcon().pixmap(16, 16)
            icon.setPixmap(pixmap)
            icon.setFixedSize(16, 16)
            row.addWidget(icon)

            name = QLabel(window.windowTitle())
            name.setObjectName("windowTitle")
            row.addWidget(name)
            row.addStretch(1)

            self.min_button = GlyphButton("minimize", "winMin")
            self.max_button = GlyphButton("maximize", "winMax")
            self.close_button = GlyphButton("close", "winClose")
            for button in (self.min_button, self.max_button, self.close_button):
                row.addWidget(button)

            self.min_button.clicked.connect(window.showMinimized)
            self.max_button.clicked.connect(self.toggle_max)
            self.close_button.clicked.connect(window.close)

        def toggle_max(self) -> None:
            window = self.window()
            if window.isMaximized():
                window.showNormal()
            else:
                window.showMaximized()

        def refresh(self) -> None:
            """The maximize glyph follows the window state."""
            self.max_button.glyph = "restore" if self.window().isMaximized() else "maximize"
            self.max_button.update()

        def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt naming)
            if event.button() == Qt.MouseButton.LeftButton:
                handle = self.window().windowHandle()
                if handle is not None and handle.startSystemMove():
                    return
            super().mousePressEvent(event)

        def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802 (Qt naming)
            if event.button() == Qt.MouseButton.LeftButton:
                self.toggle_max()
                return
            super().mouseDoubleClickEvent(event)
