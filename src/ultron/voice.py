"""Voice: speech synthesis, transcription and wake-word detection.

Backends are tried in order and each is optional — Ultron never refuses to
start because a voice package is missing:

Text to speech
    1. ``edge_tts``      — neural voices, needs network, free
    2. ``pyttsx3``       — offline, needs eSpeak (Linux) / SAPI (Windows) / NSSpeech (macOS)
    3. ``gtts``          — Google Translate voice, needs network
    If none work, ``speak()`` returns a clear error instead of silence.

Speech to text
    ``faster_whisper`` (CTranslate2) with a lazily downloaded model.
    Model choice is explicit (``tiny`` … ``large-v3``, default ``base``).

Wake word
    Energy-based frame gating + Whisper on candidate windows — no cloud
    keyword service, no always-on streaming to a third party.
"""

from __future__ import annotations

import asyncio
import io
import logging
import os
import re
import tempfile
import threading
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional, Tuple

logger = logging.getLogger("ultron.voice")


@dataclass
class VoiceInfo:
    backend: str
    detail: str


class TextToSpeech:
    """Say text out loud, preferring the best available neural voice."""

    def __init__(self, language: str = "pl-PL", prefer: Optional[str] = None):
        self.language = language
        self.prefer = prefer
        self.last_backend = ""

    # ── backend probing ────────────────────────────────────────────────
    def available(self) -> bool:
        """Whether anything can actually turn text into sound.

        The window needs this to decide whether the read-aloud toggle is a
        control or a dead button with a reason in its tooltip. `TextToSpeech`
        had no such method — `Transcriber` did — and calling it crashed the
        whole window at construction, which the screenshot job caught before
        anyone else saw it.
        """
        return bool(self.available_backends())

    @staticmethod
    def available_backends() -> List[str]:
        found = []
        for module, name in (("edge_tts", "edge_tts"), ("pyttsx3", "pyttsx3"), ("gtts", "gtts")):
            try:
                __import__(module)
                found.append(name)
            except Exception:
                continue
        if os.name == "nt":
            found.append("sapi")  # PowerShell speech, no dependency
        if os.name == "posix" and _which("say"):
            found.append("say")
        return found

    def synthesize(self, text: str, out_path: Optional[Path] = None) -> Tuple[bool, str]:
        """Render speech to an audio file. Returns (ok, path_or_error)."""
        text = (text or "").strip()
        if not text:
            return False, "nothing to say"
        out = Path(out_path) if out_path else Path(tempfile.mktemp(suffix=".mp3"))
        out.parent.mkdir(parents=True, exist_ok=True)
        backends = [self.prefer] if self.prefer else self.available_backends()
        errors: List[str] = []
        if not backends:
            # No engine at all (slim install). Say so explicitly: an empty error
            # message is a debugging trap.
            errors.append("no TTS backend installed (pip install 'ultron[voice]')")
        for backend in backends:
            if not backend:
                continue
            try:
                if backend == "edge_tts":
                    _edge_tts_save(text, out, self.language)
                elif backend == "pyttsx3":
                    _pyttsx3_save(text, out)
                elif backend == "gtts":
                    _gtts_save(text, out, self.language)
                elif backend == "sapi":
                    _sapi_save(text, out)
                elif backend == "say":
                    _say_save(text, out)
                else:
                    continue
                if out.exists() and out.stat().st_size > 0:
                    self.last_backend = backend
                    return True, str(out)
                errors.append(f"{backend}: produced no audio")
            except Exception as exc:
                errors.append(f"{backend}: {type(exc).__name__}: {str(exc)[:120]}")
                logger.debug("tts backend %s failed: %s", backend, exc)
        return False, "no speech backend succeeded: " + "; ".join(errors)

    def speak(self, text: str) -> Tuple[bool, str]:
        """Synthesize and play. Playback is best-effort."""
        ok, path_or_error = self.synthesize(text)
        if not ok:
            return False, path_or_error
        try:
            _play(Path(path_or_error))
        except Exception as exc:
            return True, f"audio at {path_or_error} (playback failed: {exc})"
        return True, path_or_error


