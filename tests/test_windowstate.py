"""Window geometry must survive a restart and land on a screen that exists."""

from __future__ import annotations

from ultron.gui.windowstate import clamp_rect, load, pack, save, unpack


FULL_HD = (0, 0, 1920, 1080)
SECOND = (1920, 0, 2560, 1440)


class TestClampRect:
    def test_a_visible_position_is_kept(self):
        rect = (100, 100, 800, 600)
        assert clamp_rect(rect, [FULL_HD]) == rect

    def test_a_window_on_a_monitor_that_disappeared_comes_back(self):
        # The second monitor is gone; the window still points at it.
        rect = (2200, 200, 800, 600)
        clamped = clamp_rect(rect, [FULL_HD])
        x, y, w, h = clamped
        assert x + w <= 1920 and y + h <= 1080
        # centred on the only screen left
        assert x == (1920 - 800) // 2 and y == (1080 - 600) // 2

    def test_a_sliver_is_not_enough(self):
        # 10 px of the window still touch the screen — not a usable position.
        rect = (-750, 100, 800, 600)
        clamped = clamp_rect(rect, [FULL_HD])
        assert clamped != rect
        assert clamp_rect((0, 100, 800, 600), [FULL_HD]) == (0, 100, 800, 600)

    def test_an_oversized_offscreen_window_is_shrunk_and_centred(self):
        clamped = clamp_rect((2200, 200, 3000, 2000), [FULL_HD])
        assert clamped == (0, 0, 1920, 1080)

    def test_an_oversized_but_visible_window_is_kept(self):
        # Windows allows windows larger than the screen; if the user wanted
        # one, restoring it smaller every start would fight them.
        rect = (0, 0, 3000, 2000)
        assert clamp_rect(rect, [FULL_HD]) == rect

    def test_no_screens_keeps_the_rect(self):
        assert clamp_rect((5, 5, 100, 100), []) == (5, 5, 100, 100)

    def test_the_second_monitor_still_counts(self):
        rect = (2200, 200, 800, 600)
        assert clamp_rect(rect, [FULL_HD, SECOND]) == rect


class TestRoundtrip:
    def test_pack_unpack_roundtrip(self):
        rect, maximized = unpack(pack((10, 20, 640, 480), True))
        assert rect == (10, 20, 640, 480) and maximized is True

    def test_save_load_roundtrip(self, tmp_path):
        path = tmp_path / "window.json"
        save(path, (1, 2, 3, 4), False)
        assert load(path) == ((1, 2, 3, 4), False)

    def test_a_corrupt_file_returns_nothing_not_a_crash(self, tmp_path):
        path = tmp_path / "window.json"
        path.write_text("{not json", encoding="utf-8")
        assert load(path) is None
        path.write_text('{"x": 1}', encoding="utf-8")
        assert load(path) is None

    def test_a_zero_sized_window_is_refused(self):
        assert unpack({"x": 0, "y": 0, "w": 0, "h": 100, "maximized": False}) is None

    def test_save_never_raises_on_an_unwritable_place(self, tmp_path):
        blocker = tmp_path / "file-not-dir"
        blocker.write_text("", encoding="utf-8")
        save(blocker / "window.json", (1, 2, 3, 4), False)  # must not raise
