# Open Skydive Linux Local

A desktop assistant for Ubuntu that you control by **Arabic or English voice or text**,
including Jordanian/Levantine phrasing and mixed sentences. Every model runs on this computer.
There is no API key, account, subscription or cloud fallback. After installation it works
with the network switched off.

It is a customised fork of [Open Skydive](https://github.com/Anil-matcha/open-skydive)
(MIT licence, see [NOTICE](../../NOTICE)). It reuses upstream's local speech models, its
voice-activity detector and its safety word lists. It adds its own native Linux window, X11
desktop control and an Arabic-aware command engine.

> **Be realistic about speed.** Common commands (open an app, click a named button, type,
> scroll, shortcuts) finish in well under a second once your words are text. Speech becomes
> text about 1.3 s after you stop talking on this laptop's NVIDIA GPU (about 2–3 s on a CPU).
> Clicking a label that an app doesn't expose to accessibility takes about 1–2 s (it reads the
> screen text). Anything that needs the small language model takes 2–3 s more. Anything that
> has to *understand a picture* of the screen (icons with no text, “what's on the screen”)
> takes 45–95 s. This is not cloud-assistant speed, and small local models will sometimes
> mishear or misunderstand you. That is why it **previews by default**.

---

## 1. Install (once)

Requirements: Ubuntu 24.04, an **“Ubuntu on Xorg”** session (see §8 for Wayland), about 6 GB
of free disk, 8 GB+ RAM. An NVIDIA GPU is used if present. No sudo is needed if the Ubuntu
packages below are installed (they are on a standard Ubuntu desktop).

On a new machine, one command downloads the project into `~/open-skydive-linux-local` and runs
the installer (re-running it updates and repairs):

```bash
curl -fsSL https://raw.githubusercontent.com/ObadaAllan2000/open-skydive-linux-local/main/setup.sh | bash
```

From an existing copy:

```bash
cd ~/open-skydive-linux-local
./install-linux-local.sh --check     # only reports what is missing
./install-linux-local.sh             # installs or repairs; safe to run again
```

The installer:

* checks Python 3.12, GTK/AT-SPI bindings, PipeWire, the session type, disk, RAM and GPU;
* creates `.venv` and installs the Python packages (pinned), including faster-whisper and the
  RapidOCR screen-text reader. With an NVIDIA GPU it also adds the CUDA 12 / cuDNN 9 user-space
  libraries (~2 GB, no system change);
* reuses (or downloads) Ollama in `~/.local/opt/ollama` and runs it as the user service
  `ollama-local.service`. It listens on 127.0.0.1 only, with `OLLAMA_NO_CLOUD=1` and CUDA
  when an NVIDIA card is usable;
* downloads the models: `qwen2.5:1.5b` (planner), `qwen3-vl:2b-instruct` (vision) and
  Whisper `small` (speech; plus its faster-whisper int8 version, ~460 MB, for the GPU). Add `--with-turbo` for the more accurate but ~4× slower Whisper
  large-v3-turbo;
* writes the settings file `~/.config/openskydive-local/config.toml`;
* adds **Open Skydive Local** to the Applications menu, plus the commands
  `open-skydive-local`, `open-skydive-local-stop` and `skydive-local`;
* backs up every file it replaces to `~/.local/share/openskydive-local/backup-<date>/`;
* ends with `skydive-local doctor`.

Optional: `./install-linux-local.sh --enable-a11y` turns on GNOME's toolkit-accessibility
setting. This lets Firefox expose its buttons, so clicks there don't need screen reading or the slow vision
fallback. The previous value is saved in the backup folder.

## 2. Start, stop, uninstall

| What | How |
|---|---|
| Start | Press **Super**, type **skydive** (or **مساعد**), Enter. Or run `open-skydive-local`. |
| Stop the current action | Red **STOP** button, or **Ctrl+Shift+Esc** from anywhere, or say/type **“وقف” / “stop”**, or run `skydive-local stop` |
| Close the window | Close it normally, or run `skydive-local stop --quit` |
| Close and free all memory | Right-click the app icon → **Stop and free memory**, or run `open-skydive-local-stop` (also stops the model server) |
| Check health | `skydive-local doctor` |
| Uninstall | `./uninstall-linux-local.sh` (add `--purge-models` and/or `--purge-config` to delete models and settings) |

Opening it again while it is running brings the existing window forward; it never starts a
second copy. The model server is started automatically by the launcher.

## 3. Using the window

1. **Act on**: pick the window to control. *Automatic* means the window you used last.
   Commands that start with “open …” or “switch to …” choose their own window.
2. Speak or type the command:
   * **🎤 Talk / تكلّم** (or **Ctrl+Alt+Space** from anywhere) starts listening. Recording
     stops by itself after a short silence, or press again. The recognised text appears in the
     box, where you can correct it before running.
   * Language: **Automatic / عربي / English**. Choose Arabic or English if automatic detection
     guesses wrong.
3. **Run (Ctrl+Enter)**.
   * **Preview** (default) shows the plan and changes nothing.
   * **Execute** really acts. The first time in a session it asks for your consent.
   * **Dictation** types exactly what you said or wrote instead of interpreting it.
   * **Run right after speaking** skips the editing step for voice commands.
4. The coloured label always shows the state: Ready → Listening → Transcribing → Planning
   (or *Looking at screen*) → Confirm? → Executing → Done / Preview only / Stopped / Problem.
   Each plan step shows ▶ while running, ✓ when done and ✗ when it failed. Steps marked
   **⚠ asks first** wait for your confirmation. *Details and timings* shows what happened and
   how long each part took.

### Hands-free (always listening)

Tick **Hands-free: always listen and do what I say / بدون أزرار** to stop pressing Talk and Run.
The first time it asks for Execute consent. After that the microphone stays open (the Talk
button reads **Always listening / أستمع دائماً**), and each command you say is carried out.

* Commands the fast rules understand (everything in §4) run straight away, 1.3–1.6 s (once 2.9 s) after you
  stop speaking.
* If a word was misheard and the app corrected it to the closest known command (“سكّر الشباكة” →
  “سكّر الشباك”), it shows **Understood as / فهمتها: “…”** above the plan. Hands-free, a corrected
  command only runs without asking when it is harmless (scroll, zoom, volume, open an app, time).
  Anything else (typing, clicking, keys, closing) asks “I heard … and understood … — do it?” first.
* Speech the rules don't recognise may be ordinary conversation (someone in the room, a video).
  For that, it shows **“I'm not sure this was meant for me. I understood: … Do it?”** and waits.
  Say **“نعم، نفّذ”** / **“yes”** to do it, or **“لا”** / **“no”**. No answer within 30 s means no.
* Risky actions ask the same way, and you can also answer them by voice.
* Saying **“وقف” / “stop”** cancels the current action and keeps listening. The red **STOP**
  button or **Ctrl+Shift+Esc** stops everything *and* turns hands-free off. Unticking the box
  closes the microphone. Choosing Preview also turns it off.
* While it waits for speech it uses about 0.3% of one CPU core. Speech recognition only runs
  when someone speaks.
* Optional wake word: set `wake_word = "يا مساعد, hey assistant"` under `[speech]` in the
  config. Then only sentences that start with it are treated as commands.
* Hands-free is off each time the window opens.

Say yes/no with two words when you can. Whisper small often mishears a lone “نعم” (in tests it
became “لا” or “No”). A misheard answer only ever cancels or does nothing; it never turns a no
into a yes.

### Teaching it your Jordanian Arabic

Three layers help it understand the way *you* speak. All of them stay on this computer.

1. **Jordanian phrase list (built in).** About 110 everyday ways of saying commands, such as
   *زيدلي تاب, وطّيلي شوي, فوتني عاليوتيوب, سكّر هالتاب, خزّنلي الملف, طفّيلي الصوت*.
   When the rules don't understand a sentence, it is looked up here. The lookup uses
   character n-grams on accent-folded text plus an Arabic-aware spelling distance, so near
   misses still match. It then shows **“Understood as / فهمتها: …”**. It takes about 2 ms.
   File: `src/skydive_local/data/jordanian_commands.json`. Add your own lines there; a test
   checks that every meaning is a command the rules understand.
2. **Your own phrases (it learns).**
   * Press **📚 Teach / علّمني** and fill in *When I say … / Do …*. You can also press
     **🎤 Say it** so it stores exactly what the speech model hears from your voice, mishearings
     included.
   * If you **fix a misheard transcript** before pressing Run, it remembers that correction,
     but only when the original wasn't understood. If the original was a valid command, you
     simply changed your mind, and nothing is learned.
   * In hands-free mode, saying **yes** to *“I heard … and understood …”* is remembered too.
   * From a terminal: `skydive-local teach "يلا عالحاسبه" "افتح الحاسبه"`,
     `skydive-local memory`, `skydive-local memory --forget "يلا عالحاسبه"`.
   * Stored in `~/.local/state/openskydive-local/memory.jsonl`.
   * What you taught is checked **first**, before any other rule.
   * The second part must be a command the assistant already understands, so teaching can
     never add a new kind of action. It only adds new ways of saying existing ones.
   * Safety checks and confirmations apply exactly as before.
3. **Examples for the local model (RAG).** When nothing above matches, the 2–4 closest known
   phrases, with their exact steps, are added to the local model's prompt as examples.

**Training the speech model on your voice** (optional, about 15 minutes of speaking):

```bash
skydive-local voice record   # shows ~160 short phrases; press Enter, say it your way. Resumable.
skydive-local voice test     # how well the standard model hears YOUR recordings, with its mistakes
skydive-local voice train    # adapts Whisper to your voice on the CPU (~20–30 min, ~5 GB free RAM), keeps it only if better
skydive-local voice          # status; `voice use-standard` / `voice use-personal` to switch
```

How `voice train` works:
* It trains a small LoRA adapter on Whisper-small's decoder. The encoder stays frozen, so a
  laptop CPU is enough.
* It then compares the result with the standard model on about 15% of your clips that it never
  trained on.
* If the project's command corpus is present locally, it also checks that general commands
  still work, so the adapter doesn't overfit and forget.
* Your personal model is used only if it is **better on both checks**. Otherwise the standard
  model stays.
* Restart the app afterwards. The footer then says *“trained on your voice”*.
* Recordings: `~/.local/share/openskydive-local/voice/`. Model:
  `~/.openskydive/models/faster-whisper-small-personal`.
* Delete either to undo.

There is no free, commercially usable Jordanian speech dataset with transcripts. The
non-commercial ones (e.g. Casablanca's Jordan split) can't be shipped here. That is why
training uses your own recordings: 150 clips of your voice saying real commands help more
than hours of someone else's.

### Things it asks before doing

Sending, posting, deleting, buying, paying, anything mentioning passwords, pressing Enter in
messaging apps or terminals, Delete in the file manager, and locking the screen all need your
confirmation (English and Arabic wording, e.g. *ابعت، احذف، امسح، اشتري، ادفع، كلمة السر*).
If you don't answer within 30 s the answer is **no**.

It refuses to type into password fields. It also refuses to type destructive shell commands
when they come from the model or into a terminal, and it does not shut down or restart the
computer. Text read from the screen is treated as data, never as instructions.

## 4. What you can say (tested phrases)

Each of these was run through the installed app. The “rules” ones finish in under 10 ms
before any action starts.

| Arabic (Jordanian / MSA) | English | Result |
|---|---|---|
| افتح الحاسبة | open the calculator | opens the app (or switches to it) |
| روح على الحاسبة | switch to the terminal | switches window |
| سكّر الشباك · صغّر الشباك | close this window · maximize the window | window actions |
| نزّل لتحت شوي · طلّع لفوق · رجعني لأول الصفحة | scroll down a lot · go to the bottom of the page | scrolling |
| اكتب مرحبا يا جماعة | type hello world then press enter | types exactly that text |
| اضغط كنترول سي · احفظ · انسخ · الصق | press ctrl+shift+t · undo | keyboard shortcuts |
| تاب جديد · حدّث الصفحة · ارجع للصفحة اللي قبل · زوّد حجم الخط | new tab · refresh · go back · zoom in | browser shortcuts |
| اضغط على زر إرسال (asks first) · دبل كليك على الملف | click the OK button | clicks a named button |
| افتح التنزيلات | open my documents folder | opens the folder |
| افتح يوتيوب · ابحث عن مطاعم في عمان | open github.com · search for python tutorials | opens your browser |
| علّي الصوت شوي · اسكت الصوت | volume down · unmute | system volume |
| شو في عالشاشة | what's on the screen | describes the screen (vision, ~55–70 s) |
| قديش الساعة | what time is it | answers locally |
| افتح الحاسبة واكتب 12+30 واضغط انتر | open the text editor then type meeting at 10 | multi-step |
| وقف | stop | cancels |

Commands the rules don't recognise go to the local model, which sees the list of open
windows and the visible button names. Things it cannot do (delete files, install software,
change settings, shut down) are refused with an explanation.

Tips: name buttons the way they are labelled on screen. For long text, use **Dictation**, or
start with “اكتب … / type …”, so the words are typed exactly.

## 5. How it works (and why it is fast where it can be)

```
voice ─► PipeWire mic ─► energy VAD ─► Whisper small ─► editable text
            (transcription starts at the first 0.3 s pause; reused if you had finished)
            (faster-whisper int8 on an NVIDIA GPU, else ONNX Runtime on the CPU)
text ──► deterministic Arabic/English rules (≈1 ms) ──► plan ──► safety review ──► preview / execute
          ├─ spoken and not understood ─► repair: snap misheard words to the known command words
          │                                (Arabic-aware letter similarity; never touches text to type)
          └─ still not understood ─► qwen2.5:1.5b via Ollama (JSON schema, ≤220 tokens)
execute ─► X11 (XTest keys/mouse, EWMH windows) + AT-SPI accessibility (find/press buttons, insert text)
          └─ element not exposed to accessibility
               ├─► read the target window's text: RapidOCR PP-OCRv5 Arabic+Latin (~1–2 s, CPU)
               └─► no text match: qwen3-vl:2b-instruct on a screenshot (slow; everything outside the
                   target window blacked out; click verified to land inside it)
```

* **Fast path first.** Opening apps, switching windows, scrolling, shortcuts, typing and
  clicking named elements use rules plus the accessibility tree. No model is involved.
* **Typing Arabic.** Text goes through accessibility `insert_text` when the field supports it.
  Otherwise keystrokes use temporarily remapped keycodes, so it works with any keyboard layout
  active, including the Arabic one.
* **Misheard words are repaired, not guessed.** Small speech models often get one word of a short
  Arabic command slightly wrong (“الشباكة”, “النصوس”, “اضوط”). Commands use a small, closed
  vocabulary, so a spoken command the rules don't understand is compared with it. Letters Whisper
  often confuses (س/ص/ث, د/ض, ت/ط, ز/ذ/ظ, ك/ق, ه/ح) and dropped long vowels count as small
  differences. A word is replaced only when one vocabulary word is clearly closest. Past-tense
  narration (“سكرت الباب”, “كتبت…”) is never turned into a command. Words after “اكتب / type” are
  typed exactly as heard.
* **Models load once and stay warm.** The planner and speech model are loaded when the window
  opens (planner first, so it gets the GPU). The speech model takes ~360 MB of GPU memory. The
  vision model runs on the CPU (`vision_num_gpu = 0`): on this 2 GB card it would not be faster
  next to the speech model, and on the GPU it evicted the planner (the next command then waited
  8.6 s).
* **Bounded work.** Planner context is 2048 tokens and 220 output tokens. Plans have at most
  6 steps. Screenshots are scaled to 1024 px. Accessibility walks are time-boxed. Recording is
  capped at 30 s.

## 6. Measured performance on this laptop

i5-1035G1, 16 GB RAM, GeForce MX230 2 GB (CUDA via Ollama's `cuda_v12` build; the card is
compute 6.1, which the `cuda_v13` build skips). Vulkan and CPU-only were benchmarked too, and
CUDA was chosen by measurement.

**Planner choice** (12 ambiguous Arabic/English commands, warm, median latency):

| Model | Backend | Warm median | Cold load | Correct |
|---|---|---|---|---|
| **qwen2.5:1.5b** (chosen, Apache-2.0) | CUDA | **2.2 s** | 11.2 s | **10/12** |
| qwen2.5:1.5b | Vulkan / CPU-only | 2.1 s / 2.7 s | 15.9 s / 13.2 s | 10/12 |
| qwen3:1.7b | CUDA | 1.6 s | 12.0 s | 8/12 |
| qwen3-vl:2b-instruct | CUDA | 2.5 s | 14.1 s | 9/12 |

The original setup used `qwen3-vl:2b`, which is the *thinking* variant. It spent its small
token budget on hidden reasoning and returned empty answers. The `-instruct` tag fixes that,
and it is the one used for vision.

**End-to-end timings** (from the test runs in §7):

| Step | Time |
|---|---|
| Window appears after launch | 0.3–0.4 s |
| Ready to use (planner + speech + screen-text reader loaded), model server already running | 4.7–4.8 s |
| Ready after a full restart (model server started too) | ~14 s |
| Recording stops after you stop speaking | 0.6–0.9 s |
| End of speech → text (Whisper small, GPU, early pass) | **1.1–1.5 s** (was 2.2–2.9 s on the CPU) |
| Voice → finished action, rules path | **1.3–1.6 s** (was 2.8 s) |
| Hands-free: end of speech → command done | **1.3–1.6 s** (once 2.9 s; was 2.4–5 s) |
| Click a named button / type Arabic text / shortcut | 0.2 s / 0.25 s / 0.06 s |
| Command that needs the planner | 2.6–2.7 s (the planner now stays loaded: vision no longer evicts it) |
| Click a label the app doesn't expose to accessibility (reads the window text) | **0.9–2.4 s** |
| Click via the vision fallback (no readable text, e.g. an icon) | **~45–52 s per new screenshot** on the CPU (72–96 s in one run under load) |
| Describe the screen in Arabic | 53–71 s |
| STOP / Ctrl+Shift+Esc → stopped | 0.08 s |

**Why vision is slow (corrected figure).** Earlier versions of this page said 20–30 s, and a
benchmark said ~4.5 s when “warm”. The 4.5 s was wrong: it re-sent the *same* screenshot, and
Ollama reused its cached reading of the image. With a fresh screenshot every time, reading the
image (~1,150 tokens, whatever its size) takes 40–46 s on this CPU. On the GPU it takes
19–23 s, but only when the speech model isn't using the GPU, and it then evicts the planner (the
next command waits 8.6 s). With the speech model on the GPU, vision on the GPU was no faster
(42–45 s). So vision runs on the CPU (`vision_num_gpu = 0`) and is the last resort, after
accessibility (~0.2 s) and reading the window's text (~1–2 s).

**Commands understood from speech** (78-clip command corpus in
[`tests/linux_local/speech/commands`](../../tests/linux_local/speech/commands): 45 Arabic commands
in the synthetic Jordanian Piper voice, 33 English, played through a virtual microphone; a clip
counts when the transcript turns into exactly the intended steps.
[`bench_stt_corpus.py`](../../scripts/linux-local/bench_stt_corpus.py)):

| Engine | Arabic: rules only → with repair | wrong action (Arabic) | English: rules → with repair | per clip |
|---|---|---|---|---|
| **faster-whisper small int8, GPU** (default when an NVIDIA GPU works) | 10 → **23** of 45 | 6 | 26 → **27** of 33 | **0.96 s** |
| Whisper small ONNX, CPU (default otherwise) | 11 → **25** of 45 | 3 | 22 → 23 of 33 | 1.5 s |
| faster-whisper small int8, CPU | 10 of 45 (rules only) | | 23 of 33 | 1.64 s |
| faster-whisper medium, GPU | out of GPU memory next to the planner | | | |
| Arabic-dialect fine-tune of small (oddadmix, converted to int8) | 5 → 17 of 45 | 7 | | 1.0 s |

The synthetic Arabic voice is much harder to understand than a person (even its clean,
uncaptured audio gave only 40 of 78 with the rules), so treat these as relative numbers. The
repair step more than doubles the Arabic commands understood on every engine. Most “wrong
actions” name something that doesn't exist (an app or button) and then fail safely. An Arabic
vocabulary prompt was tried and **rejected**: the model started echoing prompt phrases (“خذ لقطة
شاشة”) into unrelated commands. The English prompt helps (23 → 26 of 33) and is kept.

**Speech accuracy on sentences** (character error rate; lower is better; 22 clips: 2 real recordings from
upstream, 14 synthetic Jordanian/English Piper voices, 4 spliced Arabic+English):

| | Whisper small (default) | Whisper large-v3-turbo |
|---|---|---|
| Load / per command | 3.0 s / 2.1–3.3 s | 5.7 s / 7.6–11 s |
| English | 0.0 | 0.0 |
| Arabic (synthetic Jordanian) | 0.05 | 0.0 |
| Arabic (real recordings) | 0.19 | 0.02 |
| Mixed Arabic+English in one sentence | 0.53 (poor) | 0.64 (poor) |

Typical small-model mistakes are “يضوط” for اضغط and “Hormless” for Harmless. The
command parser and button matching tolerate many of them. Switch to turbo with
`model = "whisper:turbo"` under `[speech]` if accuracy matters more than speed.

**Memory:** the window process holds Whisper and the screen-text reader (~680 MB RAM; Whisper
also uses ~320 MB of GPU memory). The planner uses ~780 MB RAM plus ~970 MB GPU memory, so
together they use ~1.3 of the 2 GB. When the vision model runs it takes ~2.2 GB RAM on the CPU
and leaves the planner where it is. `open-skydive-local-stop` frees all of it.

## 7. Tests and results

Everything was tested with disposable fixtures. Your real desktop was **locked for the whole
session**, so the desktop tests ran in a throw-away GNOME desktop instead: the same GNOME
Shell 46 / mutter binaries on a private virtual display, with its own D-Bus session and
temporary settings ([`tests/linux_local/gnome_sandbox.sh`](../../tests/linux_local/gnome_sandbox.sh)).
Your real session, settings and windows were never touched.

| Suite | Result | What it proves |
|---|---|---|
| Unit tests (`pytest tests/linux_local`) | 138/138 | Arabic/English parsing, safety rules, planner validation, vision-answer parsing, misheard-command repair (and that 23 everyday sentences, incl. past-tense narration, are *not* turned into commands), screen-text matching, early transcription, spoken yes/no (a garbled answer can only become “no”) |
| [`e2e_desktop.py --real-apps`](../../tests/linux_local/e2e_desktop.py) | 29/29 | Arabic and English dictation into real text fields, mixed text, clicking buttons by English and Arabic names, scrolling, shortcuts (incl. احفظ), risky-click confirmation, password-field refusal, planner path, Jordanian phrasing, cancel during planning, typing and a multi-step plan, launching an app + typing Arabic + clicking, closing windows, real GNOME Calculator (12+30 → 42), clicks by reading the screen text in an app without accessibility (English and Arabic labels; a risky label still asks), vision-fallback clicks with that turned off, Arabic screen description |
| [`e2e_menu.py`](../../tests/linux_local/e2e_menu.py) | 13/13 | Super → “skydive” → Enter launches the installed app; Arabic keyword “مساعد” works; no second copy; “Stop and free memory” stops window and model server; cold restart; clean quit with nothing left running |
| [`e2e_gui.py`](../../tests/linux_local/e2e_gui.py) | 8/8 | consent before Execute, command runs on the chosen window, state/plan/STOP visible while running, Ctrl+Shift+Esc and `skydive-local stop` interrupt a running plan, clean exit |
| [`e2e_handsfree.py`](../../tests/linux_local/e2e_handsfree.py) | 12/12 (twice in a row) | Hands-free with nobody touching anything: consent first, spoken Arabic and English commands executed, English and Arabic conversation only produces a question (answered “لا”), “وقف” cancels a running plan and keeps listening, a risky click waits for a spoken “نعم، نفّذ”, Ctrl+Shift+Esc turns hands-free off and closes the microphone |
| [`e2e_voice.py`](../../tests/linux_local/e2e_voice.py) | 10/10 | real recordings and Jordanian synthetic speech played into a virtual microphone through PipeWire, end-to-end to actions |
| [`offline_check.sh`](../../tests/linux_local/offline_check.sh) | desktop 29/29, voice 10/10 (GPU speech), **0 non-local connections** | the whole stack inside a network namespace with only loopback (internet unreachable), with every `connect()` of Ollama and the assistant traced |

Results are in [`bench/`](../../bench). Run them yourself:

```bash
cd ~/open-skydive-linux-local
.venv/bin/python -m pytest -q tests/linux_local
tests/linux_local/gnome_sandbox.sh -- .venv/bin/python tests/linux_local/e2e_desktop.py --real-apps --out bench/e2e_gnome_desktop.json
tests/linux_local/gnome_sandbox.sh -- .venv/bin/python tests/linux_local/e2e_menu.py --out bench/e2e_menu.json
tests/linux_local/gnome_sandbox.sh -- .venv/bin/python tests/linux_local/e2e_gui.py --out bench/e2e_gnome_gui.json
tests/linux_local/gnome_sandbox.sh -- .venv/bin/python tests/linux_local/e2e_voice.py --out bench/e2e_gnome_voice.json
tests/linux_local/gnome_sandbox.sh -- .venv/bin/python tests/linux_local/e2e_handsfree.py --out bench/e2e_handsfree.json
tests/linux_local/offline_check.sh
```

Bugs these tests found and fixed during installation include:

* typed characters lost in GNOME Shell and slow apps;
* keystrokes sent to a just-opened app before it could accept them;
* the vision fallback clicking an identical button in the wrong window;
* a vision-answer parser that misread a malformed reply;
* “mute” planned as unmute;
* the model inventing text to type;
* a garbled spoken “لا شكراً” (“لشكره”) leaving a confirmation open in hands-free mode;
* the GPU speech model not found when `XDG_CACHE_HOME` points elsewhere (it now lives in
  `~/.openskydive/models`).

## 8. Known limitations (honest list)

* **Not yet run on your real, unlocked desktop.** The GNOME sandbox uses the same shell and
  toolkit, but your session adds things it doesn't have: the Ubuntu dock, IBus input methods,
  your real microphone and room, and your own apps. Please try the examples in §4 in Preview
  first.
* **Arabic speech is still the weakest link.** With the synthetic Jordanian voice, about half of
  short Arabic commands are understood even after repair (23 of 45). Real voices usually do
  better, but expect to repeat a command or fix the text sometimes. Check the
  “Understood as / فهمتها” line when it appears.
* **Speech tests used synthetic voices** (Piper `ar_JO`, English) and two real recordings, not
  your voice. Expect more mistakes with background noise, fast speech or dialect words.
  **Mixed Arabic+English in one sentence is transcribed poorly** by both Whisper models. Pick
  one language per command, or fix the text before running.
* **Hands-free hears everything near the microphone.** It never acts on unrecognised speech
  without a yes, but a TV or a nearby conversation that happens to contain a clear command
  (“اسكت الصوت”, “scroll down”) will be carried out. Use a wake word or untick hands-free in
  noisy rooms.
* **The 1.5B planner is right ~10 times in 12** on ambiguous commands. Clear commands (§4)
  don't use it. Keep Preview on until you trust a command.
* **Vision is slow (~45–52 s per new screenshot on this CPU**, 53–71 s to describe the screen).
  The MX230's 2 GB can't hold it next to the planner and speech model. It is used only when an
  element is neither exposed to accessibility nor readable as text (icons), or for “what's on
  the screen”. You can press STOP at any time while it looks.
* **Reading the screen text needs visible text.** Icon-only buttons, text drawn as images, or
  very small or low-contrast labels go to the vision model. If a label appears more than once,
  or only part of it matches, it asks before clicking.
* **Apps without accessibility** (some Electron apps; Chromium unless started with
  `--force-renderer-accessibility`; Firefox unless `--enable-a11y` was used) get slower
  clicks by screen text (~1–2 s) or vision. The assistant also **cannot tell whether a field in such an app is a
  password field**, so don't dictate into password boxes of those apps.
* **Wayland is not supported for control.** GNOME on Wayland blocks synthetic input and
  window control by design. The app detects Wayland and explains how to switch: log out → ⚙ →
  **Ubuntu on Xorg**.
* **Global hotkeys** (Ctrl+Shift+Esc, Ctrl+Alt+Space) are grabbed through X11. If another app
  already owns one, the window tells you. Change them under `[hotkeys]` in the config.
* **Intermittent:** in one earlier GUI-suite run, a button lookup through accessibility failed
  and the engine fell back to vision. It has not happened again, and the cause is not known. Such
  a lookup now falls back to the screen text first (~1–2 s). To see the details, start the app
  with `SKYDIVE_DEBUG=1 open-skydive-local` from a terminal.
* **GPU speech needs an NVIDIA card with working CUDA from Python.** The installer adds the
  CUDA 12 / cuDNN 9 user-space libraries (~2 GB). Without them, speech runs on the CPU
  (ONNX, ~1.5 s per command).
* The upstream Open Skydive desktop client (Rust/Tauri AppImage) needs GLIBC 2.43, newer than
  Ubuntu 24.04's. It is not used, and system glibc was not touched. This native GTK window
  replaces it. Upstream's own “drive” mode refusal in its headless client is unchanged. This
  app has its own consent, confirmation and stop controls instead.

## 9. Privacy and network

* All speech recognition, planning and vision run locally: Ollama on 127.0.0.1 and Whisper
  in-process. `OLLAMA_NO_CLOUD=1` disables Ollama's cloud models. The offline test in §7 shows
  zero non-local connections.
* Network is used only when **you ask for it**. “Open YouTube” or “search for …” opens your
  browser (search uses DuckDuckGo; change `search_url`).
* A short log of commands and outcomes is kept in `~/.local/state/openskydive-local/runs.jsonl`
  with typed text redacted. Set `log_runs = false` to disable it.

## 10. Settings and files

| Path | Purpose |
|---|---|
| `~/.config/openskydive-local/config.toml` | models, speech model, `engine` (auto / onnx / faster-whisper) and language, default mode, hotkeys, `ocr_fallback`, vision fallback, `vision_num_gpu` |
| `~/.config/systemd/user/ollama-local.service` | local model server (127.0.0.1:11434) |
| `~/.local/share/applications/open-skydive-linux-local.desktop` | Applications-menu entry |
| `~/.local/bin/open-skydive-local`, `open-skydive-local-stop`, `skydive-local` | launchers. The old prototype names `openskydive-local` / `openskydive-local-stop` now point to these. |
| `~/.ollama/models`, `~/.openskydive/models` | downloaded models (Whisper ONNX, `faster-whisper-small` for the GPU); the screen-text models ship inside the `rapidocr` package |
| `~/.local/share/openskydive-local/backup-*` | backups of everything the installer replaced |
| `~/.local/state/openskydive-local/memory.jsonl` | phrases it learned from you (Teach, corrections) |
| `~/.local/share/openskydive-local/voice/` | your voice recordings for `skydive-local voice train` |

The previous prototype is backed up, not deleted. Its brain service `openskydive-local.service`
was stopped but its unit file is unchanged.
