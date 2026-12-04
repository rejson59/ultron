"""Screen vision: the frame is shrunk, the permission is enforced, nothing leaks."""

from __future__ import annotations

import base64

import pytest

from ultron import permissions, vision


@pytest.fixture()
def allowed(tmp_path, monkeypatch):
    from ultron.permissions import PermissionStore

    store = PermissionStore(tmp_path / "p.json")
    permissions.use_store(store)
    store.apply(["screen.capture"])
    yield store
    permissions.use_store(None)


class FakeImage:
    """A stand-in for a PIL image, so this runs without a display."""

    def __init__(self, width, height):
        self.size = (width, height)
        self.width = width
        self.height = height

    def resize(self, size, *_):
        return FakeImage(*size)

    def convert(self, _mode):
        return self


def test_encode_downscales_to_the_width_limit(monkeypatch):
    from PIL import Image

    big = Image.new("RGB", (3840, 2160), (12, 10, 8))
    frame = vision.encode(big)
    assert frame.width == vision.MAX_WIDTH
    assert frame.height == 720                  # aspect ratio kept
    assert frame.bytes <= vision.MAX_BYTES
    assert frame.data_url.startswith("data:image/jpeg;base64,")


def test_encode_produces_a_decodable_jpeg():
    from PIL import Image

    frame = vision.encode(Image.new("RGB", (800, 600), (255, 197, 96)))
    raw = base64.b64decode(frame.data_url.split(",", 1)[1])
    assert raw[:2] == b"\xff\xd8"               # JPEG SOI
    assert Image.open(__import__("io").BytesIO(raw)).size == (800, 600)


def test_capture_without_permission_touches_nothing(allowed, monkeypatch):
    allowed.revoke("screen.capture")
    called = {"grab": 0}

    def grab():
        called["grab"] += 1
        raise AssertionError("must not reach the screen")

    monkeypatch.setattr(vision, "grab_screen", grab)
    with pytest.raises(permissions.PermissionDenied):
        vision.capture()
    assert called["grab"] == 0


def test_capture_with_permission_returns_a_frame(allowed, monkeypatch):
    from PIL import Image

    monkeypatch.setattr(vision, "grab_screen", lambda: Image.new("RGB", (2560, 1440), (5, 5, 5)))
    frame = vision.capture()
    assert frame.width == vision.MAX_WIDTH
    assert frame.source == "screen"


def test_description_is_one_request_and_reports_failure_plainly(allowed, monkeypatch):
    from PIL import Image

    monkeypatch.setattr(vision, "grab_screen", lambda: Image.new("RGB", (100, 100), (0, 0, 0)))

    class Blind:
        def vision(self, *_):
            raise RuntimeError("model said no")

    result = vision.describe("co jest na ekranie", Blind())
    assert result["ok"] is False
    assert "RuntimeError" in result["error"]
    assert result["frame"]["width"] == 100


def test_a_provider_without_vision_is_explained_not_crashed(allowed, monkeypatch):
    from PIL import Image

    monkeypatch.setattr(vision, "grab_screen", lambda: Image.new("RGB", (100, 100), (0, 0, 0)))

    class TextOnly:
        pass

    result = vision.describe("cokolwiek", TextOnly())
    assert result["ok"] is False
    assert "does not support images" in result["error"]


def test_available_reports_the_backend():
    report = vision.available()
    assert set(report) >= {"screen", "backend", "headless", "max_width"}
