"""Ultron desktop shell.

Layout::

    ┌────────────────────────── header: ULTRON · status · heartbeat ─────────┐
    │ sidebar (240)            │  tabs: CONSOLE · FORGE · SELF-HEAL · REVERSE │
    │  status tiles            │  transcript / panels                          │
    │  skills list             │  input row                                    │
    └──────────────────────────┴──────────────────────────────────────────────┘

The GUI owns no logic: it builds the same objects as the CLI, runs agent
turns in a worker thread, and renders events. Closing the window stops the
LLM clients and the REA session cleanly.
"""

from __future__ import annotations

import sys
import traceback
from typing import Any, Dict, List, Optional

from PyQt6.QtCore import QEvent, QPoint, QTimer, Qt
from PyQt6.QtGui import QColor, QIcon, QPainter
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QScrollArea,
    QSplitter,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .. import __codename__, __version__
from . import i18n
from .hud import Counter, OrbReadout, SpectrumBar, StepTracker
from .i18n import t
from ..agent import Agent
from ..config import Settings
from ..llm import LLMClient
from ..memory import Memory
from ..paths import builtin_skills_dir, ensure_state_dirs, user_skills_dir
from ..selfheal.healer import Healer
from ..skills.forge import Forge
from ..plugins import PluginAwareRegistry
from ..voice import Microphone, SpeakStream, TextToSpeech, Transcriber, spectrum_levels
from . import theme, windowstate
from .titlebar import HT_CODES, TitleBar, hit_test
from .tray import TrayController
from .widgets import (
    ActivityTrace,
    AttentionBar,
    CameraPanel,
    DocumentPanel,
    ImagesPanel,
    PluginPanel,
    MalfunctionBanner,
    SettingsDialog,
    SkillList,
    StarterGrid,
    VoiceBar,
    StatTile,
    Transcript,
    WelcomePanel,
)
from .worker import BackgroundTask, TurnWorker


#: How often the window asks the watcher what it has noticed. Long enough
#: that a psutil snapshot is nothing, short enough that a disk filling
#: up is noticed while the tab is still open.
ATTENTION_POLL_MS = 60_000


class Heartbeat(QWidget):
    """A small pulsing dot — proves the process is alive, not hung."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setFixedSize(12, 12)
        self._phase = 0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(900)

    def _tick(self) -> None:
        self._phase = (self._phase + 1) % 2
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        colour = QColor(theme.GREEN if self._phase else theme.CYAN)
        colour.setAlpha(255 if self._phase else 110)
        painter.setBrush(colour)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(1, 1, 10, 10)


# Built through `t()` when used, not at import time: the language can change
# while the program runs, and a dict captured at import would freeze the first
# one — which is how the English window ended up Polish.
GROUP_LABEL_KEYS = {
    "device": "consent.group.device",
    "files": "consent.group.files",
    "network": "consent.group.network",
    "apps": "consent.group.apps",
    "vision": "consent.group.vision",
    "automation": "consent.group.automation",
}

RISK_LABEL_KEYS = {"low": "risk.low", "medium": "risk.medium", "high": "risk.high"}


class PermissionSetup(QDialog):
    """The single consent screen. Shown once, on first run, and never again.

    Everything Ultron can ever touch is listed here — grouped by area, with a
    plain-language reason and a risk label — so the user is never interrupted
    mid-task to approve one capability at a time. Low-risk items start checked;
    destructive ones start off and take a deliberate click.
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        from .. import permissions as perms

        self.setWindowTitle("Ultron — uprawnienia")
        self.setMinimumWidth(660)
        self._boxes: dict[str, QCheckBox] = {}

        # The screen decides how tall this can be, not the number of permissions.
        # Without a cap the dialog grew past the bottom of a 900-pixel laptop
        # display, the t("consent.accept") button went with it, and there was no
        # way to scroll: the first screen a new user sees was a dead end. The
        # list scrolls; the buttons stay where a hand can reach them.
        screen = QApplication.primaryScreen()
        available = screen.availableGeometry() if screen is not None else None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll, 1)

        body = QWidget()
        scroll.setWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(26, 22, 26, 16)
        layout.setSpacing(10)

        title = QLabel(t("consent.title"))
        title.setObjectName("h1")
        layout.addWidget(title)
        intro = QLabel(
            t("consent.remembered") + " " + t("consent.intro")
        )
        intro.setWordWrap(True)
        intro.setObjectName("muted")
        layout.addWidget(intro)

        groups: dict[str, list] = {}
        for permission in perms.CATALOG:
            groups.setdefault(permission.group, []).append(permission)
        for group, items in groups.items():
            header = QLabel(t(GROUP_LABEL_KEYS.get(group, group)))
            header.setObjectName("section")
            layout.addWidget(header)
            for permission in items:
                # The catalog carries both languages (`title_pl`/`title_en`).
                # The screen always showed the Polish pair, so an English user
                # consented to permissions described in a language they may not
                # read. Pick by the window's language, not by the field name.
                polish = i18n.current_language() == "pl"
                title = permission.title_pl if polish else permission.title_en
                why = permission.why_pl if polish else permission.why_en
                box = QCheckBox(t("consent.permission",
                                  title=title,
                                  risk=t(RISK_LABEL_KEYS[permission.risk])))
                box.setChecked(permission.id in perms.PRESELECTED)
                box.setToolTip(why)
                detail = QLabel(why)
                detail.setWordWrap(True)
                detail.setObjectName("muted")
                detail.setContentsMargins(24, 0, 0, 6)
                layout.addWidget(box)
                layout.addWidget(detail)
                self._boxes[permission.id] = box
        layout.addStretch(1)

        # Outside the scroll area on purpose: a button that scrolls away is the
        # same dead end as one below the screen edge.
        footer = QWidget()
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(26, 8, 26, 14)
        choose_all = QPushButton(t("consent.select_all"))
        choose_all.clicked.connect(lambda: [b.setChecked(True) for b in self._boxes.values()])
        footer_layout.addWidget(choose_all)
        footer_layout.addStretch(1)
        accept = QPushButton(t("consent.accept"))
        accept.setObjectName("primary")
        accept.setDefault(True)
        accept.clicked.connect(self.accept)
        footer_layout.addWidget(accept)
        outer.addWidget(footer, 0)

        if available is not None:
            # Never taller than the desktop, and never so wide that it hangs off
            # a narrow screen. Both are measured from the real display.
            self.resize(min(720, available.width() - 80), min(760, available.height() - 90))
            self.setMaximumHeight(available.height() - 40)

    def chosen(self) -> list[str]:
        return [pid for pid, box in self._boxes.items() if box.isChecked()]


def show_permission_setup() -> None:
    from .. import permissions as perms

    dialog = PermissionSetup()
    if dialog.exec() == QDialog.DialogCode.Accepted:
        perms.store().apply(dialog.chosen())
    else:
        # Closing the window is a decision too: honour it instead of nagging.
        perms.store().apply([])


