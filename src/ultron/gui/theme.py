"""The Ultron look: two calm palettes, one accent, no noise.

The design brief is a working instrument panel with the manners of a
product: neutral backgrounds, high-contrast text, one muted accent colour,
thin borders and generous spacing. The old near-black-and-neon-cyan scheme
is gone — status colours are softened so they inform instead of shout.

Every colour has a semantic job:

    BG        canvas
    PANEL     elevated surfaces (cards, sidebar)
    PANEL_2   nested surfaces
    BORDER    hairlines
    CYAN      primary accent / user intent  (name kept; it is not cyan)
    GREEN     success / verified
    AMBER     in-progress / caution
    RED       failure / malfunction (also the "heartbeat" line)
    TEXT      primary text, MUTED secondary

Light and dark are two token sets with the same keys. `set_palette` rebinds
these module names, and every consumer reads them as ``theme.X`` at use time,
so switching themes restyles the whole app in place. `apply(app)` remains the
one way the palette reaches a QApplication — tests enforce that.
"""

from __future__ import annotations

from typing import Dict

# ── palettes ─────────────────────────────────────────────────────────────
DARK = {
    "BG": "#0f1114",
    "PANEL": "#16191e",
    "PANEL_2": "#1c2027",
    "BORDER": "#2b313a",
    "CARD_OK": "#16241f",
    "CARD_RUNNING": "#1b2230",
    "CARD_FAILED": "#2a1b1d",
    "CYAN": "#7aa5e8",
    "CYAN_DIM": "#3f5f96",
    "GREEN": "#69c48d",
    "AMBER": "#d4b06a",
    "RED": "#e07d76",
    "TEXT": "#e7e9ec",
    "MUTED": "#969da6",
    "MONO": "'JetBrains Mono', 'Cascadia Code', 'Fira Code', 'DejaVu Sans Mono', monospace",
}

LIGHT = {
    "BG": "#f5f6f8",
    "PANEL": "#ffffff",
    "PANEL_2": "#eceef2",
    "BORDER": "#d6dae0",
    "CARD_OK": "#e8f2ec",
    "CARD_RUNNING": "#e9eef6",
    "CARD_FAILED": "#f7e9e8",
    "CYAN": "#2f5fb8",
    "CYAN_DIM": "#4a76c8",
    "GREEN": "#2c7a4f",
    "AMBER": "#8a6416",
    "RED": "#b23b32",
    "TEXT": "#1d2229",
    "MUTED": "#5f6872",
    "MONO": "'JetBrains Mono', 'Cascadia Code', 'Fira Code', 'DejaVu Sans Mono', monospace",
}

MODES = ("dark", "light")

#: Which palette token colours each kind of activity trace line.
EVENT_TOKENS = {
    "intent": "CYAN",
    "tool_call": "AMBER",
    "tool_result": "GREEN",
    "tool": "AMBER",
    "forge": "GREEN",
    "heal": "GREEN",
    "skill_route": "CYAN",
    # Emitted by the planner and the verifier.
    "plan_suggested": "CYAN",
    "plan": "CYAN",
    "plan_result": "GREEN",
    "verified": "GREEN",
    "skill_failed": "RED",
    "llm_error": "RED",
    # Found by the test that scans the agent for note() calls: these were
    # rendering grey before, which is why a delegation looked like nothing
    # happening.
    "route": "CYAN",
    "route_fallthrough": "MUTED",
    "mcp_call": "AMBER",
    "delegate": "CYAN",
    "delegate_result": "GREEN",
    "rea_plan": "CYAN",
    "rea_started": "GREEN",
    "rea_failed": "RED",
}


