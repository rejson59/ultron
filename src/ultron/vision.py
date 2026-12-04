"""Screen vision: let the model see what the user sees.

Two halves, deliberately separated:

* **Capture** — a screenshot of the focused screen (or the whole desktop),
  downscaled hard before it leaves the process. A 4K frame at full quality is
  8 MB of base64 that adds latency and cost without adding detail: text stays
  legible at 1280 px wide, and nothing above that changes the answer.
* **Describe** — one multimodal call. The image is attached to the turn, never
  stored on disk, and never written to the audit log (only that a capture
  happened, and how big it was).

The permission check is not decoration: :func:`capture` raises
:class:`~ultron.permissions.PermissionDenied` before touching the screen, so a
call without ``screen.capture`` cannot even produce a frame.
"""

from __future__ import annotations

import base64
import io
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from . import audit
from .permissions import PermissionDenied, require

MAX_WIDTH = 1280
JPEG_QUALITY = 72
MAX_BYTES = 900_000  # keep a single request comfortably under provider limits


class VisionUnavailable(RuntimeError):
    """No screenshot backend, or a headless session."""


@dataclass
class Frame:
    data_url: str          # data:image/jpeg;base64,...
    width: int
    height: int
    bytes: int
    source: str            # how it was captured
    captured_at: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "width": self.width,
            "height": self.height,
            "bytes": self.bytes,
            "source": self.source,
            "captured_at": self.captured_at,
        }


def _have_pil() -> bool:
    try:
        import PIL.Image  # noqa: F401

        return True
    except Exception:
        return False


