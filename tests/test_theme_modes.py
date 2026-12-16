"""Light and dark are one palette away — in place, without a restart."""

from __future__ import annotations

import re

from ultron.gui import theme


class TestPaletteSwitching:
    def setup_method(self):
        theme.set_palette("dark")

    def test_the_default_is_the_calm_dark(self):
        assert theme.current_mode() == "dark"
        assert theme.BG == theme.DARK["BG"]

    def test_switching_moves_every_token_at_once(self):
        theme.set_palette("light")
        assert theme.BG == theme.LIGHT["BG"]
        assert theme.TEXT == theme.LIGHT["TEXT"]
        assert theme.CYAN == theme.LIGHT["CYAN"]
        assert theme.LIGHT["BG"] in theme.STYLESHEET
        theme.set_palette("dark")
        assert theme.DARK["BG"] in theme.STYLESHEET

    def test_an_unknown_mode_falls_back_to_dark(self):
        theme.set_palette("hologram")
        assert theme.current_mode() == "dark"

    def test_the_activity_colours_follow_the_palette(self):
        intent_dark = theme.event_colour("intent")
        theme.set_palette("light")
        intent_light = theme.event_colour("intent")
        assert intent_dark != intent_light
        assert intent_light == theme.CYAN

    def test_an_unknown_activity_still_renders_quietly(self):
        assert theme.event_colour("something-invented-later") == theme.MUTED

    def test_both_stylesheets_cover_the_same_rules(self):
        # A rule present in one theme and missing in the other is a control
        # that half-restyles when the user flips the switch. With every colour
        # value blanked out the two builds must be structurally identical.
        blank = lambda css: re.sub(r"#[0-9a-fA-F]{3,8}", "#", css)
        assert blank(theme.build_stylesheet(theme.DARK)) == blank(theme.build_stylesheet(theme.LIGHT))

    def test_resolve_mode_reads_the_system_or_takes_the_word(self):
        assert theme.resolve_mode("light") == "light"
        assert theme.resolve_mode("dark") == "dark"
        assert theme.resolve_mode("system") in ("dark", "light")
        assert theme.resolve_mode("nonsense") == "dark"
