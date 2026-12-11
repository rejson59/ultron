"""The Ultron look: near-black, cold cyan, one red heartbeat.

Colours are deliberately restrained — a working instrument panel, not a
screensaver. Every colour here has a semantic job:

    BG        canvas
    PANEL     elevated surfaces (cards, sidebar)
    CYAN      primary accent / user intent
    GREEN     success / verified
    AMBER     in-progress / caution
    RED       failure / malfunction (also the "heartbeat" line)
    TEXT      primary text, MUTED secondary
"""

from __future__ import annotations

BG = "#07090d"
PANEL = "#0d1117"
PANEL_2 = "#121923"
BORDER = "#1e2a38"
# Cards are tinted by outcome, not just marked: a running card, a finished one
# and a failed one have to be distinguishable at a glance from across the room,
# which a 2 px stripe on a dark background is not. The tints are the state
# colour at single-digit opacity over PANEL_2 — enough to separate the rows,
# not enough to compete with the text.
CARD_OK = "#0f1d1a"
CARD_RUNNING = "#141b28"
CARD_FAILED = "#20141a"
CYAN = "#22d3ee"
CYAN_DIM = "#0e7490"
GREEN = "#34d399"
AMBER = "#fbbf24"
RED = "#f43f5e"
TEXT = "#e6edf3"
MUTED = "#8b98a5"
MONO = "'JetBrains Mono', 'Cascadia Code', 'Fira Code', 'DejaVu Sans Mono', monospace"

STYLESHEET = f"""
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
#updateButton:disabled {{ color: {MUTED}; border-color: {BORDER}; background: transparent; }}
"""


def transcript_html() -> str:
    return STYLESHEET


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
    font = QFont("Inter")
    font.setPointSize(10)
    app.setFont(font)


# ── activity kinds ───────────────────────────────────────────────────────
# What colour one line of the activity trace gets. Kept here, beside the
# palette, and free of any Qt import, so it can be checked on a machine that
# cannot run the GUI at all.
EVENT_COLOURS = {
    "intent": CYAN,
    "tool_call": AMBER,
    "tool_result": GREEN,
    "tool": AMBER,
    "forge": GREEN,
    "heal": GREEN,
    "skill_route": CYAN,
    # Emitted by the planner and the verifier.
    "plan_suggested": CYAN,
    "plan": CYAN,
    "plan_result": GREEN,
    "verified": GREEN,
    "skill_failed": RED,
    "llm_error": RED,
    # Found by the test that scans the agent for note() calls: these were
    # rendering grey before, which is why a delegation looked like nothing
    # happening.
    "route": CYAN,
    "route_fallthrough": MUTED,
    "mcp_call": AMBER,
    "delegate": CYAN,
    "delegate_result": GREEN,
    "rea_plan": CYAN,
    "rea_started": GREEN,
    "rea_failed": RED,
}


def event_colour(kind: str) -> str:
    """The colour for one activity kind, defaulting to MUTED.

    An unknown kind must render, just quietly: a newer agent sending an event
    this build has never heard of is normal, and the trace must not crash on it.
    """
    return EVENT_COLOURS.get(kind, MUTED)
