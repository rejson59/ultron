"""The moving parts: a state orb, step cards, and a live event counter.

Brahma's HUD glows. Glowing is easy; glowing *for a reason* is the hard part, and
it is the only part worth copying. Every animation here is driven by a fact the
program already knows:

* the orb's colour is the agent's state — idle, listening, thinking, running a
  tool, or muted — not a decorative cycle
* its pulse speeds up when a turn is taking a long time, because a window that
  looks identical at 2 s and at 40 s tells the user nothing
* the step cards are built from the agent's real event stream, so the card
  labelled ``weather`` exists because ``weather`` ran
* the counter counts those same events

Two rules hold throughout:

1. **``prefers-reduced-motion`` is respected.** Qt exposes this as
   ``QStyleHints`` / the platform theme; where it cannot be read, animation is
   on but every animation has a still frame that is complete on its own. A state
   indicator that only means something while it moves means nothing to somebody
   who cannot see it move.
2. **Nothing animates off-screen or after the window closes.** A timer left
   running is a laptop fan on somebody's desk.
"""

from __future__ import annotations

import html
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QPainter,
    QPen,
    QRadialGradient,
)
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from . import theme
from .i18n import t

#: The five states Brahma names, with the same meaning. Colours match the rest
#: of the window rather than being picked to look flashy: an indicator that
#: disagrees with the palette reads as a mistake.
STATES = {
    "idle": theme.CYAN,
    "listening": theme.GREEN,
    "thinking": "#a78bfa",     # reasoning — Brahma's purple, kept
    "acting": theme.AMBER,     # a tool is running
    "muted": theme.RED,
    "error": theme.RED,
}


def _reduce_motion() -> bool:
    """Whether the user asked for less motion.

    Qt does not expose the freedesktop setting on every platform, so this is
    best-effort and never raises: an unavailable hint means animation stays on,
    and every animation here has a complete still frame.
    """
    try:
        from PyQt6.QtGui import QGuiApplication

        hints = QGuiApplication.styleHints()
        # Qt 6.5+ exposes colorScheme only; reducedMotion is a 6.7 addition.
        getter = getattr(hints, "reducedMotion", None)
        if callable(getter):
            return bool(getter())
    except Exception:
        pass
    return False


class StateOrb(QWidget):
    """A small disc that says what the agent is doing, and how long it has been.

    The rings expand at a rate tied to elapsed time: fast pulses mean a turn is
    short, slow wide rings mean it is hanging. Two different facts — *what* and
    *how long* — in one object the eye can read without text.
    """

    #: Emitted on every tick so a label beside the orb can show the same
    #: elapsed time the rings are drawn from — one clock, not two.
    tick = pyqtSignal(float)
    #: Emitted when the state changes, so a caption beside it can follow along.
    changed = pyqtSignal(str)

    #: 40 px, not 26. At 26 the rings had six pixels to expand into and the
    #: whole indicator read as a coloured dot in a corner; the point of it is
    #: that somebody can tell "thinking for 30 s" apart without reading a word.
    DIAMETER = 40

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedSize(self.DIAMETER, self.DIAMETER)
        self._state = "idle"
        self._started = time.monotonic()
        self._phase = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        self.setToolTip(t("orb.idle"))

    # ── state ───────────────────────────────────────────────────────────
    def set_state(self, state: str) -> None:
        """Switch state. Unknown states fall back to idle rather than raising:
        a status indicator must never be the thing that breaks a turn."""
        if state not in STATES:
            state = "idle"
        if state != self._state:
            self._state = state
            self._started = time.monotonic()
            # An explicit table, not an f-string key: a computed key is invisible
            # to the test that proves every translation is reachable, and it is
            # the kind of thing that silently grows a hole.
            self.setToolTip(_orb_texts().get(state, ""))
            self.update()
            self.changed.emit(state)

    def state(self) -> str:
        return self._state

    def elapsed(self) -> float:
        return time.monotonic() - self._started

    def _tick(self) -> None:
        if not self.isVisible():
            return  # a timer that runs off-screen is a fan on somebody's desk
        self._phase = (self._phase + 0.04) % 1.0
        self.update()
        self.tick.emit(self.elapsed())

    # ── paint ───────────────────────────────────────────────────────────
    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        centre = QPointF(self.width() / 2, self.height() / 2)
        colour = QColor(STATES[self._state])

        # The halo: a soft radial glow whose radius grows with how long this
        # state has lasted. Capped, so a stuck turn does not fill the header.
        seconds = self.elapsed()
        halo = min(1.0, seconds / 12.0)
        outer = self.width() / 2
        gradient = QRadialGradient(centre, outer * (0.62 + halo * 0.38))
        gradient.setColorAt(0.0, QColor(colour.red(), colour.green(), colour.blue(), 120))
        gradient.setColorAt(1.0, QColor(colour.red(), colour.green(), colour.blue(), 0))
        painter.setBrush(gradient)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(centre, outer, outer)

        # Two rings, offset, expanding outward. Nothing when the state is idle:
        # a still window should read as still.
        if self._state != "idle" and not _reduce_motion():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for offset in (0.0, 0.5):
                phase = (self._phase + offset) % 1.0
                radius = outer * (0.4 + phase * 0.6)
                alpha = int(150 * (1.0 - phase))
                painter.setPen(QPen(QColor(colour.red(), colour.green(), colour.blue(), alpha), 1.2))
                painter.drawEllipse(centre, radius, radius)

        # The core.
        core = outer * (0.33 if self._state == "idle" else 0.38)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(colour)
        painter.drawEllipse(centre, core, core)


