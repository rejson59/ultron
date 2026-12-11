"""The webcam, once per question.

Screen vision answers "what is on my screen". This answers "what is in front of
me" — a label in a shop, a part number on a board, the plant that is wilting.
The two are the same shape and deliberately separate: a camera pointed at a room
is a different consent, a different risk and a different failure mode than a
screenshot of a document.

One photo per question, not a stream. A camera that ships every frame is the
screen-watching problem with worse lighting: slow, expensive, and mostly
narrating a still image.

The backend is whatever the machine already has. There is no OpenCV dependency
and no bundled binary — on Windows ``ffmpeg -f dshow``, on macOS ``imagesnap`` or
``ffmpeg -f avfoundation``, on Linux ``ffmpeg -f v4l2`` or ``fswebcam``. When
none is present, :func:`unavailable_reason` names the one to install instead of
failing with "no camera".

The JPEG is parsed for its size by reading the SOF header, not by decoding the
image: the frame goes straight to the model as bytes, and pulling in an imaging
library to learn two integers would be the only reason to have one.
"""

from __future__ import annotations

import base64
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterator, List, Sequence, Tuple

from . import audit
from .permissions import PermissionDenied, require

PERMISSION = "camera.capture"
DEFAULT_TIMEOUT = 12.0

# Naming the device is how a laptop with two cameras (or a Windows machine whose
# default is an OBS virtual camera) picks the one facing the room.
DEVICE_ENV = "ULTRON_CAMERA_DEVICE"


class CameraUnavailable(RuntimeError):
    """No capture tool on this machine, or the device refused to answer."""


@dataclass
class CameraFrame:
    """One still frame, as JPEG bytes plus the data URL the model expects."""

    data: bytes
    width: int = 0
    height: int = 0
    backend: str = ""
    source: str = "camera"
    captured_at: float = field(default_factory=time.time)

    @property
    def size(self) -> int:
        return len(self.data)

    @property
    def data_url(self) -> str:
        encoded = base64.b64encode(self.data).decode("ascii")
        return f"data:image/jpeg;base64,{encoded}"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "width": self.width,
            "height": self.height,
            "bytes": self.size,
            "backend": self.backend,
            "source": self.source,
            "captured_at": self.captured_at,
        }


# ── the JPEG header ──────────────────────────────────────────────────────
# Markers that carry a length-prefixed segment, so a scan can skip them. SOI,
# EOI and the restart markers have no length and must not be skipped by one.
_STANDALONE = {0xD8, 0xD9, 0x01, *range(0xD0, 0xD8)}
_SOF = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}


def _jpeg_size(data: bytes) -> Tuple[int, int]:
    """Width and height from the first SOF segment, or ``(0, 0)``.

    Deliberately forgiving: a backend that returns an error page or a truncated
    file is a real case, and the caller wants to report "not an image", not to
    catch an ``IndexError`` from a parser that trusted its input.
    """
    if len(data) < 4 or data[0] != 0xFF or data[1] != 0xD8:
        return (0, 0)
    i = 2
    end = len(data)
    while i < end - 3:
        # A marker is 0xFF followed by a non-zero, non-0xFF type byte; fill
        # bytes (0xFF 0xFF) are legal between segments.
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker == 0xFF:
            i += 1
            continue
        if marker in _STANDALONE:
            i += 2
            continue
        if i + 4 > end:
            return (0, 0)
        length = (data[i + 2] << 8) | data[i + 3]
        if length < 2:
            return (0, 0)
        if marker in _SOF and i + 9 <= end:
            height = (data[i + 5] << 8) | data[i + 6]
            width = (data[i + 7] << 8) | data[i + 8]
            return (width, height)
        i += 2 + length
    return (0, 0)


def _looks_like_jpeg(data: bytes) -> bool:
    return len(data) > 128 and data[0] == 0xFF and data[1] == 0xD8 and data[-2:] == b"\xFF\xD9"


