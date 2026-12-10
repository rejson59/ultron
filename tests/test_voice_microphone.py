"""The microphone: does it stop when the person stops talking?

The interesting behaviour is not "it reads samples". It is the silence gate:
a recording that ends on the first quiet block cuts the speaker off before the
first word, and one that never ends fills the disk while the window waits.
"""

from __future__ import annotations

import struct

import pytest

from ultron.voice import Microphone


class FakeStream:
    """A stream that hands back prepared blocks and records how it was used."""

    def __init__(self, blocks, fail_after=None):
        self._blocks = list(blocks)
        self._i = 0
        self._fail_after = fail_after
        self.started = False
        self.stopped = False
        self.closed = False
        self.reads = 0

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def close(self):
        self.closed = True

    def read(self, frames):
        self.reads += 1
        if self._fail_after is not None and self.reads > self._fail_after:
            raise RuntimeError("device unplugged")
        if self._i >= len(self._blocks):
            return b"\x00\x00" * frames, False
        block = self._blocks[self._i]
        self._i += 1
        return block, False


def loud(frames=480, amplitude=3000):
    return struct.pack(f"<{frames}h", *([amplitude] * frames))


def quiet(frames=480):
    return b"\x00\x00" * frames


def mic_with(stream):
    return Microphone(sample_rate=16_000, block_ms=30, stream_factory=lambda **_: stream)


def test_leading_silence_does_not_end_the_recording_before_the_first_word():
    # Six quiet blocks, then speech, then enough quiet to stop. The silence
    # clock must not have started during the first six — a person who presses
    # the button and takes a breath must still be recorded.
    blocks = [quiet()] * 6 + [loud()] * 3 + [quiet()] * 4
    stream = FakeStream(blocks)
    ok, result = mic_with(stream).record(silence_seconds=0.09, max_seconds=5)

    assert ok is True, result
    # Six quiet, three loud, then the gate needs three quiet blocks (0.09 s at
    # 30 ms) to fire: twelve blocks, and every one of them in the clip. A gate
    # that started on the leading silence would have stopped at six.
    assert stream.reads == 12, f"read {stream.reads} blocks, expected the clip to run on"
    assert len(result) == 12 * len(quiet()), "did not keep every block it read"


def test_it_stops_after_the_speaker_pauses():
    # Silence for 1.2 s at 30 ms blocks is 40 blocks. A stream that stays loud
    # forever must be cut by that pause, not by max_seconds.
    blocks = [loud()] * 3 + [quiet()] * 40 + [loud()] * 200
    stream = FakeStream(blocks)
    ok, _data = mic_with(stream).record(silence_seconds=1.2, max_seconds=60)

    assert ok is True
    assert stream.reads <= 45, f"read {stream.reads} blocks, kept going past the pause"
    assert stream.stopped and stream.closed, "the device was left open"


def test_a_silent_recording_is_an_error_not_an_empty_clip():
    # Returning b"" here would send an empty prompt to the model, which answers
    # it — confidently, and about nothing.
    stream = FakeStream([quiet()] * 5)
    ok, reason = mic_with(stream).record(max_seconds=0.15, silence_seconds=0.09)

    assert ok is False
    assert "speech" in reason.lower()
    assert stream.closed, "failed recording leaked the device"


def test_the_limit_ends_a_recording_that_never_stops_talking():
    stream = FakeStream([loud()] * 1000)
    ok, _data = mic_with(stream).record(max_seconds=0.3, silence_seconds=5)

    assert ok is True
    assert stream.reads <= 11, f"max_seconds ignored: read {stream.reads} blocks"


def test_a_caller_can_stop_it_from_outside():
    stream = FakeStream([loud()] * 1000)
    calls = {"n": 0}

    def stop_after_two():
        calls["n"] += 1
        return calls["n"] > 2

    ok, _data = mic_with(stream).record(max_seconds=30, should_stop=stop_after_two)
    assert ok is True
    assert stream.reads <= 4, "should_stop did not interrupt"
    assert stream.closed


def test_a_device_that_falls_over_mid_recording_is_reported_in_words():
    stream = FakeStream([loud()] * 100, fail_after=3)
    ok, reason = mic_with(stream).record(max_seconds=5)

    assert ok is False
    assert "unplugged" in reason
    assert stream.closed, "the device stayed open after a read error"


def test_without_the_backend_it_explains_instead_of_raising():
    mic = Microphone()
    if mic.available():  # pragma: no cover - the dev machine may have one
        pytest.skip("sounddevice is installed here")

    ok, reason = mic.record(max_seconds=1)
    assert ok is False
    assert "sounddevice" in reason
    assert "pip install" in reason


def test_the_microphone_reports_itself_available_when_a_stream_is_injected():
    # `available()` must answer about the thing it will actually use, not about
    # a package that an injected device made irrelevant.
    mic = mic_with(FakeStream([]))
    assert mic.available() is True
    assert mic._blocksize() == 480