def _orb_texts() -> Dict[str, str]:
    """The tooltip for each state, resolved at call time so a language change
    takes effect without rebuilding the widget.

    Written out rather than composed from the state name: a computed key is
    invisible to the test that proves every translation is reachable, and the
    whole point of that test is to catch keys nobody can see.
    """
    return {
        "idle": t("orb.idle"),
        "listening": t("orb.listening"),
        "thinking": t("orb.thinking"),
        "acting": t("orb.acting"),
        "muted": t("orb.muted"),
        "error": t("orb.error"),
    }


@dataclass
class Step:
    """One tool call in a turn, as the transcript shows it."""
    name: str
    args: Dict[str, Any] = field(default_factory=dict)
    started: float = field(default_factory=time.monotonic)
    finished: Optional[float] = None
    ok: Optional[bool] = None
    result: str = ""

    @property
    def duration(self) -> Optional[float]:
        if self.finished is None:
            return None
        return self.finished - self.started

    def to_html(self) -> str:
        """One card: what ran, with what, how long, and whether it worked.

        The background and the left edge both follow the outcome. A card that
        differs from its neighbours only by a two-pixel stripe and a tick is a
        card you have to read; these are distinguishable while scanning.
        """
        if self.ok is None:
            colour, background = theme.AMBER, theme.CARD_RUNNING
        elif self.ok:
            colour, background = theme.GREEN, theme.CARD_OK
        else:
            colour, background = theme.RED, theme.CARD_FAILED
        elapsed = self.duration
        timing = f"{elapsed * 1000:.0f} ms" if elapsed is not None and elapsed < 1 else (
            f"{elapsed:.1f} s" if elapsed is not None else "…")
        args = ", ".join(f"{k}={v!r}" for k, v in list(self.args.items())[:3])
        if len(self.args) > 3:
            args += ", …"
        mark = "•" if self.ok is None else ("✓" if self.ok else "✗")
        # The card showed the arguments and never the answer, so a step that
        # returned `{"error": "no such path"}` looked exactly like one that
        # returned a report. The result is the part a person checks.
        body = html.escape(args)[:120]
        if self.result:
            body += html.escape("  →  " + self.result.replace("\n", " ")[:90])
        # A wider edge (3 px) and a lighter top row: the name is what the eye
        # lands on, the arguments are support.
        return (
            f'<table width="100%" cellpadding="7" cellspacing="0" '
            f'style="margin:7px 0; background:{background};'
            f'border-left:3px solid {colour}; border-radius:6px;">'
            f'<tr><td style="color:{colour}; font-family:{theme.MONO}; font-size:11px; '
            f'font-weight:600;">{mark} {html.escape(self.name)}</td>'
            f'<td align="right" style="color:{theme.MUTED}; font-family:{theme.MONO}; '
            f'font-size:10px;">{timing}</td></tr>'
            f'<tr><td colspan="2" style="color:{theme.MUTED}; font-family:{theme.MONO};'
            f'font-size:10px;">{body}</td></tr></table>'
        )

    def detail_html(self) -> str:
        """The whole result, not the ninety characters the card has room for.

        The card shows enough to tell a failure from a success. The answer a tool
        actually returned — a file list, a traceback, a table of numbers — is the
        thing a person checks next, and it was unreachable: the window kept 90
        characters of it and dropped the rest. Brahma shows this behind an
        `[Inspect]` button; the reason is the same, and the arguments are here
        too because "which path did it try" is half of every diagnosis.
        """
        if self.ok is None:
            colour = theme.AMBER
        elif self.ok:
            colour = theme.GREEN
        else:
            colour = theme.RED
        args = "\n".join(f"{k} = {v!r}" for k, v in self.args.items()) or "(no arguments)"
        result = self.result.strip() or "(no result recorded)"
        return (
            f'<table width="100%" cellpadding="7" cellspacing="0" '
            f'style="margin:0 0 7px 0; background:{theme.CARD_FAILED if self.ok is False else theme.PANEL};'
            f'border-left:2px solid {colour}; border-radius:4px;">'
            f'<tr><td style="color:{theme.MUTED}; font-family:{theme.MONO}; font-size:9px;">'
            f'arguments<br><span style="color:{theme.TEXT}">{html.escape(args)}</span>'
            f'<br><br>result<br><span style="color:{theme.TEXT}">{html.escape(result)}</span>'
            f'</td></tr></table>'
        )