class UltronWindow(QMainWindow):
    def __init__(self, settings: Optional[Settings] = None):
        super().__init__()
        ensure_state_dirs()
        self.settings = settings or Settings.load()
        self.llm = LLMClient(self.settings)
        self.memory = Memory()
        # Voice is opt-in at the widget level (`VoiceBar`), but the objects are
        # built here so the window can say *why* it cannot listen instead of
        # showing a dead button: every one of these answers `available()`.
        self.microphone = Microphone()
        self.transcriber = Transcriber()
        self.tts = TextToSpeech()
        self.speaker = SpeakStream(language=getattr(self.settings, "voice_language", "pl-PL"))
        self._recording = False
        # Built-ins first, then the user's own — the same order the CLI uses.
        # This line used to pass only `user_skills_dir()`, so a fresh install
        # showed "0 skills" and an empty list while the program shipped sixteen.
        # A window that says you have nothing when you have sixteen things is
        # not a cosmetic bug.
        self.registry = PluginAwareRegistry([builtin_skills_dir(), user_skills_dir()])
        self.registry.discover()
        self.forge = Forge(self.llm, memory=self.memory, registry=self.registry)
        self.healer = Healer(self.llm, memory=self.memory, settings=self.settings)
        # MCP was reachable from the CLI and from the API but not from the
        # window: the agent only advertises MCP tools when it is handed a
        # manager, and this line handed it none. A server configured with
        # `ultron mcp add` therefore worked in a terminal and silently did not
        # exist in the GUI — the worst kind of difference between two front ends
        # to the same program.
        from ..mcp.manager import MCPManager

        self.mcp = MCPManager()
        self.agent = Agent(
            self.settings, self.llm, self.registry, self.memory, self.forge, self.healer
        )
        self.agent.mcp = self.mcp

        # One timer for the whole window, started and stopped as speech begins
        # and ends. It is created here, not per reply, because a QTimer with a
        # parent is never collected until the parent is.
        self._voice_timer = QTimer(self)
        self._voice_timer.setInterval(300)
        self._voice_timer.timeout.connect(self._watch_speaking)

        # Watches the microphone while a clip is being recorded: `record()`
        # returns when the speaker stops, which is far too late for a bar to move.
        self._meter_timer = QTimer(self)
        self._meter_timer.setInterval(60)
        self._meter_timer.timeout.connect(self._feed_meter)

        # The tools are NOT refreshed here. That starts every enabled server,
        # each with a 180-second start timeout, on the thread building the window
        # — a configured server that never answers made the GUI take three
        # minutes to appear, with no window to say why. `_start_mcp` runs it
        # after the window is up, off the GUI thread, and the agent picks the
        # tools up when it builds its next request.
        self._mcp_ready = False
        self.history: List[Dict[str, str]] = []
        # One tracker for the session: the step cards in the transcript and the
        # header counter read from it, so they cannot disagree.
        self.steps = StepTracker()
        self._workers: List[Any] = []
        self._update_info: Optional[Dict[str, Any]] = None
        #: Set only by the tray's "Wyjdź" and Ctrl+Q: closing the window
        #: otherwise hides it to the tray instead of ending the process.
        self._really_quit = False
        self.tray = None

        self.setWindowTitle(f"ULTRON · {__codename__}")
        self.setWindowIcon(QIcon(str(_icon_path())))
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        self.resize(1180, 760)
        self._build_ui()
        self._refresh_skills()
        self._refresh_stats()
        self._refresh_readiness()

        #: Rules the user dismissed, so the bar does not re-ask about the same
        #: thing every tick. The watcher's own cooldown is the second line of
        #: defence; this is the first, because a bar that pops back is worse
        #: than one that never appeared.
        self._dismissed_rules: set[str] = set()
        self._attention_timer = QTimer(self)
        self._attention_timer.timeout.connect(self._poll_attention)
        self._attention_timer.start(ATTENTION_POLL_MS)

        self._restore_window_state()
        self._install_shortcuts()
        self._build_tray()

    # ── what it notices on its own ──────────────────────────────────────
    def _poll_attention(self) -> None:
        """Ask the watcher, off the UI thread, and show at most one thing.

        Running this on the GUI thread would freeze the window for the length
        of a psutil snapshot every few seconds. A background task costs a
        thread and keeps the window responsive, which is the whole point of the
        window.
        """
        if getattr(self, "_attention_busy", False):
            return  # a slow snapshot must not queue up behind itself
        self._attention_busy = True

        def work() -> list:
            from .. import system, watcher as watcher_module

            state = watcher_module.state_from_snapshot(system.snapshot())
            return watcher_module.Watcher().observe(state)

        task = BackgroundTask(work)
        self._workers.append(task)

        def done(observations: Any) -> None:
            self._attention_busy = False
            try:
                heard = [o for o in (observations or []) if o.rule not in self._dismissed_rules]
            except Exception:
                return
            if heard:
                # Urgent first: one slot, so the loudest thing gets it.
                heard.sort(key=lambda o: {"urgent": 0, "warning": 1}.get(o.severity, 2))
                self.attention_bar.show_observation(heard[0], on_run=self._run_suggested)

        def failed(message: str) -> None:
            self._attention_busy = False

        task.done.connect(done)
        if hasattr(task, "failed"):
            task.failed.connect(failed)
        task.start()

    def _pick_starter(self, command: str) -> None:
        """A starter chip fills the input and sends it, in one action."""
        self.tabs.setCurrentIndex(0)
        self.input.setText(command)
        self._send()

    def _dismiss_attention(self) -> None:
        rule = self.attention_bar.rule
        if rule:
            self._dismissed_rules.add(rule)
        self.attention_bar.clear()

    def _run_suggested(self, observation: Any) -> None:
        """Run the command the observation suggested, after making it a plan.

        The suggestion is a shell command in some rules and a skill call in
        others. Rather than guessing which, it is handed to the agent as a
        request — the agent has the planner, the permissions and the audit
        trail, and the bar does not become a second, less careful way to run
        things.
        """
        command = getattr(observation, "action", "") or ""
        if not command:
            return
        self.attention_bar.clear()
        self.tabs.setCurrentIndex(0)
        self.input.setText(t("console.want_to", command=command))
        self._send()

    # ── UI ──────────────────────────────────────────────────────────────
    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(18, 14, 18, 10)
        outer.setSpacing(10)

        self.titlebar = TitleBar(self)
        outer.addWidget(self.titlebar)
        outer.addLayout(self._build_header())

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self._build_sidebar())
        splitter.addWidget(self._build_main())
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([250, 900])
        outer.addWidget(splitter, 1)

        self.status = self.statusBar()
        self._update_status_bar()

    def _autonomy_name(self) -> str:
        """The autonomy level as a word, not a settings value.

        It is stored as "full"/"tiered"/"confirm"; showing that raw put English
        in a Polish window. The keys are listed literally rather than built with
        an f-string: the i18n test looks for keys in the source, and it cannot
        see a key that is assembled at runtime — the same way `orb.*` nearly
        shipped as an orphan.
        """
        names = {
            "full": "autonomy.full",
            "tiered": "autonomy.tiered",
            "confirm": "autonomy.confirm",
        }
        key = names.get(self.settings.autonomy, "autonomy.full")
        return t(key)

    def _build_header(self) -> QHBoxLayout:
        header = QHBoxLayout()
        header.setSpacing(10)
        # The wordmark lives in the title bar now; the HUD row starts with
        # what the build is, not with the name a third time.
        subtitle = QLabel(f"{__codename__} · v{__version__}")
        subtitle.setObjectName("subtitle")
        block = QVBoxLayout()
        block.setSpacing(0)
        block.addWidget(subtitle)
        header.addLayout(block)
        header.addStretch(1)
        self.mode_label = QLabel(t("app.autonomy", level=self._autonomy_name()))
        self.mode_label.setStyleSheet(f"color:{theme.AMBER}; font-size:10px; letter-spacing:2px;")
        header.addWidget(self.mode_label)

        # Only visible when a newer release exists; one click installs it.
        self.update_button = QPushButton(t("app.update_available"))
        self.update_button.setObjectName("updateButton")
        self.update_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.update_button.clicked.connect(self._on_update_clicked)
        self.update_button.hide()
        header.addWidget(self.update_button)

        # The state orb replaces the decorative heartbeat dot: it says *what*
        # the agent is doing and *how long* it has been doing it, and it is
        # driven by the same events the transcript shows. It carries its own
        # caption and clock, because a colour alone cannot say "running a tool
        # for 26 seconds" — and that is the fact a stuck turn needs to show.
        self.orb_readout = OrbReadout()
        self.orb = self.orb_readout.orb
        header.addWidget(self.orb_readout)

        # A live count of what happened this session. It changes the moment a
        # tool runs, which is feedback a static number cannot give.
        self.counter = Counter()
        header.addWidget(self.counter)
        # A reactor bar in the header: it moves only while the microphone is
        # hearing something, and it is zero otherwise. Brahma has one, and the
        # reason is honest — a still bar is evidence the microphone is silent.
        self.spectrum = SpectrumBar()
        header.addWidget(self.spectrum)

        # The language switch, in the header where it is impossible to miss.
        # Without a visible control, `ULTRON_LANG` would be a setting only the
        # author knows about, and the window would appear to have no language
        # support at all. Changing it rewrites the open window immediately.
        # Next to the language switch, because they answer the same question:
        # "make this window work the way I need it to".
        self.settings_button = QPushButton(t("settings.open"))
        self.settings_button.setObjectName("langButton")
        self.settings_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.settings_button.clicked.connect(self._open_settings)
        header.addWidget(self.settings_button)

        self.lang_button = QPushButton(i18n.current_language().upper())
        self.lang_button.setObjectName("langButton")
        self.lang_button.setToolTip(t("app.language_tooltip"))
        self.lang_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lang_button.clicked.connect(self._on_language_clicked)
        header.addWidget(self.lang_button)

        QTimer.singleShot(1200, self._check_updates)
        # Off the constructor: a server that hangs must cost a late tool list,
        # not a window that does not open.
        QTimer.singleShot(400, self._start_mcp)
        return header

    def _open_settings(self) -> None:
        """Open the settings screen, and take the result if it was saved.

        The dialog writes `.env` itself; what this does afterwards is make the
        running window agree with the file — a key typed here must work on the
        next message, not the next launch.
        """
        dialog = SettingsDialog(self.settings, self)
        dialog.exec()
        self._rebuild_client()
        self._apply_theme_mode()
        self._sync_tray()
        self._refresh_readiness()
        self.no_provider_banner.setVisible(not self.settings.available_providers())
        self.mode_label.setText(t("app.autonomy", level=self._autonomy_name()))
        self._update_status_bar()

    def _rebuild_client(self) -> None:
        """Recreate the model client after the settings changed."""
        try:
            fresh = Settings.load()
            for name in ("autonomy", "provider_order", "ollama_enabled"):
                setattr(self.settings, name, getattr(fresh, name))
            for field_name in Settings.ENV_KEYS:
                if hasattr(fresh, field_name):
                    setattr(self.settings, field_name, getattr(fresh, field_name))
            self.llm = LLMClient(self.settings)
            self.agent.llm = self.llm
        except Exception:
            pass

    def _on_language_clicked(self) -> None:
        """Flip the language and rebuild the window in place.

        Rebuilding, rather than patching every label by hand, is what makes
        this correct: a label added later is translated because it was built
        through `t()` on the way in, not because somebody remembered to add it
        to a refresh list.
        """
        nxt = "en" if i18n.current_language() == "pl" else "pl"
        i18n.set_language(nxt)
        self.retranslate()

    @staticmethod
    def _tab_keys() -> tuple:
        """The tab-title keys, in the same order the tabs are added."""
        return (
            "tab.console",
            "tab.forge",
            "tab.heal",
            "tab.docs",
            "tab.images",
            "tab.camera",
            "tab.plugins",
            "tab.reverse",
        )

    def retranslate(self) -> None:
        """Rebuild the window's text without losing the conversation.

        The transcript is the one piece of state a user would be angry to lose,
        so it is read out before the rebuild and written back after.
        """
        transcript = self.transcript.toPlainText() if hasattr(self.transcript, "toPlainText") else ""
        self.lang_button.setText(i18n.current_language().upper())
        self.mode_label.setText(t("app.autonomy", level=self._autonomy_name()))
        self.update_button.setText(t("app.update_available"))
        # In addTab order, all of them: a partial list re-titled the docs tab
        # "reverse" on a language switch while the real reverse tab kept its
        # old language. The pair is pinned in test_gui_i18n.
        for index, key in enumerate(self._tab_keys()):
            self.tabs.setTabText(index, t(key))
        if transcript:
            self.transcript.setPlainText(transcript)
        self._update_status_bar()

    # ── self-update ─────────────────────────────────────────────────────
    def _check_updates(self) -> None:
        """Runs off the UI thread; a slow GitHub never freezes the window."""
        import os

        from ..updater import UpdateChecker

        if os.environ.get("ULTRON_NO_UPDATE_CHECK") == "1":
            return
        self._checker = UpdateChecker(on_result=self._on_update_info)
        self._checker.start()

    def _on_update_info(self, info: Dict[str, Any]) -> None:
        self._update_info = info
        if info.get("error") or not info.get("available"):
            self.update_button.hide()
            return
        self.update_button.setText(t("app.update_button"))
        self.update_button.show()

    def _on_update_clicked(self) -> None:
        info = self._update_info or {}
        if not info.get("available"):
            return
        answer = QMessageBox.question(
            self,
            "Ultron",
            t("app.update_prompt", version=info.get("latest")),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.update_button.setText(t("app.updating"))
        self.update_button.setEnabled(False)

        from PyQt6.QtWidgets import QProgressDialog

        from .worker import ProgressBus

        progress_dialog = QProgressDialog(t("app.updating"), "", 0, 100, self)
        progress_dialog.setWindowTitle("Ultron")
        progress_dialog.setWindowModality(Qt.WindowModality.WindowModal)
        progress_dialog.setMinimumDuration(0)
        progress_dialog.setAutoClose(False)
        progress_dialog.setAutoReset(False)
        bus = ProgressBus(self)

        def on_progress(done: int, total: int) -> None:
            if total > 0:
                progress_dialog.setMaximum(100)
                progress_dialog.setValue(min(100, int(done * 100 / total)))
            else:
                progress_dialog.setMaximum(0)  # busy indicator, size unknown

        bus.progress.connect(on_progress)
        self._progress_bus = bus  # keep alive for the task's lifetime

        def job():
            from .. import updater

            return updater.run_update(restart=True, progress=bus.progress.emit)

        def done(result):
            progress_dialog.close()
            if not result.get("ok"):
                self.update_button.setText(t("app.update_failed"))
                self.update_button.setEnabled(True)
                QMessageBox.warning(self, "Ultron", str(result.get("error") or result)[:800])
                return
            # The swap helper restarts us; closing cleanly is all that is left.
            self.close()

        task = BackgroundTask(job)
        task.done.connect(done)

        def failed(message: str) -> None:
            progress_dialog.close()
            self.update_button.setText(t("app.update_failed"))
            self.update_button.setEnabled(True)
            QMessageBox.warning(self, "Ultron", message[:800])

        task.failed.connect(failed)
        self._workers.append(task)
        task.start()

    # ── window chrome, state, tray, shortcuts ───────────────────────────
    def nativeEvent(self, eventType, message):  # noqa: N802 (Qt naming)
        """Answer WM_NCHITTEST so a frameless window still resizes and snaps."""
        if sys.platform == "win32":
            try:
                import ctypes
                from ctypes import wintypes

                if bytes(eventType) == b"windows_generic_MSG":
                    msg = wintypes.MSG.from_address(int(message))
                    if msg.message == 0x0084:  # WM_NCHITTEST
                        x = ctypes.c_short(msg.lParam & 0xFFFF).value
                        y = ctypes.c_short((msg.lParam >> 16) & 0xFFFF).value
                        local = self.mapFromGlobal(QPoint(x, y))
                        part = hit_test(local.x(), local.y(), self.width(), self.height())
                        if part is not None:
                            return True, HT_CODES[part]
            except Exception:
                pass  # a curious message must never take the window down
        return super().nativeEvent(eventType, message)

    def changeEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self.titlebar.refresh()

    def allow_close(self) -> None:
        self._really_quit = True

    def _restore_window_state(self) -> None:
        """Where the window was — but only somewhere still visible."""
        try:
            from PyQt6.QtGui import QGuiApplication

            from ..paths import ultron_home

            saved = windowstate.load(ultron_home() / "window.json")
            if saved is None:
                return
            rect, maximized = saved
            screens = []
            for screen in QGuiApplication.screens():
                g = screen.geometry()
                screens.append((g.x(), g.y(), g.width(), g.height()))
            x, y, w, h = windowstate.clamp_rect(rect, screens)
            self.setGeometry(x, y, w, h)
            if maximized:
                self.setWindowState(Qt.WindowState.WindowMaximized)
        except Exception:
            pass  # a bad saved state falls back to the default geometry

    def _save_window_state(self) -> None:
        try:
            from ..paths import ultron_home

            geometry = self.normalGeometry() if self.isMaximized() else self.geometry()
            windowstate.save(
                ultron_home() / "window.json",
                (geometry.x(), geometry.y(), geometry.width(), geometry.height()),
                self.isMaximized(),
            )
        except Exception:
            pass  # a lost window position must never become a crash on exit

    def _install_shortcuts(self) -> None:
        """The keys a desktop app is expected to answer."""
        from PyQt6.QtGui import QKeySequence, QShortcut

        def bind(sequence, callback):
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.activated.connect(callback)
            return shortcut

        bind("Ctrl+1", lambda: self.tabs.setCurrentIndex(0))
        bind("Ctrl+2", lambda: self.tabs.setCurrentIndex(1))
        bind("Ctrl+3", lambda: self.tabs.setCurrentIndex(2))
        bind("Ctrl+4", lambda: self.tabs.setCurrentIndex(3))
        bind("Ctrl+5", lambda: self.tabs.setCurrentIndex(4))
        bind("Ctrl+6", lambda: self.tabs.setCurrentIndex(5))
        bind("Ctrl+7", lambda: self.tabs.setCurrentIndex(6))
        bind("Ctrl+L", self.focus_console_input)
        bind("F5", self.refresh_from_tray)
        bind("Ctrl+,", self.open_settings_from_tray)
        bind("Ctrl+Shift+U", self.check_updates_from_tray)
        bind("Ctrl+Q", self._quit_from_shortcut)

    def _quit_from_shortcut(self) -> None:
        self.allow_close()
        self.close()

    def _build_tray(self) -> None:
        from PyQt6.QtWidgets import QSystemTrayIcon

        if not self.settings.tray_enabled:
            return
        try:
            if not QSystemTrayIcon.isSystemTrayAvailable():
                return
        except Exception:
            return
        texts = {
            "show": t("tray.show"),
            "hide": t("tray.hide"),
            "new_chat": t("tray.new_chat"),
            "refresh": t("tray.refresh"),
            "settings": t("settings.open"),
            "updates": t("tray.updates"),
            "quit": t("tray.quit"),
        }
        self.tray = TrayController(self, QIcon(str(_icon_path())), texts)

    def focus_console_input(self) -> None:
        self.tabs.setCurrentIndex(0)
        self.input.setFocus()

    def refresh_from_tray(self) -> None:
        self._refresh_skills()
        self._refresh_stats()
        self._refresh_readiness()

    def open_settings_from_tray(self) -> None:
        if not self.isVisible():
            self.tray.show_window() if self.tray else self.show()
        self._open_settings()

    def check_updates_from_tray(self) -> None:
        self._check_updates()

    def _sync_tray(self) -> None:
        """Follow the tray checkbox without demanding a restart."""
        want = self.settings.tray_enabled
        have = self.tray is not None
        if want and not have:
            self._build_tray()
        elif not want and have:
            self.tray.shutdown()
            self.tray = None

    def _apply_theme_mode(self) -> None:
        """The theme choice takes effect on the whole app at once."""
        from PyQt6.QtWidgets import QApplication

        app = QApplication.instance()
        if app is not None:
            theme.switch(app, theme.resolve_mode(self.settings.theme_mode))

    def _build_sidebar(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 8, 0)
        layout.setSpacing(10)

        # Three numbers a person can act on. The old row was skills / patches /
        # memories, and on a fresh install two of them were zero — a dashboard
        # of nothing. "tools" is what it can do right now, "forged" is what you
        # taught it, "memories" is what it remembers about you. Patches moved to
        # the SELF-HEAL tab, where a patch count means something.
        tiles = QGridLayout()
        tiles.setSpacing(8)
        self.tile_tools = StatTile(t("side.tools"), "0")
        self.tile_skills = StatTile(t("side.forged"), "0", theme.GREEN)
        self.tile_memories = StatTile(t("side.memories"), "0", theme.AMBER)
        # One row of three, not two rows with a gap. The old layout put two
        # tiles on the first row and one stretched across the second, which in
        # a 250 px sidebar read as a broken table.
        tiles.addWidget(self.tile_tools, 0, 0)
        tiles.addWidget(self.tile_skills, 0, 1)
        tiles.addWidget(self.tile_memories, 0, 2)
        for column in range(3):
            tiles.setColumnStretch(column, 1)
        layout.addLayout(tiles)

        # Title and a live count on one line: "CO POTRAFI   35 z 35". The count
        # is the honest size of the list, and it moves when the filter does.
        head = QHBoxLayout()
        head.setSpacing(6)
        label = QLabel(t("side.capabilities"))
        label.setObjectName("section")
        head.addWidget(label)
        head.addStretch(1)
        self.skill_count = QLabel("")
        self.skill_count.setStyleSheet(f"color:{theme.MUTED}; font-size:9px;")
        head.addWidget(self.skill_count)
        layout.addLayout(head)

        self.skill_filter = QLineEdit()
        self.skill_filter.setObjectName("input")
        self.skill_filter.setPlaceholderText(t("side.filter"))
        self.skill_filter.setClearButtonEnabled(True)
        self.skill_filter.textChanged.connect(self._filter_skills)
        layout.addWidget(self.skill_filter)

        self.skill_list = SkillList()
        self.skill_list.itemDoubleClicked.connect(self._on_skill_activated)
        layout.addWidget(self.skill_list, 1)

        # The badges use single letters to fit a 220 px column, so the letters
        # are explained once, under the list, in the same place every time.
        legend = QLabel(t("side.legend"))
        legend.setStyleSheet(f"color:{theme.MUTED}; font-size:9px;")
        legend.setToolTip(t("side.badge.network_tip") + "\n"
                          + t("side.badge.process_tip") + "\n"
                          + t("side.badge.offline_tip"))
        layout.addWidget(legend)

        self.btn_refresh = QPushButton(t("side.refresh"))
        self.btn_refresh.clicked.connect(self._refresh_skills)
        layout.addWidget(self.btn_refresh)
        return panel

    def _build_main(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(8, 0, 0, 0)
        layout.setSpacing(10)

        self.malfunction = MalfunctionBanner()
        layout.addWidget(self.malfunction)

        # An app with no key answers nothing, and an empty chat box looks the
        # same whether it is waiting for you or incapable of replying. Say it on
        # the window at start, not after the first message fails.
        self.no_provider_banner = self._build_no_provider_banner()
        layout.addWidget(self.no_provider_banner)

        # What the watcher has noticed, where a person using the window can
        # actually see it. Before this, observations existed in the terminal
        # and in /api/attention/check, and the window showed a chat box.
        self.attention_bar = AttentionBar()
        self.attention_bar.dismiss.clicked.connect(self._dismiss_attention)
        layout.addWidget(self.attention_bar)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_console_tab(), t("tab.console"))
        self.tabs.addTab(self._build_forge_tab(), t("tab.forge"))
        self.tabs.addTab(self._build_heal_tab(), t("tab.heal"))
        self.tabs.addTab(self._build_docs_tab(), t("tab.docs"))
        self.tabs.addTab(self._build_images_tab(), t("tab.images"))
        self.tabs.addTab(self._build_camera_tab(), t("tab.camera"))
        self.tabs.addTab(self._build_plugins_tab(), t("tab.plugins"))
        self.tabs.addTab(self._build_rea_tab(), t("tab.reverse"))
        layout.addWidget(self.tabs, 1)
        return container

    def _build_camera_tab(self) -> QWidget:
        """One photo from the webcam and a question about it.

        The panel takes the provider because the tab is built after the client
        is, and importing it back would be a cycle.
        """
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        self.camera_panel = CameraPanel(self.llm)
        layout.addWidget(self.camera_panel, 1)
        return page

    def _build_plugins_tab(self) -> QWidget:
        """What is installed, and a switch for each. The forge makes them; this
        is the only place a person can see or stop one."""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        self.plugins_panel = PluginPanel()
        self.plugins_panel.changed.connect(self._on_plugin_changed)
        layout.addWidget(self.plugins_panel, 1)
        return page

    def _on_plugin_changed(self, data: dict) -> None:
        """Rebuild the tools the agent offers, and say it in the transcript.

        The agent holds the registry it was built with, so a switch that only
        updated this panel would leave the model with the old tool list.
        """
        try:
            self.registry.discover()
        except Exception:
            pass
        if data.get("action") == "remove":
            line = t("plugins.removed", name=data.get("name", ""))
        else:
            state = t("plugins.state.on") if data.get("enabled") else t("plugins.state.off")
            line = t("plugins.changed", name=data.get("name", ""), state=state)
        try:
            self.transcript.add_system(line)
        except Exception:
            pass
        try:
            self._refresh_skills()
        except Exception:
            pass

    def _build_console_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        # The welcome panel sits above the transcript and disappears on the
        # first message. An empty window is the worst possible first
        # impression of a program that can do sixteen things.
        self.welcome = WelcomePanel()
        layout.addWidget(self.welcome)

        # Six commands a person types first, as buttons. Content instead of
        # emptiness: this is what fills the space the panel does not use.
        self.starters = StarterGrid(self._pick_starter)
        layout.addWidget(self.starters)

        # The transcript and the event trace are both empty until something
        # happens. Showing two bordered black rectangles under the welcome panel
        # was the difference between "a program waiting for you" and "a program
        # that failed to draw itself". They appear with the first message.
        self.transcript = Transcript()
        self.trace = ActivityTrace()
        self.transcript.hide()
        self.trace.hide()
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.transcript)
        split.addWidget(self.trace)
        split.setSizes([480, 140])
        # The splitter has to be *added*. Without this line the transcript and
        # the trace were created, parented to nothing, and destroyed the moment
        # the function returned — so a conversation never appeared at all, and
        # `window.transcript.show()` raised "wrapped C/C++ object has been
        # deleted". Found by a screenshot job that tried to show a transcript.
        layout.addWidget(split, 1)

        row = QHBoxLayout()
        self.input = QLineEdit()
        self.input.setObjectName("input")
        # Five controls live in this row; without a floor the input is the one
        # that shrinks, and it is the one people type into.
        self.input.setMinimumWidth(260)
        self.input.setPlaceholderText(
            t("console.placeholder")
        )
        self.input.returnPressed.connect(self._send)
        # Every step card can show its full result, all at once. Brahma calls
        # this `[Inspect]`; the reason is the same — the card has room for ninety
        # characters of an answer, and the answer is often longer.
        self.btn_details = QPushButton(t("console.details"))
        # Not `langButton`: that rule carries `min-width: 0`, and a QSS min-width
        # overrides `setMinimumWidth`, which is why "wynik" kept rendering as
        # "wyni…" after the widget's own minimum was raised twice.
        self.btn_details.setObjectName("detailButton")
        self.btn_details.setCheckable(True)
        self.btn_details.setToolTip(t("console.details.tip"))
        # A QPushButton's text is clipped rather than wrapped, so a squeezed
        # layout turns "wynik" into "wyni…". Two controls in this row were
        # already handled by `#langButton`'s `min-width: 0`; these need a floor.
        self.btn_details.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.btn_details.toggled.connect(self._toggle_details)

        self.btn_send = QPushButton(t("console.send"))
        self.btn_send.setObjectName("primary")
        self.btn_send.clicked.connect(self._send)

        self.voice = VoiceBar(speak_available=self.tts.available())
        self.voice.record_clicked.connect(self._toggle_recording)
        self.voice.speak_toggled.connect(self._set_speak_mode)
        if not self.microphone.available():
            self.voice.btn_mic.setToolTip(
                t("voice.error.no_mic", reason=self.microphone.unavailable_reason())
            )

        row.addWidget(self.input, 1)
        row.addWidget(self.btn_details)
        row.addWidget(self.voice)
        row.addWidget(self.btn_send)
        layout.addLayout(row)

        # The transcript starts empty on purpose: the welcome panel says what
        # used to go here, in a form a person can read, and it is the thing
        # this branch exists to fix.
        return page

    def _build_forge_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        title = QLabel(t("forge.title"))
        title.setObjectName("section")
        layout.addWidget(title)

        self.forge_goal = QLineEdit()
        self.forge_goal.setObjectName("input")
        self.forge_goal.setPlaceholderText(
            t("forge.goal.placeholder")
        )
        self.forge_context = QLineEdit()
        self.forge_context.setObjectName("input")
        self.forge_context.setPlaceholderText(
            t("forge.context.placeholder")
        )
        self.btn_forge = QPushButton(t("forge.button"))
        self.btn_forge.setObjectName("primary")
        self.btn_forge.clicked.connect(self._run_forge)
        self.forge_output = QTextEdit()
        self.forge_output.setObjectName("transcript")
        self.forge_output.setReadOnly(True)
        # An empty read-only box looks like a control that failed to load. Say
        # what will appear here, in the same place the result will appear.
        self.forge_output.setPlaceholderText(
            t("forge.empty")
        )

        layout.addWidget(self.forge_goal)
        layout.addWidget(self.forge_context)
        layout.addWidget(self.btn_forge)
        layout.addWidget(self.forge_output, 1)
        return page

    def _build_heal_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        title = QLabel(t("heal.title"))
        title.setObjectName("section")
        layout.addWidget(title)

        self.heal_input = QTextEdit()
        self.heal_input.setObjectName("transcript")
        self.heal_input.setPlaceholderText("Traceback (most recent call last):\n  File \"...\", line ..., in ...\n...")
        self.heal_input.setStyleSheet(f"font-family:{theme.MONO}; font-size:11px;")
        self.heal_input.setMaximumHeight(220)

        row = QHBoxLayout()
        self.btn_heal = QPushButton(t("heal.button"))
        self.btn_heal.setObjectName("primary")
        self.btn_heal.clicked.connect(self._run_heal)
        self.btn_heal_dry = QPushButton(t("heal.propose_only"))
        self.btn_heal_dry.clicked.connect(lambda: self._run_heal(dry_run=True))
        row.addWidget(self.btn_heal)
        row.addWidget(self.btn_heal_dry)
        row.addStretch(1)

        self.heal_output = QTextEdit()
        self.heal_output.setObjectName("transcript")
        self.heal_output.setReadOnly(True)
        self.heal_output.setPlaceholderText(
            t("heal.empty")
        )

        layout.addWidget(self.heal_input)
        layout.addLayout(row)
        layout.addWidget(self.heal_output, 1)
        return page

    def _build_docs_tab(self) -> QWidget:
        """Write a .docx/.xlsx/.pptx/.pdf without a model in the loop.

        The agent already had `ultron_document`; reaching it meant asking a model
        to call it, which needs a key, a network and a well-phrased sentence. A
        person who wants a one-page PDF needs none of those.
        """
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        self.docs = DocumentPanel()
        self.docs.made.connect(self._on_document_made)
        layout.addWidget(self.docs, 1)
        return page

    def _build_images_tab(self) -> QWidget:
        """What was drawn, and the prompt for the next one.

        The draw command wrote real files into a folder nobody opened twice;
        this is that folder, on screen.
        """
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        self.images_panel = ImagesPanel()
        self.images_panel.made.connect(self._on_image_made)
        layout.addWidget(self.images_panel, 1)
        return page

    def _on_image_made(self, data: dict) -> None:
        """Record it where the rest of the window looks, so it is not a ghost."""
        try:
            self.memory.record_event("image", data.get("path", ""))
        except Exception:
            pass
        self._refresh_stats()

    def _on_document_made(self, data: dict) -> None:
        """Record it where the rest of the window looks, so it is not a ghost."""
        try:
            self.memory.record_event("document", data.get("path", ""))
        except Exception:
            pass
        self._refresh_stats()

    def _build_rea_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        title = QLabel(t("rea.title"))
        title.setObjectName("section")
        layout.addWidget(title)

        self.rea_target = QLineEdit()
        self.rea_target.setObjectName("input")
        self.rea_target.setPlaceholderText(
            t("read.target.placeholder")
        )
        self.rea_question = QLineEdit()
        self.rea_question.setObjectName("input")
        self.rea_question.setPlaceholderText(
            t("rea.placeholder")
        )
        self.btn_rea = QPushButton(t("rea.button"))
        self.btn_rea.setObjectName("primary")
        self.btn_rea.clicked.connect(self._run_rea)
        self.rea_output = QTextEdit()
        self.rea_output.setObjectName("transcript")
        self.rea_output.setReadOnly(True)
        self.rea_output.setStyleSheet(f"font-family:{theme.MONO}; font-size:11px;")
        self.rea_output.setPlaceholderText(
            t("rea.empty")
        )

        layout.addWidget(self.rea_target)
        layout.addWidget(self.rea_question)
        layout.addWidget(self.btn_rea)
        layout.addWidget(self.rea_output, 1)
        return page

    # ── actions ─────────────────────────────────────────────────────────
    def _start_mcp(self) -> None:
        """Bring MCP tools up after the window is visible.

        The screenshot job and a person double-clicking the app both need the
        window now; a server that takes two minutes to answer can be late.
        `BackgroundTask` runs it off the GUI thread, and the result only needs to
        reach `agent.mcp`, which the agent reads when it builds a request.
        """
        if self.mcp is None:
            return
        self._mcp_task = BackgroundTask(self.mcp.refresh_tools)
        self._mcp_task.done.connect(self._on_mcp_ready)
        self._mcp_task.failed.connect(self._on_mcp_failed)
        self._workers.append(self._mcp_task)
        self._mcp_task.start()

    def _on_mcp_ready(self, tools: Any) -> None:
        self._mcp_ready = True
        count = len(tools or [])
        if count:
            # The sidebar's tool count is what the welcome panel quotes, so a
            # server that came up after the window opened is not a ghost.
            self._refresh_stats()

    def _on_mcp_failed(self, message: str) -> None:
        self._mcp_ready = False
        self._last_mcp_error = message

    def _toggle_details(self, on: bool) -> None:
        self.transcript.set_details_visible(on)
        self.btn_details.setText(t("console.hide_details") if on else t("console.details"))

    def _send(self) -> None:
        text = self.input.text().strip()
        if not text or self._busy():
            return
        self.input.clear()
        if getattr(self, "welcome", None) is not None:
            self.welcome.hide()
            self.starters.hide()
            self.transcript.show()
            self.trace.show()
        self.transcript.add_user(text)
        self._set_busy(True)

        worker = TurnWorker(self.agent, text, self.history)
        worker.event.connect(self._on_event)
        worker.finished_turn.connect(lambda turn: self._on_turn(turn, text))
        worker.failed.connect(self._on_failure)
        worker.finished.connect(lambda: self._set_busy(False))
        self._workers.append(worker)
        worker.start()

    # ── voice ──────────────────────────────────────────────────────────
    def _toggle_recording(self) -> None:
        """One button, two meanings: start talking, or stop early.

        Recording happens on a worker because `record()` blocks until the
        speaker pauses; doing it on the GUI thread would freeze the orb, the
        clock and the stop button — the three things a person watches while
        waiting for the microphone.
        """
        if self._recording:
            self._recording = False
            self.voice.set_state("thinking")
            return
        if not self.microphone.available():
            self.voice.set_state("idle", t("voice.error.no_mic", reason=self.microphone.unavailable_reason()))
            return
        self._recording = True
        self.microphone.clear_latest()
        self.voice.set_state("recording")
        self.spectrum.set_levels([0.0] * SpectrumBar.BARS, colour=theme.GREEN)
        self._meter_timer.start()
        self._recorder = BackgroundTask(
            self.microphone.record, max_seconds=15.0, should_stop=lambda: not self._recording
        )
        self._recorder.done.connect(self._on_recorded)
        self._recorder.failed.connect(self._on_voice_failed)
        self._workers.append(self._recorder)
        self._recorder.start()

    def _feed_meter(self) -> None:
        """Draw what the microphone is hearing right now."""
        block = self.microphone.latest_pcm()
        if not block:
            return
        self.spectrum.set_levels(spectrum_levels(block), colour=theme.GREEN)

    def _on_recorded(self, result: Any) -> None:
        ok, payload = result
        self._recording = False
        self._meter_timer.stop()
        self.spectrum.reset()
        if not ok:
            # `payload` is already a sentence written for a person; showing it
            # in the tooltip and the state line is the whole error handling.
            self.voice.set_state("idle", str(payload))
            self.voice.btn_mic.setText(t("voice.mic.idle"))
            return
        if not self.transcriber.available():
            self.voice.set_state("idle", t("voice.error.no_stt", reason=self.transcriber.unavailable_reason()))
            return
        self.voice.set_state("thinking")
        self._transcribe = BackgroundTask(self.transcriber.transcribe_bytes, payload)
        self._transcribe.done.connect(self._on_transcribed)
        self._transcribe.failed.connect(self._on_voice_failed)
        self._workers.append(self._transcribe)
        self._transcribe.start()

    def _on_transcribed(self, result: Any) -> None:
        ok, text = result
        self.voice.set_state("idle")
        if not ok:
            self.voice.set_state("idle", str(text))
            return
        text = (text or "").strip()
        if not text:
            self.voice.set_state("idle", t("voice.error.no_stt", reason="empty transcript"))
            return
        # Into the input, not straight to the model: speech recognition
        # mishears names, and sending a wrong prompt confidently is worse than
        # letting the person fix one word first.
        self.input.setText(text)
        self.input.setFocus()
        self.input.selectAll()
        # The tooltip keeps what was heard after the input is cleared, so a
        # misheard word can still be read back a second later.
        self.voice.set_state("idle", t("voice.heard", text=text))

    def _on_voice_failed(self, message: str) -> None:
        self._recording = False
        self.voice.set_state("idle", message)

    def _set_speak_mode(self, on: bool) -> None:
        if not on and self.speaker is not None:
            self.speaker.stop()

    def _speak(self, text: str) -> None:
        if not self.voice.speaking() or not (text or "").strip():
            return
        self.voice.set_state("talking")
        self.speaker.start(text, on_chunk=None)
        # Watch the stream instead of blocking: `speaking` goes false on its own
        # when the last sentence is done or when the user stops it. The timer is
        # built once with the window — one per reply leaked a ticking QTimer per
        # reply, and twenty replies left twenty of them running.
        self._voice_timer.start()

    def _watch_speaking(self) -> None:
        if self.speaker.speaking:
            return
        self._voice_timer.stop()
        self.voice.set_state("idle")
        error = getattr(self.speaker, "last_error", "")
        if not error:
            return
        # It failed. Saying nothing while the toggle still reads "czytaj: tak"
        # is the failure this method exists to prevent: the next reply would
        # fail the same way and the person would hear silence twice and blame
        # the speakers. Turn it off, say why, leave text alone.
        self.voice.set_speaking(False)
        self.voice.set_speak_available(False, t("voice.speak.failed", reason=error))
        self.transcript.add_system(t("voice.speak.failed_line", reason=error))

    def _on_turn(self, turn: Any, user_text: str) -> None:
        self.orb.set_state("idle")
        self.transcript.add_ultron(turn.text)
        self._speak(turn.text)
        self.history.append({"role": "user", "content": user_text})
        self.history.append({"role": "assistant", "content": turn.text})
        self._refresh_skills()
        self._refresh_stats()

    def _run_forge(self) -> None:
        goal = self.forge_goal.text().strip()
        if not goal or self._busy():
            return
        self.forge_output.setPlainText("Forging… static analysis → sandbox execution → hot-load")
        self._set_busy(True)
        self.tabs.setCurrentIndex(1)

        task = BackgroundTask(self.forge.forge, goal, context=self.forge_context.text().strip())
        task.done.connect(self._on_forge_done)
        task.failed.connect(self._on_failure)
        task.finished.connect(lambda: self._set_busy(False))
        self._workers.append(task)
        task.start()

    def _on_forge_done(self, outcome: Any) -> None:
        lines = [outcome.message, ""]
        if outcome.crucible:
            lines.append(outcome.crucible.report.render())
            for case in outcome.crucible.test_results:
                status = "PASS" if case.get("passed") else "FAIL"
                lines.append(f"[{status}] {case.get('input')} → {str(case.get('output', case.get('error', '')))[:200]}")
        if outcome.directory:
            lines.append(f"\ninstalled at: {outcome.directory}")
        self.forge_output.setPlainText("\n".join(lines))
        self.transcript.add_system(f"forge: {outcome.message}")
        self._refresh_skills()
        self._refresh_stats()

    def _run_heal(self, dry_run: bool = False) -> None:
        tb = self.heal_input.toPlainText().strip()
        if not tb or self._busy():
            return
        self.heal_output.setPlainText("Diagnosing…")
        self.malfunction.begin("locating the failing frame and extracting scope…")
        self._set_busy(True)

        def job():
            return self.healer.heal(tb, verification=None if dry_run else self.healer.verify_with_tests, dry_run=dry_run)

        task = BackgroundTask(job)
        task.done.connect(self._on_heal_done)
        task.failed.connect(self._on_failure)
        task.finished.connect(lambda: self._set_busy(False))
        self._workers.append(task)
        task.start()

    def _on_heal_done(self, outcome: Any) -> None:
        data = outcome.to_dict()
        lines = [outcome.message, ""]
        if data.get("exception"):
            lines.append(f"exception: {data['exception']}")
        if data.get("target"):
            lines.append(f"target:    {data['target']}:{data.get('line')}")
        if outcome.diff:
            lines += ["", outcome.diff]
        if data.get("verification"):
            lines += ["", "verification:", data["verification"][-1500:]]
        self.heal_output.setPlainText("\n".join(lines))
        self.malfunction.finish(outcome.message)
        QTimer.singleShot(6000, self.malfunction.hide)
        self._refresh_stats()

    def _run_rea(self) -> None:
        target = self.rea_target.text().strip()
        question = self.rea_question.text().strip() or t("rea.placeholder")
        if not target or self._busy():
            return
        self.rea_output.setPlainText(t("rea.building"))
        self._set_busy(True)

        def job():
            from ..re.playbook import InvestigationBrief, build_investigation_prompt

            return build_investigation_prompt(InvestigationBrief(target=target, question=question))

        task = BackgroundTask(job)
        task.done.connect(lambda text: self.rea_output.setPlainText(text))
        task.failed.connect(self._on_failure)
        task.finished.connect(lambda: self._set_busy(False))
        self._workers.append(task)
        task.start()

    def _on_skill_activated(self, item) -> None:
        name = item.data(Qt.ItemDataRole.UserRole)
        if name:
            self.tabs.setCurrentIndex(0)
            self.input.setText(t("console.use_skill", name=name))
            self.input.setFocus()

    def _build_no_provider_banner(self) -> QFrame:
        """One visible line when there is no model to answer with.

        Every other part of this window is decoration without a provider: the
        tabs open, the input accepts text, and nothing comes back. The banner
        names the file to edit and the command that verifies it.
        """
        frame = QFrame()
        frame.setObjectName("card")
        frame.setStyleSheet(
            f"QFrame#card {{ background:{theme.PANEL}; border:1px solid {theme.AMBER}; border-radius:10px; }}"
        )
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(14, 10, 14, 10)
        title = QLabel(t("nomodel.title"))
        title.setStyleSheet(
            f"color:{theme.AMBER}; font-weight:700; font-size:12px; letter-spacing:1px;"
        )
        title.setWordWrap(True)
        detail = QLabel(
            t("nomodel.detail")
        )
        detail.setWordWrap(True)
        detail.setStyleSheet(f"color:{theme.TEXT}; font-size:11px;")
        layout.addWidget(title)
        layout.addWidget(detail)
        if self.settings.available_providers():
            frame.hide()
        return frame

    def _on_failure(self, message: str) -> None:
        self.orb.set_state("error")
        self.transcript.add_error(message)
        self._set_busy(False)

    def _on_skill_activated_noop(self) -> None:
        pass

    # ── state ───────────────────────────────────────────────────────────
    def _busy(self) -> bool:
        return any(w.isRunning() for w in self._workers if hasattr(w, "isRunning"))

    def _on_event(self, event: Dict[str, Any]) -> None:
        """One path for every agent event: the trace, the step cards, the orb.

        Routing all four through one method is what keeps them honest. Three
        separate connections would drift the first time somebody added a fifth
        consumer and forgot one of them.
        """
        self.trace.add_event(event)
        step = self.steps.handle(event)
        kind = str(event.get("kind") or "")

        if kind in ("tool", "tool_call"):
            # `tool_call` is what the tool-calling loop emits; this branch used
            # to test for `tool` alone, so a model-driven turn never turned the
            # orb amber and the event counter never counted. Caught by a
            # screenshot showing "0 zdarzeń" over a trace full of events.
            self.orb.set_state("acting")
            self.counter.bump()
            if step is not None:
                self.transcript.add_step(step)
        elif kind in ("tool_result", "tool_error"):
            self.orb.set_state("thinking")
            if step is not None:
                self.transcript.update_step(step)
        elif kind == "thinking":
            self.orb.set_state("thinking")
        elif kind in ("result", "text", "done"):
            self.orb.set_state("idle")

    def _set_busy(self, busy: bool) -> None:
        # The orb is the one indicator that must never lie about whether work is
        # happening: busy with no tool yet means thinking, not idle.
        if busy and self.orb.state() == "idle":
            self.orb.set_state("thinking")
        elif not busy:
            self.orb.set_state("idle")
        self.btn_send.setEnabled(not busy)
        self.btn_forge.setEnabled(not busy)
        self.btn_heal.setEnabled(not busy)
        self.btn_heal_dry.setEnabled(not busy)
        self.btn_rea.setEnabled(not busy)
        self.input.setEnabled(not busy)

    def _refresh_skills(self) -> None:
        self.registry.discover()
        # The welcome panel names the sizes of the two things this program is.
        # Passing the real numbers is the difference between a caption and a
        # claim: the source said "16 / 25" long after it was 35 / 74.
        if getattr(self, "welcome", None) is not None:
            self.welcome.set_counts(
                skills=len(self.registry.list()),
                tools=len(getattr(self.agent, "tools", []) or []),
            )
        # Usage comes from the same events table the audit trail reads, so the
        # sidebar cannot claim a skill was used when the log says otherwise.
        usage = self.memory.skill_usage()
        last = self.memory.last_used()
        self.skill_list.populate(self.registry.list(), usage=usage, last_used=last)
        self._filter_skills(self.skill_filter.text())

    def _filter_skills(self, text: str) -> None:
        """Apply the sidebar filter and keep the count honest.

        The count is `shown of total`, not `total`: a filter that leaves three
        rows under a header saying 35 is a header that stopped describing the
        list under it.
        """
        self.skill_list.set_filter(text)
        total = self.skill_list.total
        # An empty list shows its own "nothing here" row, which is not a skill;
        # counting it would report "1 z 35" for a search that found nothing.
        shown = self.skill_list.count() if total else 0
        self.skill_count.setText(t("side.count", shown=shown, total=total))

    def _refresh_readiness(self) -> None:
        """Tell the welcome panel what is switched on, in one line."""
        panel = getattr(self, "welcome", None)
        if panel is None:
            return
        providers = ", ".join(self.settings.available_providers())
        from .. import permissions as perms

        granted = perms.store().granted() if hasattr(perms.store(), "granted") else []
        panel.set_readiness(
            provider=providers,
            gui=True,
            can_online="network.read" in granted or not granted,
        )

    def _refresh_stats(self) -> None:
        """Counts that describe the program, not its history of failures.

        "skills" used to mean "every skill in the registry", which on a fresh
        install read 0 because the window never loaded the built-ins. Forgery
        is the interesting number there; the tools the agent exposes and the
        memories it holds are the other two.
        """
        stats = self.memory.stats()
        skills = self.registry.list()
        forged = sum(1 for s in skills if not getattr(s, "builtin", False))
        self.tile_tools.set_value(len(self.agent.tools))
        self.tile_skills.set_value(forged)
        # `forged` alone (0 on a fresh install) next to a list of sixteen read
        # as "the counter is broken". The tile has a tooltip that says both
        # numbers, so the count and the list can never disagree again.
        self.tile_skills.setToolTip(t("side.skills_tip", total=len(skills), forged=forged))
        self.tile_memories.set_value(stats["memories"] + stats["rules"] + stats["lessons"])

    def _update_status_bar(self) -> None:
        providers = (", ".join(self.settings.available_providers())
                     or t("foot.providers_none"))
        self.status.showMessage(
            f"{t('foot.providers', names=providers)}   ·   "
            f"{t('foot.home', path=user_skills_dir().parent)}   ·   "
            # The status bar used to print the raw setting ("autonomy: full"),
            # so the footer and the header disagreed about the same value.
            f"{t('foot.autonomy', level=self._autonomy_name().lower())}"
        )

    def closeEvent(self, event) -> None:  # noqa: N802
        # Closing the window hides it to the tray unless this is a real exit
        # ("Wyjdź", Ctrl+Q): a background agent that dies on ✕ is not one.
        if not self._really_quit and self.tray is not None and self.settings.close_to_tray:
            self.tray.hide_window()
            event.ignore()
            return
        self._save_window_state()
        if self.tray is not None:
            self.tray.shutdown()
        for worker in self._workers:
            try:
                if hasattr(worker, "isRunning") and worker.isRunning():
                    worker.wait(2000)
            except Exception:
                pass
        try:
            self.llm.close()
            self.memory.close()
        except Exception:
            pass
        super().closeEvent(event)