def build_stylesheet(c: Dict[str, str]) -> str:
    """The application stylesheet for one palette. Every colour comes from `c`."""
    BG, PANEL, PANEL_2, BORDER = c["BG"], c["PANEL"], c["PANEL_2"], c["BORDER"]
    CARD_OK, CARD_RUNNING, CARD_FAILED = c["CARD_OK"], c["CARD_RUNNING"], c["CARD_FAILED"]
    CYAN, CYAN_DIM, GREEN, AMBER, RED = c["CYAN"], c["CYAN_DIM"], c["GREEN"], c["AMBER"], c["RED"]
    TEXT, MUTED = c["TEXT"], c["MUTED"]
    return f"""
* {{ font-family: 'Inter', 'Segoe UI', 'Ubuntu', 'Helvetica Neue', sans-serif; }}
QMainWindow, QWidget#root {{ background: {BG}; }}
/* Dialogs too. Without this the settings screen had the platform's grey
   window colour behind a dark body — a white/grey frame around a black card,
   which looks like a different program than the one behind it. */
QDialog {{ background: {BG}; }}
/* A QScrollArea paints its own viewport, so a dialog whose body scrolls stayed
   light while the dialog around it was dark. Painted explicitly, viewport
   included — this is what the settings screen looked like. */
QScrollArea, QScrollArea > QWidget > QWidget {{ background: {BG}; border: 0; }}

/* A combo box had no rule at all, so the autonomy selector in settings was the
   one white control in a dark window. Drop-down included: the popup is a
   separate widget and inherits nothing. */
QComboBox {{
    background: {PANEL};
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: 8px;
    padding: 6px 10px;
    font-size: 12px;
}}
QComboBox:focus, QComboBox:on {{ border-color: {CYAN_DIM}; }}
QComboBox::drop-down {{ border: 0; width: 22px; }}
QComboBox QAbstractItemView {{
    background: {PANEL};
    color: {TEXT};
    border: 1px solid {BORDER};
    selection-background-color: {PANEL_2};
    selection-color: {CYAN};
    outline: 0;
}}

/* Every scrollbar, not only the transcript's and the list's. The settings body
   scrolled with the platform's light bar down its right edge. */
QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 2px 0 2px 2px;
}}
QScrollBar::handle:vertical {{ background: {BORDER}; border-radius: 4px; min-height: 24px; }}
QScrollBar::handle:vertical:hover {{ background: {CYAN_DIM}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}
QLabel {{ color: {TEXT}; }}

QLabel#title {{ color: {CYAN}; font-size: 15px; font-weight: 700; letter-spacing: 3px; }}
QLabel#subtitle {{ color: {MUTED}; font-size: 11px; letter-spacing: 1px; }}
QLabel#section {{ color: {MUTED}; font-size: 10px; font-weight: 600; letter-spacing: 2px; }}

QFrame#card {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 10px;
}}

QListWidget {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 10px;
    color: {TEXT};
    padding: 6px;
    outline: 0;
}}
QListWidget::item {{ padding: 8px; border-radius: 6px; }}
/* A scrollbar drawn *over* the item was cutting the ends of every line in the
   skills list: the text ran under it. Reserved space, not a floating handle. */
QListWidget QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 2px 0 2px 2px;
}}
QListWidget QScrollBar::handle:vertical {{
    background: {BORDER};
    border-radius: 4px;
    min-height: 24px;
}}
QListWidget QScrollBar::handle:vertical:hover {{ background: {CYAN_DIM}; }}
QListWidget QScrollBar::add-line:vertical, QListWidget QScrollBar::sub-line:vertical {{ height: 0; }}
QListWidget QScrollBar::add-page:vertical, QListWidget QScrollBar::sub-page:vertical {{ background: none; }}
QListWidget::item:selected {{ background: {PANEL_2}; border: 1px solid {CYAN_DIM}; }}
QListWidget::item:hover {{ background: {PANEL_2}; }}

QListWidget#pluginList {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 12px;
    color: {TEXT};
    font-size: 12px;
    padding: 6px;
}}
QListWidget#pluginList::item {{
    padding: 6px 8px;
    border-bottom: 1px solid {BORDER};
}}
QListWidget#pluginList::item:selected {{
    background: {PANEL_2};
    color: {CYAN};
}}

QTextEdit#cameraAnswer {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 12px;
    color: {TEXT};
    font-size: 13px;
    padding: 8px;
}}
QLabel#cameraPreview {{
    background: {PANEL_2};
    border: 1px dashed {BORDER};
    border-radius: 12px;
    color: {MUTED};
}}

QTextEdit#transcript, QTextEdit#trace, QTextEdit#docBody {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 12px;
    color: {TEXT};
    font-size: 13px;
    padding: 8px;
}}
QTextEdit#transcript QScrollBar:vertical, QTextEdit#trace QScrollBar:vertical,
QTextEdit#docBody QScrollBar:vertical {{
    background: transparent; width: 8px; margin: 4px;
}}
QTextEdit#transcript QScrollBar::handle:vertical, QTextEdit#trace QScrollBar::handle:vertical,
QTextEdit#docBody QScrollBar::handle:vertical {{
    background: {BORDER}; border-radius: 4px; min-height: 24px;
}}

QLineEdit#input {{
    background: {PANEL_2};
    border: 1px solid {BORDER};
    border-radius: 12px;
    padding: 12px 14px;
    color: {TEXT};
    font-size: 14px;
    selection-background-color: {CYAN_DIM};
}}
QLineEdit#input:focus {{ border: 1px solid {CYAN_DIM}; }}

QPushButton {{
    background: {PANEL_2};
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: 8px;
    padding: 8px 14px;
    font-size: 12px;
}}
QPushButton:hover {{ border-color: {CYAN_DIM}; }}
QPushButton:pressed {{ background: {PANEL}; }}
QPushButton#primary {{ background: {CYAN_DIM}; color: {BG}; font-weight: 700; border: none; }}
QPushButton#primary:hover {{ background: {CYAN}; }}
QPushButton:disabled {{ color: {MUTED}; border-color: {BORDER}; }}

QTabWidget::pane {{ border: 1px solid {BORDER}; border-radius: 10px; top: -1px; }}
QTabBar::tab {{
    background: transparent; color: {MUTED}; padding: 8px 16px;
    border-bottom: 2px solid transparent; font-size: 11px; letter-spacing: 1px;
}}
QTabBar::tab:selected {{ color: {CYAN}; border-bottom: 2px solid {CYAN}; }}

QProgressBar {{
    background: {PANEL_2}; border: none; border-radius: 5px; height: 8px;
    text-align: center; color: transparent;
}}
QProgressBar::chunk {{ background: {CYAN}; border-radius: 5px; }}

QTableWidget {{
    background: {PANEL}; border: 1px solid {BORDER}; border-radius: 10px;
    color: {TEXT}; gridline-color: {BORDER}; font-size: 12px;
}}
QHeaderView::section {{
    background: {PANEL_2}; color: {MUTED}; border: none;
    padding: 6px; font-size: 10px; letter-spacing: 1px;
}}

QSplitter::handle {{ background: transparent; }}
QStatusBar {{ background: {PANEL}; color: {MUTED}; font-size: 11px; }}

#updateButton {{
    background: rgba(251, 191, 36, 0.12);
    color: #fbbf24;
    border: 1px solid rgba(251, 191, 36, 0.45);
    border-radius: 6px;
    padding: 5px 12px;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 1.5px;
}}
#updateButton:hover {{ background: rgba(251, 191, 36, 0.22); }}
/* The language switch. Deliberately quiet: it is a preference, not an action,
   and a loud control next to the update button would compete with it. Wide
   enough for "PL" and "EN" but never for a word, so it cannot be mistaken for
   a command. */
#langButton {{
    background: transparent;
    color: {MUTED};
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 3px 9px;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 1.5px;
    min-width: 0;
}}
#langButton:hover {{ color: {CYAN}; border-color: {CYAN_DIM}; }}

/* The microphone: quiet when idle, red and loud while recording. A control
   that looks the same in both states is one that gets left on. */
/* Checkboxes: there was no rule at all, so the label took the platform colour
   and the Settings → Permissions list rendered almost black on a dark panel —
   thirteen permissions you could tick but not read. */
QCheckBox {{
    color: {TEXT};
    font-size: 11px;
    spacing: 8px;
    padding: 2px 0;
}}
QCheckBox:disabled {{ color: {MUTED}; }}
QCheckBox::indicator {{
    width: 13px;
    height: 13px;
    border: 1px solid {BORDER};
    border-radius: 3px;
    background: {PANEL};
}}
QCheckBox::indicator:hover {{ border-color: {CYAN_DIM}; }}
QCheckBox::indicator:checked {{
    background: {GREEN};
    border-color: {GREEN};
}}

/* Its own rule, because the shared one sets min-width: 0 and Qt lets the
   stylesheet win over setMinimumWidth. */
#detailButton {{
    background: {PANEL};
    color: {MUTED};
    border: 1px solid {BORDER};
    border-radius: 8px;
    padding: 8px 12px;
    font-size: 11px;
    font-weight: 600;
    min-width: 66px;
}}
#detailButton:hover {{ border-color: {CYAN_DIM}; color: {CYAN}; }}
#detailButton:checked {{
    background: {CARD_RUNNING};
    color: {AMBER};
    border-color: {AMBER};
}}

#micButton, #speakButton {{
    background: {PANEL};
    color: {MUTED};
    border: 1px solid {BORDER};
    border-radius: 8px;
    padding: 8px 12px;
    font-size: 11px;
    font-weight: 600;
    min-width: 0;
}}
#micButton:hover, #speakButton:hover {{ border-color: {CYAN_DIM}; color: {CYAN}; }}
#micButton[state="recording"] {{
    background: {CARD_FAILED};
    color: {RED};
    border-color: {RED};
}}
#micButton[state="thinking"] {{
    background: {CARD_RUNNING};
    color: {AMBER};
    border-color: {AMBER};
}}
#micButton[state="talking"] {{
    background: {CARD_OK};
    color: {GREEN};
    border-color: {GREEN};
}}
#speakButton:checked {{
    background: {CARD_OK};
    color: {GREEN};
    border-color: {GREEN};
}}
#speakButton:disabled {{ color: {MUTED}; background: transparent; border-color: {BORDER}; }}
#updateButton:disabled {{ color: {MUTED}; border-color: {BORDER}; background: transparent; }}\n"""


