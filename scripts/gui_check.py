"""Build the real window in both languages and say whether it is translated.

Run where Qt works (CI, or a desktop). Prints a report and exits nonzero if any
visible string is identical in Polish and English but should not be — the exact
bug that started this work.

This exists as a separate script so the answer can be written to a file and read
back by somebody who cannot reach the job log or the artifact store.
"""
from __future__ import annotations

import json
import os
import sys
from typing import Any, Dict, List

# Product names, pure numbers and version strings read the same in both
# languages on purpose. Everything else being identical is the bug.
IDENTICAL_OK = {"ULTRON", "PROJECT ULTRON"}


def is_expected(text: str) -> bool:
    value = text.strip()
    return value in IDENTICAL_OK or value.isdigit() or value.startswith("v0.")


def collect(lang: str) -> Dict[str, Any]:
    """Build the window once in ``lang`` and return every visible string."""
    os.environ["ULTRON_LANG"] = lang
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import (
        QApplication, QCheckBox, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
        QTabWidget, QTextEdit, QWidget,
    )

    from ultron.gui import i18n
    from ultron.gui.app import UltronWindow

    app = QApplication.instance() or QApplication(sys.argv[:1])
    i18n._CACHE = None

    window = UltronWindow()
    window.resize(1220, 860)
    window.show()
    for _ in range(40):
        app.processEvents()

    seen: List[Dict[str, str]] = []

    def walk(widget: QWidget) -> None:
        for cls, attr in ((QLabel, "text"), (QPushButton, "text"), (QCheckBox, "text"),
                          (QLineEdit, "placeholderText"),
                          (QPlainTextEdit, "placeholderText"),
                          (QTextEdit, "placeholderText")):
            if isinstance(widget, cls):
                value = (getattr(widget, attr, "") or "").strip()
                if value and widget.isVisible():
                    seen.append({"type": cls.__name__, "text": value.replace("\n", " ⏎ ")})
        if isinstance(widget, QTabWidget):
            for index in range(widget.count()):
                seen.append({"type": "Tab", "text": widget.tabText(index)})
        for child in widget.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly):
            walk(child)

    walk(window)
    window.close()
    return {"lang": i18n.current_language(), "count": len(seen), "texts": seen}


def main() -> int:
    report: Dict[str, Any] = {}
    for lang in ("pl", "en"):
        report[lang] = collect(lang)

    pl = {e["text"] for e in report["pl"]["texts"]}
    en = {e["text"] for e in report["en"]["texts"]}
    shared = sorted(t for t in (pl & en) if not is_expected(t))

    report["shared"] = shared
    report["verdict"] = "translated" if not shared else "mixed"
    text = json.dumps(report, ensure_ascii=False, indent=1)

    out = os.environ.get("GUI_REPORT")
    if out:
        with open(out, "w", encoding="utf-8") as handle:
            handle.write(text)

    print(f"PL: {report['pl']['count']} widocznych napisów")
    print(f"EN: {report['en']['count']} widocznych napisów")
    if shared:
        print(f"MIESZANY JĘZYK — {len(shared)} zdań identycznych w obu:")
        for item in shared:
            print("   ", repr(item))
        return 1
    print("OK — żadne zdanie nie jest wspólne, oba języki są przetłumaczone.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
