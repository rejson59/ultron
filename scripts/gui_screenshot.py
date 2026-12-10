"""Render the real window offscreen and save it as a PNG.

This runs in CI because the sandbox has no libxkbcommon and no libGL: the window
cannot be built there at all, so "I looked at it" would be a claim, not a fact.
The screenshot is uploaded as an artifact, which makes it checkable.
"""
from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv)

from ultron.gui import i18n  # noqa: E402
from ultron.gui.app import UltronWindow  # noqa: E402

out = sys.argv[1] if len(sys.argv) > 1 else "shot"
lang = sys.argv[2] if len(sys.argv) > 2 else "pl"
os.environ["ULTRON_LANG"] = lang
i18n._CACHE = None

window = UltronWindow()
window.resize(1220, 860)
window.show()
for _ in range(40):
    app.processEvents()
window.grab().save(f"{out}.png")
print(f"saved {out}.png  lang={i18n.current_language()}")
