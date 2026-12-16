"""One log file for the whole application, with a size it cannot exceed.

``ultron.log`` in the user's data folder is where everything lands: logging
records with timestamps and the logger's name as context, uncaught exceptions
from any thread, and (in a frozen build) a copy of the process output. One
rotating text stream owns the file — the entry point tees into it, logging
writes through it — so rotation happens in exactly one place and cannot be
blocked by a second handle holding the file open.

A log that cannot be written must never be the reason the app dies: every
write and the rotation itself swallow their errors.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Dict, Optional

#: One half-megabyte and three generations: a log big enough to hold a bad
#: night, small enough that a user can still mail it.
MAX_BYTES = 512 * 1024
BACKUPS = 3

_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"

_STREAMS: Dict[str, "RotatingTextWriter"] = {}
_configured_path: Optional[Path] = None


class RotatingTextWriter:
    """A text stream that rolls its file over at ``max_bytes``.

    It looks enough like a text stream for ``print``, ``traceback`` and
    ``logging.StreamHandler`` to write through it. ``close`` closes the file;
    ``fileno`` raises, because there is no single stable handle to promise.
    """

    def __init__(self, path: Path, max_bytes: int = MAX_BYTES, backups: int = BACKUPS):
        self.name = str(path)
        self.encoding = "utf-8"
        self.errors = "replace"
        self._path = Path(path)
        self._max = max_bytes
        self._backups = backups
        self._file = None
        self._open()

    def _open(self) -> None:
        # Swallows its own errors: construction must succeed even where no
        # file can be made, so the caller cannot die over a broken log.
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._file = open(self._path, "a", encoding="utf-8", errors="replace")
        except Exception:
            self._file = None

    @property
    def ok(self) -> bool:
        """True when a file is actually open — a dead stream must not pass."""
        return self._file is not None

    def write(self, text) -> int:
        try:
            if self._file is None:
                self._open()
            self._file.write(text)
            if self._file.tell() >= self._max:
                self._rotate()
        except Exception:
            pass  # a broken log is a report lost, not the app
        return len(text) if isinstance(text, str) else 0

    def _rotate(self) -> None:
        try:
            self._file.close()
        except Exception:
            pass
        self._file = None
        try:
            for i in range(self._backups - 1, 0, -1):
                src = Path(f"{self._path}.{i}")
                dst = Path(f"{self._path}.{i + 1}")
                if src.exists():
                    os.replace(src, dst)
            if self._path.exists():
                os.replace(self._path, Path(f"{self._path}.1"))
        except Exception:
            pass  # rotation is a courtesy; writing continues either way
        try:
            self._open()
        except Exception:
            pass

    def flush(self) -> None:
        try:
            if self._file is not None:
                self._file.flush()
        except Exception:
            pass  # logging this would recurse through the handler that failed

    def close(self) -> None:
        try:
            if self._file is not None:
                self._file.close()
        except Exception:
            pass
        self._file = None

    def isatty(self) -> bool:
        return False

    def fileno(self) -> int:
        raise OSError("the rotating log stream has no stable handle")


def rotating_stream(path: Path) -> RotatingTextWriter:
    """The one stream for `path`. Created on first use, reused after that."""
    key = str(Path(path))
    if key not in _STREAMS:
        _STREAMS[key] = RotatingTextWriter(Path(path))
    return _STREAMS[key]


def configure_logging(home: Optional[Path] = None) -> Optional[Path]:
    """Point the `ultron.*` loggers and uncaught exceptions at the log file.

    Idempotent: calling it again (CLI, GUI and tests all do) returns the path
    already in use instead of stacking handlers. The exception hooks are
    chained, not replaced: whatever the platform or a debugger installed
    still runs, after the record is written.
    """
    global _configured_path
    if _configured_path is not None:
        return _configured_path
    try:
        from .paths import ultron_home

        path = (home or ultron_home()) / "ultron.log"
        stream = rotating_stream(path)
    except Exception:
        return None

    try:
        handler = logging.StreamHandler(stream)
        handler.setFormatter(logging.Formatter(_FORMAT))
        logger = logging.getLogger("ultron")
        logger.addHandler(handler)
        if logger.level == logging.NOTSET:
            logger.setLevel(logging.INFO)
    except Exception:
        pass

    # Captured here, not read from a global at call time: a global read turns
    # two configure() calls into a hook that eventually calls itself.
    previous = sys.excepthook

    def _excepthook(tp, value, tb):
        try:
            logging.getLogger("ultron.crash").critical(
                "uncaught exception", exc_info=(tp, value, tb)
            )
        except Exception:
            pass
        previous(tp, value, tb)

    def _thread_excepthook(args):
        try:
            logging.getLogger("ultron.crash").critical(
                "uncaught exception in thread %s",
                getattr(args, "thread", "?"),
                exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
            )
        except Exception:
            pass

    try:
        import threading

        sys.excepthook = _excepthook
        threading.excepthook = _thread_excepthook
    except Exception:
        pass

    _configured_path = path
    return path


def log_path() -> Optional[Path]:
    return _configured_path


def reveal(path: Path) -> bool:
    """Open the log or its folder in the platform's file manager.

    The contents are never shown or copied anywhere: the user gets their own
    file manager pointed at their own file.
    """
    try:
        path = Path(path)
        if path.is_file():
            target = path.parent
        else:
            target = path
        if sys.platform == "win32":
            os.startfile(str(target))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            import subprocess

            subprocess.Popen(["open", str(target)])
        else:
            import subprocess

            subprocess.Popen(["xdg-open", str(target)])
        return True
    except Exception:
        return False
