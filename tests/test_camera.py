"""The camera module, executed rather than only imported.

There is no webcam on a build machine and no camera tool in an empty container,
so every test here works on the two halves that can be checked honestly: the
JPEG header is parsed from real bytes, and the backend selection is driven by
a fake `subprocess` that fails in the ways real ones fail. The last thing a
camera module needs is a test that passes because the camera was absent.

The permission refusal is checked too, because a camera on a laptop is the most
sensitive thing this project touches after the screen, and "it asked first" is
the whole promise.
"""

from __future__ import annotations

import subprocess
import sys

import pytest

from ultron import camera


# ── a real JPEG header, built by hand ────────────────────────────────────
def _jpeg(width: int = 1280, height: int = 720, *, sof: int = 0xC0) -> bytes:
    """A minimal, structurally valid JPEG: SOI, APP0, SOF0, SOS, EOI.

    Not a decodable image — it is the header and the markers, which is exactly
    what `_jpeg_size` reads. Building it here rather than checking in a binary
    keeps the test honest about what it is testing.
    """
    app0 = b"\xFF\xE0" + (16).to_bytes(2, "big") + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof_data = (
        b"\x08"
        + height.to_bytes(2, "big")
        + width.to_bytes(2, "big")
        + b"\x03\x01\x11\x00\x02\x11\x01\x03\x11\x01"
    )
    sof_seg = bytes([0xFF, sof]) + (len(sof_data) + 2).to_bytes(2, "big") + sof_data
    sos = b"\xFF\xDA" + (8).to_bytes(2, "big") + b"\x01\x01\x00\x00\x3F\x00"
    filler = b"\x00" * 200
    return b"\xFF\xD8" + app0 + sof_seg + sos + filler + b"\xFF\xD9"


def test_the_size_comes_from_the_sof_header_not_from_decoding():
    """1280×720 is in the bytes; nothing here decodes an image."""
    assert camera._jpeg_size(_jpeg(1280, 720)) == (1280, 720)
    assert camera._jpeg_size(_jpeg(640, 480)) == (640, 480)


def test_a_progressive_jpeg_is_read_by_the_same_parser():
    """Phone cameras and some webcams produce SOF2, not SOF0.

    A parser that only knows 0xC0 reports 0×0 for those — and the size is shown
    to the user as evidence a photo happened.
    """
    assert camera._jpeg_size(_jpeg(1920, 1080, sof=0xC2)) == (1920, 1080)


def test_an_html_error_page_is_not_mistaken_for_a_photo():
    """A backend that fails often prints its error to stdout."""
    html = b"<html><body>Error: no such device</body></html>" * 20
    assert camera._jpeg_size(html) == (0, 0)
    assert camera._looks_like_jpeg(html) is False


def test_a_truncated_jpeg_reports_no_size_instead_of_raising():
    """A half-written file is a real backend failure; it must not be an exception."""
    full = _jpeg()
    # Cut before the SOF segment is complete. A cut after it is a truncated
    # image whose size is still known — and reporting the size is correct there.
    for cut in (2, 10, 25, 28):
        assert camera._jpeg_size(full[:cut]) == (0, 0), cut


def test_garbage_does_not_raise_from_the_header_parser():
    """Fuzz-ish: every prefix of a random-looking blob must be safe."""
    blob = bytes(range(256)) * 4
    for cut in range(0, 300, 7):
        width, height = camera._jpeg_size(blob[:cut])
        assert isinstance(width, int) and isinstance(height, int)


# ── backend selection ────────────────────────────────────────────────────
def test_the_backends_for_this_platform_are_the_ones_that_exist_here():
    names = [b.name for b in camera.iter_backends()]
    assert names, "no backend at all on any platform"
    if sys.platform == "win32":
        assert names[0] == "ffmpeg-dshow"
    elif sys.platform == "darwin":
        assert "imagesnap" in names
    else:
        assert names[0] == "ffmpeg-v4l2"
        assert "fswebcam" in names


def test_the_device_can_be_named(monkeypatch):
    """Two cameras on one laptop is normal; the env var picks one."""
    monkeypatch.setenv(camera.DEVICE_ENV, "USB Camera")
    first = next(camera.iter_backends())
    assert "USB Camera" in " ".join(first.argv)


def test_available_says_what_it_looked_for_when_it_finds_nothing(monkeypatch):
    """`{'camera': False}` alone is not actionable; the names are."""
    monkeypatch.setattr(camera.shutil, "which", lambda exe: None)
    state = camera.available()
    assert state["camera"] is False
    assert state["looked_for"], "no tools named; the message cannot be acted on"
    assert state["backend"] == ""


