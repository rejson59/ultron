"""The system tray: the app's home when the window is closed.

Closing the window must not mean losing the agent: with the tray enabled the
window hides instead of dying, the icon's menu keeps the common actions one
click away, and "Wyjdź" is the only thing that actually quits. The icon
itself is the application icon, so the taskbar, the tray and the .exe all
show the same mark.
"""

from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import QObject
from PyQt6.QtGui import QAction, QIcon
from PyQt6.QtWidgets import QMenu, QSystemTrayIcon


class TrayController(QObject):
    """Owns the tray icon and its menu; the window provides the actions."""

    def __init__(self, window, icon: QIcon, texts: dict, parent: Optional[QObject] = None):
        super().__init__(parent or window)
        self.window = window
        self.texts = texts

        self.menu = QMenu()
        self.action_toggle = QAction(texts["hide"], self)
        self.action_new = QAction(texts["new_chat"], self)
        self.action_refresh = QAction(texts["refresh"], self)
        self.action_settings = QAction(texts["settings"], self)
        self.action_updates = QAction(texts["updates"], self)
        self.action_quit = QAction(texts["quit"], self)

        self.action_toggle.triggered.connect(self.toggle_window)
        self.action_new.triggered.connect(self.open_new_chat)
        self.action_refresh.triggered.connect(window.refresh_from_tray)
        self.action_settings.triggered.connect(window.open_settings_from_tray)
        self.action_updates.triggered.connect(window.check_updates_from_tray)
        self.action_quit.triggered.connect(self.quit)

        self.menu.addAction(self.action_toggle)
        self.menu.addSeparator()
        self.menu.addAction(self.action_new)
        self.menu.addAction(self.action_refresh)
        self.menu.addSeparator()
        self.menu.addAction(self.action_settings)
        self.menu.addAction(self.action_updates)
        self.menu.addSeparator()
        self.menu.addAction(self.action_quit)

        self.icon = QSystemTrayIcon(icon, self)
        self.icon.setContextMenu(self.menu)
        self.icon.setToolTip("Ultron")
        # Single click toggles the window, double click opens it — the two
        # gestures users try first. The menu is a right-click away.
        self.icon.activated.connect(self._on_activated)
        self.icon.show()

    # ── actions ─────────────────────────────────────────────────────────
    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.toggle_window()
        elif reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.show_window()

    def toggle_window(self) -> None:
        if self.window.isVisible():
            self.hide_window()
        else:
            self.show_window()

    def show_window(self) -> None:
        self.window.showNormal() if self.window.isMinimized() else self.window.show()
        self.window.raise_()
        self.window.activateWindow()
        self.action_toggle.setText(self.texts["hide"])

    def hide_window(self) -> None:
        self.window.hide()
        self.action_toggle.setText(self.texts["show"])

    def open_new_chat(self) -> None:
        self.show_window()
        self.window.focus_console_input()

    def quit(self) -> None:
        """The only door that really closes: bypasses close-to-tray."""
        self.window.allow_close()
        self.window.close()

    def shutdown(self) -> None:
        """Remove the icon before the interpreter goes."""
        try:
            self.icon.hide()
        except Exception:
            pass