class StepTracker:
    """Turns the agent's event stream into step cards.

    The agent emits ``{"kind": "tool", "tool": ...}`` when a tool is called and a
    result event afterwards. This pairs them, so the transcript can show a card
    that starts as "running" and becomes "✓ 180 ms" — the thing Brahma's HUD
    cards do, built from facts rather than a mock.
    """

    def __init__(self) -> None:
        self.steps: List[Step] = []
        self._open: Dict[str, Step] = {}

    def begin(self, name: str, args: Optional[Dict[str, Any]] = None,
              at: Optional[float] = None) -> Step:
        step = Step(name=name, args=dict(args or {}))
        # The agent stamps every event with `t`, seconds since the turn began.
        # That is the honest timeline: it is the time the tool actually took,
        # not the time between two Qt slots firing. Without it the card said
        # "0 ms" for work the trace showed taking 210 ms — two clocks in one
        # window, disagreeing.
        if at is not None:
            step.started = at
        self.steps.append(step)
        self._open[name] = step
        return step

    def finish(self, name: str, ok: bool, result: str = "",
               at: Optional[float] = None) -> Optional[Step]:
        step = self._open.pop(name, None)
        if step is None:
            return None
        step.finished = at if at is not None else time.monotonic()
        step.ok = ok
        step.result = result
        return step

    def handle(self, event: Dict[str, Any]) -> Optional[Step]:
        """Consume one agent event. Returns a step if it completed one."""
        kind = event.get("kind")
        # The agent emits `tool_call` before dispatching and `tool_result`
        # after, and it puts the verdict in `ok` — a tool that failed still
        # arrives as `tool_result`. Reading the verdict off the *name* marked
        # every failure green, which is worse than showing nothing.
        stamp = event.get("t")
        stamp = float(stamp) if isinstance(stamp, (int, float)) else None
        if kind in ("tool", "tool_call"):
            name = str(event.get("tool") or "")
            if name:
                return self.begin(name, event.get("args") or {}, at=stamp)
        if kind in ("tool_result", "tool_error", "result", "error"):
            name = str(event.get("tool") or "")
            if not name and self._open:
                name = next(reversed(self._open))
            if kind == "tool_result" and "ok" in event:
                ok = bool(event.get("ok"))
            else:
                ok = kind not in ("tool_error", "error")
            return self.finish(name, ok=ok, at=stamp,
                               result=str(event.get("result") or event.get("error") or "")[:200])
        return None

    def counts(self) -> Dict[str, int]:
        """How many times each tool ran — the dashboard's scale uses the same
        idea, and both read it from the events rather than from a counter
        somebody has to remember to increment."""
        tally: Dict[str, int] = {}
        for step in self.steps:
            tally[step.name] = tally.get(step.name, 0) + 1
        return tally


class Counter(QLabel):
    """A number that moves when something happens, and says what.

    A plain count is a fact; a count that changes the moment a tool runs is
    feedback. The pulse is 220 ms — long enough to notice, short enough not to
    be a thing you wait for.
    """

    changed = pyqtSignal(int)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._value = 0
        self.setObjectName("counter")
        self.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self._render()

    def value(self) -> int:
        return self._value

    def bump(self, by: int = 1) -> None:
        self._value += by
        self._render()
        self.changed.emit(self._value)

    def _render(self) -> None:
        self.setText(t("hud.events", count=self._value))


