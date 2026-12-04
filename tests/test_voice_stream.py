"""Talking back must feel like a conversation, not a queue of recordings.

The important behaviours are that speech starts before the whole answer is
synthesised, that a new answer interrupts the old one, and that stopping is
immediate rather than at the end of the sentence.

No test here touches the network: the synthesizer is injected.
"""

from __future__ import annotations

import threading
import time

from ultron.voice import SpeakStream


class FakeSynth:
    """Stands in for edge-tts: yields small pieces, slowly, until told to stop."""

    def __init__(self, chunks: int = 3, delay: float = 0.01):
        self.chunks = chunks
        self.delay = delay
        self.sentences: list[str] = []
        self.emitted = 0

    def __call__(self, sentence: str):
        self.sentences.append(sentence)
        for index in range(self.chunks):
            if self.delay:
                time.sleep(self.delay)
            self.emitted += 1
            yield f"<{sentence}:{index}>".encode()


def test_sentences_are_split_punctuation_first():
    assert SpeakStream.sentences("Cześć! Jak leci? To trzy zdania. Koniec") == [
        "Cześć!",
        "Jak leci?",
        "To trzy zdania.",
        "Koniec",
    ]
    assert SpeakStream.sentences("   ") == []
    assert SpeakStream.sentences("Jedno bez kropki") == ["Jedno bez kropki"]


def test_audio_is_emitted_per_sentence_not_at_the_end():
    """The first sentence must be heard before the second is synthesised."""
    synth = FakeSynth(chunks=2, delay=0.0)
    heard: list[bytes] = []
    stream = SpeakStream(synth=synth).start("Pierwsze zdanie. Drugie zdanie.", on_chunk=heard.append)
    stream.wait(timeout=5)

    assert synth.sentences == ["Pierwsze zdanie.", "Drugie zdanie."]
    assert len(heard) == 4
    assert heard[0] == b"<Pierwsze zdanie.:0>"


def test_a_new_answer_interrupts_the_previous_one():
    """Saying something new must cancel what is still being said."""
    slow = FakeSynth(chunks=200, delay=0.01)  # a long utterance: 400 chunks in total
    stream = SpeakStream(synth=slow).start("Bardzo długie zdanie. I jeszcze jedno.")
    time.sleep(0.06)
    assert stream.speaking

    stream.start("Krótkie zdanie.")
    stream.wait(timeout=5)

    assert slow.sentences[-1] == "Krótkie zdanie."
    # Interrupted early: nowhere near the 400 chunks the whole reply would take.
    assert slow.emitted < 400, "the first utterance ran to completion instead of being cut off"


def test_stop_is_immediate_and_reports_whether_it_was_speaking():
    blocker = threading.Event()

    def hanging_synth(sentence: str):
        for _ in range(1000):
            if blocker.wait(0.01):
                return
            yield b"x"

    stream = SpeakStream(synth=hanging_synth).start("Długo. Bardzo długo.")
    time.sleep(0.05)
    assert stream.stop() is True
    blocker.set()
    stream.wait(timeout=3)
    assert stream.speaking is False
    assert stream.stop() is False, "a second stop must not claim it stopped anything"


def test_a_failing_sentence_does_not_end_the_reply():
    calls = {"n": 0}

    def flaky(sentence: str):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("backend hiccup")
        yield b"ok"

    heard: list[bytes] = []
    stream = SpeakStream(synth=flaky).start("Psuje się. Działa.", on_chunk=heard.append)
    stream.wait(timeout=5)

    assert heard == [b"ok"]


def test_nothing_to_say_finishes_quietly():
    synth = FakeSynth()
    stream = SpeakStream(synth=synth).start("")
    stream.wait(timeout=2)

    assert synth.sentences == []
    assert stream.speaking is False


def test_wait_returns_even_if_synthesis_is_slow():
    stream = SpeakStream(synth=FakeSynth(chunks=10, delay=0.05)).start("Trwa.")
    started = time.time()
    stream.wait(timeout=0.05)
    assert time.time() - started < 1.0, "wait(timeout) must honour the timeout"
    stream.stop()