def _event_map(c: Dict[str, str]) -> Dict[str, str]:
    return {kind: c[token] for kind, token in EVENT_TOKENS.items()}


def build_qpalette(c: Dict[str, str]):
    """A QPalette matching the tokens, for the parts QSS does not reach."""
    from PyQt6.QtGui import QColor, QPalette

    p = QPalette()
    for role, key in (
        (QPalette.ColorRole.Window, "BG"),
        (QPalette.ColorRole.Base, "PANEL"),
        (QPalette.ColorRole.AlternateBase, "PANEL_2"),
        (QPalette.ColorRole.ToolTipBase, "PANEL"),
        (QPalette.ColorRole.ToolTipText, "TEXT"),
    ):
        p.setColor(role, QColor(c[key]))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        p.setColor(role, QColor(c["TEXT"]))
    p.setColor(QPalette.ColorRole.Button, QColor(c["PANEL"]))
    p.setColor(QPalette.ColorRole.Highlight, QColor(c["CYAN_DIM"]))
    p.setColor(QPalette.ColorRole.HighlightedText, QColor(c["TEXT"]))
    p.setColor(QPalette.ColorRole.PlaceholderText, QColor(c["MUTED"]))
    p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(c["MUTED"]))
    p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(c["MUTED"]))
    return p


