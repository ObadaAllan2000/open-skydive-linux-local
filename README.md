# Open Skydive Linux Local

**A free, fully local desktop assistant for Ubuntu that you control by voice or text, in Arabic or English.**
افتح الحاسبة · اضغط على زر إرسال · نزّل لتحت شوي · open Firefox · type hello then press enter

* **Arabic and English**, including Jordanian/Levantine phrasing, by voice or typed text. Correct Arabic typing (RTL, any keyboard layout).
* **100 % local and free.** No API key, account, subscription or cloud fallback. After installing, it works with the network off.
* **Fast path first.** Common commands are understood by deterministic rules and carried out through accessibility and X11 in well under a second. A small local language model is used only for what the rules don't understand.
* **Safe by default.** Every command is previewed first. Sending, deleting, paying or anything about passwords asks you. It never types into password fields. **STOP** (or Ctrl+Shift+Esc, or saying “وقف”/“stop”) works at any moment.
* **Push-to-talk or hands-free.** Optionally it listens all the time and acts when you speak, asking before it acts on anything it isn't sure was meant for it.

It is a Linux port and extension of [Open Skydive](https://github.com/Anil-matcha/open-skydive) (MIT). The original project's README is kept in [README.upstream.md](README.upstream.md), and its code (cloud providers, macOS/Windows clients) is still in this repository. See [NOTICE](NOTICE) and [LICENSE](LICENSE).

## Install (one command)

Requirements:
* Ubuntu 24.04 (or similar), logged in with **“Ubuntu on Xorg”**. Wayland blocks desktop control: at the login screen click ⚙ and choose *Ubuntu on Xorg*.
* About 6 GB of free disk and 8 GB or more of RAM.
* An NVIDIA GPU is used if present; it is optional.

```bash
curl -fsSL https://raw.githubusercontent.com/ObadaAllan2000/open-skydive-linux-local/main/setup.sh | bash
```

Or clone it yourself:

```bash
git clone https://github.com/ObadaAllan2000/open-skydive-linux-local.git ~/open-skydive-linux-local
cd ~/open-skydive-linux-local
./setup.sh --check   # only reports what is missing
./setup.sh           # installs or repairs; safe to re-run
```

Everything installs in your home folder; **no sudo** is needed. If a basic Ubuntu package is missing, the installer prints the one `sudo apt install …` line you need.

The installer sets up:
* a Python environment;
* the [Ollama](https://ollama.com) model server, as a user service listening on 127.0.0.1 only;
* the free models: `qwen2.5:1.5b` (understanding), `qwen3-vl:2b-instruct` (seeing the screen) and Whisper small (speech);
* a local screen-text reader;
* an **Open Skydive Local** entry in the Applications menu.

## Use

1. Press **Super**, type **skydive** (or **مساعد**), press Enter. Or run `open-skydive-local`.
2. Press **🎤 Talk** (or **Ctrl+Alt+Space** anywhere) and say a command, or type it.
3. Press **Run** (Ctrl+Enter). **Preview** shows the plan and changes nothing. Switch to **Execute** to let it act; it asks for consent once.
4. Optional: tick **Hands-free** to skip the buttons. Say **“نعم، نفّذ” / “yes”** to confirm when it asks.
5. Speak the way you speak. It knows about 110 Jordanian phrasings (*زيدلي تاب، وطّيلي شوي، فوتني عاليوتيوب*), learns from your corrections and from **📚 Teach / علّمني**, and can adapt speech recognition to your own voice on your own computer (`skydive-local voice record`, then `skydive-local voice train`). See [Teaching it your Jordanian Arabic](docs/linux-local/README.md#teaching-it-your-jordanian-arabic).

| Say or type | It does |
|---|---|
| افتح الحاسبة · open the calculator | opens Calculator |
| اضغط على زر إرسال · click Send | clicks the button (asks first: “send”) |
| اكتب مرحبا يا جماعة · type hello world | types into the focused field |
| نزّل لتحت شوي · scroll down a little | scrolls |
| رجعني لأول الصفحة · go to the top | scrolls to the top |
| احفظ · save · تاب جديد · new tab | keyboard shortcuts |
| علّي الصوت · mute | volume |
| روح على فايرفوكس · switch to Firefox | focuses that window |
| ابحث عن مطاعم في عمان | web search in your browser |
| روح على تاب اليوتيوب · go to the YouTube tab | finds that browser tab |
| سكر كل التابات الا اليوتيوب · close all tabs except YouTube | closes the other tabs |
| ابحث في اليوتيوب عن … | searches YouTube |
| قديش الساعة · what time is it | answers locally |
| شو في عالشاشة · what's on the screen | describes the screen (slow, see below) |
| وقف · stop | stops immediately |

| Task | Command |
|---|---|
| Stop and free all memory | `open-skydive-local-stop` (or right-click the app icon → *Stop and free memory*) |
| Check that everything works | `skydive-local doctor` |
| Uninstall | `./uninstall-linux-local.sh` (add `--purge-models --purge-config` to delete everything) |

The full guide covers settings, hands-free, measured performance, tests and limitations: **[docs/linux-local/README.md](docs/linux-local/README.md)**.

## How fast is it?

Measured on a 2020 laptop (i5-1035G1, 16 GB, GeForce MX230 2 GB):

| Step | Time |
|---|---|
| Speech → text after you stop talking | ~1.1–1.5 s with the NVIDIA GPU (~2–3 s on a CPU) |
| Open an app, click a named button, type, scroll, shortcut | 0.06–0.4 s |
| Click a label the app doesn't expose to accessibility (reads the screen text) | ~1–2 s |
| A command only the small language model understands | +2–3 s |
| Anything that needs to *see* the screen (icon-only buttons, “what's on the screen”) | 45–95 s |

This is not cloud-assistant speed, and small local models sometimes mishear. That is why it previews by default and shows **“Understood as …”** when it corrected a misheard word. The speech accuracy numbers come from synthetic voices; real voices, noise and accents vary.

## Privacy

Speech recognition, planning, screen reading and vision all run on your computer. The model server listens on 127.0.0.1 only and has cloud features disabled (`OLLAMA_NO_CLOUD=1`). A test run inside a network namespace with no internet passes the full desktop and voice suites with zero outside connections. Screen content is treated as untrusted data and is never followed as instructions.

## Development

```bash
.venv/bin/python -m pytest -q tests/linux_local                  # unit tests
tests/linux_local/gnome_sandbox.sh -- .venv/bin/python tests/linux_local/e2e_desktop.py --out /tmp/desktop.json
```

The end-to-end suites run in a throw-away GNOME desktop, so your own session is never touched. The voice suites need test audio. The synthetic clips aren't committed because the English Piper voices have non-commercial licences. Recreate them locally with `scripts/linux-local/make_speech_corpus.py` and `make_command_corpus.py` (they need [Piper](https://github.com/rhasspy/piper) and the voices they name).

## Licence

MIT, the same as upstream Open Skydive. Upstream's copyright notices are kept unchanged in [LICENSE](LICENSE); [NOTICE](NOTICE) lists what this port adds and the licence of every model and library it downloads. The models are downloaded from their publishers under their own licences: Qwen2.5 and Qwen3-VL (Apache-2.0), Whisper (MIT), PP-OCRv5 via RapidOCR (Apache-2.0).
