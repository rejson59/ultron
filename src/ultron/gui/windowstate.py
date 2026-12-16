"""Remembering where the window was — and bringing it back somewhere sane.

A window that restores itself onto a monitor that no longer exists shows the
user nothing and steals a taskbar entry. The geometry is therefore stored as
plain JSON in the user's data folder and every restore passes through
``clamp_rect``, which moves the window back onto a screen that is still there.
Pure functions on tuples, so this whole module is testable without Qt.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable, Optional, Tuple

#: A rect is (x, y, width, height) in global desktop coordinates.
Rect = Tuple[int, int, int, int]

#: How much of the window must stay on a screen for the position to count as
#: visible. A sliver of one pixel is technically visible and practically lost.
MIN_VISIBLE = 80


def clamp_rect(rect: Rect, screens: Iterable[Rect], min_visible: int = MIN_VISIBLE) -> Rect:
    """Return a position where `rect` is meaningfully visible on some screen.

    An empty screen list (a display subsystem that cannot enumerate) keeps the
    rect as given: refusing to place a window is worse than a wrong placement.
    """
    x, y, w, h = rect
    screens = [tuple(map(int, s)) for s in screens]
    if not screens:
        return (x, y, w, h)

    def meaningfully_visible(r: Rect, s: Rect) -> bool:
        # Enough of the window on *both* axes: a 50 px vertical sliver of an
        # 800 px window is a lost window, however tall it is. A window smaller
        # than the margin counts when all of it is on the screen.
        rx, ry, rw, rh = r
        sx, sy, sw, sh = s
        ix = max(0, min(rx + rw, sx + sw) - max(rx, sx))
        iy = max(0, min(ry + rh, sy + sh) - max(ry, sy))
        return ix >= min(min_visible, rw) and iy >= min(min_visible, rh)

    for s in screens:
        if meaningfully_visible((x, y, w, h), s):
            return (x, y, w, h)

    # Nothing of the window is really visible: centre it on the first screen,
    # clamped to that screen's size so a large window cannot start off-screen.
    sx, sy, sw, sh = screens[0]
    w = min(w, sw)
    h = min(h, sh)
    x = sx + max(0, (sw - w) // 2)
    y = sy + max(0, (sh - h) // 2)
    return (x, y, w, h)


def pack(rect: Rect, maximized: bool) -> dict:
    x, y, w, h = rect
    return {"x": int(x), "y": int(y), "w": int(w), "h": int(h), "maximized": bool(maximized)}


def unpack(data: dict) -> Optional[Tuple[Rect, bool]]:
    try:
        rect = (int(data["x"]), int(data["y"]), int(data["w"]), int(data["h"]))
        if rect[2] <= 0 or rect[3] <= 0:
            return None
        return rect, bool(data.get("maximized"))
    except Exception:
        return None


def save(path: Path, rect: Rect, maximized: bool) -> None:
    """Best effort: a window position is never worth an exception."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(pack(rect, maximized)), encoding="utf-8")
    except Exception:
        pass  # this module never logs or raises — a nicety, not an event


def load(path: Path) -> Optional[Tuple[Rect, bool]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return unpack(data)
