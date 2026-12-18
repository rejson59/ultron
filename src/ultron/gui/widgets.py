"""Reusable widgets: chat renderer, activity trace, skill cards, stat tiles."""

from __future__ import annotations

import html
import json
import time
from typing import Any, Dict, List, Optional

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QImage, QPixmap
from PyQt6.QtWidgets import (
    QScrollArea,
    QFrame,
    QGridLayout,
    QLabel,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QTextEdit,
    QHBoxLayout,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .i18n import current_language, t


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
        meta = QLabel(t("side.forged_version", version=version))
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
        # Its own name: it used to call itself "transcript", so the trace wore
        # the conversation's style and any lookup by name found the wrong one.
        self.setObjectName("trace")
        self.setStyleSheet(
            f"QTextEdit#trace {{ font-family:{theme.MONO}; font-size:11px; background:{theme.PANEL}; }}"
        )
        self._start = time.monotonic()

    def add_event(self, event: Dict[str, Any]) -> None:
        kind = event.get("kind", "?")
        # The agent stamps each event with `t`; falling back to this widget's
        # own clock only when an event has none. The trace and the step cards
        # used two different clocks, so they disagreed about the same tool.
        stamp = event.get("t")
        dt = float(stamp) if isinstance(stamp, (int, float)) else time.monotonic() - self._start
        colour = theme.event_colour(kind)
        payload = {k: v for k, v in event.items() if k not in ("kind", "t")}
        body = html.escape(json.dumps(payload, ensure_ascii=False, default=str)[:220])
        self.append(
            f'<span style="color:{theme.MUTED}">{dt:6.2f}s</span> '
            f'<span style="color:{colour}; font-weight:600">{html.escape(kind):<12}</span> '
            f'<span style="color:{theme.TEXT}">{body}</span>'
        )


class Transcript(QTextEdit):
    """Chat transcript, rendered from a list of pieces rather than edited in place.

    A step card is a table, and Qt lays a table out as *several* document blocks.
    So a block number is not a stable address for a card: rewriting that block
    split the card and left half of it on screen, which is what the screenshots
    showed twice — a finished card nested inside its own "running" copy.

    This keeps the transcript as an ordered list of pieces and re-renders the
    document whenever one changes. A turn has a handful of pieces, so the cost
    is nothing next to being right.
    """

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setObjectName("transcript")
        # The pieces in order: ("html", str) or ("step", Step).
        self._pieces: list = []
        # Step name -> index in `_pieces`, so a finish finds its own card.
        self._step_index: dict[str, int] = {}
        # Which cards are showing their full result. A set on the view, because
        # a widget rebuilt from `_pieces` has no other memory of it.
        self._expanded: set = set()
        self._show_all_details = False

    # ── rendering ───────────────────────────────────────────────────────
    def _render(self) -> None:
        parts = []
        for kind, value in self._pieces:
            if kind != "step":
                parts.append(value)
                continue
            card = value.to_html()
            if self._show_all_details or value.name in self._expanded:
                card += value.detail_html()
            parts.append(card)
        self.setHtml("".join(parts))
        self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())

    def _append_html(self, markup: str) -> None:
        self._pieces.append(("html", markup))
        self._render()

    def set_details_visible(self, visible: bool) -> None:
        """Open or close every step's full result at once.

        Per-card toggling needs a hit test against table blocks that Qt renders
        as several of them; measuring those was guesswork that would have failed
        on a card with wrapped text. One switch over the whole transcript answers
        the question people actually have — "what did it really return" — and it
        cannot land on the wrong card.
        """
        self._show_all_details = bool(visible)
        self._expanded = set()
        self._render()

    @property
    def details_visible(self) -> bool:
        return self._show_all_details

    # ── public ──────────────────────────────────────────────────────────
    def _bubble(self, author: str, text: str, colour: str) -> None:
        safe = html.escape(text).replace("\n", "<br>")
        safe = _code_blocks(safe)
        self._append_html(
            f'<div style="margin:10px 0 4px 0">'
            f'<span style="color:{colour}; font-size:10px; font-weight:700; letter-spacing:2px">{author}</span>'
            f'</div>'
            f'<div style="color:{theme.TEXT}; font-size:13px; line-height:1.5">{safe}</div>'
        )

    def add_user(self, text: str) -> None:
        self._bubble("YOU", text, theme.CYAN)

    def add_ultron(self, text: str) -> None:
        self._bubble("ULTRON", text, theme.GREEN)

    def add_system(self, text: str) -> None:
        self._append_html(
            f'<div style="color:{theme.MUTED}; font-size:11px; margin:8px 0; '
            f'border-left:2px solid {theme.BORDER}; padding-left:8px">{html.escape(text)}</div>'
        )

    def add_error(self, text: str) -> None:
        self._append_html(
            f'<div style="color:{theme.RED}; font-size:12px; margin:8px 0">{html.escape(text)}</div>'
        )

    def add_step(self, step: Any) -> None:
        """A tool call, as a card that starts unfinished.

        The card is added when the tool starts and replaced when it ends, so a
        turn that is still running still shows *what* it is running. A
        transcript that only appears when everything is done is a transcript
        that looks frozen for forty seconds.
        """
        self._step_index[step.name] = len(self._pieces)
        self._pieces.append(("step", step))
        self._render()

    def update_step(self, step: Any) -> None:
        """Replace this step's card with the finished one.

        By name, not by position: the list holds the card, so the card that
        changes is the card that was drawn, wherever it sits.
        """
        index = self._step_index.pop(step.name, None)
        if index is None:
            self.add_step(step)
            return
        self._pieces[index] = ("step", step)
        self._render()

    def steps_shown(self) -> int:
        return sum(1 for kind, _ in self._pieces if kind == "step")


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
        self.title = QLabel(t("malfunction.title"))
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
        self.title.setText(t("malfunction.fixed"))


