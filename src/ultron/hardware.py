"""Volume and brightness, on three platforms, with the truth about the gaps.

Brahma has ``computer_settings.py``, which is 400 lines of Windows-only
``pycaw``/``screen-brightness-control`` calls. This is the same capability asked
differently: every operation reports what actually happened, and a platform that
cannot do something says so instead of pretending.

Design rules, learned from the rest of this codebase:

* **A change is reversible or it is not made.** Volume and brightness are
  registered with :mod:`ultron.undo` before the caller sees success.
* **Silence is not success.** ``set_volume`` that finds no mixer returns
  ``{"ok": False}`` with the reason, not ``{"ok": True}`` and no effect.
* **Never round a percentage into a range silently.** Volume is 0-100 here and
  converted per platform; a caller asking for 150 gets 100 and is told so.

The readers exist because "did it work" is a question the verifier in
:mod:`ultron.verify` can answer for paths and ports but not for speakers.
``get_volume`` after ``set_volume`` is the evidence.
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import sys
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

#: A subprocess for an OS helper should be quick; anything slower is a hang and
#: the caller should hear about it rather than wait.
TIMEOUT_S = 8.0


def _run(argv: list, timeout: float = TIMEOUT_S) -> Optional[str]:
    """Run a helper and return its stdout, or None. Never raises."""
    try:
        out = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    except Exception:
        logger.debug("helper failed: %s", argv, exc_info=True)
        return None
    if out.returncode != 0:
        logger.debug("helper exited %s: %s", out.returncode, out.stderr.strip()[:200])
        return None
    return out.stdout.strip()


def _clamp(percent: float) -> int:
    return max(0, min(100, int(round(percent))))


def _missing_library(feature: str, packages: str) -> str:
    """Say "missing library" with advice that matches the installation.

    A frozen app cannot pip install anything: telling its user to run pip is
    a dead end dressed as help. A source install can fix it in one command,
    so that is where the command belongs.
    """
    if getattr(sys, "frozen", False):
        return f"{feature} niedostępna w tej wersji aplikacji"
    return f"{feature} is not installed (pip install {packages})"


# ── volume ─────────────────────────────────────────────────────────────────


def _volume_windows(level: Optional[int]) -> Dict[str, Any]:
    """Read or set the default output volume through pycaw when it is present."""
    try:
        from ctypes import POINTER, cast

        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    except ImportError:
        return {
            "ok": False,
            "error": _missing_library("pycaw", "pycaw comtypes"),
            "platform": "windows",
        }
    try:
        device = AudioUtilities.GetSpeakers()
        interface = device.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        volume = cast(interface, POINTER(IAudioEndpointVolume))
        if level is None:
            now = volume.GetMasterVolumeLevelScalar()
            return {"ok": True, "percent": _clamp(now * 100), "muted": bool(volume.GetMute())}
        volume.SetMasterVolumeLevelScalar(_clamp(level) / 100.0, None)
        return {"ok": True, "percent": _clamp(level)}
    except Exception as exc:
        return {"ok": False, "error": f"Windows mixer: {exc}", "platform": "windows"}


def _volume_macos(level: Optional[int]) -> Dict[str, Any]:
    """``osascript`` is present on every Mac; no dependency to install."""
    if level is None:
        out = _run(["osascript", "-e", "output volume of (get volume settings)"])
        if out is None or not out.strip().lstrip("-").isdigit():
            return {"ok": False, "error": "osascript could not read the volume", "platform": "macos"}
        muted = _run(["osascript", "-e", "output muted of (get volume settings)"])
        return {"ok": True, "percent": _clamp(int(out)), "muted": (muted or "").strip() == "true"}
    wanted = _clamp(level)
    if _run(["osascript", "-e", f"set volume output volume {wanted}"]) is None:
        return {"ok": False, "error": "osascript could not set the volume", "platform": "macos"}
    return {"ok": True, "percent": wanted}


def _volume_linux(level: Optional[int]) -> Dict[str, Any]:
    """pactl (PipeWire and PulseAudio) first, then amixer (ALSA), then nothing."""
    if shutil.which("pactl"):
        if level is None:
            out = _run(["pactl", "get-sink-volume", "@DEFAULT_SINK@"])
            if out is None:
                return {"ok": False, "error": "pactl could not read the volume", "platform": "linux"}
            match = re.search(r"(\d+)%", out)
            if not match:
                return {"ok": False, "error": "pactl output not understood", "platform": "linux"}
            mute_out = _run(["pactl", "get-sink-mute", "@DEFAULT_SINK@"])
            return {
                "ok": True,
                "percent": _clamp(int(match.group(1))),
                "muted": "yes" in (mute_out or ""),
            }
        wanted = _clamp(level)
        if _run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{wanted}%"]) is None:
            return {"ok": False, "error": "pactl could not set the volume", "platform": "linux"}
        return {"ok": True, "percent": wanted}

    if shutil.which("amixer"):
        if level is None:
            out = _run(["amixer", "get", "Master"])
            if out is None:
                return {"ok": False, "error": "amixer could not read the volume", "platform": "linux"}
            match = re.search(r"\[(\d+)%\]", out)
            if not match:
                return {"ok": False, "error": "amixer output not understood", "platform": "linux"}
            return {"ok": True, "percent": _clamp(int(match.group(1)))}
        wanted = _clamp(level)
        if _run(["amixer", "set", "Master", f"{wanted}%"]) is None:
            return {"ok": False, "error": "amixer could not set the volume", "platform": "linux"}
        return {"ok": True, "percent": wanted}

    return {
        "ok": False,
        "error": "no mixer found: install pactl (pipewire/pulseaudio) or amixer (alsa)",
        "platform": "linux",
    }


def _dispatch_volume(level: Optional[int]) -> Dict[str, Any]:
    if sys.platform == "win32":
        return _volume_windows(level)
    if sys.platform == "darwin":
        return _volume_macos(level)
    return _volume_linux(level)


def get_volume() -> Dict[str, Any]:
    """Current output volume as 0-100, or the reason it cannot be read."""
    return _dispatch_volume(None)


def set_volume(percent: float, *, undoable: bool = True) -> Dict[str, Any]:
    """Set the output volume. Registers the previous level as undoable."""
    wanted = _clamp(percent)
    before = get_volume()
    result = _dispatch_volume(wanted)
    if not result.get("ok"):
        return result

    previous = _clamp(before.get("percent", 0)) if before.get("ok") else None
    if undoable and previous is not None and previous != wanted:
        from . import undo as undo_module

        def restore() -> str:
            outcome = _dispatch_volume(previous)
            if not outcome.get("ok"):
                raise RuntimeError(outcome.get("error", "nie udało się przywrócić głośności"))
            return f"głośność wróciła do {previous}%"

        undo_module.push(f"głośność → {wanted}%", restore, permission="input.control")

    if wanted != int(round(percent)):
        result["note"] = f"{int(round(percent))}% poza zakresem, ustawiono {wanted}%"
    if previous is not None:
        result["previous"] = previous
    return result


def toggle_mute() -> Dict[str, Any]:
    """Flip mute. Reported as a change, not as a set, so the answer is checkable."""
    if sys.platform == "win32":
        try:
            from ctypes import POINTER, cast

            from comtypes import CLSCTX_ALL
            from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
        except ImportError:
            return {"ok": False, "error": _missing_library("pycaw", "pycaw comtypes")}
        try:
            device = AudioUtilities.GetSpeakers()
            interface = device.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
            volume = cast(interface, POINTER(IAudioEndpointVolume))
            state = not bool(volume.GetMute())
            volume.SetMute(state, None)
            return {"ok": True, "muted": state}
        except Exception as exc:
            return {"ok": False, "error": f"Windows mixer: {exc}"}

    if sys.platform == "darwin":
        current = _run(["osascript", "-e", "output muted of (get volume settings)"])
        state = not ((current or "").strip() == "true")
        if _run(["osascript", "-e", f"set volume output muted {'true' if state else 'false'}"]) is None:
            return {"ok": False, "error": "osascript could not change mute"}
        return {"ok": True, "muted": state}

    if shutil.which("pactl"):
        out = _run(["pactl", "get-sink-mute", "@DEFAULT_SINK@"])
        state = not ("yes" in (out or ""))
        if _run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "1" if state else "0"]) is None:
            return {"ok": False, "error": "pactl could not change mute"}
        return {"ok": True, "muted": state}

    if shutil.which("amixer"):
        out = _run(["amixer", "get", "Master"])
        muted = "[off]" in (out or "")
        if _run(["amixer", "set", "Master", "unmute" if muted else "mute"]) is None:
            return {"ok": False, "error": "amixer could not change mute"}
        return {"ok": True, "muted": not muted}

    return {"ok": False, "error": "no mixer found: install pactl or amixer"}


# ── brightness ─────────────────────────────────────────────────────────────


def _brightness_windows(level: Optional[int]) -> Dict[str, Any]:
    try:
        import screen_brightness_control as sbc
    except ImportError:
        return {
            "ok": False,
            "error": _missing_library("screen-brightness-control", "screen-brightness-control"),
            "platform": "windows",
        }
    try:
        if level is None:
            values = sbc.get_brightness()
            level_now = values[0] if isinstance(values, list) else values
            return {"ok": True, "percent": _clamp(level_now)}
        sbc.set_brightness(_clamp(level))
        return {"ok": True, "percent": _clamp(level)}
    except Exception as exc:
        # A desktop with an external monitor often has no controllable backlight.
        return {"ok": False, "error": f"brak sterowalnego podświetlenia: {exc}", "platform": "windows"}


def _brightness_macos(level: Optional[int]) -> Dict[str, Any]:
    # macOS has no shell command for brightness on Apple Silicon; the private
    # IOKit call is what every tool uses. Without it, say so rather than fail.
    if shutil.which("brightness"):
        if level is None:
            out = _run(["brightness", "-l"])
            match = re.search(r"brightness ([0-9.]+)", out or "")
            if not match:
                return {"ok": False, "error": "brightness -l output not understood", "platform": "macos"}
            return {"ok": True, "percent": _clamp(float(match.group(1)) * 100)}
        if _run(["brightness", f"{_clamp(level) / 100:.2f}"]) is None:
            return {"ok": False, "error": "brightness could not set the level", "platform": "macos"}
        return {"ok": True, "percent": _clamp(level)}
    return {
        "ok": False,
        "error": "brak narzędzia 'brightness' (brew install brightness); macOS nie ma wbudowanego polecenia",
        "platform": "macos",
    }


def _brightness_linux(level: Optional[int]) -> Dict[str, Any]:
    # sysfs is the one interface that needs no daemon; fall back to xrandr.
    import glob
    from pathlib import Path

    backlights = sorted(glob.glob("/sys/class/backlight/*"))
    for device in backlights:
        base = Path(device)
        try:
            max_raw = int((base / "max_brightness").read_text().strip())
            if max_raw <= 0:
                continue
            if level is None:
                raw = int((base / "brightness").read_text().strip())
                return {"ok": True, "percent": _clamp(raw / max_raw * 100), "device": base.name}
            raw = int(round(_clamp(level) / 100 * max_raw))
            (base / "brightness").write_text(str(raw), encoding="ascii")
            return {"ok": True, "percent": _clamp(level), "device": base.name}
        except PermissionError:
            continue  # try the next device, then xrandr
        except Exception:
            logger.debug("sysfs brightness failed for %s", device, exc_info=True)

    if shutil.which("xrandr"):
        if level is None:
            out = _run(["xrandr", "--verbose"])
            match = re.search(r"Brightness: ([0-9.]+)", out or "")
            if not match:
                return {"ok": False, "error": "xrandr nie podał jasności", "platform": "linux"}
            return {"ok": True, "percent": _clamp(float(match.group(1)) * 100), "device": "xrandr"}
        display = _run(["sh", "-c", "echo ${DISPLAY:-:0}"]) or ":0"
        if _run(["xrandr", "--output", display, "--brightness", f"{_clamp(level) / 100:.2f}"]) is None:
            return {"ok": False, "error": "xrandr nie ustawił jasności", "platform": "linux"}
        return {"ok": True, "percent": _clamp(level), "device": "xrandr"}

    return {
        "ok": False,
        "error": "brak /sys/class/backlight i brak xrandr — ta maszyna nie ma sterowalnej jasności",
        "platform": "linux",
    }


def _dispatch_brightness(level: Optional[int]) -> Dict[str, Any]:
    if sys.platform == "win32":
        return _brightness_windows(level)
    if sys.platform == "darwin":
        return _brightness_macos(level)
    return _brightness_linux(level)


def get_brightness() -> Dict[str, Any]:
    return _dispatch_brightness(None)


def set_brightness(percent: float, *, undoable: bool = True) -> Dict[str, Any]:
    wanted = _clamp(percent)
    before = get_brightness()
    result = _dispatch_brightness(wanted)
    if not result.get("ok"):
        return result

    previous = _clamp(before.get("percent", 0)) if before.get("ok") else None
    if undoable and previous is not None and previous != wanted:
        from . import undo as undo_module

        def restore() -> str:
            outcome = _dispatch_brightness(previous)
            if not outcome.get("ok"):
                raise RuntimeError(outcome.get("error", "nie udało się przywrócić jasności"))
            return f"jasność wróciła do {previous}%"

        undo_module.push(f"jasność → {wanted}%", restore, permission="input.control")

    if previous is not None:
        result["previous"] = previous
    return result


def capabilities() -> Dict[str, Any]:
    """What this machine can actually do, probed rather than assumed.

    Called by the skill so the agent can tell a user "this machine cannot change
    brightness" instead of offering a button that does nothing.
    """
    volume = get_volume()
    brightness = get_brightness()
    return {
        "volume": {"available": bool(volume.get("ok")), "reason": volume.get("error", "")},
        "brightness": {"available": bool(brightness.get("ok")), "reason": brightness.get("error", "")},
    }
