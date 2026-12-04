"""The live screen stream must report changes, not narration of a still image.

These tests use synthetic frames and never touch a real screen, so they run on
CI where no display exists at all.
"""

from __future__ import annotations

import pytest

from ultron import permissions, vision
from ultron.permissions import PermissionStore

pytest.importorskip("PIL")
from PIL import Image, ImageDraw  # noqa: E402


@pytest.fixture()
def granted(tmp_path, monkeypatch):
    store = PermissionStore(tmp_path / "permissions.json")
    store.grant_all()
    monkeypatch.setattr(permissions, "_default", store)
    monkeypatch.setenv("ULTRON_HOME", str(tmp_path))
    return store


def _frame(dialog: bool = False, title: str = "Ultron window") -> Image.Image:
    image = Image.new("RGB", (320, 200), (25, 25, 30))
    draw = ImageDraw.Draw(image)
    draw.text((10, 10), title, fill=(220, 220, 220))
    if dialog:
        draw.rectangle([40, 60, 280, 160], fill=(90, 35, 35))
        draw.text((60, 90), "Error: connection lost", fill=(255, 255, 255))
    return image


def _tick_with(stream: vision.ScreenStream, image: Image.Image, monkeypatch, force: bool = False):
    monkeypatch.setattr(vision, "grab_screen", lambda: image)
    stream._last_emit = 0.0  # bypass the interval, not the change detection
    return stream.tick(force=force)


def test_identical_frames_are_not_sent(granted, monkeypatch):
    stream = vision.ScreenStream(interval_s=0)
    first = _tick_with(stream, _frame(), monkeypatch)
    second = _tick_with(stream, _frame(), monkeypatch)

    assert first is not None and first["type"] == "frame"
    assert second is None, "a still screen must not be described over and over"
    assert stream.stats()["frames"] == 2
    assert stream.stats()["skipped"] == 1


def test_a_dialog_appearing_is_sent(granted, monkeypatch):
    stream = vision.ScreenStream(interval_s=0)
    _tick_with(stream, _frame(), monkeypatch)
    assert _tick_with(stream, _frame(), monkeypatch) is None

    event = _tick_with(stream, _frame(dialog=True), monkeypatch)
    assert event is not None
    assert event["changed"] > vision.CHANGE_THRESHOLD
    assert event["image"].startswith("data:image/jpeg;base64,")
    assert event["frames"] == 3


def test_force_sends_even_when_nothing_changed(granted, monkeypatch):
    stream = vision.ScreenStream(interval_s=0)
    _tick_with(stream, _frame(), monkeypatch)
    assert _tick_with(stream, _frame(), monkeypatch, force=True) is not None


def test_missing_backend_reports_unavailable_instead_of_raising(granted, monkeypatch):
    def boom():
        raise vision.VisionUnavailable("no screenshot tool on this box")

    monkeypatch.setattr(vision, "grab_screen", boom)
    stream = vision.ScreenStream(interval_s=0)
    stream._last_emit = 0.0
    event = stream.tick(force=True)

    assert event == {"type": "unavailable", "error": "no screenshot tool on this box"}


def test_capture_requires_permission(tmp_path, monkeypatch):
    store = PermissionStore(tmp_path / "permissions.json")
    store.grant_all()
    store.revoke("screen.capture")
    monkeypatch.setattr(permissions, "_default", store)
    monkeypatch.setattr(vision, "grab_screen", lambda: _frame())

    with pytest.raises(permissions.PermissionDenied):
        vision.capture()

    # And the stream must degrade to a sentence, not crash the socket thread.
    stream = vision.ScreenStream(interval_s=0)
    stream._last_emit = 0.0
    event = stream.tick(force=True)
    assert event["type"] == "unavailable"


def test_interval_is_never_zero(granted):
    assert vision.ScreenStream(interval_s=0).interval_s >= 0.25
    assert vision.ScreenStream(interval_s=5).interval_s == 5


def test_describe_is_ignored_without_a_model(granted):
    stream = vision.ScreenStream(interval_s=0, describe=True, llm=None)
    assert stream.describe is False
    assert stream.stats()["describing"] is False


def test_capture_failure_names_the_tool_and_the_cause(monkeypatch):
    """A bare "exit status 1" told the user nothing; the message must now explain."""
    import subprocess

    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/" + name if name == "import" else None)

    def boom(*args, **kwargs):
        raise subprocess.CalledProcessError(
            1, "import", stderr=b"import-im6.q16: unable to open X server `'"
        )

    monkeypatch.setattr(subprocess, "run", boom)
    with pytest.raises(vision.VisionUnavailable) as info:
        vision._grab_linux()

    message = str(info.value)
    assert "import" in message
    assert "wyświetlacz" in message or "X server" in message
    assert "exit status" not in message