def _grab_windows() -> Any:
    """A full-screen grab using only the standard library's ctypes."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    width = user32.GetSystemMetrics(0)
    height = user32.GetSystemMetrics(1)
    hdc = user32.GetDC(0)
    try:
        memdc = gdi32.CreateCompatibleDC(hdc)
        bitmap = gdi32.CreateCompatibleBitmap(hdc, width, height)
        gdi32.SelectObject(memdc, bitmap)

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [
                ("biSize", wintypes.DWORD),
                ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD),
            ]

        header = BITMAPINFOHEADER()
        header.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        header.biWidth = width
        header.biHeight = -height  # top-down
        header.biPlanes = 1
        header.biBitCount = 32
        header.biCompression = 0
        buffer = ctypes.create_string_buffer(width * height * 4)
        gdi32.GetDIBits(memdc, bitmap, 0, height, buffer, ctypes.byref(header), 0)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(memdc)
    finally:
        user32.ReleaseDC(0, hdc)

    from PIL import Image

    return Image.frombuffer("RGBA", (width, height), buffer, "raw", "BGRA", 0, 1).convert("RGB")


def _grab_macos() -> Any:
    import subprocess
    import tempfile

    from PIL import Image

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        target = tmp.name
    try:
        subprocess.run(["screencapture", "-x", "-t", "png", target], check=True, timeout=20, capture_output=True)
        return Image.open(target).convert("RGB")
    finally:
        try:
            os.unlink(target)
        except OSError:
            pass


def _grab_linux() -> Any:
    """gnome-screenshot, then grim (Wayland), then a plain X11 fallback."""
    import shutil
    import subprocess
    import tempfile

    from PIL import Image

    candidates = []
    if shutil.which("gnome-screenshot"):
        candidates.append(["gnome-screenshot", "-f"])
    if shutil.which("grim"):
        candidates.append(["grim"])
    if shutil.which("import"):  # ImageMagick, X11
        candidates.append(["import", "-window", "root"])
    if shutil.which("scrot"):
        candidates.append(["scrot", "-o"])

    tried = []
    for command in candidates:
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            target = tmp.name
        try:
            subprocess.run(command + [target], check=True, timeout=20, capture_output=True)
            if Path(target).stat().st_size:
                return Image.open(target).convert("RGB")
            tried.append(f"{command[0]}: wrote an empty file")
        except Exception as exc:  # try the next backend
            # The bare subprocess error ("returned non-zero exit status 1") tells
            # a user nothing. Name the tool and the likely cause instead.
            tried.append(f"{command[0]}: {_human_capture_error(command[0], exc)}")
        finally:
            try:
                os.unlink(target)
            except OSError:
                pass
    if not candidates:
        raise VisionUnavailable(
            "nie ma czym zrobić zrzutu ekranu — zainstaluj gnome-screenshot, grim albo scrot"
        )
    raise VisionUnavailable(
        "żadne narzędzie zrzutu nie zadziałało ("
        + "; ".join(tried)
        + "). Na Linuksie zwykle znaczy to, że sesja nie ma dostępu do wyświetlacza — "
        "uruchom Ultrona w sesji graficznej albo ustaw DISPLAY."
    )


def _human_capture_error(tool: str, exc: Exception) -> str:
    """Turn a subprocess failure into the sentence the user needs."""
    import subprocess

    if isinstance(exc, FileNotFoundError):
        return "nie znaleziono programu"
    if isinstance(exc, subprocess.TimeoutExpired):
        return "zawiesił się i został przerwany po 20 s"
    text = str(getattr(exc, "stderr", "") or exc)
    if isinstance(exc, subprocess.CalledProcessError):
        text = (exc.stderr or b"").decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else str(exc.stderr or exc)
    text = text.strip().splitlines()
    detail = text[-1][:160] if text else ""
    if "unable to open display" in detail.lower() or "cannot open display" in detail.lower():
        return "brak dostępu do wyświetlacza (DISPLAY nie ustawiony?)"
    return f"błąd: {detail}" if detail else "nie powiodło się"


def grab_screen() -> Any:
    """Return a PIL image of the primary screen. Does no permission check."""
    if not _have_pil():
        raise VisionUnavailable("Pillow is required for screen capture (pip install pillow)")
    if os.environ.get("ULTRON_HEADLESS") == "1":
        raise VisionUnavailable("headless session: there is no screen to capture")
    import sys

    if sys.platform == "win32":
        return _grab_windows()
    if sys.platform == "darwin":
        return _grab_macos()
    return _grab_linux()


def encode(image: Any) -> Frame:
    """Downscale, re-encode as JPEG, and describe what happened."""
    from PIL import Image

    assert isinstance(image, Image.Image)
    width, height = image.size
    if width > MAX_WIDTH:
        ratio = MAX_WIDTH / float(width)
        image = image.resize((MAX_WIDTH, max(1, int(height * ratio))), Image.LANCZOS)
    quality = JPEG_QUALITY
    while True:
        buffer = io.BytesIO()
        image.convert("RGB").save(buffer, format="JPEG", quality=quality, optimize=True)
        raw = buffer.getvalue()
        if len(raw) <= MAX_BYTES or quality <= 40:
            break
        quality -= 12
    encoded = base64.b64encode(raw).decode("ascii")
    return Frame(
        data_url=f"data:image/jpeg;base64,{encoded}",
        width=image.width,
        height=image.height,
        bytes=len(raw),
        source="screen",
        captured_at=time.time(),
    )


def capture() -> Frame:
    """The permission-checked entry point every caller must use."""
    require("screen.capture")
    frame = encode(grab_screen())
    # Record that it happened and how big it was — never the pixels.
    audit.record("vision.capture", width=frame.width, height=frame.height, bytes=frame.bytes)
    return frame


# ── describing ───────────────────────────────────────────────────────────
VISION_PROMPT = {
    "pl": (
        "Opisz dokładnie to, co widać na zrzucie ekranu, pod kątem pytania "
        "użytkownika. Czytaj widoczny tekst dosłownie. Jeśli pytanie dotyczy "
        "błędu, przepisz komunikat. Jeśli czegoś nie widać, powiedz to wprost "
        "zamiast zgadywać."
    ),
    "en": (
        "Describe exactly what the screenshot shows, focused on the user's "
        "question. Read visible text literally. If the question is about an "
        "error, quote the message. If something is not visible, say so plainly "
        "instead of guessing."
    ),
}


def describe(question: str, llm: Any, *, language: str = "pl") -> Dict[str, Any]:
    """Capture the screen and ask the model about it.

    ``llm`` is the agent's provider object. Providers that cannot take an image
    raise ``LLMError``; we surface that as a plain sentence rather than a stack
    trace, because a user asking "what is on my screen" deserves an answer.
    """
    frame = capture()
    instruction = VISION_PROMPT.get(language, VISION_PROMPT["en"])
    prompt = f"{instruction}\n\nPYTANIE / QUESTION: {question or '—'}"
    try:
        answer = llm.vision(prompt, frame.data_url)
    except AttributeError:
        return {
            "ok": False,
            "error": "the active provider does not support images; "
            "switch to one with vision (gemini, openai, anthropic)",
            "frame": frame.to_dict(),
        }
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:300]}", "frame": frame.to_dict()}
    audit.record("vision.described", question=question[:120], bytes=frame.bytes)
    return {"ok": True, "answer": answer, "frame": frame.to_dict()}


# ── live stream ──────────────────────────────────────────────────────────
#
# Polling the screen and shipping every frame to a model would be slow,
# expensive and mostly useless: a static desktop produces identical frames.
# So the stream runs in two tiers.
#
#   Tier 1 (every tick, no model, no network): hash a downscaled thumbnail.
#   A frame is "new" only when that hash changes and the change is large
#   enough to matter. This is milliseconds and costs nothing.
#
#   Tier 2 (only for new frames): the full frame may be described by the
#   model, or just handed to the client as a GIF like every screenshot tool.
#
# The result is a stream that reports what actually changed instead of
# narrating a still image forever.

THUMB_SIZE = 32  # 32x32 grey thumbnail: cheap to hash, still sensitive to real change
CHANGE_THRESHOLD = 0.02  # fraction of pixels that must differ before it counts


def _signature(image: Any, previous: Any = None) -> Tuple[str, float]:
    """Return (hash, changed fraction) for a downscaled grey thumbnail."""
    from PIL import Image

    import hashlib

    thumb = image.convert("L").resize((THUMB_SIZE, THUMB_SIZE), Image.Resampling.LANCZOS)
    raw = thumb.tobytes()
    digest = hashlib.blake2b(raw, digest_size=8).hexdigest()
    if previous is None:
        return digest, 1.0
    prev_raw = previous.convert("L").resize((THUMB_SIZE, THUMB_SIZE), Image.Resampling.LANCZOS).tobytes()
    # Count pixels whose brightness moved by more than 12/255 — that ignores
    # antialiasing and cursor blink while catching windows, menus and errors.
    changed = sum(1 for a, b in zip(raw, prev_raw) if abs(a - b) > 12)
    return digest, changed / float(len(raw))


class ScreenStream:
    """Poll the screen, emit only genuinely new frames.

    ``tick()`` is called by the WebSocket loop or a background thread. It never
    raises for a missing backend: a headless machine reports ``available:
    False`` once, and the caller decides what to tell the user.
    """

    def __init__(self, interval_s: float = 1.0, describe: bool = False, question: str = "", llm: Any = None):
        self.interval_s = max(0.25, float(interval_s))
        self.describe = bool(describe) and llm is not None
        self.question = question
        self.llm = llm
        self.frames = 0
        self.changes = 0
        self.started = time.time()
        self.last_signature: Optional[str] = None
        self.skipped = 0
        self._emitted_image: Any = None
        self._last_emit = 0.0

    def tick(self, force: bool = False) -> Optional[Dict[str, Any]]:
        """One poll. Returns an event dict when there is something to send."""
        now = time.time()
        if not force and now - self._last_emit < self.interval_s:
            return None
        self._last_emit = now
        try:
            require("screen.capture")
            image = grab_screen()
        except (VisionUnavailable, PermissionDenied) as exc:
            return {"type": "unavailable", "error": str(exc)[:200]}
        self.frames += 1
        signature, changed = _signature(image, self._emitted_image)
        is_new = force or self.last_signature is None or signature != self.last_signature or changed >= CHANGE_THRESHOLD
        if not is_new:
            self.skipped += 1
            return None
        # Compare the *next* frame against the last one we actually sent, not
        # against the last one we looked at. Otherwise a screen that flickers
        # below the threshold never accumulates into a reported change.
        self._emitted_image = image
        self.last_signature = signature
        self.changes += 1
        frame = encode(image)
        audit.record("vision.stream_frame", width=frame.width, height=frame.height, bytes=frame.bytes)
        event: Dict[str, Any] = {
            "type": "frame",
            "frame": frame.to_dict(),
            "image": frame.data_url,
            "changed": round(changed, 3),
            "frames": self.frames,
            "changes": self.changes,
            "uptime_s": round(now - self.started, 1),
        }
        if self.describe:
            try:
                instruction = VISION_PROMPT.get("pl")
                answer = self.llm.vision(f"{instruction}\n\nPYTANIE: {self.question or 'Co istotnego się zmieniło?'}", frame.data_url)
                event["note"] = answer
            except Exception as exc:
                event["note_error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
        return event

    def stats(self) -> Dict[str, Any]:
        return {
            "frames": self.frames,
            "changes": self.changes,
            "skipped": self.skipped,
            "interval_s": self.interval_s,
            "uptime_s": round(time.time() - self.started, 1),
            "describing": self.describe,
        }


def available() -> Dict[str, Any]:
    """Honest capability report for `ultron doctor` and the GUI."""
    import sys

    backend = {"win32": "gdi32", "darwin": "screencapture"}.get(sys.platform, "gnome-screenshot/grim")
    return {
        "screen": _have_pil(),
        "backend": backend,
        "headless": os.environ.get("ULTRON_HEADLESS") == "1",
        "max_width": MAX_WIDTH,
    }


def save_debug_frame(path: Optional[Path] = None) -> Path:
    """Write the current frame to a file — used by tests, never by the agent."""
    require("screen.capture")
    frame = encode(grab_screen())
    target = Path(path) if path else Path("screen.jpg")
    header, _, payload = frame.data_url.partition(",")
    target.write_bytes(base64.b64decode(payload))
    return target