class SkillRow(QWidget):
    """One skill in the sidebar: name, a one-line description, its origin.

    This replaced a flat string in a ``QListWidget``. That version rendered
    ``"name  ·  v1.0.0"`` into a fixed-width row, so a description never
    appeared at all — and the empty state was one clipped sentence
    ("no skills yet — ask Ultron to forge on…") that told a new user nothing
    about the sixteen capabilities already installed.

    The description is one elided line, not a wrapped paragraph. Wrapped rows
    need a height that matches what Qt will actually lay out, and every attempt
    to predict that came out a line short: the rows overlapped and each
    description lost its ending. A single line has one height by construction,
    the full text stays one hover away, and seventeen of them can be scanned
    without scrolling through the same number of paragraphs.
    """

    def __init__(self, name: str, description: str = "", *, forged: bool = False,
                 permissions: Optional[Dict[str, Any]] = None,
                 uses: int = 0, last_used: Optional[float] = None,
                 parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.skill_name = name
        self._full_description = description
        self.permissions = dict(permissions or {})
        self.uses = uses
        self.last_used = last_used
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(1)

        top = QHBoxLayout()
        top.setSpacing(6)
        dot = QLabel("●")
        dot.setStyleSheet(f"color:{theme.GREEN if forged else theme.CYAN_DIM}; font-size:8px;")
        top.addWidget(dot)
        title = QLabel(name.replace("_", " "))
        title.setStyleSheet(f"color:{theme.TEXT}; font-size:12px; font-weight:600;")
        top.addWidget(title, 1)
        for badge in self._badges():
            top.addWidget(badge)
        layout.addLayout(top)

        if description:
            desc = QLabel()
            desc.setStyleSheet(f"color:{theme.MUTED}; font-size:10px;")
            # The description's tooltip carries the usage line, so a row stays
            # one line tall and the fact is still one hover away.
            if uses:
                desc.setToolTip(t("side.usage", count=uses) + "\n"
                                + self._ago_tooltip(last_used))
            desc.setTextFormat(Qt.TextFormat.PlainText)
            layout.addWidget(desc)
            self._desc = desc
            self._elide()

        # One fixed height, measured once from the fonts the stylesheet will
        # actually use. `sizeHint()` depends on when Qt last laid the row out:
        # asking it right after `setFixedWidth` returned a stale, too-small
        # value and the rows drew on top of each other — which is exactly what
        # the screenshot showed. A row whose text is one elided line has the
        # same height at every width, so there is nothing to recompute.
        title.ensurePolished()
        title_h = title.fontMetrics().height()
        desc_h = 0
        if description:
            self._desc.ensurePolished()
            # Pin the line too, so the label cannot claim more than one line.
            desc_h = self._desc.fontMetrics().height()
            self._desc.setFixedHeight(desc_h)
        margins = layout.contentsMargins()
        self._row_height = (
            margins.top() + margins.bottom() + title_h + desc_h
            + layout.spacing()
        )
        self.setFixedHeight(self._row_height)

    def _ago_tooltip(self, last_used: Optional[float]) -> str:
        if not last_used:
            return t("side.usage.never")
        seconds = max(0.0, time.time() - last_used)
        if seconds < 90:
            ago = t("side.ago.now")
        elif seconds < 3600:
            ago = t("side.ago.minutes", n=int(seconds // 60))
        elif seconds < 86400:
            ago = t("side.ago.hours", n=int(seconds // 3600))
        else:
            ago = t("side.ago.days", n=int(seconds // 86400))
        return t("side.usage.tip", ago=ago)

    def _badges(self) -> List[QLabel]:
        """What the manifest lets this skill do, as one letter each.

        The three facts come straight out of `permissions` — network, running
        programs, and "neither, so it works offline". Nothing is inferred and
        nothing is decorative: if the manifest says `network: False` there is no
        network badge, and a skill that claims neither gets the offline one
        because the absence itself is the relevant fact.
        """
        marks = []
        network = bool(self.permissions.get("network"))
        process = bool(self.permissions.get("subprocess"))
        if network:
            marks.append(("N", t("side.badge.network"), t("side.badge.network_tip"), theme.AMBER))
        if process:
            marks.append(("P", t("side.badge.process"), t("side.badge.process_tip"), theme.RED))
        if not network and not process:
            marks.append(("O", t("side.badge.offline"), t("side.badge.offline_tip"), theme.GREEN))
        labels = []
        for letter, name, tip, colour in marks:
            badge = QLabel(letter)
            badge.setToolTip(t("side.badge.tip", name=name, tip=tip))
            badge.setStyleSheet(
                f"color:{colour}; font-size:8px; font-weight:700; "
                f"border:1px solid {colour}; border-radius:3px; padding:0 2px;"
            )
            labels.append(badge)
        return labels

    def _elide(self) -> None:
        """Fit the one line to the width the row actually has.

        Called on every resize, because the elided text depends on the width —
        and the width changes when the scrollbar appears.
        """
        desc = getattr(self, "_desc", None)
        if desc is None:
            return
        inner = max(self.width() - 20, 60)
        desc.setText(
            desc.fontMetrics().elidedText(
                self._full_description, Qt.TextElideMode.ElideRight, inner
            )
        )

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt's spelling
        super().resizeEvent(event)
        self._elide()


class SkillList(QListWidget):
    """The skill list in the sidebar, built from real widgets.

    It shows what the program can do *now*: the built-in skills that ship with
    it plus anything forged. Showing only forged skills made a fresh install
    look empty and broken — a list of zeros above a list with one clipped line
    of text, which is exactly what a new user saw.
    """

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        # Kept so the rows can be re-measured when the sidebar changes width.
        # Declared here because `resizeEvent` can fire before the first
        # `populate`.
        self._rows: list = []
        # What `populate` was given, kept so the filter can re-render without
        # asking the registry again — a search must not hit the disk.
        self._all: List[Any] = []
        self._usage: Dict[str, int] = {}
        self._last_used: Dict[str, float] = {}
        self._empty_state = ""

    def populate(self, skills: List[Any], usage: Optional[Dict[str, int]] = None,
                 last_used: Optional[Dict[str, float]] = None) -> None:
        self._all = list(skills)
        self._usage = dict(usage or {})
        self._last_used = dict(last_used or {})
        self._render(self._all)

    @property
    def total(self) -> int:
        return len(self._all)

    def set_filter(self, text: str) -> None:
        """Show only the skills whose name, description or tags match.

        Matching the tags is the point: typing "offline" finds the skills that
        work without a network, which is a question about the manifest that the
        user cannot answer from a name.
        """
        needle = text.strip().lower()
        if not needle:
            self._empty_state = ""
            self._render(self._all)
            return
        # "nothing matches the filter" and "nothing is installed" are different
        # facts and must not share a sentence.
        self._empty_state = t("side.no_match")
        def matches(skill: Any) -> bool:
            manifest = getattr(skill, "manifest", skill)
            haystack = " ".join([
                str(getattr(manifest, "name", "")),
                str(getattr(manifest, "description", "")),
                " ".join(getattr(manifest, "tags", []) or []),
            ]).lower()
            return needle in haystack
        self._render([skill for skill in self._all if matches(skill)])

    def _render(self, skills: List[Any]) -> None:
        self.clear()
        self._rows = []
        if not skills:
            item = QListWidgetItem(self._empty_state or t("side.nothing_installed"))
            item.setForeground(Qt.GlobalColor.gray)
            self.addItem(item)
            return
        # Wrapping a description into a 220 px column produces horizontal
        # overflow, and Qt answers that with a horizontal scrollbar under a
        # vertical one — the sidebar on a fresh install had both. Wrapping is
        # right; the extra bar is what needed turning off.
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setWordWrap(False)
        for skill in skills:
            manifest = skill.manifest
            row = SkillRow(
                manifest.name,
                getattr(manifest, "description", "") or "",
                forged=not getattr(skill, "builtin", False),
                permissions=getattr(manifest, "permissions", None),
                uses=self._usage.get(manifest.name, 0),
                last_used=self._last_used.get(manifest.name),
            )
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, manifest.name)
            item.setToolTip(getattr(manifest, "description", "") or manifest.name)
            self.addItem(item)
            self.setItemWidget(item, row)
            self._rows.append((item, row))
        self._fit_rows()

    def _fit_rows(self) -> None:
        """Size every row to the width the list actually has.

        Fitting once, at populate time, measured a viewport that was still
        empty — and the vertical scrollbar took its width afterwards, so each
        row stayed a few pixels too wide and its wrapped text was cut
        mid-word. The bar overlaps the row, so the row must be told the width
        it has *now*.
        """
        width = self.viewport().width()
        if width <= 0:
            return
        for item, row in self._rows:
            row.setFixedWidth(width)
            item.setSizeHint(QSize(width, row._row_height))

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt's spelling
        super().resizeEvent(event)
        self._fit_rows()


class WelcomePanel(QFrame):
    """What a new user sees instead of an empty chat box.

    The first window used to open on a transcript containing one grey sentence
    and an empty sidebar, which reads as "this program does nothing yet". The
    truth is the opposite: sixteen skills, twenty-five tools, and a list of
    things it will refuse to do without permission.

    Three columns, because someone opening a strange program has three
    questions: what can you do, how do I start, what will you not do.
    """

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(14)

        heading = QLabel(t("welcome.heading"))
        heading.setStyleSheet(f"color:{theme.TEXT}; font-size:15px; font-weight:600;")
        layout.addWidget(heading)
        sub = QLabel(
            t("welcome.sub")
        )
        sub.setWordWrap(True)
        sub.setStyleSheet(f"color:{theme.MUTED}; font-size:11px;")
        layout.addWidget(sub)

        # Fixed height on purpose: the panel has a fixed amount of content, and
        # letting it stretch turned a third of the window into empty black
        # space between the columns and the input row.
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

        # Filled in by `set_counts` once the registry and the tool list exist.
        # Declared *before* the columns are built: building them first read an
        # attribute that did not exist yet, the panel came out with an empty
        # column block, and the later rebuild replaced a host that was never in
        # the layout. The screenshot showed a gap with nothing in it.
        self._counts = {"skills": 0, "tools": 0}
        self._columns_host = self._build_columns_host()
        layout.addWidget(self._columns_host)

        self.readiness = QLabel("")
        self.readiness.setWordWrap(True)
        self.readiness.setStyleSheet(f"color:{theme.MUTED}; font-size:10px;")
        layout.addWidget(self.readiness)

    def _build_columns(self) -> QHBoxLayout:
        """The three columns, built from whatever the counts are right now."""
        columns = QHBoxLayout()
        columns.setSpacing(18)
        # The two lines whose numbers move. They are built by the same helper
        # `set_counts` uses, so the bold name, the description under it and the
        # stylesheet cannot drift between the first render and the update.
        self._count_skills = self._count_label("welcome.col.can.1", "welcome.col.can.1.d")
        self._count_tools = self._count_label("welcome.col.can.2", "welcome.col.can.2.d")
        columns.addWidget(self._column(
            t("welcome.col.can"),
            [(self._count_skills, t("welcome.col.can.1.d")),
             (self._count_tools, t("welcome.col.can.2.d")),
             (t("welcome.col.can.3"), t("welcome.col.can.3.d"))],
            theme.CYAN,
        ), 1)
        columns.addWidget(self._column(
            t("welcome.col.start"),
            [(t("welcome.col.start.1"), t("welcome.col.start.1.d")),
             (t("welcome.col.start.2"), t("welcome.col.start.2.d")),
             (t("welcome.col.start.3"), t("welcome.col.start.3.d"))],
            theme.GREEN,
        ), 1)
        columns.addWidget(self._column(
            t("welcome.col.wont"),
            [(t("welcome.col.wont.1"), t("welcome.col.wont.1.d")),
             (t("welcome.col.wont.2"), t("welcome.col.wont.2.d")),
             (t("welcome.col.wont.3"), t("welcome.col.wont.3.d"))],
            theme.AMBER,
        ), 1)
        return columns

    def set_counts(self, *, skills: int, tools: int) -> None:
        """Put the real numbers in the two lines that carry them.

        The panel used to claim "16 skills / 25 tools" in the source, true on the
        day it was written and stale by the time the program shipped 35 and 74.

        Only the numbers change, so only the text changes. Three earlier attempts
        rebuilt the column layout instead — and each left the panel blank in the
        screenshot: `deleteLater` drew two sets on top of each other,
        `setParent(None)` detached the columns without the parent reclaiming the
        space, and replacing the host left the old one in the layout beside the
        new one. Rebuilding a live layout to change two strings was the mistake;
        `setText` on two labels is the whole job.
        """
        self._counts = {"skills": skills, "tools": tools}
        if getattr(self, "_count_skills", None) is not None:
            self._paint_count(self._count_skills, "welcome.col.can.1", "welcome.col.can.1.d")
        if getattr(self, "_count_tools", None) is not None:
            self._paint_count(self._count_tools, "welcome.col.can.2", "welcome.col.can.2.d")

    def _count_label(self, key: str, detail_key: str) -> QLabel:
        label = QLabel("")
        self._paint_count(label, key, detail_key)
        return label

    def _paint_count(self, label: QLabel, key: str, detail_key: str) -> None:
        """One line with a number in it, in the same shape every time."""
        n = self._counts.get("skills" if "can.1" in key else "tools", 0)
        label.setText(f"<b>{html.escape(t(key, n=n))}</b><br>{html.escape(t(detail_key))}")
        label.setWordWrap(True)
        label.setStyleSheet(f"color:{theme.MUTED}; font-size:10px; margin-bottom:4px;")

    def _build_columns_host(self) -> QWidget:
        host = QWidget()
        host_layout = QVBoxLayout(host)
        host_layout.setContentsMargins(0, 0, 0, 0)
        host_layout.setSpacing(0)
        host_layout.addLayout(self._build_columns())
        return host

    def set_readiness(self, *, provider: str, gui: bool, can_online: bool) -> None:
        """One honest line about what is switched on right now.

        Two states looked identical before: an assistant that is ready and
        waiting, and one that cannot answer because no model is configured.
        A green dot with a sentence beats a user asking a question and getting
        silence.
        """
        parts = []
        parts.append(
            f"<span style='color:{theme.GREEN}'>●</span> {t('welcome.ready.model')}: "
            + html.escape(provider or t("welcome.ready.none"))
        )
        parts.append(
            f"<span style='color:{theme.GREEN if gui else theme.AMBER}'>●</span> "
            + t("welcome.ready.window") + ": "
            + t("welcome.ready.ok" if gui else "welcome.ready.none")
        )
        parts.append(
            f"<span style='color:{theme.GREEN if can_online else theme.MUTED}'>●</span> "
            + t("welcome.ready.net") + ": "
            + t("welcome.ready.net.on" if can_online else "welcome.ready.net.off")
        )
        self.readiness.setText("   ·   ".join(parts))

    def _column(self, title: str, items: list, accent: str) -> QWidget:
        box = QWidget()
        box_layout = QVBoxLayout(box)
        box_layout.setContentsMargins(0, 0, 0, 0)
        box_layout.setSpacing(6)
        head = QLabel(title)
        head.setStyleSheet(
            f"color:{accent}; font-size:9px; font-weight:700; letter-spacing:2px;"
        )
        box_layout.addWidget(head)
        for name, detail in items:
            if isinstance(name, QLabel):
                # Built by `_count_label`, which already set its markup and
                # style. Re-wrapping it here would escape the first build's tags
                # into view as literal text.
                box_layout.addWidget(name)
                continue
            row = QLabel(f"<b>{html.escape(name)}</b><br>{html.escape(detail)}")
            row.setWordWrap(True)
            row.setStyleSheet(f"color:{theme.MUTED}; font-size:10px; margin-bottom:4px;")
            box_layout.addWidget(row)
        box_layout.addStretch(1)
        return box


class StarterGrid(QWidget):
    """Chips that fill the empty space under the welcome panel.

    A fixed-height welcome panel left four hundred pixels of nothing beneath
    it. Stretching the panel instead just moved the emptiness inside it. The
    honest answer is content: the six things a person actually types first,
    each one a click away from being asked.
    """

    def __init__(self, on_pick, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._on_pick = on_pick
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(8)

        head = QLabel(t("welcome.starts"))
        head.setStyleSheet(f"color:{theme.MUTED}; font-size:9px; letter-spacing:2px;")
        outer.addWidget(head)

        grid = QGridLayout()
        grid.setSpacing(8)
        # The first three are the questions people ask a desktop assistant
        # every day, and they are answered by rules, without a model. Putting
        # them first means a fresh install with no API key still does something
        # useful on the first click — which is the whole argument for the
        # everyday skills existing at all.
        # Labels and the command they send are separate keys: in English the
        # chip says "Inspect the machine" but still asks "sprawdź komputer",
        # because the rule that answers it matches Polish. Translating the
        # command would translate it away from the only thing that handles it.
        starters = [
            (t("start.weather"), t("start.weather.cmd")),
            (t("start.plan"), t("start.plan.cmd")),
            (t("start.net"), t("start.net.cmd")),
            (t("start.machine"), t("start.machine.cmd")),
            (t("start.disk"), t("start.disk.cmd")),
            (t("start.lan"), t("start.lan.cmd")),
            (t("start.save"), t("start.save.cmd")),
            (t("start.abilities"), t("start.abilities.cmd")),
            (t("start.volume"), t("start.volume.cmd")),
        ]
        for index, (label, command) in enumerate(starters):
            chip = QPushButton(label)
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.setToolTip(command)
            chip.setStyleSheet(
                f"QPushButton {{ background:{theme.PANEL}; color:{theme.TEXT}; "
                f"border:1px solid {theme.BORDER}; border-radius:8px; padding:9px 12px; "
                f"font-size:11px; text-align:left; }}"
                f"QPushButton:hover {{ border-color:{theme.CYAN_DIM}; color:{theme.CYAN}; }}"
            )
            chip.clicked.connect(lambda _=False, text=command: self._on_pick(text))
            grid.addWidget(chip, index // 3, index % 3)
        outer.addLayout(grid)


class ProviderCard(QFrame):
    """One model provider: a key, a model, and a button that proves it works.

    Brahma's settings screen has a test-connection button per service, and that
    is the right idea: a key you cannot check is a key you will discover is
    wrong at the moment you needed an answer. The button here sends one real
    request and reports the real outcome — it does not turn green because the
    field is non-empty.
    """

    def __init__(self, name: str, label: str, *, model_field: str, key_field: str,
                 base_field: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.name = name
        self.model_field = model_field
        self.key_field = key_field
        self.base_field = base_field
        self.setObjectName("providerCard")
        self.setStyleSheet(
            f"#providerCard {{ background:{theme.PANEL}; border:1px solid {theme.BORDER}; "
            f"border-radius:10px; }}"
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)

        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel(label)
        title.setStyleSheet(f"color:{theme.TEXT}; font-size:12px; font-weight:600;")
        head.addWidget(title)
        self.status = QLabel("")
        self.status.setStyleSheet(f"color:{theme.MUTED}; font-size:9px;")
        head.addWidget(self.status)
        head.addStretch(1)
        layout.addLayout(head)

        self.key = QLineEdit()
        self.key.setObjectName("input")
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setPlaceholderText(t("settings.key_placeholder"))
        layout.addWidget(self.key)

        row = QHBoxLayout()
        row.setSpacing(6)
        self.model = QLineEdit()
        self.model.setObjectName("input")
        self.model.setPlaceholderText(t("settings.model_placeholder"))
        row.addWidget(self.model, 1)
        self.test_button = QPushButton(t("settings.test"))
        self.test_button.setObjectName("smallButton")
        self.test_button.clicked.connect(self._test)
        row.addWidget(self.test_button)
        layout.addLayout(row)

        self._on_test = None

    # ── values ──────────────────────────────────────────────────────────
    def load(self, settings) -> None:
        self.key.setText(getattr(settings, self.key_field, "") or "")
        self.model.setText(getattr(settings, self.model_field, "") or "")
        self._set_status("", theme.MUTED)

    def values(self) -> Dict[str, str]:
        out = {
            self.key_field: self.key.text().strip(),
            self.model_field: self.model.text().strip(),
        }
        return out

    def set_test_handler(self, handler) -> None:
        self._on_test = handler

    def _set_status(self, text: str, colour: str) -> None:
        self.status.setText(text)
        self.status.setStyleSheet(f"color:{colour}; font-size:9px;")

    # ── the test that is not a decoration ───────────────────────────────
    def _test(self) -> None:
        self._set_status(t("settings.testing"), theme.AMBER)
        self.test_button.setEnabled(False)
        if self._on_test is None:
            self._set_status(t("settings.no_test"), theme.MUTED)
            self.test_button.setEnabled(True)
            return
        try:
            ok, detail = self._on_test(self.name, self.values())
        except Exception as exc:  # a failed test is a result, not a crash
            ok, detail = False, str(exc)
        self._set_status(
            (t("settings.test_ok") if ok else t("settings.test_failed")),
            theme.GREEN if ok else theme.RED,
        )
        self.status.setToolTip(detail or "")
        self.test_button.setEnabled(True)


class SettingsDialog(QDialog):
    """The screen Brahma has and this window did not: configure it here.

    Everything editable is in ``Settings.ENV_KEYS``, saved with
    ``Settings.save_env`` — a real write to ``.env``, because a settings screen
    that only changes the running process looks like it worked and is gone at
    the next start. Keys are masked, and the only way to learn whether one is
    right is the button that asks the provider.
    """

    def __init__(self, settings, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        from ..config import AUTONOMY_LEVELS

        self.settings = settings
        self.setWindowTitle(t("settings.title"))
        self.setMinimumWidth(620)
        self._cards: List[ProviderCard] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        screen = QApplication.primaryScreen()
        available = screen.availableGeometry() if screen is not None else None

        # Title and intro sit above the scroll area: a screen whose own name
        # scrolls away opens answering "what is this?".
        heading = QWidget()
        heading_layout = QVBoxLayout(heading)
        heading_layout.setContentsMargins(22, 18, 22, 6)
        heading_layout.setSpacing(4)
        heading_title = QLabel(t("settings.title"))
        heading_title.setObjectName("h1")
        heading_layout.addWidget(heading_title)
        heading_intro = QLabel(t("settings.intro"))
        heading_intro.setWordWrap(True)
        heading_intro.setObjectName("muted")
        heading_layout.addWidget(heading_intro)
        outer.addWidget(heading, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll, 1)

        body = QWidget()
        scroll.setWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(22, 18, 22, 14)
        layout.setSpacing(10)

        layout.addWidget(self._section(t("settings.autonomy")))
        self.autonomy = QComboBox()
        self.autonomy.setObjectName("input")
        for level in AUTONOMY_LEVELS:
            self.autonomy.addItem(t(f"autonomy.{level}"), level)
        index = self.autonomy.findData(settings.autonomy)
        if index >= 0:
            self.autonomy.setCurrentIndex(index)
        layout.addWidget(self.autonomy)
        hint = QLabel(t("settings.autonomy_hint"))
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color:{theme.MUTED}; font-size:9px;")
        layout.addWidget(hint)

        layout.addWidget(self._section(t("settings.models")))
        for name, label, key, model in (
            ("openai", "OpenAI", "openai_api_key", "openai_model"),
            ("openrouter", "OpenRouter", "openrouter_api_key", "openrouter_model"),
            ("gemini", "Gemini", "gemini_api_key", "gemini_model"),
            ("anthropic", "Anthropic", "anthropic_api_key", "anthropic_model"),
        ):
            card = ProviderCard(name, label, key_field=key, model_field=model)
            card.load(settings)
            card.set_test_handler(self._test_provider)
            self._cards.append(card)
            layout.addWidget(card)

        # Ollama has no key and no remote: it is a local address, and saying so
        # is most of what a user needs to get it working.
        layout.addWidget(self._section(t("settings.local")))
        self.ollama_card = ProviderCard(
            "ollama", "Ollama", key_field="ollama_base_url", model_field="ollama_model"
        )
        self.ollama_card.key.setEchoMode(QLineEdit.EchoMode.Normal)
        self.ollama_card.key.setPlaceholderText(t("settings.ollama_address"))
        self.ollama_card.load(settings)
        self.ollama_card.set_test_handler(self._test_provider)
        self._cards.append(self.ollama_card)
        layout.addWidget(self.ollama_card)

        # Permissions. The refusal message the rest of the app prints says
        # Update: what version this is, how this installation updates, and a
        # check on demand. The header button only appears when GitHub says there
        # is something newer, and hides again on error — so a person with a
        # question about updating had nowhere to ask it. This is that place.
        # Appearance. The theme applies the moment it is saved — a setting
        # that needs a restart to look different is a setting people think is
        # broken.
        layout.addWidget(self._section(t("settings.appearance")))
        theme_row = QHBoxLayout()
        theme_label = QLabel(t("settings.theme"))
        theme_label.setStyleSheet(f"color:{theme.TEXT}; font-size:11px;")
        theme_row.addWidget(theme_label)
        self.theme_combo = QComboBox()
        self.theme_combo.setObjectName("input")
        self.theme_combo.addItem(t("settings.theme.system"), "system")
        self.theme_combo.addItem(t("settings.theme.light"), "light")
        self.theme_combo.addItem(t("settings.theme.dark"), "dark")
        current_theme = getattr(settings, "theme_mode", "system")
        for index in range(self.theme_combo.count()):
            if self.theme_combo.itemData(index) == current_theme:
                self.theme_combo.setCurrentIndex(index)
        theme_row.addWidget(self.theme_combo, 1)
        layout.addLayout(theme_row)

        # Tray and background behaviour.
        layout.addWidget(self._section(t("settings.tray")))
        self.tray_box = QCheckBox(t("settings.tray_enabled"))
        self.tray_box.setChecked(getattr(settings, "tray_enabled", True))
        layout.addWidget(self.tray_box)
        self.close_tray_box = QCheckBox(t("settings.close_to_tray"))
        self.close_tray_box.setChecked(getattr(settings, "close_to_tray", True))
        layout.addWidget(self.close_tray_box)

        layout.addWidget(self._section(t("settings.update")))
        self.update_version = QLabel("")
        self.update_version.setWordWrap(True)
        self.update_version.setStyleSheet(f"color:{theme.TEXT}; font-size:11px;")
        layout.addWidget(self.update_version)
        self.update_hint = QLabel("")
        self.update_hint.setWordWrap(True)
        self.update_hint.setStyleSheet(f"color:{theme.MUTED}; font-size:9px;")
        layout.addWidget(self.update_hint)
        self.auto_updates_box = QCheckBox(t("settings.auto_updates"))
        self.auto_updates_box.setChecked(getattr(settings, "auto_check_updates", True))
        layout.addWidget(self.auto_updates_box)
        row_update = QHBoxLayout()
        self.btn_check_update = QPushButton(t("settings.update_check"))
        self.btn_check_update.setObjectName("detailButton")
        self.btn_check_update.clicked.connect(self._check_update_now)
        row_update.addWidget(self.btn_check_update)
        row_update.addStretch(1)
        layout.addLayout(row_update)
        self._update_state = {}
        self._show_update_state()

        # "enable it in Settings → Permissions", and there was no such section —
        # the advice pointed at a screen that did not exist. One checkbox per
        # permission, grouped, in both languages.
        layout.addWidget(self._section(t("settings.permissions")))
        perm_hint = QLabel(t("settings.permissions_hint"))
        perm_hint.setWordWrap(True)
        perm_hint.setStyleSheet(f"color:{theme.MUTED}; font-size:9px;")
        layout.addWidget(perm_hint)
        self.permission_boxes: List[tuple] = []
        self._permissions = None
        try:
            from ..permissions import CATALOG, store

            self._permissions = store()
            granted = set(self._permissions.granted())
            language = current_language()
            by_group: Dict[str, list] = {}
            for perm in CATALOG:
                by_group.setdefault(perm.group, []).append(perm)
            for group, perms in by_group.items():
                group_label = QLabel(group.upper())
                group_label.setStyleSheet(
                    f"color:{theme.CYAN}; font-size:9px; font-weight:700; letter-spacing:1px;"
                )
                layout.addWidget(group_label)
                for perm in perms:
                    label = perm.title_pl if language == "pl" else perm.title_en
                    box = QCheckBox(label)
                    box.setChecked(perm.id in granted)
                    box.setToolTip(perm.why_pl if language == "pl" else perm.why_en)
                    layout.addWidget(box)
                    self.permission_boxes.append((perm.id, box))
        except Exception as exc:
            broken = QLabel(t("settings.permissions_error", reason=f"{type(exc).__name__}: {exc}"))
            broken.setWordWrap(True)
            broken.setStyleSheet(f"color:{theme.RED}; font-size:9px;")
            layout.addWidget(broken)

        # MCP servers, which were invisible here before: they could be added with
        # `ultron mcp add` and then never turn up in the window. A list with a
        # checkbox each is the smallest honest thing — it says which are
        # configured, whether each is running, and lets one be switched off
        # without a terminal.
        layout.addWidget(self._section(t("settings.mcp")))
        self.mcp_hint = QLabel(t("settings.mcp_hint"))
        self.mcp_hint.setWordWrap(True)
        self.mcp_hint.setStyleSheet(f"color:{theme.MUTED}; font-size:9px;")
        layout.addWidget(self.mcp_hint)
        self.mcp_rows: List[tuple] = []
        try:
            from ..mcp.manager import MCPManager

            self._mcp = MCPManager()
            servers = self._mcp.servers()
        except Exception as exc:
            self._mcp = None
            servers = []
            self.mcp_hint.setText(t("settings.mcp_error", reason=f"{type(exc).__name__}: {exc}"))
        if not servers and self._mcp is not None:
            empty = QLabel(t("settings.mcp_none"))
            empty.setWordWrap(True)
            empty.setStyleSheet(f"color:{theme.MUTED}; font-size:9px;")
            layout.addWidget(empty)
        for server in servers:
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            box = QCheckBox(server["name"])
            box.setChecked(bool(server["enabled"]))
            detail = QLabel(
                t(
                    "settings.mcp_running_on" if server["running"] else "settings.mcp_stopped_on",
                    command=server["command"],
                )
            )
            detail.setStyleSheet(f"color:{theme.MUTED}; font-size:9px;")
            row_layout.addWidget(box)
            row_layout.addWidget(detail, 1)
            layout.addWidget(row)
            self.mcp_rows.append((server["name"], box))
        layout.addStretch(1)

        # Logs. The folder opens in the user's own file manager: the program
        # never shows or copies the contents, so no key can leak from here.
        layout.addWidget(self._section(t("settings.logs")))
        row_logs = QHBoxLayout()
        self.btn_open_log = QPushButton(t("settings.open_log_folder"))
        self.btn_open_log.setObjectName("detailButton")
        self.btn_open_log.clicked.connect(self._open_log_folder)
        row_logs.addWidget(self.btn_open_log)
        row_logs.addStretch(1)
        layout.addLayout(row_logs)

        self.result_label = QLabel("")
        self.result_label.setWordWrap(True)
        layout.addWidget(self.result_label)

        footer = QWidget()
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(22, 8, 22, 14)
        self.where = QLabel("")
        self.where.setStyleSheet(f"color:{theme.MUTED}; font-size:9px;")
        footer_layout.addWidget(self.where, 1)
        cancel = QPushButton(t("settings.cancel"))
        cancel.clicked.connect(self.reject)
        footer_layout.addWidget(cancel)
        save = QPushButton(t("settings.save"))
        save.setObjectName("primary")
        save.setDefault(True)
        save.clicked.connect(self._save)
        footer_layout.addWidget(save)
        outer.addWidget(footer, 0)

        if available is not None:
            self.resize(min(680, available.width() - 80), min(780, available.height() - 90))

    # ── update ─────────────────────────────────────────────────────────
    def _show_update_state(self) -> None:
        """Say the version and how this copy updates, in words."""
        state = self._update_state
        version = state.get("current") or ""
        mode = state.get("mode") or ""
        if not version:
            try:
                from .. import __version__

                version = __version__
            except Exception:
                version = "?"
        if not mode:
            try:
                from ..updater import update_mode

                mode = update_mode()
            except Exception:
                mode = ""
        # The source is shown, not just implied: a person deciding whether to
        # trust an update can see which server it comes from.
        try:
            from ..updater import REPO

            source = f"https://github.com/{REPO}/releases"
        except Exception:
            source = "?"
        self.update_version.setText(
            t("settings.update_current", version=version, mode=mode or "?")
            + "\n"
            + t("settings.update_source")
            + ": "
            + source
        )
        # A lookup table rather than an f-string: a key built at runtime is a
        # key nothing can find, and the translator check that catches orphans
        # cannot see it.
        mode_text = {
            "binary": t("settings.update_mode.binary"),
            "git": t("settings.update_mode.git"),
            "pip": t("settings.update_mode.pip"),
        }.get(mode, t("settings.update_mode.none"))
        text = mode_text
        if state.get("latest") and state.get("available"):
            text = t("settings.update_available", version=state["latest"]) + " " + text
        elif state.get("checked") and not state.get("error"):
            text = t("settings.update_none") + " " + text
        elif state.get("error"):
            text = t("settings.update_error", reason=str(state["error"])[:160]) + " " + text
        self.update_hint.setText(text)

    def _check_update_now(self) -> None:
        """Ask GitHub, on the UI thread, with the button disabled while it runs.

        A check is one HTTPS request with a short timeout; it is not worth a
        worker thread and the complexity of marshalling a result back.
        """
        self.btn_check_update.setEnabled(False)
        self.btn_check_update.setText(t("settings.update_checking"))
        from PyQt6.QtCore import QCoreApplication

        QCoreApplication.processEvents()
        try:
            from ..updater import check_for_update

            info = check_for_update()
            self._update_state = {**info, "checked": True}
        except Exception as exc:  # noqa: BLE001 - an offline check is an answer
            self._update_state = {"error": f"{type(exc).__name__}: {exc}", "checked": True}
        finally:
            self.btn_check_update.setEnabled(True)
            self.btn_check_update.setText(t("settings.update_check"))
        self._show_update_state()

    def update_report(self) -> Dict[str, Any]:
        """What the last check found. Empty before the first one."""
        return dict(self._update_state)

    def _section(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("section")
        return label

    # ── behaviour ───────────────────────────────────────────────────────
    def updates(self) -> Dict[str, str]:
        values: Dict[str, str] = {"autonomy": self.autonomy.currentData()}
        for card in self._cards:
            values.update(card.values())
        values["ollama_enabled"] = "1" if self.ollama_card.values()["ollama_model"] else "0"
        values["theme_mode"] = self.theme_combo.currentData()
        values["tray_enabled"] = "1" if self.tray_box.isChecked() else "0"
        values["close_to_tray"] = "1" if self.close_tray_box.isChecked() else "0"
        values["auto_check_updates"] = "1" if self.auto_updates_box.isChecked() else "0"
        return values

    def _open_log_folder(self) -> None:
        from ..logging_setup import reveal
        from ..paths import ultron_home

        if not reveal(ultron_home() / "ultron.log"):
            self.result_label.setText(t("settings.save_failed", error="log folder"))
            self.result_label.setStyleSheet(f"color:{theme.RED}; font-size:10px;")

    def _save_permissions(self) -> None:
        """Write the checkboxes. Separate write, separate failure: a permission
        file that cannot be saved must not lose the API keys."""
        if getattr(self, "_permissions", None) is None:
            return
        for perm_id, box in getattr(self, "permission_boxes", []):
            try:
                if box.isChecked():
                    self._permissions.grant(perm_id)
                else:
                    self._permissions.revoke(perm_id)
            except Exception:
                continue

    def _save_mcp(self) -> None:
        """Persist the checkboxes. Separate from `_save` so a failure here
        cannot stop the .env from being written, or the other way round."""
        if getattr(self, "_mcp", None) is None:
            return
        for name, box in getattr(self, "mcp_rows", []):
            try:
                self._mcp.set_enabled(name, box.isChecked())
            except Exception:
                continue

    def _save(self) -> None:
        from ..config import Settings

        updates = self.updates()
        secrets = set(Settings.SECRET_FIELDS)
        # An empty key field means "leave it alone", not "delete my key": the
        # field is masked, so it is empty whenever the user has not re-typed it.
        updates = {
            field: value for field, value in updates.items()
            if not (field in secrets and not value)
        }
        try:
            path = self.settings.save_env(updates)
        except Exception as exc:
            self.result_label.setText(t("settings.save_failed", error=str(exc)))
            self.result_label.setStyleSheet(f"color:{theme.RED}; font-size:10px;")
            return
        # The MCP switches are saved after the .env, so a server entry that
        # refuses to be written still leaves the keys saved rather than undoing
        # both.
        self._save_permissions()
        self._save_mcp()
        self.result_label.setText(t("settings.saved", path=str(path)))
        self.result_label.setStyleSheet(f"color:{theme.GREEN}; font-size:10px;")
        # Keep the running window in step with the file it just wrote, so the
        # next message can use the key without a restart.
        for field, value in updates.items():
            if hasattr(self.settings, field):
                current = getattr(self.settings, field)
                # bools come back from the form as "0"/"1" strings.
                if isinstance(current, bool):
                    value = value in ("1", "true", "yes", "on", True)
                setattr(self.settings, field, value)

    def _test_provider(self, name: str, values: Dict[str, str]):
        """One real request, and the provider's own words if it fails."""
        from ..config import Settings
        from ..llm import LLMClient

        probe = Settings()
        for field, value in values.items():
            if hasattr(probe, field) and value:
                setattr(probe, field, value)
        # Ollama is off unless explicitly enabled; a test is an explicit ask.
        probe.ollama_enabled = True
        probe.provider_order = [name]
        client = LLMClient(probe)
        try:
            result = client.chat(
                [{"role": "user", "content": "Reply with the single word: ready"}],
                temperature=0.0, max_tokens=16,
            )
        except Exception as exc:
            return False, str(exc)[:300]
        finally:
            try:  # a test must not leave a socket open per card
                client.close()
            except Exception:
                pass
        # `chat` returns an LLMResult: the text, plus which provider answered.
        text = (getattr(result, "text", "") or "").strip()
        provider = getattr(result, "provider", name)
        return bool(text), f"{provider}: {text[:120]}"


class VoiceBar(QWidget):
    """The microphone and the speaker, next to the input.

    The voice stack could already hear, transcribe and speak; the window had no
    way to reach any of it, so the assistant was one-way. This is the part a
    person touches: one button that records until they stop talking, one toggle
    that decides whether answers are read aloud.

    The states are the point. A microphone that looks identical while it is
    recording and while it is idle is a microphone that gets left on. The label
    changes, the colour changes, and the timer in the tooltip says how long the
    clip is getting — the same honesty the step cards use.
    """

    record_clicked = pyqtSignal()
    speak_toggled = pyqtSignal(bool)

    def __init__(self, speak_available: bool = True, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._state = "idle"
        self._speak_available = speak_available

        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)

        self.btn_mic = QPushButton(t("voice.mic.idle"))
        self.btn_mic.setObjectName("micButton")
        self.btn_mic.setToolTip(t("voice.mic.tip"))
        self.btn_mic.clicked.connect(self.record_clicked.emit)
        # Clipped text is unreadable text: the input row holds four controls and
        # a squeezed button shows "mikro…" instead of what it does.
        self.btn_mic.setMinimumWidth(104)

        self.btn_speak = QPushButton(t("voice.speak.off"))
        self.btn_speak.setObjectName("speakButton")
        self.btn_speak.setCheckable(True)
        self.btn_speak.setToolTip(
            t("voice.speak.tip") if speak_available else t("voice.speak.unavailable")
        )
        self.btn_speak.setEnabled(speak_available)
        self.btn_speak.setMinimumWidth(96)
        self.btn_speak.toggled.connect(self._on_speak_toggled)

        row.addWidget(self.btn_mic)
        row.addWidget(self.btn_speak)

    # ── state ──────────────────────────────────────────────────────────
    def set_state(self, state: str, detail: str = "") -> None:
        """idle | recording | thinking | talking — each visible at a glance."""
        self._state = state
        labels = {
            "idle": t("voice.mic.idle"),
            "recording": t("voice.mic.recording"),
            "thinking": t("voice.mic.thinking"),
            "talking": t("voice.mic.talking"),
        }
        self.btn_mic.setText(labels.get(state, labels["idle"]))
        self.btn_mic.setProperty("state", state)
        # Qt only re-reads a property selector after the style is asked to
        # re-evaluate; without this the colour stays on the first state.
        style = self.btn_mic.style()
        if style is not None:
            style.unpolish(self.btn_mic)
            style.polish(self.btn_mic)
        if detail:
            self.btn_mic.setToolTip(detail)

    @property
    def state(self) -> str:
        return self._state

    def set_speak_available(self, available: bool, reason: str = "") -> None:
        self._speak_available = available
        self.btn_speak.setEnabled(available)
        self.btn_speak.setToolTip(t("voice.speak.tip") if available else (reason or t("voice.speak.unavailable")))

    def speaking(self) -> bool:
        return self.btn_speak.isChecked()

    def set_speaking(self, on: bool) -> None:
        # Blocked: the checkbox reflects the real setting, not a click, and
        # emitting here would start playback while restoring saved state.
        was = self.btn_speak.blockSignals(True)
        self.btn_speak.setChecked(on)
        self.btn_speak.blockSignals(was)
        self._paint_speak_label()

    def _on_speak_toggled(self, checked: bool) -> None:
        self._paint_speak_label()
        self.speak_toggled.emit(checked)

    def _paint_speak_label(self) -> None:
        self.btn_speak.setText(t("voice.speak.on") if self.btn_speak.isChecked() else t("voice.speak.off"))


class DocumentPanel(QWidget):
    """Write a real file without needing a model.

    `documents.py` could already produce a .docx, .xlsx, .pptx and .pdf — the
    agent exposes it as `ultron_document` — but the only way to reach it was to
    ask a model to call the tool, which needs a key, a network and a sentence
    phrased well enough to be understood. A person who wants a one-page PDF has
    none of those problems; they want a button, a title and a body.

    The generated file is a real artifact, so the panel reports where it landed
    and offers to open the folder. `ok=False` comes with the reason as text; a
    silent failure here would look like a save that worked.
    """

    made = pyqtSignal(object)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._last_path = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.kind = QComboBox()
        for value, label in (
            ("docx", t("doc.kind.docx")),
            ("xlsx", t("doc.kind.xlsx")),
            ("pptx", t("doc.kind.pptx")),
            ("pdf", t("doc.kind.pdf")),
        ):
            self.kind.addItem(label, value)
        self.kind.currentIndexChanged.connect(lambda _i: self._update_hint())

        self.title = QLineEdit()
        self.title.setPlaceholderText(t("doc.title.placeholder"))
        self.title.setObjectName("input")

        top.addWidget(self.kind)
        top.addWidget(self.title, 1)
        layout.addLayout(top)

        # Literals, not an f-string: the orphan check reads translation calls out
        # of the source, and a key assembled at runtime is a key nobody audits.
        self._hints = {
            "docx": t("doc.hint.docx"),
            "xlsx": t("doc.hint.xlsx"),
            "pptx": t("doc.hint.pptx"),
            "pdf": t("doc.hint.pdf"),
        }
        self.hint = QLabel(self._hints["docx"])
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet(f"color:{theme.MUTED}; font-size:10px;")
        layout.addWidget(self.hint)

        self.body = QTextEdit()
        self.body.setObjectName("docBody")
        self.body.setPlaceholderText(t("doc.body.placeholder"))
        layout.addWidget(self.body, 1)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.btn_make = QPushButton(t("doc.make"))
        self.btn_make.setObjectName("primary")
        self.btn_make.clicked.connect(self._make)
        self.btn_open = QPushButton(t("doc.open"))
        self.btn_open.setObjectName("langButton")
        self.btn_open.setEnabled(False)
        self.btn_open.clicked.connect(self._open_folder)
        buttons.addWidget(self.btn_make)
        buttons.addWidget(self.btn_open)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.result = QLabel("")
        self.result.setWordWrap(True)
        self.result.setStyleSheet(f"color:{theme.MUTED}; font-size:10px;")
        layout.addWidget(self.result)

    def _update_hint(self) -> None:
        self.hint.setText(self._hints.get(self.kind.currentData(), ""))

    def _make(self) -> None:
        from .. import documents

        kind = self.kind.currentData()
        title = self.title.text().strip() or t("doc.untitled")
        body = self.body.toPlainText().strip()
        if not body and kind != "xlsx":
            self.result.setText(t("doc.error.empty"))
            return

        try:
            if kind == "docx":
                outcome = documents.write_docx(title, body)
            elif kind == "pdf":
                outcome = documents.write_pdf(title, body)
            elif kind == "pptx":
                # One slide per blank-line-separated block, the first line as
                # the heading: the same shape the model produces, without one.
                slides = []
                for block in [b.strip() for b in body.split("\n\n") if b.strip()]:
                    head, _, rest = block.partition("\n")
                    slides.append({"title": head.strip(), "body": rest.strip()})
                outcome = documents.write_pptx(title, slides or [{"title": title, "body": body}])
            else:
                rows = []
                for line in body.splitlines():
                    if not line.strip():
                        continue
                    cells = [c.strip() for c in line.split("\t")]
                    if not rows and len(cells) == 1:
                        cells = [c.strip() for c in line.split(",")]
                    rows.append(cells)
                outcome = documents.write_xlsx(title, rows or [[title]])
        except Exception as exc:
            self.result.setText(t("doc.error.failed", reason=f"{type(exc).__name__}: {exc}"))
            return

        data = outcome.to_dict()
        if data.get("ok"):
            self._last_path = data.get("path", "")
            self.btn_open.setEnabled(bool(self._last_path))
            self.result.setText(t("doc.saved", path=self._last_path, summary=data.get("summary", "")))
            self.made.emit(data)
        else:
            self.result.setText(t("doc.error.failed", reason=data.get("error", "")))

    def _open_folder(self) -> None:
        if not self._last_path:
            return
        from pathlib import Path

        from PyQt6.QtCore import QUrl
        from PyQt6.QtGui import QDesktopServices

        QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(self._last_path).parent)))


# ── images ───────────────────────────────────────────────────────────────
def open_with_system(path: str) -> bool:
    """Open a file the way the OS would — one seam at the platform edge.

    The camera panel has `grab_frame` for the same reason: a test that reaches
    the real thing here would launch a viewer on the CI desktop, and a panel
    that cannot be tested without launching one is a panel that goes untested.
    """
    from PyQt6.QtCore import QUrl
    from PyQt6.QtGui import QDesktopServices

    return bool(QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))))


class ImagesPanel(QWidget):
    """See what was drawn, and draw one more — without a model in the loop.

    `ultron draw` writes real files, but a command that prints a path is not a
    gallery: the pictures landed in a folder nobody opened twice. This panel
    is the folder — newest first, a picture instead of a bare filename, and
    one prompt box for the next one. The generation call is seconds of network,
    so it runs in a worker: a window frozen mid-request is the exact failure
    this release line has been hunting.

    Deletion is offered because a gallery is also where pictures pile up, and
    it is fenced in `images.delete_generated`: a gallery that could delete any
    path a click names would be a file remover with a nice icon.
    """

    made = pyqtSignal(object)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._task: Any = None
        self._folder = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.prompt = QLineEdit()
        self.prompt.setObjectName("input")
        self.prompt.setPlaceholderText(t("img.prompt.placeholder"))
        self.size = QComboBox()
        # Numbers, not translations: a size is a size in every language.
        for label, value in (
            ("1024 × 1024", "1024x1024"),
            ("1792 × 1024", "1792x1024"),
            ("1024 × 1792", "1024x1792"),
        ):
            self.size.addItem(label, value)
        self.btn_draw = QPushButton(t("img.make"))
        self.btn_draw.setObjectName("primary")
        self.btn_draw.clicked.connect(self._draw)
        top.addWidget(self.prompt, 1)
        top.addWidget(self.size)
        top.addWidget(self.btn_draw)
        layout.addLayout(top)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.btn_refresh = QPushButton(t("img.refresh"))
        self.btn_refresh.setObjectName("langButton")
        self.btn_refresh.clicked.connect(self._refresh)
        self.btn_folder = QPushButton(t("img.open.folder"))
        self.btn_folder.setObjectName("langButton")
        self.btn_folder.clicked.connect(self._open_folder)
        self.btn_delete = QPushButton(t("img.delete"))
        self.btn_delete.setObjectName("langButton")
        self.btn_delete.clicked.connect(self._delete_selected)
        buttons.addWidget(self.btn_refresh)
        buttons.addWidget(self.btn_folder)
        buttons.addWidget(self.btn_delete)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.empty = QLabel(t("img.empty"))
        self.empty.setWordWrap(True)
        self.empty.setStyleSheet(f"color:{theme.MUTED}; font-size:10px;")
        layout.addWidget(self.empty)

        self.gallery = QListWidget()
        self.gallery.setObjectName("imgGallery")
        self.gallery.itemDoubleClicked.connect(self._open_item)
        layout.addWidget(self.gallery, 1)

        self.result = QLabel("")
        self.result.setWordWrap(True)
        self.result.setStyleSheet(f"color:{theme.MUTED}; font-size:10px;")
        layout.addWidget(self.result)

        self._refresh()

    def _refresh(self) -> None:
        """Rebuild the listing from disk. The disk is the truth, not memory."""
        from pathlib import Path

        from .. import images

        self.gallery.clear()
        entries = images.gallery()
        self.empty.setVisible(not entries)
        for entry in entries:
            item = QListWidgetItem(entry["name"])
            item.setIcon(QIcon(entry["path"]))
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(entry["mtime"]))
            item.setToolTip(t("img.item.tip", name=entry["name"], when=when))
            item.setData(Qt.ItemDataRole.UserRole, entry["path"])
            self.gallery.addItem(item)
        if entries and not self._folder:
            self._folder = str(Path(entries[0]["path"]).parent)

    def _draw(self) -> None:
        prompt = self.prompt.text().strip()
        if not prompt:
            self.result.setText(t("img.error", reason=t("img.reason.empty-prompt")))
            return
        from .worker import BackgroundTask

        def work() -> Any:
            from .. import images
            from ..config import Settings

            result = images.generate(
                prompt, settings=Settings.load(), size=str(self.size.currentData() or "1024x1024")
            )
            return result.to_dict()

        self.btn_draw.setEnabled(False)
        self.result.setText(t("img.busy"))
        self._task = BackgroundTask(work)
        self._task.done.connect(self._on_drawn)
        self._task.failed.connect(self._on_failed)
        self._task.finished.connect(lambda: self.btn_draw.setEnabled(True))
        self._task.start()

    def _on_drawn(self, data: Any) -> None:
        from pathlib import Path

        data = data or {}
        if data.get("ok"):
            self._folder = str(Path(data.get("path", "")).parent) if data.get("path") else self._folder
            meta = f"{data.get('provider', '')} / {data.get('model', '')}, {data.get('size', '')}, {data.get('seconds', 0):.1f} s"
            self.result.setText(t("img.saved", path=data.get("path", ""), meta=meta))
            self.made.emit(data)
            self._refresh()
        else:
            # The reason, verbatim: "generation failed" alone is a support
            # ticket, and the provider names what actually went wrong.
            self.result.setText(t("img.error", reason=data.get("error", "")))

    def _on_failed(self, error: str) -> None:
        self.result.setText(t("img.error", reason=error))

    def _selected_path(self) -> str:
        item = self.gallery.currentItem()
        if item is None:
            return ""
        return str(item.data(Qt.ItemDataRole.UserRole) or "")

    def _open_item(self, item: Any = None) -> None:
        path = str(item.data(Qt.ItemDataRole.UserRole) or "") if item is not None else self._selected_path()
        if not path:
            self.result.setText(t("img.error", reason=t("img.reason.not-selected")))
            return
        open_with_system(path)

    def _open_folder(self) -> None:
        from pathlib import Path

        from ..paths import artifacts_dir

        target = self._folder or str(artifacts_dir())
        Path(target).mkdir(parents=True, exist_ok=True)
        open_with_system(target)

    def _delete_selected(self) -> None:
        from pathlib import Path

        from .. import images

        path = self._selected_path()
        if not path:
            self.result.setText(t("img.error", reason=t("img.reason.not-selected")))
            return
        if images.delete_generated(path):
            self.result.setText(t("img.deleted", name=Path(path).name))
            self._refresh()
        else:
            self.result.setText(t("img.error", reason=t("img.reason.refused")))


# ── camera ───────────────────────────────────────────────────────────────
class CameraPanel(QWidget):
    """One photo from the webcam, and the answer to a question about it.

    The camera module can take a frame and ask a model what it shows; without a
    screen it was reachable only by typing a sentence the model had to interpret
    as a camera request. A person who wants to know "what does this label say"
    wants a button.

    The preview is the proof. A panel that reports "frame captured, 640x480" and
    shows nothing looks identical to one that returned a black rectangle, and
    the whole point of a camera is the picture.
    """

    captured = pyqtSignal(object)

    def __init__(self, llm: Any = None, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._frame = None
        # The provider is handed in, not imported: `app.py` imports this module,
        # so reaching back into `app` for the client would be a cycle, and a
        # worker that imports its caller is a thread that can deadlock on import.
        self._llm = llm

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.btn_grab = QPushButton(t("camera.grab"))
        self.btn_grab.setObjectName("primary")
        self.btn_grab.clicked.connect(self._grab)
        self.btn_ask = QPushButton(t("camera.ask"))
        self.btn_ask.setObjectName("detailButton")
        self.btn_ask.setEnabled(False)
        self.btn_ask.clicked.connect(self._ask)
        self.question = QLineEdit()
        self.question.setObjectName("input")
        self.question.setPlaceholderText(t("camera.question.placeholder"))
        row.addWidget(self.btn_grab)
        row.addWidget(self.question, 1)
        row.addWidget(self.btn_ask)
        layout.addLayout(row)

        self.preview = QLabel(t("camera.preview.empty"))
        self.preview.setObjectName("cameraPreview")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumHeight(240)
        # The photo is scaled to the label, not to a number guessed at build
        # time: the first screenshot showed a 1280x720 frame drawn at 360px in
        # the middle of an empty box, because the scale target was a constant.
        self._image = None
        layout.addWidget(self.preview, 1)

        self.answer = QLabel("")
        self.answer.setWordWrap(True)
        self.answer.setObjectName("cameraAnswer")
        layout.addWidget(self.answer)

        self.status = QLabel(t("camera.status"))
        self.status.setStyleSheet(f"color:{theme.MUTED}; font-size:10px;")
        layout.addWidget(self.status)

        if not camera_available():
            self.btn_grab.setEnabled(False)
            self.btn_grab.setToolTip(camera_reason())
            self.status.setText(t("camera.unavailable", reason=camera_reason()))

    # ── action ─────────────────────────────────────────────────────────
    def _grab(self) -> None:
        self.status.setText(t("camera.grabbing"))
        self.btn_grab.setEnabled(False)
        from PyQt6.QtCore import QCoreApplication

        QCoreApplication.processEvents()
        try:
            frame = grab_frame()
        except Exception as exc:  # noqa: BLE001 - a refusal is the answer
            self.status.setText(t("camera.failed", reason=f"{type(exc).__name__}: {exc}"))
            self.btn_grab.setEnabled(True)
            return
        self._frame = frame
        if not self._show_frame(frame):
            self.btn_grab.setEnabled(True)
            return
        self.captured.emit({**frame.to_dict()})

    def _show_frame(self, frame: Any) -> bool:
        """Draw the frame and report it. False means it was not an image.

        Split out of `_grab` so the screenshot script draws a frame through the
        same code the button uses. A demo path that drew its own picture would
        photograph something no user can reach.
        """
        image = QImage()
        image.loadFromData(frame.data)
        return self._show_image(image, frame)

    def _show_image(self, image: "QImage", frame: Any) -> bool:
        """Draw an already-decoded image and report the frame it came from.

        Split again so the screenshot script can hand in a live QImage: encoding
        a JPEG in CI killed the process inside Qt's encoder, and there is no
        reason to encode a picture that is about to be drawn.
        """
        if image.isNull():
            self.status.setText(t("camera.failed", reason="the frame could not be decoded"))
            return False
        self._image = image
        self._fit_preview()
        self.btn_grab.setEnabled(True)
        self.btn_ask.setEnabled(True)
        self.status.setText(
            t(
                "camera.captured",
                width=frame.width,
                height=frame.height,
                kb=max(1, frame.size // 1024),
                backend=frame.backend,
            )
        )
        return True

    def _fit_preview(self) -> None:
        """Scale the photo to the label, keeping its aspect ratio."""
        if self._image is None:
            return
        box = self.preview.size()
        width = max(box.width(), 1)
        height = max(box.height(), 1)
        self.preview.setPixmap(
            QPixmap.fromImage(self._image).scaled(
                width,
                height,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt naming
        super().resizeEvent(event)
        self._fit_preview()

    def _ask(self) -> None:
        if self._frame is None:
            return
        from .worker import BackgroundTask

        self.btn_ask.setEnabled(False)
        self.answer.setText(t("camera.thinking"))
        self._task = BackgroundTask(
            ask_about, self._llm, self.question.text().strip(), self._frame
        )
        self._task.done.connect(self._on_answer)
        self._task.failed.connect(self._on_failed)
        self._task.finished.connect(lambda: self.btn_ask.setEnabled(True))
        self._task.start()

    def _on_answer(self, result: Any) -> None:
        if isinstance(result, dict) and result.get("ok"):
            self.answer.setText(result.get("answer", ""))
            return
        error = result.get("error", "") if isinstance(result, dict) else str(result)
        self.answer.setText(t("camera.failed", reason=error))

    def _on_failed(self, message: str) -> None:
        self.answer.setText(t("camera.failed", reason=message))


# ── the module-level hooks the panel calls ────────────────────────────
# Wrapped so the widget can be imported without the camera module's permission
# store being touched at import time, and so the tests can replace one function
# instead of a whole module.
def camera_available() -> bool:
    from .. import camera

    return bool(camera.available()["camera"])


def camera_reason() -> str:
    from .. import camera

    return camera.unavailable_reason()


def grab_frame() -> Any:
    from .. import camera

    return camera.capture()


def ask_about(llm: Any, question: str, frame: Any) -> Any:
    from .. import camera

    return camera.describe(question, llm, frame=frame)


# ── plugins ──────────────────────────────────────────────────────────────
class PluginPanel(QWidget):
    """Every skill on this machine, and a switch for each one.

    The forge tab makes skills; nothing in the window could show, disable or
    delete one. That is a shape this project keeps producing — a working module
    behind no screen — and it is the shape this panel exists to close.

    A disabled row is not simply greyed out: the skill is not loaded at all, so
    the model never sees the name. The panel says that in the status line,
    because "off" in a list can mean a great many things.
    """

    changed = pyqtSignal(object)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._rows: Dict[str, Any] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.filter = QLineEdit()
        self.filter.setObjectName("input")
        self.filter.setPlaceholderText(t("plugins.filter.placeholder"))
        self.filter.textChanged.connect(self._apply_filter)
        self.btn_refresh = QPushButton(t("plugins.refresh"))
        self.btn_refresh.setObjectName("detailButton")
        self.btn_refresh.clicked.connect(self.refresh)
        row.addWidget(self.filter, 1)
        row.addWidget(self.btn_refresh)
        layout.addLayout(row)

        self.list = QListWidget()
        self.list.setObjectName("pluginList")
        layout.addWidget(self.list, 1)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.btn_toggle = QPushButton(t("plugins.toggle"))
        self.btn_toggle.setObjectName("primary")
        self.btn_toggle.clicked.connect(self._toggle)
        self.btn_remove = QPushButton(t("plugins.remove"))
        self.btn_remove.setObjectName("detailButton")
        self.btn_remove.clicked.connect(self._remove)
        buttons.addWidget(self.btn_toggle)
        buttons.addWidget(self.btn_remove)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.status = QLabel(t("plugins.status.empty"))
        self.status.setWordWrap(True)
        self.status.setStyleSheet(f"color:{theme.MUTED}; font-size:10px;")
        layout.addWidget(self.status)

        self.refresh()

    # ── data ───────────────────────────────────────────────────────────
    def refresh(self) -> None:
        rows = plugin_list()
        self._all = rows
        self.list.clear()
        self._rows.clear()
        for plugin in rows:
            mark = "●" if plugin["enabled"] else "○"
            kind = t("plugins.kind.builtin") if plugin["kind"] == "builtin" else t("plugins.kind.user")
            # The whole row goes through `t`: the test that forbids a literal in
            # a widget constructor is right, and a row assembled from translated
            # parts with an f-string is still a hard-coded widget text.
            item = QListWidgetItem(
                t(
                    "plugins.row",
                    mark=mark,
                    name=plugin["name"],
                    version=plugin["version"],
                    kind=kind,
                )
            )
            item.setToolTip(plugin["description"])
            item.setData(Qt.ItemDataRole.UserRole, plugin["name"])
            if not plugin["enabled"]:
                item.setForeground(QColor(theme.MUTED))
            self.list.addItem(item)
            self._rows[plugin["name"]] = plugin
        self._update_status()
        if self.list.count() and self.list.currentRow() < 0:
            self.list.setCurrentRow(0)

    def _apply_filter(self, text: str) -> None:
        needle = text.strip().lower()
        for index in range(self.list.count()):
            item = self.list.item(index)
            name = item.data(Qt.ItemDataRole.UserRole) or ""
            plugin = self._rows.get(name, {})
            haystack = f"{name} {plugin.get('description', '')}".lower()
            self.list.item(index).setHidden(bool(needle) and needle not in haystack)

    def _update_status(self) -> None:
        enabled = sum(1 for p in self._rows.values() if p["enabled"])
        total = len(self._rows)
        self.status.setText(
            t("plugins.status.count", enabled=enabled, total=total)
        )

    def _selected(self) -> Optional[str]:
        item = self.list.currentItem()
        if item is None:
            return None
        return item.data(Qt.ItemDataRole.UserRole)

    # ── actions ────────────────────────────────────────────────────────
    def _toggle(self) -> None:
        name = self._selected()
        if not name:
            return
        plugin = self._rows.get(name)
        if not plugin:
            return
        result = set_plugin_enabled(name, not plugin["enabled"])
        if not result.get("ok"):
            self.status.setText(t("plugins.failed", reason=result.get("error", "")))
            return
        self.refresh()
        self.changed.emit({"action": "toggle", "name": name, "enabled": result["enabled"]})

    def _remove(self) -> None:
        name = self._selected()
        if not name:
            return
        result = remove_plugin(name)
        if not result.get("ok"):
            # A built-in refusal names the reason and the alternative. Showing
            # "failed" here would hide the only useful half of the answer.
            self.status.setText(t("plugins.failed", reason=result.get("error", "")))
            return
        self.refresh()
        self.changed.emit({"action": "remove", "name": name})


# ── the module-level hooks the panel calls ────────────────────────────
def plugin_list() -> List[Dict[str, Any]]:
    from .. import plugins

    return plugins.summary()["plugins"]


def set_plugin_enabled(name: str, enabled: bool) -> Dict[str, Any]:
    from .. import plugins

    return plugins.set_enabled(name, enabled)


def remove_plugin(name: str) -> Dict[str, Any]:
    from .. import plugins

    return plugins.remove(name)
