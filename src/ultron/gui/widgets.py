"""Reusable widgets: chat renderer, activity trace, skill cards, stat tiles."""

from __future__ import annotations

import html
import json
import time
from typing import Any, Dict, List, Optional

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QFrame,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QTextEdit,
    QHBoxLayout,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import theme


class StatTile(QFrame):
    """A label + big number, used for counters."""

    def __init__(self, label: str, value: str = "0", accent: str = theme.CYAN, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(2)
        self._label = QLabel(label.upper())
        self._label.setStyleSheet(f"color:{theme.MUTED}; font-size:9px; letter-spacing:2px;")
        self._value = QLabel(value)
        self._value.setStyleSheet(f"color:{accent}; font-size:22px; font-weight:700;")
        layout.addWidget(self._label)
        layout.addWidget(self._value)

    def set_value(self, value: Any) -> None:
        self._value.setText(str(value))


class SkillCard(QFrame):
    """One skill in the sidebar."""

    def __init__(self, name: str, description: str, version: str = "1.0.0", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.name = name
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 9, 12, 9)
        layout.setSpacing(3)
        title = QLabel(name.replace("_", " "))
        title.setStyleSheet(f"color:{theme.TEXT}; font-size:13px; font-weight:600;")
        meta = QLabel(f"v{version} · forged")
        meta.setStyleSheet(f"color:{theme.CYAN}; font-size:9px; letter-spacing:1px;")
        desc = QLabel(description)
        desc.setWordWrap(True)
        desc.setStyleSheet(f"color:{theme.MUTED}; font-size:11px;")
        layout.addWidget(title)
        layout.addWidget(meta)
        layout.addWidget(desc)


class ActivityTrace(QTextEdit):
    """Append-only, colour-coded trace of agent events (the 'chain of thought')."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setObjectName("transcript")
        self.setStyleSheet(
            f"QTextEdit#transcript {{ font-family:{theme.MONO}; font-size:11px; background:{theme.PANEL}; }}"
        )
        self._start = time.monotonic()

    def add_event(self, event: Dict[str, Any]) -> None:
        kind = event.get("kind", "?")
        dt = time.monotonic() - self._start
        colour = theme.event_colour(kind)
        payload = {k: v for k, v in event.items() if k not in ("kind", "t")}
        body = html.escape(json.dumps(payload, ensure_ascii=False, default=str)[:220])
        self.append(
            f'<span style="color:{theme.MUTED}">{dt:6.2f}s</span> '
            f'<span style="color:{colour}; font-weight:600">{html.escape(kind):<12}</span> '
            f'<span style="color:{theme.TEXT}">{body}</span>'
        )


class Transcript(QTextEdit):
    """Chat transcript with markdown-ish rendering for code blocks."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setObjectName("transcript")

    def _bubble(self, author: str, text: str, colour: str) -> None:
        safe = html.escape(text).replace("\n", "<br>")
        safe = _code_blocks(safe)
        self.append(
            f'<div style="margin:10px 0 4px 0">'
            f'<span style="color:{colour}; font-size:10px; font-weight:700; letter-spacing:2px">{author}</span>'
            f'</div>'
            f'<div style="color:{theme.TEXT}; font-size:13px; line-height:1.5">{safe}</div>'
        )
        self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())

    def add_user(self, text: str) -> None:
        self._bubble("YOU", text, theme.CYAN)

    def add_ultron(self, text: str) -> None:
        self._bubble("ULTRON", text, theme.GREEN)

    def add_system(self, text: str) -> None:
        self.append(
            f'<div style="color:{theme.MUTED}; font-size:11px; margin:8px 0; '
            f'border-left:2px solid {theme.BORDER}; padding-left:8px">{html.escape(text)}</div>'
        )
        self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())

    def add_error(self, text: str) -> None:
        self.append(
            f'<div style="color:{theme.RED}; font-size:12px; margin:8px 0">{html.escape(text)}</div>'
        )
        self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())


def _code_blocks(text: str) -> str:
    if "```" not in text:
        return text
    parts = text.split("```")
    out: List[str] = []
    for index, part in enumerate(parts):
        if index % 2 == 1:
            out.append(
                f'<pre style="background:{theme.PANEL_2}; border:1px solid {theme.BORDER}; '
                f'border-radius:8px; padding:10px; color:{theme.CYAN}; '
                f'font-family:{theme.MONO}; font-size:11px; white-space:pre-wrap">{part.strip()}</pre>'
            )
        else:
            out.append(part)
    return "".join(out)