def test_available_does_not_open_the_device(monkeypatch):
    """Answering "is there a camera" must not light the camera light."""
    called = []
    monkeypatch.setattr(camera.subprocess, "run", lambda *a, **k: called.append(a))
    monkeypatch.setattr(camera.shutil, "which", lambda exe: f"/usr/bin/{exe}")
    camera.available()
    assert called == []


def test_the_reason_names_something_to_install(monkeypatch):
    monkeypatch.setattr(camera.shutil, "which", lambda exe: None)
    reason = camera.unavailable_reason()
    assert "ffmpeg" in reason or "imagesnap" in reason or "fswebcam" in reason
    assert "install" in reason


# ── capture ──────────────────────────────────────────────────────────────
def _fake_run(frames: dict, *, raises: Exception | None = None):
    """A stand-in for `subprocess.run` that writes a JPEG to the path it is given."""

    def run(argv, **kwargs):
        if raises is not None:
            raise raises
        out = argv[-1]
        data = frames.get(argv[0], b"")
        from pathlib import Path

        Path(out).write_bytes(data)
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    return run


def test_capture_asks_for_permission_before_it_touches_the_camera(monkeypatch):
    """The refusal has to come first, or the promise is decoration."""
    from ultron.permissions import PermissionStore, store as current

    touched = []
    monkeypatch.setattr(camera.subprocess, "run", lambda *a, **k: touched.append(a))

    def deny(self, permission):
        raise camera.PermissionDenied(permission)

    monkeypatch.setattr(PermissionStore, "require", deny)
    with pytest.raises(camera.PermissionDenied):
        camera.capture()
    assert touched == [], "the device was opened before consent was checked"
    assert current is not None


def test_a_capture_returns_the_frame_and_its_size(monkeypatch):
    monkeypatch.setattr(camera, "require", lambda permission: None)
    monkeypatch.setattr(camera.shutil, "which", lambda exe: f"/usr/bin/{exe}")
    monkeypatch.setattr(camera.subprocess, "run", _fake_run({"ffmpeg": _jpeg(1280, 720)}))

    frame = camera.capture()

    assert frame.width == 1280 and frame.height == 720
    assert frame.backend == "ffmpeg-v4l2"
    assert frame.data.startswith(b"\xFF\xD8")
    assert frame.data_url.startswith("data:image/jpeg;base64,")
    assert frame.to_dict()["width"] == 1280


def test_a_failing_backend_falls_through_to_the_next(monkeypatch):
    """An installed ffmpeg with no camera attached is the common case."""
    monkeypatch.setattr(camera, "require", lambda permission: None)
    monkeypatch.setattr(camera.shutil, "which", lambda exe: f"/usr/bin/{exe}")

    def run(argv, **kwargs):
        from pathlib import Path

        if argv[0] == "ffmpeg":
            raise camera.CameraUnavailable("no such device")
        Path(argv[-1]).write_bytes(_jpeg(640, 480))
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    monkeypatch.setattr(camera, "subprocess", type("m", (), {"run": staticmethod(run),
                                                             "CompletedProcess": subprocess.CompletedProcess,
                                                             "TimeoutExpired": subprocess.TimeoutExpired}))

    frame = camera.capture()
    assert frame.backend == "fswebcam"
    assert (frame.width, frame.height) == (640, 480)


def test_when_every_backend_fails_the_reasons_are_kept(monkeypatch):
    """One sentence naming each attempt beats "camera failed"."""
    monkeypatch.setattr(camera, "require", lambda permission: None)
    monkeypatch.setattr(camera.shutil, "which", lambda exe: f"/usr/bin/{exe}")

    def run(argv, **kwargs):
        raise camera.CameraUnavailable(f"{argv[0]} said no")

    monkeypatch.setattr(camera, "subprocess", type("m", (), {"run": staticmethod(run),
                                                             "CompletedProcess": subprocess.CompletedProcess,
                                                             "TimeoutExpired": subprocess.TimeoutExpired}))
    with pytest.raises(camera.CameraUnavailable) as caught:
        camera.capture()
    message = str(caught.value)
    assert "ffmpeg" in message and "fswebcam" in message


def test_a_timeout_is_reported_not_hung(monkeypatch):
    monkeypatch.setattr(camera, "require", lambda permission: None)
    monkeypatch.setattr(camera.shutil, "which", lambda exe: f"/usr/bin/{exe}")

    def run(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, kwargs.get("timeout", 1))

    monkeypatch.setattr(camera, "subprocess", type("m", (), {"run": staticmethod(run),
                                                             "CompletedProcess": subprocess.CompletedProcess,
                                                             "TimeoutExpired": subprocess.TimeoutExpired}))
    with pytest.raises(camera.CameraUnavailable) as caught:
        camera.capture(timeout=0.01)
    assert "did not answer" in str(caught.value)


