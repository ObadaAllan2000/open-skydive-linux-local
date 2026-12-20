"""Settings in ~/.config/openskydive-local/config.toml (created with defaults on first run)."""

from __future__ import annotations

import os
import tomllib
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "openskydive-local"
CONFIG_PATH = CONFIG_DIR / "config.toml"
STATE_DIR = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "openskydive-local"


@dataclass
class Models:
    ollama_url: str = "http://127.0.0.1:11434"
    planner: str = "qwen2.5:1.5b"
    vision: str = "qwen3-vl:2b-instruct"
    planner_keep_alive: str = "60m"
    vision_keep_alive: str = "3m"
    planner_num_ctx: int = 2048
    planner_num_predict: int = 220
    vision_num_ctx: int = 4096
    vision_max_edge: int = 1024
    # 0 = run the vision model on the CPU. On a 2 GB GPU it barely fits anyway (measured: same
    # speed), and keeping it off the GPU stops it evicting the planner and speech model. -1 = auto.
    vision_num_gpu: int = 0
    warm_on_start: bool = True


@dataclass
class Speech:
    model: str = "whisper:small"  # whisper:turbo is more accurate for Arabic but ~4x slower on this CPU
    engine: str = "auto"  # auto (faster-whisper on an NVIDIA GPU if usable, else ONNX on the CPU) | onnx | faster-whisper
    language: str = "auto"  # auto | ar | en
    auto_stop: bool = True  # stop recording after a pause
    silence_ms: int = 900
    max_seconds: float = 30.0
    run_after_voice: bool = False  # False: show the transcript for review first
    microphone: str = ""  # PipeWire source name; "" = the default microphone
    wake_word: str = ""  # hands-free: if set (e.g. "يا مساعد, hey assistant"), only commands starting with it run
    # Hands-free: before acting on speech the rules didn't clearly recognise (the planner's reading, or
    # a corrected mishearing that types/clicks/closes), ask "was this meant for me?". Off = just do it.
    # Sending, deleting, paying and passwords always ask, whatever this says.
    hands_free_ask_unsure: bool = True
    # Use the speech model adapted to your own voice (`skydive-local voice train`) once one has been
    # trained and found better than the standard one.
    personal_model: bool = True


@dataclass
class Behavior:
    default_mode: str = "preview"  # preview | execute
    typing: str = "auto"  # auto (accessibility, then keystrokes) | atspi | xtest
    confirm_timeout_s: int = 30
    vision_fallback: bool = True
    ocr_fallback: bool = True  # read the window's text (RapidOCR) before asking the vision model
    search_url: str = "https://duckduckgo.com/?q="
    log_runs: bool = True


@dataclass
class Hotkeys:
    stop: str = "ctrl+shift+Escape"
    talk: str = "ctrl+alt+space"


@dataclass
class Config:
    models: Models = field(default_factory=Models)
    speech: Speech = field(default_factory=Speech)
    behavior: Behavior = field(default_factory=Behavior)
    hotkeys: Hotkeys = field(default_factory=Hotkeys)

    @classmethod
    def load(cls, path: Path = CONFIG_PATH) -> "Config":
        cfg = cls()
        if path.exists():
            data = tomllib.loads(path.read_text(encoding="utf-8"))
            for section in fields(cls):
                obj = getattr(cfg, section.name)
                for k, v in (data.get(section.name) or {}).items():
                    if hasattr(obj, k):
                        setattr(obj, k, type(getattr(obj, k))(v))
        else:
            cfg.save(path)
        return cfg

    def save(self, path: Path = CONFIG_PATH) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = ["# Open Skydive Linux Local settings. Everything runs on this computer.", ""]
        for section, values in asdict(self).items():
            lines.append(f"[{section}]")
            for k, v in values.items():
                if isinstance(v, bool):
                    lines.append(f"{k} = {'true' if v else 'false'}")
                elif isinstance(v, (int, float)):
                    lines.append(f"{k} = {v}")
                else:
                    lines.append(f'{k} = "{v}"')
            lines.append("")
        path.write_text("\n".join(lines), encoding="utf-8")