class AttentionBar(QFrame):
    """One unprompted observation, shown without interrupting the conversation.

    The watcher has been able to notice things for several releases and the
    GUI has never asked it anything: the observations existed in the terminal
    and in the heartbeat API, and a person using the window saw a chat box. A
    feature nobody can see is a feature that is not there.

    This is deliberately not a popup. An assistant that interrupts is an
    assistant people close. The bar sits above the transcript, says one thing,
    offers the command that addresses it, and can be dismissed — and after a
    dismissal it does not ask again about the same rule until the cooldown the
    watcher already enforces has passed.
    """

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("card")
        self.setVisible(False)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 10, 8)
        layout.setSpacing(10)

        self.dot = QLabel("●")
        self.dot.setStyleSheet(f"color:{theme.CYAN}; font-size:11px;")
        layout.addWidget(self.dot)

        self.message = QLabel("")
        self.message.setWordWrap(True)
        self.message.setStyleSheet(f"color:{theme.TEXT}; font-size:12px;")
        layout.addWidget(self.message, 1)

        self.action = QPushButton("")
        self.action.setCursor(Qt.CursorShape.PointingHandCursor)
        self.action.setStyleSheet(
            f"QPushButton {{ background:{theme.PANEL_2}; color:{theme.CYAN}; border:1px solid "
            f"{theme.BORDER}; border-radius:6px; padding:4px 10px; font-size:11px; }}"
            f"QPushButton:hover {{ border-color:{theme.CYAN}; }}"
        )
        self.action.setVisible(False)
        layout.addWidget(self.action)

        self.dismiss = QPushButton("×")
        self.dismiss.setFixedSize(20, 20)
        self.dismiss.setCursor(Qt.CursorShape.PointingHandCursor)
        self.dismiss.setStyleSheet(
            f"QPushButton {{ background:transparent; color:{theme.MUTED}; border:none; font-size:14px; }}"
            f"QPushButton:hover {{ color:{theme.TEXT}; }}"
        )
        layout.addWidget(self.dismiss)

        #: The rule currently on screen, so a dismissal can be remembered.
        self.rule = ""
        self._on_run: Optional[Any] = None

    def show_observation(self, observation: Any, on_run: Optional[Any] = None) -> None:
        """Put one observation on the bar. Called from the GUI's polling timer."""
        self.rule = getattr(observation, "rule", "")
        severity = getattr(observation, "severity", "note")
        # `theme` has no YELLOW. It has AMBER, which is what "warning" means in
        # this palette — the name in the lookup table was wrong, so every disk,
        # battery and memory warning raised AttributeError inside the bar that
        # was supposed to show it. The bar raised instead of warning.
        colour = {"urgent": theme.RED, "warning": theme.AMBER}.get(severity, theme.CYAN)
        self.dot.setStyleSheet(f"color:{colour}; font-size:11px;")
        self.message.setText(getattr(observation, "message", ""))
        self.setStyleSheet(
            f"QFrame#card {{ background:{theme.PANEL}; border:1px solid {colour}; "
            f"border-radius:8px; }}"
        )
        action = getattr(observation, "action", "") or ""
        self.action.setVisible(bool(action))
        self.action.setText(action.split()[0] + " " + " ".join(action.split()[1:2]) if action else "")
        self._on_run = on_run

        # The connection is rebuilt each time rather than connected once, so a
        # stale closure cannot run the previous observation's command.
        try:
            self.action.clicked.disconnect()
        except (RuntimeError, TypeError):
            pass
        if on_run is not None:
            self.action.clicked.connect(lambda: on_run(observation))

        self.setVisible(True)

    def clear(self) -> None:
        self.setVisible(False)
        self.rule = ""
        self.message.setText("")


class MalfunctionBanner(QFrame):
    """Red strip shown while the Healer runs, with a progress bar."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("card")
        self.setStyleSheet(
            f"QFrame#card {{ background:{theme.PANEL}; border:1px solid {theme.RED}; border-radius:10px; }}"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        self.title = QLabel("MALFUNCTION — self-repair in progress")
        self.title.setStyleSheet(f"color:{theme.RED}; font-weight:700; font-size:12px; letter-spacing:1px;")
        self.detail = QLabel("")
        self.detail.setWordWrap(True)
        self.detail.setStyleSheet(f"color:{theme.TEXT}; font-size:11px;")
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        layout.addWidget(self.title)
        layout.addWidget(self.detail)
        layout.addWidget(self.bar)
        self.hide()

    def begin(self, detail: str) -> None:
        self.detail.setText(detail)
        self.bar.setValue(5)
        self.show()

    def progress(self, percent: int, detail: str = "") -> None:
        self.bar.setValue(max(0, min(100, percent)))
        if detail:
            self.detail.setText(detail)

    def finish(self, detail: str) -> None:
        self.bar.setValue(100)
        self.detail.setText(detail)
        self.title.setText("SELF-REPAIR COMPLETE")


class SkillList(QListWidget):
    """Flat list used in the sidebar for quick access to forged skills."""

    def populate(self, skills: List[Any]) -> None:
        self.clear()
        if not skills:
            item = QListWidgetItem("no skills yet — ask Ultron to forge one")
            item.setForeground(Qt.GlobalColor.gray)
            self.addItem(item)
            return
        for skill in skills:
            manifest = skill.manifest
            item = QListWidgetItem(f"{manifest.name}  ·  v{manifest.version}")
            item.setToolTip(manifest.description)
            item.setData(Qt.ItemDataRole.UserRole, manifest.name)
            self.addItem(item)
