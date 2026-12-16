"""Qt worker: run one agent turn off the UI thread and stream events."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from PyQt6.QtCore import QObject, QThread, pyqtSignal


class TurnWorker(QThread):
    event = pyqtSignal(dict)
    finished_turn = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, agent: Any, message: str, history: List[Dict[str, str]], parent: Optional[QObject] = None):
        super().__init__(parent)
        self.agent = agent
        self.message = message
        self.history = history
        self._cancelled = False

    def run(self) -> None:
        try:
            original_emit = self.agent.emit
            self.agent.emit = lambda event: self.event.emit(dict(event))
            try:
                turn = self.agent.chat(self.message, self.history)
            finally:
                self.agent.emit = original_emit
            self.finished_turn.emit(turn)
        except Exception as exc:  # surface, never crash the UI thread
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class ProgressBus(QObject):
    """One signal, so a worker thread can move numbers onto the UI thread.

    Anything touching a progress bar must arrive queued through Qt's event
    loop; calling into the widget from the worker thread is how update
    downloads used to risk painting mid-frame.
    """

    progress = pyqtSignal(int, int)


class BackgroundTask(QThread):
    """Generic worker for one-shot jobs (heal, forge, rea)."""

    done = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, fn, *args, **kwargs):
        super().__init__()
        self._fn = fn
        self._args = args
        self._kwargs = kwargs

    def run(self) -> None:
        try:
            self.done.emit(self._fn(*self._args, **self._kwargs))
        except Exception as exc:
            self.failed.emit(f"{type(exc).__name__}: {exc}")