# ── backends ─────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Backend:
    """One way to get a frame out of this machine."""

    name: str
    argv: Sequence[str]
    outfile: bool = True       # writes to a path we give it, rather than stdout

    def command(self, path: Path) -> List[str]:
        return [part.replace("{out}", str(path)) for part in self.argv]


def _device() -> str:
    return os.environ.get(DEVICE_ENV, "").strip()


def iter_backends() -> Iterator[Backend]:
    """Every backend that could run here, best first.

    Ordered by what is most likely to work unattended. `ffmpeg` is first because
    it is the one tool that exists on all three platforms and takes the frame
    count directly; the others are single-shot utilities that are already
    installed on their platform by default often enough to be worth trying.
    """
    device = _device()

    if sys.platform == "win32":
        # DirectShow wants "video=<name>"; without a name it opens the default
        # device, which is what a person means by "the camera".
        target = f"video={device}" if device else "video=default"
        yield Backend(
            "ffmpeg-dshow",
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "dshow",
             "-i", target, "-frames:v", "1", "-y", "-q:v", "3", "{out}"],
        )
    elif sys.platform == "darwin":
        target = device or "0"
        yield Backend(
            "ffmpeg-avfoundation",
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "avfoundation",
             "-i", target, "-frames:v", "1", "-y", "-q:v", "3", "{out}"],
        )
        yield Backend("imagesnap", ["imagesnap", "-q", "{out}"])
    else:
        target = device or "/dev/video0"
        yield Backend(
            "ffmpeg-v4l2",
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "v4l2",
             "-i", target, "-frames:v", "1", "-y", "-q:v", "3", "{out}"],
        )
        yield Backend("fswebcam", ["fswebcam", "-q", "-r", "1280x720", "{out}"])


def _tool_present(argv: Sequence[str]) -> bool:
    exe = argv[0]
    return shutil.which(exe) is not None


def available() -> Dict[str, Any]:
    """Whether a frame can probably be taken, and by what.

    "Probably" is the honest word: a tool being on PATH says nothing about a
    camera being plugged in, and this function does not open the device to find
    out — doing so would light the camera light just to answer a question.
    """
    looked_for = sorted({b.argv[0] for b in iter_backends()})
    for backend in iter_backends():
        if _tool_present(backend.argv):
            return {"camera": True, "backend": backend.name, "looked_for": looked_for}
    return {"camera": False, "backend": "", "looked_for": looked_for}


def unavailable_reason() -> str:
    """A sentence a person can act on, naming what to install."""
    state = available()
    if state["camera"]:
        return ""
    if sys.platform == "win32":
        hint = "install ffmpeg (winget install Gyan.FFmpeg) or ffmpeg.exe on PATH"
    elif sys.platform == "darwin":
        hint = "install imagesnap (brew install imagesnap) or ffmpeg (brew install ffmpeg)"
    else:
        hint = "install ffmpeg (apt install ffmpeg) or fswebcam (apt install fswebcam)"
    return f"no camera capture tool found ({', '.join(state['looked_for'])}) — {hint}"