def _icon_path():
    from pathlib import Path

    base = Path(__file__).resolve().parent / "assets"
    # The .ico carries all sizes (16 → 256), so the tray and the title bar
    # never get a blurry upscale; the png is the fallback for odd platforms.
    ico = base / "ultron.ico"
    return ico if ico.is_file() else base / "ultron.png"


def run() -> int:
    import logging

    from ..config import Settings
    from ..logging_setup import configure_logging

    configure_logging()
    log = logging.getLogger(__name__)
    # Every line below is a breadcrumb in the log: "klikam i nic nie ma" has
    # been reported from a real machine, and a startup that narrates itself is
    # the only way to say which step swallowed the window.
    log.info(t("app.log.start"))
    # The palette goes on before the first widget exists — a stylesheet set
    # after the window paints is a white flash first and a theme second.
    settings = Settings.load()
    log.info(t("app.log.settings"))
    theme.set_palette(theme.resolve_mode(settings.theme_mode))
    app = QApplication(sys.argv)
    log.info(t("app.log.qt"))
    app.setApplicationName("Ultron")
    app.setDesktopFileName("ultron")          # matches the .desktop entry on Linux
    app.setWindowIcon(QIcon(str(_icon_path())))
    theme.apply(app)
    from .. import permissions as perms

    if not perms.store().asked:
        log.info(t("app.log.permissions_open"))
        show_permission_setup()
        log.info(t("app.log.permissions_done"))
    try:
        window = UltronWindow(settings)
    except Exception:
        log.error(t("app.log.window_failed"), exc_info=True)
        QMessageBox.critical(None, "Ultron", t("app.start_failed") + "\n\n" + traceback.format_exc()[-2000:])
        return 1
    log.info(t("app.log.window_built"))
    window.show()
    log.info(t("app.log.window_shown"))
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(run())