class StepCard(QWidget):
    """One step, as a widget rather than HTML — for places that need a real
    widget (the live strip under the header)."""

    def __init__(self, step: Step, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(0)
        label = QLabel(step.name)
        label.setStyleSheet(
            f"color:{theme.CYAN}; font-family:{theme.MONO}; font-size:11px; font-weight:600;")
        layout.addWidget(label)
        self.setObjectName("card")

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(140, 44)


class OrbReadout(QWidget):
    """The orb with the two facts a picture alone cannot state: its state, and
    how long it has been in it.

    Brahma puts the orb alone in the corner. A colour can say "busy"; it cannot
    say *which* kind of busy, and it cannot say whether the turn has been going
    for two seconds or forty. Those two facts sit next to it in words and
    seconds, driven by the orb's own clock, so the label and the rings can never
    disagree about how long this has been happening.
    """

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.orb = StateOrb(self)
        self._label = QLabel()
        self._elapsed = QLabel("")
        for widget in (self._label, self._elapsed):
            widget.setStyleSheet(f"color:{theme.MUTED}; font-size:10px;")

        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(self._label)
        column.addWidget(self._elapsed)

        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        row.addWidget(self.orb)
        row.addLayout(column)
        row.addStretch(1)

        self.orb.tick.connect(self._on_tick)
        self.orb.changed.connect(lambda _state: self.orb_state_changed())
        self.set_state("idle")

    # ── state ───────────────────────────────────────────────────────────
    # Both entry points are exposed: the window calls the readout, but the
    # render script (and any older caller) calls the orb. A readout that
    # follows only one of them shows "ready" while the orb is amber — which is
    # exactly what the first screenshot of this feature showed.
    def orb_state_changed(self) -> None:
        self._label.setText(_orb_labels().get(self.orb.state(), ""))
        self._on_tick(self.orb.elapsed())

    def set_state(self, state: str) -> None:
        self.orb.set_state(state)
        self._label.setText(_orb_labels().get(self.orb.state(), ""))
        self._on_tick(self.orb.elapsed())

    def state(self) -> str:
        return self.orb.state()

    def _on_tick(self, seconds: float) -> None:
        # Nothing to time when nothing is happening: "gotów 0,0 s" is noise.
        if self.orb.state() == "idle":
            self._elapsed.setText("")
            return
        # Seconds stay visible past a minute; MM:SS for a long turn reads as a
        # clock, which is the thing a stuck turn needs to look like.
        if seconds < 60:
            text = f"{seconds:.0f} s"
        else:
            text = f"{int(seconds // 60)}:{int(seconds % 60):02d}"
        self._elapsed.setText(text)


def _orb_labels() -> Dict[str, str]:
    """The short caption per state, spelled out for the orphan test."""
    return {
        "idle": t("orb.label.idle"),
        "listening": t("orb.label.listening"),
        "thinking": t("orb.label.thinking"),
        "acting": t("orb.label.acting"),
        "muted": t("orb.label.muted"),
        "error": t("orb.label.error"),
    }


class SpectrumBar(QWidget):
    """Nine bars that move with the microphone, the way a voice assistant's do.

    Brahma's header has a reactive frequency spectrum. Ours had a halo that grew
    with elapsed time, which says how long a turn has run and nothing about
    whether anything is being heard — so a dead microphone and a silent room
    looked the same.

    The bars are fed by `spectrum_levels` on real PCM blocks during a recording.
    They fall back to zero when nothing is being captured, because a meter that
    keeps moving with no input is decoration pretending to be a measurement.
    """

    BARS = 9
    # 22 px, not 18: at 18 the bars were a smudge next to the counter, and the
    # whole point is that they are readable while the rest of the window is busy.
    HEIGHT = 22

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(self.HEIGHT)
        self.setMinimumWidth(self.BARS * 7 + 16)
        self._levels: List[float] = [0.0] * self.BARS
        self._color = theme.CYAN
        self.setToolTip(t("spectrum.idle"))

    def set_levels(self, levels: List[float], colour: Optional[str] = None) -> None:
        """Take one frame. Short lists are padded, long ones cut: the widget's
        width is fixed, and a bar with no data is zero, not missing."""
        padded = list(levels[: self.BARS]) + [0.0] * max(0, self.BARS - len(levels))
        self._levels = [max(0.0, min(1.0, level)) for level in padded]
        if colour:
            self._color = colour
        self.update()

    def reset(self) -> None:
        self._levels = [0.0] * self.BARS
        self.update()

    def levels(self) -> List[float]:
        return list(self._levels)

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        colour = QColor(self._color)
        gap = 3.0
        width = max(2.0, (self.width() - gap * (self.BARS - 1)) / self.BARS)
        for index, level in enumerate(self._levels):
            height = max(1.5, level * (self.height() - 2))
            x = index * (width + gap)
            y = self.height() - height
            # Taller bars are brighter: the eye reads height first and brightness
            # second, and both should say the same thing. The floor is 150, not
            # 90 — at 90 a quiet bar on a black header was invisible, and an
            # invisible bar reads as a missing one.
            alpha = int(150 + 105 * level)
            painter.setBrush(QColor(colour.red(), colour.green(), colour.blue(), alpha))
            painter.drawRoundedRect(QRectF(x, y, width, height), 2.0, 2.0)
