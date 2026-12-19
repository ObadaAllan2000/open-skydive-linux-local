"""Whisper through CTranslate2 (faster-whisper): int8 on the CPU or the NVIDIA GPU.

Same interface as stt.Transcriber. Everything runs locally; models are read
from local files only (download them once with `skydive-local speech-model
install fw:<size>`), so nothing is fetched while transcribing.
"""

from __future__ import annotations

import ctypes
import glob
import os
import site
import threading
import time
from pathlib import Path

from openskydive.audio.utterance import heard_speech

from .stt import RATE, SpeechError, Transcript, _clean

# Short vocabulary prompts: Whisper treats the prompt as preceding text, which
# nudges spelling of the words commands use (app names, verbs) without
# forcing them. Kept short: long prompts slow decoding and invite echoes.
# English only: measured on the command corpus it helps English (23 -> 27 of 33), while an
# Arabic prompt made the model echo prompt phrases ("خذ لقطة شاشة") into unrelated commands.
PROMPTS = {
    "en": "Open the calculator, click the button, type, scroll down, go back, close the window, volume up.",
}

_CUDA_READY: bool | None = None


def _preload_cuda_libs() -> bool:
    """Make the pip-installed CUDA 12 / cuDNN 9 libraries visible to CTranslate2.

    The wheels ship them under site-packages/nvidia/*/lib, which the dynamic
    loader doesn't search; load them by absolute path (no system change)."""
    global _CUDA_READY
    if _CUDA_READY is not None:
        return _CUDA_READY
    roots = [Path(p) / "nvidia" for p in site.getsitepackages() + [site.getusersitepackages()]]
    wanted = ["cuda_runtime/lib/libcudart.so.12", "cublas/lib/libcublasLt.so.12", "cublas/lib/libcublas.so.12",
              "cudnn/lib/libcudnn.so.9"]
    ok = True
    for rel in wanted:
        hits = [r / rel for r in roots if (r / rel).exists()]
        if not hits:
            ok = ok and rel.startswith("cudnn")  # cuDNN is only needed by some ops; libcublas is required
            continue
        try:
            ctypes.CDLL(str(hits[0]), mode=ctypes.RTLD_GLOBAL)
        except OSError:
            ok = False
    # cuDNN loads its sub-libraries lazily by name; give it the folder too.
    for r in roots:
        for d in glob.glob(str(r / "cudnn/lib")):
            os.environ["LD_LIBRARY_PATH"] = d + os.pathsep + os.environ.get("LD_LIBRARY_PATH", "")
    _CUDA_READY = ok
    return ok


def model_path(model: str) -> Path:
    """Where a faster-whisper model lives: a folder given directly, or <models root>/faster-whisper-<size>
    next to the ONNX speech models (not the Hugging Face cache, which moves with XDG_CACHE_HOME)."""
    p = Path(model).expanduser()
    if p.is_dir():
        return p
    from openskydive.audio.local_speech import models_root

    return models_root() / f"faster-whisper-{model}"


def model_ready(model: str) -> bool:
    return (model_path(model) / "model.bin").is_file()


def install_model(size: str = "small") -> Path:
    """Download Systran/faster-whisper-<size> (MIT) once into the models folder."""
    from huggingface_hub import snapshot_download

    dest = model_path(size)
    snapshot_download(f"Systran/faster-whisper-{size}", local_dir=str(dest),
                      allow_patterns=["config.json", "model.bin", "tokenizer.json", "vocabulary.*"])
    return dest


def cuda_available() -> bool:
    try:
        _preload_cuda_libs()
        import ctranslate2

        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


