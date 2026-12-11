"""The audio meter: does it show the shape of the sound or just its volume?

Brahma's header has a nine-bar spectrum that moves when you talk. Ours had a halo
that grew with time, which tells you *how long* a turn has run and nothing about
whether the microphone hears anything. A meter fed by the wrong numbers is worse
than none: it looks like proof that the microphone works.
"""

from __future__ import annotations

import math
import struct

import pytest

from ultron.voice import spectrum_levels

SR = 16_000


def tone(freq: float, amplitude: int = 12_000, n: int = 512) -> bytes:
    return struct.pack(
        f"<{n}h", *[int(amplitude * math.sin(2 * math.pi * freq * i / SR)) for i in range(n)]
    )


def test_silence_is_every_band_at_zero():
    """A quiet room must not light the meter up.

    The Hann window is what makes this true: without it the block edges leak
    energy across the spectrum and silence looks like broadband noise.
    """
    levels = spectrum_levels(b"\x00\x00" * 512)
    assert len(levels) == 8
    assert all(level == 0.0 for level in levels), levels


def test_a_low_tone_lights_only_the_low_bands():
    levels = spectrum_levels(tone(200))
    assert max(levels[:3]) > 0.3, f"a 200 Hz tone barely registered: {levels}"
    assert max(levels[3:]) < 0.01, f"a 200 Hz tone leaked into the treble: {levels}"


def test_a_high_tone_lights_only_the_high_bands():
    levels = spectrum_levels(tone(5000))
    assert max(levels[5:]) > 0.03, f"a 5 kHz tone barely registered: {levels}"
    assert max(levels[:4]) < 0.001, f"a 5 kHz tone leaked into the bass: {levels}"


def test_the_peak_lands_in_the_band_that_covers_the_frequency():
    """The exact check, because the loose one did not catch a folded spectrum.

    An earlier version sampled every fourth point of the block. Decimating by
    four aliases everything above 2 kHz: a 5 kHz tone showed up as 1 kHz and lit
    band 4. A comparison of "low half vs high half" passed anyway.
    """
    # Band edges for 8 bands, 80 Hz to 8 kHz, from the same formula the code uses.
    low, high = 80.0, 8000.0
    edges = [low * (high / low) ** (i / 8) for i in range(9)]

    def band_of(freq: float) -> int:
        for index in range(8):
            if edges[index] <= freq < edges[index + 1]:
                return index
        return 7

    for freq in (200, 440, 1000, 3000, 5000):
        levels = spectrum_levels(tone(freq))
        peak = max(range(8), key=lambda i: levels[i])
        # One band of tolerance: a 512-sample window has a main lobe wide enough
        # to split a tone across the two bands it straddles (440 Hz sits on the
        # 450 Hz edge), which is what a real spectrum does. Being two bands off
        # is the failure mode — that is aliasing.
        assert abs(peak - band_of(freq)) <= 1, (
            f"{freq} Hz peaked in band {peak}, but it belongs to band {band_of(freq)}: "
            f"{[round(v, 4) for v in levels]}"
        )
        # And the energy must be *there*: a correct band full of zeros is not a meter.
        assert levels[band_of(freq)] > 0.02, (
            f"{freq} Hz left its own band dark: {[round(v, 4) for v in levels]}"
        )


def test_a_louder_sound_produces_taller_bars():
    quiet = spectrum_levels(tone(700, amplitude=2000))
    loud = spectrum_levels(tone(700, amplitude=20_000))

    assert sum(loud) > sum(quiet) * 3, f"the meter ignores loudness: quiet={quiet}, loud={loud}"


def test_every_level_is_within_zero_and_one():
    """A bar pinned at 1.0 says nothing; a level above it crashes the painter."""
    for amplitude in (1, 500, 8000, 32000):
        for freq in (120, 900, 4000, 7500):
            levels = spectrum_levels(tone(freq, amplitude=amplitude))
            assert all(0.0 <= level <= 1.0 for level in levels), (freq, amplitude, levels)


def test_a_block_shorter_than_the_window_is_handled():
    # The first block after pressing the button is a fraction of a window.
    short = tone(440, n=64)
    levels = spectrum_levels(short)
    assert len(levels) == 8
    assert all(0.0 <= level <= 1.0 for level in levels)


def test_empty_and_odd_length_input_returns_zeros_instead_of_raising():
    """A device that hands back a truncated block must not stop the meter."""
    assert spectrum_levels(b"") == [0.0] * 8
    assert spectrum_levels(b"\x01") == [0.0] * 8
    assert spectrum_levels(b"\x01\x02\x03") == [0.0] * 8


def test_the_number_of_bands_is_respected():
    assert len(spectrum_levels(tone(440), bands=4)) == 4
    assert len(spectrum_levels(tone(440), bands=16)) == 16


@pytest.mark.parametrize("freq", [150, 400, 1000])
def test_the_band_with_the_most_energy_follows_the_pitch(freq):
    """Monotonic on purpose: a rising tone must move the peak to the right.

    This is the property the bars exist to show. If a 150 Hz tone and a 1 kHz
    tone both peaked in band 0, the meter would be a volume indicator wearing a
    spectrum's clothes.
    """
    peaks = [max(range(8), key=lambda i: spectrum_levels(tone(f))[i]) for f in (150, 400, 1000)]
    assert peaks[0] <= peaks[1] <= peaks[2], f"the peak does not rise with pitch: {peaks}"
    assert peaks[0] < peaks[2], f"pitch does not move the peak at all: {peaks}"
