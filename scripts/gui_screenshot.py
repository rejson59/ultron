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

from ultron.gui import i18n, theme  # noqa: E402

theme.apply(app)  # the window is styled through the application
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
window.grab().save(f"{out}-idle.png")
print(f"saved {out}-idle.png  lang={i18n.current_language()}")

# A second frame mid-turn: the orb acting, step cards in the transcript, a
# nonzero counter. An empty window screenshot proves the window opens; this one
# proves what it looks like while it is doing something, which is the only
# state a HUD exists for.
from ultron.gui.hud import Step  # noqa: E402

window.welcome.hide()
window.starters.hide()
window.transcript.show()
window.transcript.add_user("Co zajmuje dysk?")
window.orb.set_state("acting")
window.counter.bump(3)
first = Step(name="disk_report", args={"path": "C:/", "top": 10})
first.ok, first.finished = True, first.started + 0.18
window.transcript.add_step(first)
running = Step(name="system_info", args={"metric": "cpu"})
window.transcript.add_step(running)
window.transcript.add_ultron("Najwięcej zajmuje cache przeglądarki — 2,1 GB. Reszta to dwa pliki ISO.")
for _ in range(40):
    app.processEvents()
window.grab().save(f"{out}-busy.png")
print(f"saved {out}-busy.png  orb={window.orb.state()}  counter={window.counter.value()}")
