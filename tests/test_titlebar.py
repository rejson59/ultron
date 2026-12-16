"""The frameless window must answer Windows' hit-test the way Windows does."""

from __future__ import annotations

from ultron.gui.titlebar import HT_CODES, hit_test

W, H = 1000, 700


class TestHitTest:
    def test_the_corners_resize_in_the_right_direction(self):
        assert hit_test(1, 1, W, H) == "topleft"
        assert hit_test(W - 1, 1, W, H) == "topright"
        assert hit_test(1, H - 1, W, H) == "bottomleft"
        assert hit_test(W - 1, H - 1, W, H) == "bottomright"

    def test_the_edges_resize(self):
        assert hit_test(2, 300, W, H) == "left"
        assert hit_test(W - 2, 300, W, H) == "right"
        assert hit_test(500, 2, W, H) == "top"
        assert hit_test(500, H - 2, W, H) == "bottom"

    def test_the_title_row_is_the_caption(self):
        assert hit_test(400, 18, W, H) == "caption"

    def test_the_buttons_are_where_the_hand_goes(self):
        # 138 px zone, three 46 px cells: minimize, maximize, close.
        assert hit_test(W - 130, 18, W, H) == "minimize"
        assert hit_test(W - 84, 18, W, H) == "maximize"
        assert hit_test(W - 38, 18, W, H) == "close"

    def test_the_resize_border_wins_over_the_title_row(self):
        assert hit_test(400, 1, W, H) == "top"
        assert hit_test(500, 2, W, H) == "top"

    def test_everything_below_the_row_is_the_app(self):
        assert hit_test(500, 200, W, H) is None
        assert hit_test(W - 38, 200, W, H) is None

    def test_points_outside_are_client_not_a_crash(self):
        assert hit_test(-5, -5, W, H) == "client"
        assert hit_test(W + 5, 10, W, H) == "client"

    def test_every_answer_is_a_known_code(self):
        for x, y in [(1, 1), (500, 1), (500, 18), (W - 1, 300), (500, 300)]:
            part = hit_test(x, y, W, H)
            if part is not None:
                assert part in HT_CODES
