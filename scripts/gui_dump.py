"""Print every visible string in the real window. Runs where Qt works (CI).

A screenshot proves the window builds; this proves what it *says*. It walks the
widget tree after layout, so it sees what a user would read — including text set
later by a timer or an event handler — rather than what the source implies.
"""
from __future__ import annotations

import json
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import (  # noqa: E402
    QApplication, QCheckBox, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
    QTabWidget, QTextEdit, QWidget,
)

app = QApplication(sys.argv[:1])

from ultron.gui import i18n  # noqa: E402
from ultron.gui.app import UltronWindow  # noqa: E402

lang = sys.argv[1] if len(sys.argv) > 1 else "pl"
os.environ["ULTRON_LANG"] = lang
i18n._CACHE = None

window = UltronWindow()
window.resize(1220, 860)
window.show()
for _ in range(40):
    app.processEvents()

seen = []


def walk(widget: QWidget) -> None:
    for cls, attr in ((QLabel, "text"), (QPushButton, "text"), (QCheckBox, "text"),
                      (QLineEdit, "placeholderText"), (QPlainTextEdit, "placeholderText"),
                      (QTextEdit, "placeholderText")):
        if isinstance(widget, cls):
            value = getattr(widget, attr, "") or ""
            if value.strip() and widget.isVisible():
                seen.append({"type": cls.__name__, "text": value.strip()[:120]})
    if isinstance(widget, QTabWidget):
        for index in range(widget.count()):
            seen.append({"type": "Tab", "text": widget.tabText(index)})
    for child in widget.findChildren(QWidget, options=__import__(
            "PyQt6.QtCore", fromlist=["Qt"]).Qt.FindChildOption.FindDirectChildrenOnly):
        walk(child)


walk(window)
for entry in seen:
    entry["text"] = entry["text"].replace("\n", " ⏎ ")
payload = {"lang": i18n.current_language(), "count": len(seen), "texts": seen}

# Printed as a readable list as well as JSON. The JSON is the machine's copy;
# this one is for a log a person (or an agent with no artifact access) can read.
print(f"=== {payload['lang'].upper()} — {payload['count']} widocznych napisów ===")
for entry in seen:
    print(f"  [{entry['type']}] {entry['text']}")
print("=== JSON ===")
print(json.dumps(payload, ensure_ascii=False))
