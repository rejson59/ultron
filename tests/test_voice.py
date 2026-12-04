"""Voice tests: every backend is mocked, so no audio device or network is needed."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from ultron import voice


@pytest.fixture(autouse=True)
def _no_real_engines(monkeypatch):
    """Make sure a developer machine's real TTS never speaks during tests."""

    def boom(*args, **kwargs):
        raise AssertionError("real TTS backend must not run in tests")

    monkeypatch.setattr(voice, "edge_speak", boom, raising=False)


def test_backend_list_is_honest_about_what_is_installed():
    backends = voice.TextToSpeech().available_backends()
    # A slim install may legitimately have none; what must never happen is a
    # backend being advertised that cannot be imported.
    import importlib.util

    mapping = {"edge_tts": "edge_tts", "pyttsx3": "pyttsx3", "gtts": "gtts"}
    for name in backends:
        module = mapping.get(name)
        if module:
            assert importlib.util.find_spec(module) is not None, name


def test_synthesize_falls_back_through_backends(tmp_path, monkeypatch):
    tts = voice.TextToSpeech(prefer=None)
    # Pin the backend list so the test does not depend on which extras are
    # installed in the environment running it.
    monkeypatch.setattr(voice.TextToSpeech, "available_backends", staticmethod(lambda: ["edge_tts", "pyttsx3", "gtts"]))

    def fail_edge(text, out, language):
        raise RuntimeError("no network")

    def fail_pyttsx3(text, out):
        raise RuntimeError("no espeak")

    def succeed_gtts(text, out, language):
        Path(out).write_bytes(b"ID3fake")
        return out

    monkeypatch.setattr(voice, "_edge_tts_save", fail_edge, raising=False)
    monkeypatch.setattr(voice, "_pyttsx3_save", fail_pyttsx3, raising=False)
    monkeypatch.setattr(voice, "_gtts_save", succeed_gtts, raising=False)
    target = tmp_path / "out.mp3"
    ok, result = tts.synthesize("cześć", out_path=target)
    assert ok is True, result
    assert result == str(target)
    assert tts.last_backend == "gtts"


def test_synthesize_reports_every_failure(tmp_path, monkeypatch):
    tts = voice.TextToSpeech()
    monkeypatch.setattr(voice.TextToSpeech, "available_backends", staticmethod(lambda: ["edge_tts", "pyttsx3", "gtts"]))

    def fail(name):
        def inner(*args, **kwargs):
            raise RuntimeError(name)

        return inner

    monkeypatch.setattr(voice, "_edge_tts_save", fail("edge"), raising=False)
    monkeypatch.setattr(voice, "_pyttsx3_save", fail("pyttsx3"), raising=False)
    monkeypatch.setattr(voice, "_gtts_save", fail("gtts"), raising=False)
    ok, error = tts.synthesize("x", out_path=tmp_path / "never.mp3")
    assert ok is False
    for name in ("edge", "pyttsx3", "gtts"):
        assert name in error


def test_synthesize_explains_a_slim_install(tmp_path, monkeypatch):
    monkeypatch.setattr(voice.TextToSpeech, "available_backends", staticmethod(lambda: []))
    ok, error = voice.TextToSpeech().synthesize("x", out_path=tmp_path / "x.mp3")
    assert ok is False
    assert "no TTS backend installed" in error


def test_empty_text_is_rejected_without_touching_backends(tmp_path):
    ok, error = voice.TextToSpeech().synthesize("   ", out_path=tmp_path / "x.mp3")
    assert ok is False and "nothing" in error


def test_wav_from_pcm_has_valid_header():
    pcm = struct.pack("<1600h", *([0] * 1600))
    wav = voice.wav_from_pcm(pcm, sample_rate=16000)
    assert wav[:4] == b"RIFF" and wav[8:12] == b"WAVE"
    assert len(wav) == 44 + len(pcm)


def test_detect_wake_word_ignores_silence():
    silence = struct.pack("<16000h", *([0] * 16000))
    heard, transcript, rms = voice.detect_wake_word(silence)
    assert heard is False and transcript == ""
    assert rms < 500


def test_detect_wake_word_transcribes_loud_audio(monkeypatch):
    loud = struct.pack("<16000h", *([8000] * 16000))

    class FakeTranscriber:
        def __init__(self, **kwargs):
            pass

        def transcribe_bytes(self, data, suffix=".wav"):
            return True, "Ultron, jaka jest pogoda?"

    monkeypatch.setattr(voice, "Transcriber", FakeTranscriber)
    heard, transcript, rms = voice.detect_wake_word(loud, energy_threshold=500)
    assert heard is True
    assert "ultron" in transcript.lower()
    assert rms > 500


def test_energy_gate_blocks_quiet_audio(monkeypatch):
    quiet = struct.pack("<16000h", *([100] * 16000))
    called = {"n": 0}

    class FakeTranscriber:
        def __init__(self, **kwargs):
            pass

        def transcribe_bytes(self, *a, **k):
            called["n"] += 1
            return True, "ultron"

    monkeypatch.setattr(voice, "Transcriber", FakeTranscriber)
    heard, _, _ = voice.detect_wake_word(quiet, energy_threshold=2000)
    assert heard is False
    # The gate must prevent the expensive transcription entirely.
    assert called["n"] == 0