class FastTranscriber:
    def __init__(self, model: str = "small", device: str = "auto", threads: int = 4, prompt: bool = False,
                 beam_size: int = 1, download_root: str | None = None):
        if device in ("auto", "cuda") and cuda_available():
            device = "cuda"
        elif device == "cuda":
            raise SpeechError("CUDA is not usable here; use device 'cpu'.")
        else:
            device = "cpu"
        try:
            from faster_whisper import WhisperModel
        except ImportError as e:  # pragma: no cover - install problem
            raise SpeechError("faster-whisper is not installed. Re-run install-linux-local.sh.") from e
        import numpy as np

        t0 = time.perf_counter()
        local = model_path(model)
        if not (local / "model.bin").is_file():
            raise SpeechError(f"Speech model faster-whisper-{model} is not downloaded. Re-run ./install-linux-local.sh")
        try:
            self.model = WhisperModel(str(local), device=device, compute_type="int8",
                                      cpu_threads=threads, num_workers=1, download_root=download_root,
                                      local_files_only=True)
        except Exception as e:
            raise SpeechError(f"Could not load speech model {model!r} on {device}: {e}") from e
        self.load_ms = (time.perf_counter() - t0) * 1000
        self.np = np
        self.spec = f"fw:{model}"
        self.device = device
        self.prompt = prompt
        self.beam_size = beam_size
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
        lang = language if language in ("ar", "en") else None
        with self._lock:
            t0 = time.perf_counter()
            if audio_s <= 29.0:
                text, lang = self._one_pass(wave, lang)
            else:  # long dictation: faster-whisper's own segment loop
                segments, info = self.model.transcribe(
                    wave, language=lang, beam_size=self.beam_size, best_of=1, temperature=0.0,
                    condition_on_previous_text=False, without_timestamps=True, vad_filter=False,
                    initial_prompt=PROMPTS.get(lang or "", None) if self.prompt else None,
                    no_speech_threshold=0.6, log_prob_threshold=-1.0, compression_ratio_threshold=2.4)
                text = " ".join(seg.text.strip() for seg in segments).strip()
                lang = lang or getattr(info, "language", "auto")
            ms = (time.perf_counter() - t0) * 1000
        return Transcript(_clean(text), lang, ms, audio_s)

    def _one_pass(self, wave, lang: str | None) -> tuple[str, str]:
        """A command (< 30 s): run the encoder once, pick Arabic or English from that same
        encoder output when the language is 'auto', then decode greedily.

        faster-whisper's own `transcribe` encodes twice when it has to detect the language
        (+0.7 s here), and may pick any of 99 languages: Jordanian Arabic was sometimes
        taken for Persian or Urdu. Only Arabic and English are expected here."""
        from faster_whisper.audio import pad_or_trim
        from faster_whisper.tokenizer import Tokenizer
        from faster_whisper.transcribe import get_compression_ratio, get_suppressed_tokens

        m = self.model
        feats = m.feature_extractor(wave)
        enc = m.encode(pad_or_trim(feats))
        if lang is None:
            probs = dict(m.model.detect_language(enc)[0])
            lang = "ar" if probs.get("<|ar|>", 0.0) >= probs.get("<|en|>", 0.0) else "en"
        tok = Tokenizer(m.hf_tokenizer, m.model.is_multilingual, task="transcribe", language=lang)
        previous = tok.encode(" " + PROMPTS[lang]) if self.prompt and lang in PROMPTS else []
        prompt = m.get_prompt(tok, previous, without_timestamps=True)
        res = m.model.generate(enc, [prompt], beam_size=self.beam_size, max_length=min(m.max_length, len(prompt) + 200),
                               return_scores=True, return_no_speech_prob=True, suppress_blank=True,
                               suppress_tokens=get_suppressed_tokens(tok, [-1]))[0]
        ids = res.sequences_ids[0]
        text = tok.decode(ids).strip()
        avg_logprob = res.scores[0] * len(ids) / (len(ids) + 1) if ids else -10.0
        if res.no_speech_prob > 0.6 and avg_logprob < -1.0:
            return "", lang  # Whisper's own "this was not speech" rule
        if text and get_compression_ratio(text) > 2.4:
            return "", lang  # a repetition loop, not what was said
        return text, lang