def transcript_html() -> str:
    return STYLESHEET


def current_mode() -> str:
    return _MODE


def set_palette(mode: str) -> None:
    """Make `mode` the active palette. Every `theme.X` read follows instantly."""
    global _MODE, STYLESHEET, EVENT_COLOURS
    if mode not in MODES:
        mode = "dark"
    tokens = DARK if mode == "dark" else LIGHT
    _MODE = mode
    globals().update(tokens)
    STYLESHEET = build_stylesheet(tokens)
    EVENT_COLOURS = _event_map(tokens)


def detect_system_mode() -> str:
    """What the operating system's theme says — 'dark' or 'light'.

    Windows answers in the registry, macOS through `defaults`; everything
    else is taken for dark, which is also the app's own default. A detection
    that cannot read anything must not raise: a theme question is never worth
    a crash.
    """
    import sys

    if sys.platform == "win32":
        try:
            import winreg

            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            )
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return "light" if value else "dark"
        except Exception:
            return "dark"
    if sys.platform == "darwin":
        try:
            import subprocess

            out = subprocess.run(
                ["defaults", "read", "-g", "AppleInterfaceStyle"],
                capture_output=True, text=True, timeout=3,
            )
            return "light" if "Dark" not in out.stdout else "dark"
        except Exception:
            return "dark"
    return "dark"


