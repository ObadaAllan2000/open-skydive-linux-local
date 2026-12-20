"""Local speech: microphone capture (PipeWire) with end-of-speech detection, and
Whisper transcription through ONNX Runtime on the CPU (upstream's pinned,
hash-checked model files; nothing is sent anywhere).

Language: 'ar', 'en' or 'auto'. Forcing the language is more reliable for short
commands; 'auto' lets Whisper detect it (mixed Arabic/English speech is
transcribed in the detected main language, with English words often kept in
Latin script).
"""

from __future__ import annotations

import re

import os
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass

from openskydive.audio.local_speech import MODELS, model_dir
from openskydive.audio.utterance import heard_speech
from openskydive.audio.vad import EnergyVAD

RATE = 16000


class SpeechError(RuntimeError):
    pass


@dataclass
class Transcript:
    text: str
    language: str
    ms: float
    audio_s: float
    early: bool = False  # came from the pause-time pass


class Transcriber:
    """Loads once, transcribes one utterance at a time."""

    def __init__(self, spec: str = "whisper:small", threads: int = 4):
        if spec not in MODELS or MODELS[spec].kind != "whisper":
            raise SpeechError(f"Unknown speech model {spec!r}; use whisper:small or whisper:turbo.")
        folder = model_dir(spec)
        if not folder.is_dir() or not any(folder.iterdir()):
            raise SpeechError(f"Speech model {spec} is not downloaded. Run: skydive-local setup-models")
        import numpy as np
        import onnx_asr
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads
        opts.inter_op_num_threads = 1
        opts.log_severity_level = 3
        t0 = time.perf_counter()
        self.np = np
        self.spec = spec
        self.asr = onnx_asr.load_model("whisper", str(folder), quantization=MODELS[spec].variant, sess_options=opts,
                                       providers=["CPUExecutionProvider"])
        self.load_ms = (time.perf_counter() - t0) * 1000
        self._lock = threading.Lock()

    def transcribe(self, pcm: bytes, language: str = "auto", rate: int = RATE) -> Transcript:
        np = self.np
        wave = np.frombuffer(pcm[: len(pcm) // 2 * 2], np.int16).astype(np.float32) / 32768
        if rate != RATE and len(wave):
            at = np.arange(int(len(wave) * RATE / rate)) * rate / RATE
            wave = np.interp(at, np.arange(len(wave)), wave).astype(np.float32)
        audio_s = len(wave) / RATE
        if audio_s < 0.2 or not heard_speech(pcm, rate):
            return Transcript("", language, 0.0, audio_s)
        opts = {"language": language} if language in ("ar", "en") else {}
        with self._lock:
            t0 = time.perf_counter()
            text = str(self.asr.recognize(wave, sample_rate=RATE, **opts)).strip()
            ms = (time.perf_counter() - t0) * 1000
        return Transcript(_clean(text), language, ms, audio_s)


def load_transcriber(spec: str = "whisper:small", engine: str = "auto", log=None, personal: bool = True):
    """The fastest usable local engine: faster-whisper (CTranslate2 int8) on an NVIDIA GPU when
    it works here and the model is on disk, otherwise ONNX Runtime on the CPU. With `personal`,
    the model adapted to the user's voice (`skydive-local voice train`) is preferred if present."""
    if engine in ("auto", "faster-whisper") and spec == "whisper:small":
        try:
            from .stt_fast import FastTranscriber, cuda_available, model_ready

            gpu = cuda_available()
            if personal and model_ready("small-personal"):
                try:
                    return FastTranscriber("small-personal", device="cuda" if gpu else "cpu", prompt=True)
                except Exception as e:
                    if log:
                        log(f"personal speech model unavailable ({e}); using the standard one")
            if model_ready("small") and (gpu or engine == "faster-whisper"):
                return FastTranscriber("small", device="cuda" if gpu else "cpu", prompt=True)
        except Exception as e:  # fall back to the CPU engine, but say why
            if log:
                log(f"faster-whisper unavailable ({e}); using ONNX on the CPU")
    return Transcriber(spec)


# Whisper's common hallucinations on silence, breathing or background noise (compared normalized:
# lower-case, no punctuation, unified Arabic letters). Seen live: "You" ran a 6-step plan.
_JUNK = {
    "you", "thank you", "thanks", "thanks for watching", "thank you for watching", "bye", "bye bye", "so",
    "please subscribe", "subscribe", "music", "applause", "laughter", "silence", "the end", "you you",
    "شكرا", "شكرا لكم", "شكرا للمشاهده", "شكرا علي المشاهده", "اشترك في القناه", "اشتركوا في القناه",
    "لا تنسوا الاشتراك في القناه", "ترجمه نانسي قنقر", "موسيقي", "السلام عليكم ورحمه الله وبركاته",
    "مع السلامه", "الي اللقاء",
}


def _clean(text: str) -> str:
    from .textnorm import normalize

    t = text.strip()
    if not t.strip(".…♪-–— []()\"'"):
        return ""
    if normalize(re.sub(r"[\[\]()♪]", " ", t)) in _JUNK:
        return ""
    return t


def read_wav(path: str) -> tuple[bytes, int]:
    import wave

    with wave.open(path, "rb") as w:
        if w.getsampwidth() != 2:
            raise SpeechError("Expected 16-bit audio.")
        frames = w.readframes(w.getnframes())
        rate = w.getframerate()
        if w.getnchannels() == 2:
            import array

            a = array.array("h", frames)
            frames = array.array("h", ((a[i] + a[i + 1]) // 2 for i in range(0, len(a), 2))).tobytes()
        return frames, rate


class EarlyTranscriber:
    """Transcribe at each pause, in the background; reuse that result when the speaker
    indeed stopped there. Saves most of the end-of-speech wait (`silence_ms`).

    One pass runs at a time (they share the model). A pause while a pass is still running
    queues the newest audio, which starts as soon as that pass ends."""

    def __init__(self, transcriber, language: str):
        self.tr = transcriber
        self.language = language
        self._jobs: list[tuple[int, threading.Thread, list]] = []
        self._pending: bytes | None = None
        self._lock = threading.Lock()

    def on_pause(self, pcm: bytes) -> None:
        with self._lock:
            if self._jobs and self._jobs[-1][1].is_alive():
                self._pending = pcm
                return
            self._start(pcm)

    def _start(self, pcm: bytes) -> None:  # with the lock held
        box: list = []
        th = threading.Thread(target=self._run, args=(pcm, box), daemon=True)
        self._jobs.append((len(pcm), th, box))
        th.start()

    def _run(self, pcm: bytes, box: list) -> None:
        try:
            box.append(self.tr.transcribe(pcm, self.language))
        except Exception as e:  # the final pass reports errors
            box.append(e)
        with self._lock:
            if self._pending is not None:
                nxt, self._pending = self._pending, None
                self._start(nxt)

    def final(self, pcm: bytes, voice_end: int) -> "Transcript":
        while True:
            with self._lock:
                pend = self._pending
                job = next((j for j in reversed(self._jobs) if j[0] >= voice_end), None)
                running = self._jobs[-1][1] if self._jobs else None
            if job is not None:
                job[1].join()
                if job[2] and isinstance(job[2][0], Transcript):
                    r = job[2][0]
                    r.early = True
                    return r
                break
            if pend is not None and len(pend) >= voice_end and running is not None:
                running.join()  # the queued pass starts when this one ends
                continue
            break
        return self.tr.transcribe(pcm, self.language)


class Recorder:
    """Push-to-talk capture through `pw-record` (PipeWire) to raw 16 kHz mono.

    stop() ends it; with auto_stop=True it also ends by itself after the
    speaker has been silent for `silence_ms` (energy VAD), or at max_s."""

    def __init__(self, *, auto_stop: bool = True, silence_ms: int = 900, max_s: float = 30.0, on_level=None,
                 target: str = "", no_speech_s: float | None = 8.0, preroll_ms: int | None = None,
                 on_pause=None, pause_ms: int = 300):
        self.target = target  # a PipeWire source name; "" = the default microphone
        # Hands-free listening waits for speech indefinitely (no_speech_s=None) and keeps only
        # `preroll_ms` of audio before the speech starts, so Whisper never sees minutes of silence.
        self.no_speech_s = no_speech_s
        self.preroll_ms = preroll_ms
        self.auto_stop = auto_stop
        self.silence_ms = silence_ms
        self.max_s = max_s
        self.on_level = on_level
        # on_pause(pcm) is called (from the capture thread) once per pause, after `pause_ms` of
        # silence following speech, so transcription can start before the utterance is declared over.
        self.on_pause = on_pause
        self.pause_ms = pause_ms
        self.voice_end = 0  # buffer length at the last voiced chunk
        self.proc: subprocess.Popen | None = None
        self.buf = bytearray()
        self.done = threading.Event()
        self.heard = False
        self.error = ""
        self._thread: threading.Thread | None = None

    @staticmethod
    def available() -> str | None:
        if shutil.which("pw-record"):
            return "pw-record"
        if shutil.which("arecord"):
            return "arecord"
        return None

    def start(self) -> None:
        tool = self.available()
        if tool is None:
            raise SpeechError("No microphone recorder found (pw-record or arecord).")
        cmd = (["pw-record", "--rate", str(RATE), "--channels", "1", "--format", "s16"]
               + (["--target", self.target] if self.target else []) + ["-"] if tool == "pw-record"
               else ["arecord", "-q", "-r", str(RATE), "-c", "1", "-f", "S16_LE", "-t", "raw", "-"])
        try:
            self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        except OSError as e:
            raise SpeechError(f"Could not start the microphone: {e}") from e
        self._thread = threading.Thread(target=self._pump, daemon=True)
        self._thread.start()

    def _pump(self) -> None:
        vad = EnergyVAD(rate=RATE, hangover_ms=self.silence_ms, max_utterance_s=self.max_s)
        start = time.monotonic()
        chunk = RATE // 50 * 2  # 20 ms
        paused = False
        assert self.proc and self.proc.stdout
        try:
            while not self.done.is_set():
                data = self.proc.stdout.read(chunk)
                if not data:
                    break
                self.buf += data
                if self.on_level:
                    from openskydive.audio.vad import rms_dbfs

                    self.on_level(rms_dbfs(data))
                for ev in vad.feed(data):
                    if ev.kind == "start":
                        if not self.heard:
                            start = time.monotonic()  # max_s counts from the start of speech
                        self.heard = True
                    elif ev.kind == "end" and self.auto_stop and self.heard:
                        self.done.set()
                if self.heard and vad._active:
                    if vad.silence_ms == 0:
                        self.voice_end = len(self.buf)
                        paused = False
                    elif not paused and vad.silence_ms >= self.pause_ms and self.on_pause and not self.done.is_set():
                        paused = True
                        try:
                            self.on_pause(bytes(self.buf))
                        except Exception:
                            pass
                if self.preroll_ms is not None and not self.heard:
                    keep = RATE * 2 * self.preroll_ms // 1000
                    if len(self.buf) > keep * 4:
                        del self.buf[:len(self.buf) - keep]
                if self.heard and time.monotonic() - start > self.max_s:
                    break
                if not self.heard and self.no_speech_s is not None and time.monotonic() - start > max(self.max_s, self.no_speech_s):
                    break
                if self.auto_stop and not self.heard and self.no_speech_s is not None \
                        and time.monotonic() - start > self.no_speech_s:
                    break  # nothing said
        finally:
            self._kill()
            if self.proc and self.proc.stderr and not self.buf:
                self.error = self.proc.stderr.read().decode(errors="replace")[-400:]
            self.done.set()

    def _kill(self) -> None:
        p = self.proc
        if p and p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGINT)
                p.wait(timeout=2)
            except Exception:
                p.kill()

    def stop(self) -> bytes:
        self.done.set()
        self._kill()
        if self._thread:
            self._thread.join(timeout=3)
        if not self.buf and self.error:
            raise SpeechError("The microphone gave no audio: " + self.error.strip())
        return bytes(self.buf)

    def wait(self, timeout: float | None = None) -> bytes:
        self.done.wait(timeout)
        return self.stop()