def test_a_backend_that_writes_an_error_page_is_rejected(monkeypatch):
    """Exit code 0 with HTML in the file is how a broken driver fails."""
    monkeypatch.setattr(camera, "require", lambda permission: None)
    monkeypatch.setattr(camera.shutil, "which", lambda exe: f"/usr/bin/{exe}")
    monkeypatch.setattr(camera.subprocess, "run", _fake_run({"ffmpeg": b"<html>no</html>" * 20}))

    with pytest.raises(camera.CameraUnavailable) as caught:
        camera.capture()
    assert "did not return a JPEG" in str(caught.value)


# ── saving ───────────────────────────────────────────────────────────────
def test_saving_writes_the_bytes_and_a_path(tmp_path):
    frame = camera.CameraFrame(data=_jpeg(), width=1280, height=720, backend="test")
    path = camera.save_frame(frame, tmp_path)
    assert path.is_file()
    assert path.read_bytes() == frame.data
    assert path.suffix == ".jpg"


def test_the_data_url_is_the_bytes_and_nothing_else():
    frame = camera.CameraFrame(data=b"\xFF\xD8abc")
    assert frame.data_url == "data:image/jpeg;base64,/9hhYmM="


# ── describing ───────────────────────────────────────────────────────────
class _Vision:
    def __init__(self, answer="na zdjęciu jest etykieta", raises=None):
        self.answer = answer
        self.raises = raises
        self.calls = []

    def vision(self, prompt, data_url):
        self.calls.append((prompt, data_url))
        if self.raises:
            raise self.raises
        return self.answer


def test_describe_sends_the_frame_and_returns_the_answer():
    llm = _Vision()
    frame = camera.CameraFrame(data=_jpeg(), width=640, height=480)
    result = camera.describe("co mówi etykieta?", llm, frame=frame, language="pl")
    assert result["ok"] is True
    assert result["answer"] == "na zdjęciu jest etykieta"
    assert result["frame"]["width"] == 640
    assert llm.calls and "co mówi etykieta?" in llm.calls[0][0]
    assert llm.calls[0][1].startswith("data:image/jpeg;base64,")


def test_a_provider_without_vision_says_so_instead_of_raising():
    """The local models have no image path. That is a sentence, not a traceback."""
    llm = _Vision(raises=NotImplementedError("no images here"))
    result = camera.describe("co to jest?", llm, frame=camera.CameraFrame(data=_jpeg()))
    assert result["ok"] is False
    assert "vision" in result["error"]


def test_a_failing_model_call_is_reported_with_its_type():
    llm = _Vision(raises=RuntimeError("quota exceeded"))
    result = camera.describe("co to jest?", llm, frame=camera.CameraFrame(data=_jpeg()))
    assert result["ok"] is False
    assert "RuntimeError" in result["error"] and "quota" in result["error"]


def test_a_permission_refusal_is_not_swallowed_by_describe(monkeypatch):
    """`describe` catches camera failures; consent must still reach the caller."""
    def refuse(permission):
        raise camera.PermissionDenied(permission)

    monkeypatch.setattr(camera, "require", refuse)
    with pytest.raises(camera.PermissionDenied):
        camera.describe("co to jest?", _Vision())


# ── the command, and the README that describes it ────────────────────────
def test_the_camera_command_exists_and_asks_for_consent():
    """`ultron camera` is in the README, so it has to be in the parser.

    It was not, once: the section was written before the command, and the first
    run of `ultron camera --help` died with "invalid choice". A document that
    describes a command nobody can run is the same false claim as a tool list
    naming a tool the agent does not have.
    """
    from ultron import cli

    parsed = cli.build_parser().parse_args(["camera", "co mówi etykieta?", "--save"])
    assert parsed.func is cli.cmd_camera
    assert parsed.question == "co mówi etykieta?"
    assert parsed.save is True


def test_every_readme_camera_example_is_a_real_command():
    """Every `ultron camera ...` line in the README must survive argparse."""
    import re
    import shlex
    from pathlib import Path

    from ultron import cli

    readme = (Path(__file__).resolve().parent.parent / "README.md").read_text(encoding="utf-8")
    # Shell lines only — a line inside code spans is prose, not a command.
    lines = [line for line in re.findall(r"^ultron camera[^\n#]*", readme, re.M)
             if not line.startswith("`")]
    assert lines, "the README stopped mentioning the camera command"
    parser = cli.build_parser()
    for line in lines:
        assert parser.parse_args(shlex.split(line)[1:]).func is cli.cmd_camera, line


def test_the_camera_command_is_in_the_generated_reference():
    """The page's command list is generated, and the camera has to be in it."""
    from pathlib import Path

    html = (Path(__file__).resolve().parent.parent / "site" / "index.html").read_text(encoding="utf-8")
    block = html.split("<!-- BEGIN GENERATED COMMANDS -->", 1)[1].split(
        "<!-- END GENERATED COMMANDS -->", 1)[0]
    assert "<code>camera</code>" in block
