# Benchmark and test results

Measured on an i5-1035G1 laptop with 16 GB RAM and a GeForce MX230 (2 GB). The scripts that
produce them are in `scripts/linux-local/` and `tests/linux_local/`; the guide
(`docs/linux-local/README.md` §6–§7) summarizes them.

| File | What it is |
|---|---|
| `e2e_gnome_desktop.json`, `e2e_gnome_voice.json`, `e2e_gnome_gui.json`, `e2e_handsfree.json`, `e2e_menu.json` | End-to-end suites run in a throw-away GNOME desktop (`tests/linux_local/gnome_sandbox.sh`) on the final code |
| `offline/` | The same desktop and voice suites inside a network namespace with no internet; `summary.json` lists every connection attempt (none left the machine). Home-folder paths in the traces are shown as `~` |
| `stt_corpus_*.json` | Speech → command accuracy and latency on the 78-clip command corpus (`scripts/linux-local/bench_stt_corpus.py`): ONNX Whisper small on the CPU vs faster-whisper int8 on the GPU, forced vs automatic language, plain rules vs rules with misheard-word repair |
| `stt_small.json`, `stt_turbo.json` | Earlier character-error-rate runs, Whisper small vs large-v3-turbo |
| `planner.json` | Planner model comparison (qwen2.5:1.5b, qwen3:1.7b, qwen3-vl:2b-instruct; CUDA, Vulkan, CPU) |
| `vision.json` | Early vision-model runs. **Its "warm" times (≈4–5 s) are too low:** repeated runs reused the same screenshot, so Ollama's prompt cache skipped the image. A fresh screenshot costs ≈45–52 s on this CPU and ≈20 s when the GPU is free. Later end-to-end runs show the real figure |
| `e2e_gnome_gui_intermittent_failure.json` | The one run where an accessibility lookup failed and vision was used instead (kept for the record; see the guide's limitations) |
| `archive-bare-x/` | First runs on a bare X server, before the GNOME sandbox existed |

Synthetic test audio is not in the repository (the English Piper voices' data has non-commercial
licences). Recreate it with `scripts/linux-local/make_speech_corpus.py` and
`make_command_corpus.py`.
