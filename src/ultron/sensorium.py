"""Who is in front of the machine, and are they still there?

The watcher in :mod:`ultron.watcher` has a rule for late-night work and it reads
``state["user_active"]`` and ``state["hour"]`` — but nothing produced those keys,
so the rule could never fire. That is the gap this fills, and it is deliberately
small.

Brahma has a 500-line sensorium daemon that polls foreground windows and idle
time on Windows only, through ``ctypes``. This asks the question in the terms each
platform already provides and returns ``None`` where an answer is not available,
because "I do not know whether you are at the keyboard" is a usable fact while a
guessed ``True`` is not.

What it does not do: read window titles, watch keystrokes, or record what you do.
Knowing that someone is present is enough to decide whether to speak; knowing
what they are typing is a different product with different obligations.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

#: Idle longer than this, and nobody is at the keyboard. Two minutes is short
#: enough that a nudge is not sent to an empty chair and long enough that
#: reading a sentence does not count as leaving.
IDLE_THRESHOLD_S = 120.0


@dataclass
class Presence:
    """What could be established about the person at the machine."""

    active: Optional[bool]
    idle_s: Optional[float] = None
    hour: int = field(default_factory=lambda: datetime.now().hour)
    source: str = "unknown"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "active": self.active,
            "idle_s": self.idle_s,
            "hour": self.hour,
            "source": self.source,
        }

    def as_state(self) -> Dict[str, Any]:
        """The two keys the watcher's late-session rule reads."""
        return {"user_active": self.active, "hour": self.hour}


def _windows_idle() -> Optional[float]:
    """Seconds since the last input, from the one API that answers this."""
    try:
        import ctypes
        from ctypes import wintypes

        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

        info = LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(LASTINPUTINFO)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
            return None
        elapsed_ms = ctypes.windll.kernel32.GetTickCount() - info.dwTime
        # A negative or absurd value means the tick counter wrapped or the call
        # lied; reporting it as "idle for 49 days" would silence every nudge.
        if elapsed_ms < 0 or elapsed_ms > 86_400_000:
            return None
        return elapsed_ms / 1000.0
    except Exception:
        logger.debug("Windows idle probe failed", exc_info=True)
        return None


def _macos_idle() -> Optional[float]:
    """Seconds since the last HID event, via a one-line Swift call on the system."""
    try:
        out = subprocess.run(
            ["ioreg", "-c", "IOHIDSystem"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        for line in out.stdout.splitlines():
            if "HIDIdleTime" in line:
                # Its value is in nanoseconds.
                return int(line.split("=")[-1].strip()) / 1_000_000_000
        return None
    except Exception:
        logger.debug("macOS idle probe failed", exc_info=True)
        return None


def _linux_idle() -> Optional[float]:
    """Seconds since last input, from X11 or from the freedesktop idle daemon.

    X11 needs ``xprintidle``, which is usually not installed; the logind path is
    the one that works on a modern desktop.
    """
    if os.environ.get("DISPLAY"):
        binary = shutil.which("xprintidle")
        if binary:
            try:
                out = subprocess.run([binary], capture_output=True, text=True, timeout=3)
                return int(out.stdout.strip()) / 1000.0
            except Exception:
                logger.debug("xprintidle failed", exc_info=True)
    try:
        out = subprocess.run(
            ["loginctl", "show-session", "self", "-p", "IdleHint", "-p", "IdleSinceHint"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        values = dict(
            line.split("=", 1) for line in out.stdout.splitlines() if "=" in line
        )
        if values.get("IdleHint") == "yes" and values.get("IdleSinceHint", "0").isdigit():
            since_us = int(values["IdleSinceHint"]) / 1_000_000
            if since_us > 0:
                return max(0.0, time.time() - since_us)
    except Exception:
        logger.debug("loginctl idle probe failed", exc_info=True)
    return None


def idle_seconds() -> Optional[float]:
    """How long since the last input, or ``None`` when it cannot be known."""
    if os.name == "nt":
        return _windows_idle()
    if os.sys.platform == "darwin":
        return _macos_idle()
    return _linux_idle()


def presence(idle_threshold_s: float = IDLE_THRESHOLD_S) -> Presence:
    """Current presence, saying ``None`` rather than guessing.

    An unknown idle time becomes ``active=None``, not ``active=True``. The
    watcher treats ``None`` as "no evidence of absence" and stays quiet, which is
    the right behaviour when a machine cannot be asked.
    """
    idle = idle_seconds()
    if idle is None:
        return Presence(active=None, idle_s=None, source="unknown")
    return Presence(
        active=idle < idle_threshold_s,
        idle_s=round(idle, 1),
        source="probe",
    )


def enriched_state(state: Dict[str, Any], *, idle_threshold_s: float = IDLE_THRESHOLD_S) -> Dict[str, Any]:
    """Add presence to a watcher reading, without overwriting what is there.

    A reading that already says the user is active is left alone: a caller that
    knows better — a test, or a future event source — should not be second-guessed
    by a probe.
    """
    merged = dict(state)
    if "user_active" not in merged:
        merged["user_active"] = presence(idle_threshold_s).active
    merged.setdefault("hour", datetime.now().hour)
    return merged