# ── capture ──────────────────────────────────────────────────────────────
def _run_backend(backend: Backend, timeout: float) -> bytes:
    """Run one backend and return its JPEG, or raise `CameraUnavailable`."""
    with tempfile.TemporaryDirectory(prefix="ultron-cam-") as tmp:
        path = Path(tmp) / "frame.jpg"
        argv = backend.command(path)
        try:
            proc = subprocess.run(
                argv,
                capture_output=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise CameraUnavailable(
                f"the camera did not answer within {timeout:.0f}s ({backend.name})"
            ) from exc
        except (OSError, ValueError) as exc:
            raise CameraUnavailable(f"cannot run {backend.name}: {exc}") from exc

        if backend.outfile:
            if not path.is_file():
                detail = (proc.stderr or proc.stdout or b"").decode("utf-8", "replace")
                raise CameraUnavailable(
                    f"{backend.name} produced no file" + (f": {detail.strip()[:200]}" if detail.strip() else "")
                )
            data = path.read_bytes()
        else:
            data = proc.stdout or b""

        if not _looks_like_jpeg(data):
            detail = (proc.stderr or b"").decode("utf-8", "replace").strip()[:200]
            raise CameraUnavailable(
                f"{backend.name} did not return a JPEG" + (f": {detail}" if detail else "")
            )
        return data


def capture(timeout: float = DEFAULT_TIMEOUT) -> CameraFrame:
    """Take one photo. The permission is checked before the device is touched.

    Every backend is tried in order rather than only the first that exists: an
    installed `ffmpeg` with no camera attached fails, and the right answer there
    is to try the next tool, not to report a broken machine.
    """
    require(PERMISSION)
    attempts: List[str] = []
    for backend in iter_backends():
        if not _tool_present(backend.argv):
            continue
        try:
            data = _run_backend(backend, timeout)
        except CameraUnavailable as exc:
            attempts.append(str(exc))
            continue
        width, height = _jpeg_size(data)
        frame = CameraFrame(data=data, width=width, height=height, backend=backend.name)
        # Record that a photo happened and how big it was — never the pixels,
        # and never where it was pointed.
        audit.record("camera.capture", width=width, height=height, bytes=frame.size, backend=backend.name)
        return frame

    if attempts:
        raise CameraUnavailable("; ".join(attempts))
    raise CameraUnavailable(unavailable_reason())


def save_frame(frame: CameraFrame, directory: Path | None = None) -> Path:
    """Write the frame to disk. Only ever on an explicit request."""
    target_dir = Path(directory) if directory else Path.home() / ".ultron" / "captures"
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(frame.captured_at))
    path = target_dir / f"camera-{stamp}.jpg"
    path.write_bytes(frame.data)
    audit.record("camera.saved", path=str(path), bytes=frame.size)
    return path


# ── describing ───────────────────────────────────────────────────────────
CAMERA_PROMPT = {
    "pl": (
        "Opisz dokładnie to, co widać na zdjęciu z kamery, pod kątem pytania. "
        "Jeśli na zdjęciu jest tekst, przepisz go dosłownie. Jeśli czegoś nie da "
        "się odczytać, powiedz czego, zamiast zgadywać."
    ),
    "en": (
        "Describe exactly what the camera photo shows, in line with the question. "
        "If there is text in the frame, transcribe it verbatim. If something "
        "cannot be read, say what rather than guessing."
    ),
}


def describe(
    question: str,
    llm: Any,
    *,
    language: str = "pl",
    frame: CameraFrame | None = None,
) -> Dict[str, Any]:
    """Answer a question about one photo, taking the photo if not given one.

    ``llm`` is the agent's provider. A provider without ``vision`` is a real
    case, not a bug: the local models have no image path, and the answer is a
    sentence saying so rather than a traceback.
    """
    if frame is None:
        try:
            frame = capture()
        except PermissionDenied:
            raise
        except CameraUnavailable as exc:
            return {"ok": False, "error": str(exc)}

    instruction = CAMERA_PROMPT.get(language, CAMERA_PROMPT["en"])
    prompt = f"{instruction}\n\nPYTANIE / QUESTION: {question or '—'}"
    try:
        answer = llm.vision(prompt, frame.data_url)
    except NotImplementedError:
        return {
            "ok": False,
            "error": "the active provider cannot read images; use a vision-capable model",
            "frame": frame.to_dict(),
        }
    except AttributeError:
        return {
            "ok": False,
            "error": "the active provider cannot read images; use a vision-capable model",
            "frame": frame.to_dict(),
        }
    except Exception as exc:
        return {
            "ok": False,
            "error": f"{type(exc).__name__}: {str(exc)[:300]}",
            "frame": frame.to_dict(),
        }
    audit.record("camera.described", question=question[:120], bytes=frame.size)
    return {"ok": True, "answer": answer, "frame": frame.to_dict()}