def resolve_mode(setting: str) -> str:
    """'system' becomes the detected theme; a bad value becomes dark."""
    if setting == "system":
        return detect_system_mode()
    return setting if setting in MODES else "dark"


def apply(app) -> None:
    """Put the palette on the application — the one way in.

    Every screenshot taken before this existed was of an unstyled window: the
    renderers built the window but never set the stylesheet, so the HUD came
    back white and the pictures said nothing true about the app. `run()` and
    both render scripts call this, so "it looked right on my machine" cannot
    mean "I set a stylesheet by hand".
    """
    from PyQt6.QtGui import QFont

    app.setStyleSheet(STYLESHEET)
    try:
        app.setPalette(build_qpalette(globals()))
    except Exception:
        pass  # a palette is a refinement; the stylesheet alone still styles
    font = QFont("Inter")
    font.setPointSize(10)
    app.setFont(font)


def switch(app, mode: str) -> None:
    """Change the theme live: every open window and dialog follows at once."""
    set_palette(mode)
    apply(app)
    try:
        for widget in app.topLevelWidgets():
            widget.update()
    except Exception:
        pass


# ── activity kinds ───────────────────────────────────────────────────────
# What colour one line of the activity trace gets. Kept here, beside the
# palette, and free of any Qt import, so it can be checked on a machine that
# cannot run the GUI at all.

def event_colour(kind: str) -> str:
    """The colour for one activity kind, defaulting to MUTED.

    An unknown kind must render, just quietly: a newer agent sending an event
    this build has never heard of is normal, and the trace must not crash on it.
    """
    return EVENT_COLOURS.get(kind, MUTED)


# ── active palette ───────────────────────────────────────────────────────
# Bound at import and rebound by `set_palette`. Consumers must read colours
# as `theme.X` at use time (`from . import theme`) — a `from .theme import X`
# would freeze one palette for the rest of the process.
_MODE = "dark"
BG = DARK["BG"]
PANEL = DARK["PANEL"]
PANEL_2 = DARK["PANEL_2"]
BORDER = DARK["BORDER"]
CARD_OK = DARK["CARD_OK"]
CARD_RUNNING = DARK["CARD_RUNNING"]
CARD_FAILED = DARK["CARD_FAILED"]
CYAN = DARK["CYAN"]
CYAN_DIM = DARK["CYAN_DIM"]
GREEN = DARK["GREEN"]
AMBER = DARK["AMBER"]
RED = DARK["RED"]
TEXT = DARK["TEXT"]
MUTED = DARK["MUTED"]
MONO = DARK["MONO"]
STYLESHEET = build_stylesheet(DARK)
EVENT_COLOURS = _event_map(DARK)
