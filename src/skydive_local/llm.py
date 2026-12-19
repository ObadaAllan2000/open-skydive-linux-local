"""Minimal, cancellable client for the local Ollama server (127.0.0.1 only).

Why not the OpenAI-compatible endpoint: the native /api/chat lets us turn
thinking off (`think: false`), constrain output with a JSON schema (`format`),
bound context (`num_ctx`) and output (`num_predict`), and keep the model
resident (`keep_alive`) per request.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from urllib.parse import urlparse

import httpx


class Cancelled(Exception):
    pass


class LLMError(RuntimeError):
    pass


@dataclass
class ChatResult:
    content: str
    thinking: str = ""
    total_ms: float = 0.0
    load_ms: float = 0.0
    prompt_tokens: int = 0
    prompt_ms: float = 0.0
    eval_tokens: int = 0
    eval_ms: float = 0.0
    done_reason: str = ""
    raw: dict = field(default_factory=dict)

    @property
    def tokens_per_s(self) -> float:
        return self.eval_tokens / (self.eval_ms / 1000) if self.eval_ms else 0.0


def _local_only(url: str) -> str:
    host = urlparse(url).hostname or ""
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise LLMError(f"Refusing non-local model server {url!r}: this build only talks to models on this computer.")
    return url.rstrip("/")


class Ollama:
    def __init__(self, base_url: str = "http://127.0.0.1:11434", timeout_s: float = 180.0):
        self.base = _local_only(base_url)
        self.timeout_s = timeout_s
        self._lock = threading.Lock()
        self._active: httpx.Response | None = None

    # ------------------------------------------------------------ helpers
    def alive(self, timeout: float = 1.5) -> bool:
        try:
            return httpx.get(self.base + "/api/version", timeout=timeout).status_code == 200
        except httpx.HTTPError:
            return False

    def version(self) -> str:
        return httpx.get(self.base + "/api/version", timeout=3).json().get("version", "?")

    def models(self) -> list[str]:
        data = httpx.get(self.base + "/api/tags", timeout=5).json()
        return [m["name"] for m in data.get("models", [])]

    def loaded(self) -> list[dict]:
        return httpx.get(self.base + "/api/ps", timeout=5).json().get("models", [])

    def unload(self, model: str) -> None:
        httpx.post(self.base + "/api/generate", json={"model": model, "keep_alive": 0}, timeout=30)

    def cancel(self) -> None:
        """Abort the request in flight: closing the stream makes Ollama stop generating."""
        resp = self._active
        if resp is not None:
            try:
                resp.close()
            except Exception:
                pass

    # ------------------------------------------------------------ chat
    def chat(
        self,
        model: str,
        messages: list[dict],
        *,
        schema: dict | None = None,
        think: bool = False,
        num_ctx: int = 2048,
        num_predict: int = 256,
        temperature: float = 0.0,
        keep_alive: str = "30m",
        num_gpu: int | None = None,
        cancel: threading.Event | None = None,
        options: dict | None = None,
    ) -> ChatResult:
        body: dict = {
            "model": model,
            "messages": messages,
            "stream": True,
            "think": think,
            "keep_alive": keep_alive,
            "options": {"num_ctx": num_ctx, "num_predict": num_predict, "temperature": temperature, "top_k": 20,
                        "top_p": 0.8, **(options or {})},
        }
        if num_gpu is not None:
            body["options"]["num_gpu"] = num_gpu
        if schema is not None:
            body["format"] = schema
        content, thinking, last = [], [], {}
        t0 = time.perf_counter()
        with self._lock:
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            try:
                with httpx.stream("POST", self.base + "/api/chat", json=body,
                                  timeout=httpx.Timeout(self.timeout_s, connect=3.0)) as resp:
                    self._active = resp
                    if resp.status_code != 200:
                        detail = resp.read().decode(errors="replace")[:400]
                        raise LLMError(f"Ollama returned {resp.status_code}: {detail}")
                    for line in resp.iter_lines():
                        if cancel is not None and cancel.is_set():
                            raise Cancelled()
                        if not line:
                            continue
                        chunk = json.loads(line)
                        if "error" in chunk:
                            raise LLMError(str(chunk["error"]))
                        msg = chunk.get("message") or {}
                        content.append(msg.get("content") or "")
                        thinking.append(msg.get("thinking") or "")
                        if chunk.get("done"):
                            last = chunk
                            break
            except Cancelled:
                raise
            except httpx.ConnectError as e:
                raise LLMError("The local model server (Ollama) is not running. Start it with: "
                               "systemctl --user start ollama-local.service") from e
            except (httpx.ReadError, httpx.RemoteProtocolError, httpx.StreamClosed) as e:
                if cancel is not None and cancel.is_set():
                    raise Cancelled() from e
                raise LLMError(f"Connection to the local model broke: {e}") from e
            except httpx.TimeoutException as e:
                raise LLMError(f"The local model did not answer within {self.timeout_s:.0f} s.") from e
            finally:
                self._active = None
        ns = 1e6
        return ChatResult(
            content="".join(content).strip(),
            thinking="".join(thinking).strip(),
            total_ms=(time.perf_counter() - t0) * 1000,
            load_ms=last.get("load_duration", 0) / ns,
            prompt_tokens=last.get("prompt_eval_count", 0),
            prompt_ms=last.get("prompt_eval_duration", 0) / ns,
            eval_tokens=last.get("eval_count", 0),
            eval_ms=last.get("eval_duration", 0) / ns,
            done_reason=last.get("done_reason", ""),
            raw={k: v for k, v in last.items() if k != "message"},
        )
