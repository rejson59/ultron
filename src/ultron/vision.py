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
from typing import Any, Dict, Optional

from . import audit
from .permissions import require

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

    last_error = "no screenshot tool found (install gnome-screenshot, grim or scrot)"
    for command in candidates:
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            target = tmp.name
        try:
            subprocess.run(command + [target], check=True, timeout=20, capture_output=True)
            if Path(target).stat().st_size:
                return Image.open(target).convert("RGB")
        except Exception as exc:  # try the next backend
            last_error = f"{command[0]}: {exc}"
        finally:
            try:
                os.unlink(target)
            except OSError:
                pass
    raise VisionUnavailable(last_error)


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