class Transcriber:
    """Speech-to-text via faster-whisper, model loaded lazily."""

    def __init__(self, model_size: str = "base", device: str = "cpu", compute_type: str = "int8"):
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self._model = None

    def available(self) -> bool:
        try:
            import faster_whisper  # noqa: F401

            return True
        except Exception:
            return False

    @staticmethod
    def unavailable_reason() -> str:
        return "faster-whisper is not installed (pip install 'ultron[voice]')"

    def _load(self):
        if self._model is None:
            from faster_whisper import WhisperModel

            self._model = WhisperModel(self.model_size, device=self.device, compute_type=self.compute_type)
        return self._model

    def transcribe_file(self, path: Path, language: Optional[str] = None) -> Tuple[bool, str]:
        if not self.available():
            return False, "faster-whisper is not installed (pip install 'ultron[voice]')"
        try:
            segments, info = self._load().transcribe(str(path), language=language, vad_filter=True)
            text = " ".join(seg.text.strip() for seg in segments).strip()
            return True, text
        except Exception as exc:
            return False, f"transcription failed: {type(exc).__name__}: {exc}"

    def transcribe_bytes(self, data: bytes, suffix: str = ".wav", language: Optional[str] = None) -> Tuple[bool, str]:
        tmp = Path(tempfile.mktemp(suffix=suffix))
        tmp.write_bytes(data)
        try:
            return self.transcribe_file(tmp, language)
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass


class SpeakStream:
    """Speak text in a background thread, sentence by sentence, and stop on cue.

    Three things make this usable in conversation rather than merely correct:
    the caller returns immediately, audio starts with the first sentence instead
    of the last, and saying something new cancels what is still being said.
    """

    def __init__(self, language: str = "pl-PL", synth=None):
        self.language = language
        self._stopped = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.spoken = 0
        self.cancelled = False
        # The first error, kept: a stream that silently says nothing is
        # indistinguishable from a stream that was never asked to speak.
        self.last_error = ""
        # Injectable so tests never touch the network.
        self._injected = synth is not None
        self._synth = synth if synth is not None else (
            lambda text: _edge_tts_stream(text, self.language)
        )

    # ── control ────────────────────────────────────────────────────────
    def available(self) -> bool:
        """Whether *this* stream can produce sound, not whether TTS can at all.

        `SpeakStream` streams through edge-tts, which needs the package and the
        network. `TextToSpeech.available()` answers about its own three backends
        — one of which is `sapi` on Windows, requiring no network — so the window
        enabled "read aloud" on a machine where every syllable would fail and
        nothing would be said, with no message. The two questions are different
        and were being answered by the same call.
        """
        if self._injected:
            return True
        try:
            import edge_tts  # noqa: F401
        except Exception:
            return False
        # The package being installed is not the same as the service being
        # reachable, but a reachability probe here costs up to a second of window
        # start and can still be wrong — this sandbox accepts the TCP connection
        # and fails the TLS handshake, so the probe answers yes either way. The
        # honest check is the first sentence: `start()` reports what happened and
        # the window reacts. A probe that cannot tell the two cases apart would
        # only add a delay to every launch.
        return True

    @property
    def unavailable_reason(self) -> str:
        return (
            "streaming speech needs edge-tts and a network connection "
            "(pip install 'ultron[voice]'); the settings dialog's text-to-speech "
            "may still work"
        )

    def start(self, text: str, on_chunk=None) -> "SpeakStream":
        previous = self._thread
        if previous and previous.is_alive():
            self.cancelled = True
            self._stopped.set()
            # Let the old thread notice before the new one begins, otherwise both
            # talk at once. Bounded: a wedged backend must not block the reply.
            previous.join(timeout=0.2)
        # A fresh event per utterance. Reusing one object means start() clears the
        # flag the previous thread is still checking, and the old reply resumes.
        self._stopped = threading.Event()
        self.cancelled = False
        self._thread = threading.Thread(
            target=self._run, args=(text, on_chunk, self._stopped), daemon=True, name="ultron-speak"
        )
        self._thread.start()
        return self

    def stop(self) -> bool:
        """Ask the current utterance to stop. Returns True if one was running."""
        running = bool(self._thread and self._thread.is_alive())
        if running:
            self.cancelled = True
        self._stopped.set()
        return running

    def wait(self, timeout: Optional[float] = None) -> None:
        if self._thread:
            self._thread.join(timeout)

    @property
    def speaking(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    # ── internals ──────────────────────────────────────────────────────
    @staticmethod
    def sentences(text: str) -> List[str]:
        """Split into speakable pieces so the first words leave immediately."""
        pieces = re.split(r"(?<=[.!?…])\s+", (text or "").strip())
        return [p.strip() for p in pieces if p.strip()]

    def _run(self, text: str, on_chunk, stop: threading.Event) -> None:
        # ``stop`` is bound to this utterance. Reading self._stopped would make a
        # cancelled reply keep talking after start() replaced the event.
        try:
            for sentence in self.sentences(text):
                if stop.is_set():
                    return
                try:
                    for chunk in self._synth(sentence):
                        if stop.is_set():
                            return
                        self.spoken += len(chunk)
                        if on_chunk:
                            on_chunk(chunk)
                except Exception as exc:  # one bad sentence must not end the reply
                    logger.debug("speak chunk failed: %s", exc)
                    if not self.last_error:
                        self.last_error = f"{type(exc).__name__}: {str(exc)[:160]}"
        finally:
            stop.set()


def detect_wake_word(
    audio: bytes,
    wake_word: str = "ultron",
    model_size: str = "base",
    energy_threshold: int = 500,
) -> Tuple[bool, str, float]:
    """Heuristic gate: is the wake word in this short clip?

    Returns (heard, transcript, rms_energy). The energy gate runs first so
    silence never touches the model — that keeps a listening loop cheap and
    auditable: we can state exactly how much audio was transcribed.
    """
    energy = _rms(audio)
    if energy < energy_threshold:
        return False, "", energy
    transcriber = Transcriber(model_size=model_size)
    ok, text = transcriber.transcribe_bytes(audio)
    if not ok:
        return False, text, energy
    heard = wake_word.lower() in (text or "").lower()
    return heard, text, energy


# ── backends ────────────────────────────────────────────────────────────
def _edge_tts_save(text: str, out: Path, language: str) -> None:
    import edge_tts

    voice = os.environ.get("ULTRON_TTS_VOICE") or _voice_for(language)

    async def _run():
        communicate = edge_tts.Communicate(text, voice)
        await communicate.save(str(out))

    asyncio.run(_run())


def _edge_tts_stream(text: str, language: str):
    """Yield MP3 bytes from edge-tts as they arrive.

    The blocking ``save`` used elsewhere waits for the whole file, which for a
    sentence means silence followed by a burst. Talking back needs the first
    audio much sooner than that.
    """
    import asyncio

    import edge_tts

    voice = os.environ.get("ULTRON_TTS_VOICE") or _voice_for(language)

    async def _run():
        communicate = edge_tts.Communicate(text, voice)
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio" and chunk.get("data"):
                yield chunk["data"]

    async def _pump(queue: "asyncio.Queue"):
        try:
            async for piece in _run():
                queue.put_nowait(piece)
        finally:
            queue.put_nowait(None)

    def generator():
        loop = asyncio.new_event_loop()
        queue: "asyncio.Queue" = asyncio.Queue()
        try:
            task = loop.create_task(_pump(queue))
            while True:
                item = loop.run_until_complete(queue.get())
                if item is None:
                    break
                yield item
            loop.run_until_complete(task)
        finally:
            loop.close()

    return generator()


def _voice_for(language: str) -> str:
    mapping = {
        "pl": "pl-PL-MarekNeural",
        "en": "en-US-AndrewNeural",
        "de": "de-DE-KillianNeural",
        "es": "es-ES-AlvaroNeural",
        "fr": "fr-FR-HenriNeural",
        "it": "it-IT-DiegoNeural",
    }
    return mapping.get(language.split("-")[0].lower(), "en-US-AndrewNeural")


def _pyttsx3_save(text: str, out: Path) -> None:
    import pyttsx3

    engine = pyttsx3.init()
    engine.save_to_file(text, str(out))
    engine.runAndWait()


def _gtts_save(text: str, out: Path, language: str) -> None:
    from gtts import gTTS

    tts = gTTS(text=text, lang=language.split("-")[0].lower())
    tts.save(str(out))


def _sapi_save(text: str, out: Path) -> None:
    import subprocess

    escaped = text.replace("'", "''")
    script = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        f"$s.SetOutputToWaveFile('{out}'); $s.Speak('{escaped}'); $s.Dispose()"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", script], check=True, timeout=60, capture_output=True)


def _say_save(text: str, out: Path) -> None:
    import subprocess

    aiff = out.with_suffix(".aiff")
    subprocess.run(["say", "-o", str(aiff), text], check=True, timeout=60)
    out.write_bytes(aiff.read_bytes())


def _play(path: Path) -> None:
    import subprocess
    import sys

    if sys.platform.startswith("win"):
        os.startfile(str(path))  # type: ignore[attr-defined]
        return
    for player, args in (("afplay", [str(path)]), ("mpv", ["--no-video", str(path)]), ("ffplay", ["-nodisp", "-autoexit", str(path)]), ("aplay", [str(path)])):
        if _which(player):
            subprocess.run([player, *args], check=False, timeout=300)
            return
    raise RuntimeError("no audio player found (afplay/mpv/ffplay/aplay)")


def _which(name: str) -> Optional[str]:
    from shutil import which

    return which(name)


def _rms(pcm_bytes: bytes) -> float:
    """Root-mean-square of 16-bit little-endian PCM."""
    if not pcm_bytes:
        return 0.0
    import array
    import math

    samples = array.array("h")
    usable = len(pcm_bytes) - (len(pcm_bytes) % 2)
    samples.frombytes(pcm_bytes[:usable])
    if not samples:
        return 0.0
    return math.sqrt(sum(s * s for s in samples) / len(samples))


def wav_from_pcm(pcm: bytes, sample_rate: int = 16000, channels: int = 1) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return buffer.getvalue()


def iter_voices() -> Iterable[str]:
    for backend in TextToSpeech.available_backends():
        yield backend


class Microphone:
    """Capture speech from the default input device, with a silence stop.

    The rest of this module could talk and transcribe bytes but had nothing that
    produced those bytes: a conversation needs a microphone, and a microphone
    that only stops when the person says so is a button, not a conversation.

    The device is injectable (`stream_factory`) because the tests have no sound
    card and because a wrong-selected device should be replaceable without
    monkeypatching a library. When `sounddevice` is missing, `available()` says
    so and `record()` returns that sentence instead of raising — a window that
    crashes because a package is absent is worse than one that explains.
    """

    def __init__(
        self,
        sample_rate: int = 16_000,
        channels: int = 1,
        stream_factory=None,
        block_ms: int = 30,
    ):
        self.sample_rate = sample_rate
        self.channels = channels
        self.block_ms = block_ms
        self._stream_factory = stream_factory
        # The most recent block, so a meter can draw what is being heard while
        # the recording is still running. Guarded by a lock because the recorder
        # thread writes it and the GUI thread reads it.
        self._latest = b""
        self._latest_lock = threading.Lock()

    def available(self) -> bool:
        if self._stream_factory is not None:
            return True
        try:
            import sounddevice  # noqa: F401

            return True
        except Exception:
            return False

    @staticmethod
    def unavailable_reason() -> str:
        return "sounddevice is not installed (pip install 'ultron[voice]')"

    def latest_pcm(self) -> bytes:
        """The last block captured, empty when nothing is recording.

        A meter has to see the audio *while* it is being recorded; the return
        value of `record()` arrives when the clip is over, which is too late for
        a bar to move.
        """
        with self._latest_lock:
            return self._latest

    def clear_latest(self) -> None:
        with self._latest_lock:
            self._latest = b""

    def _blocksize(self) -> int:
        return max(1, int(self.sample_rate * self.block_ms / 1000))

    def record(
        self,
        max_seconds: float = 15.0,
        silence_seconds: float = 1.2,
        energy_threshold: int = 400,
        should_stop=None,
    ) -> Tuple[bool, bytes | str]:
        """Record until the speaker pauses, the limit is hit, or `should_stop`.

        Returns ``(True, pcm_bytes)`` or ``(False, human_readable_reason)``.
        Silence before the first word does not end the recording — pressing a
        button and pausing for a breath must not produce an empty clip — so the
        silence clock only starts once something has been heard.
        """
        if not self.available():
            return False, self.unavailable_reason()

        factory = self._stream_factory
        if factory is None:
            import sounddevice

            factory = sounddevice.RawInputStream

        chunks: List[bytes] = []
        heard_speech = False
        silent_blocks = 0
        silence_blocks_needed = max(1, int(silence_seconds * 1000 / self.block_ms))
        max_blocks = max(1, int(max_seconds * 1000 / self.block_ms))
        blocksize = self._blocksize()

        try:
            stream = factory(
                samplerate=self.sample_rate,
                blocksize=blocksize,
                channels=self.channels,
                dtype="int16",
            )
        except Exception as exc:
            return False, f"cannot open the microphone: {type(exc).__name__}: {exc}"

        try:
            stream.start()
            for _ in range(max_blocks):
                if should_stop is not None and should_stop():
                    break
                data, _overflowed = stream.read(blocksize)
                raw = bytes(data)
                chunks.append(raw)
                with self._latest_lock:
                    self._latest = raw
                if _rms(raw) >= energy_threshold:
                    heard_speech = True
                    silent_blocks = 0
                elif heard_speech:
                    silent_blocks += 1
                    if silent_blocks >= silence_blocks_needed:
                        break
        except Exception as exc:
            return False, f"recording failed: {type(exc).__name__}: {exc}"
        finally:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass

        if not heard_speech:
            return False, "no speech heard — nothing was loud enough to transcribe"
        return True, b"".join(chunks)


def spectrum_levels(
    pcm_bytes: bytes,
    bands: int = 8,
    sample_rate: int = 16_000,
    window: int = 512,
) -> List[float]:
    """Split one block of PCM into `bands` energy levels, each 0.0–1.0.

    A microphone meter that only shows loudness cannot tell speech from a door
    closing. This is a real spectrum: a Hann window, a discrete Fourier transform
    over a small number of bands, and each band's magnitude scaled against a
    reference so the result is comparable from block to block.

    No numpy: eight bands over 512 samples is a few thousand arithmetic
    operations, and a 40 ms timer has time for it. Adding a 15 MB dependency to
    draw eight bars would be the wrong trade.

    Bands are spread logarithmically — human hearing is not linear, and eight
    equal-width bins over 0–8 kHz would put seven of them in the treble where
    speech has almost nothing.
    """
    import array
    import cmath
    import math

    levels = [0.0] * max(1, bands)
    usable = len(pcm_bytes) - (len(pcm_bytes) % 2)
    if usable < 4:
        return levels
    samples = array.array("h")
    samples.frombytes(pcm_bytes[:usable])
    if len(samples) > window:
        samples = samples[-window:]
    count = len(samples)
    if count < 8:
        return levels

    # Hann window: without it, the block edges leak energy into every band and
    # silence looks like broadband noise.
    hann = [0.5 - 0.5 * math.cos(2 * math.pi * i / (count - 1)) for i in range(count)]
    windowed = [samples[i] * hann[i] for i in range(count)]

    nyquist = sample_rate / 2.0
    # Logarithmic edges from 80 Hz to the Nyquist frequency.
    low, high = 80.0, max(nyquist, 160.0)
    span = len(levels)
    edges = [low * (high / low) ** (i / span) for i in range(span + 1)]

    for band in range(len(levels)):
        f_lo, f_hi = edges[band], edges[band + 1]
        # Bin range for this band, at least one bin wide.
        k_lo = max(1, int(f_lo * count / sample_rate))
        k_hi = max(k_lo + 1, int(f_hi * count / sample_rate))
        energy = 0.0
        # The DFT is evaluated only at the bins this band needs, over every
        # sample. An earlier version sampled every 4th point to save time and it
        # folded the spectrum: a 5 kHz tone appeared at 1 kHz, in band 4, because
        # decimating by 4 moves anything above 2 kHz. A bar that points at the
        # wrong frequency is worse than no bar.
        for k in range(k_lo, min(k_hi, count // 2)):
            angle = -2j * math.pi * k / count
            total = 0j
            for n in range(count):
                total += windowed[n] * cmath.exp(angle * n)
            energy += abs(total)
        bins = max(1, min(k_hi, count // 2) - k_lo)
        magnitude = energy / bins / max(1, count)
        # 32768 is full scale; a speech peak sits well under it. The reference is
        # empirical and capped, because a bar pinned at 1.0 says nothing.
        level = magnitude / 900.0
        levels[band] = max(0.0, min(1.0, level))
    return levels
