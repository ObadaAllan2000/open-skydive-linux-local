"""Teach the speech model your own voice and accent, entirely on this computer.

  skydive-local voice record   # say ~150 short commands (about 15 minutes), saved locally
  skydive-local voice test     # how well the current speech model hears *your* recordings
  skydive-local voice train    # adapt whisper-small to them (CPU, minutes), keep it only if better

Training is a LoRA adapter on Whisper's *decoder* only: the encoder stays frozen and is run
once per clip, so a laptop CPU is enough and the general model is disturbed as little as
possible. The adapter is merged, converted to the same CTranslate2 int8 format as the stock
model, then compared with the stock model on recordings it never trained on (and on the
project's own command corpus, if present, to catch forgetting). It is adopted only if it is
better; otherwise the stock model stays in use. Nothing leaves the machine.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import shutil
import time
import wave
from pathlib import Path

from . import intents, knowledge
from .textnorm import has_arabic, normalize, strip_marks

DATA_DIR = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "openskydive-local" / "voice"
CLIPS_DIR = DATA_DIR / "clips"
META = DATA_DIR / "clips.jsonl"
REPORT = DATA_DIR / "last_training.json"
PERSONAL = "small-personal"  # -> <models>/faster-whisper-small-personal
RATE = 16000
MIN_CLIPS = 40

# Plain commands and dictation, said the user's own way, on top of the Jordanian phrase list.
PLAIN_PROMPTS = [
    "افتح الحاسبة", "افتح جوجل كروم", "افتح فايرفوكس", "افتح التيرمنال", "افتح الملفات", "افتح الاعدادات",
    "سكر الشباك", "صغر الشباك", "كبر الشباك", "روح على التيرمنال", "تاب جديد", "سكر التاب",
    "نزل لتحت", "طلع لفوق", "ارجع", "حدث الصفحة", "علي الصوت", "وطي الصوت", "اسكت الصوت",
    "انسخ", "الصق", "احفظ", "تراجع", "حدد الكل", "اضغط انتر", "اضغط على ارسال",
    "ابحث عن مطاعم في عمان", "ابحث في يوتيوب عن اغاني عمرو دياب", "اكتب مرحبا كيفك",
    "اكتب انا جاي بعد شوي", "اكتب الاجتماع الساعة خمسة", "افتح يوتيوب في تاب جديد",
    "قديش الساعة", "شو في عالشاشة", "وقف", "لا", "نعم نفذ",
    "open the calculator", "open chrome", "close this window", "new tab", "close the tab",
    "scroll down", "scroll up", "go back", "switch to the terminal", "volume up", "volume down",
    "type hello world", "search for the weather in Amman", "press enter", "take a screenshot",
    "what time is it", "what's on the screen", "stop", "yes do it", "no",
]


# ------------------------------------------------------------------ recordings
def prompts() -> list[str]:
    seen, out = set(), []
    for p in [e.say for e in knowledge.builtin_entries()] + PLAIN_PROMPTS:
        p = strip_marks(p).strip()
        if p and normalize(p) not in seen:
            seen.add(normalize(p))
            out.append(p)
    return out


def clips() -> list[dict]:
    """Recorded clips (latest record per file), skipping deleted/missing ones."""
    by_file: dict[str, dict] = {}
    if META.exists():
        for line in META.read_text("utf-8").splitlines():
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if r.get("deleted"):
                by_file.pop(r.get("file", ""), None)
            elif r.get("file") and r.get("text"):
                by_file[r["file"]] = r
    return [r for r in by_file.values() if (CLIPS_DIR / r["file"]).is_file()]


def _append_meta(record: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with META.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def _save_wav(path: Path, pcm: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm)


def _load_wave(path: Path):
    import numpy as np

    from .stt import read_wav

    pcm, rate = read_wav(str(path))
    x = np.frombuffer(pcm[: len(pcm) // 2 * 2], np.int16).astype(np.float32) / 32768
    if rate != RATE and len(x):
        at = np.arange(int(len(x) * RATE / rate)) * rate / RATE
        x = np.interp(at, np.arange(len(x)), x).astype(np.float32)
    return x


def record(microphone: str = "", *, inp=input, out=print) -> int:
    """Interactive: show each phrase, record it once spoken, save it. Resumable."""
    from .stt import Recorder, SpeechError

    have = {normalize(c["prompt"]) for c in clips() if c.get("prompt")}
    todo = [p for p in prompts() if normalize(p) not in have]
    total = len(prompts())
    out("Say each phrase the way YOU normally say it (your accent, your speed), after pressing Enter.\n"
        "Recording stops by itself after a short pause. Everything stays on this computer, in\n"
        f"{DATA_DIR}\n"
        "Keys: Enter = record · e = I said it differently (type what you said) · s = skip · q = quit\n"
        "قول كل جملة بطريقتك العادية بعد ما تكبس Enter. التسجيل بوقف لحاله بعد سكتة قصيرة.\n")
    done = total - len(todo)
    for prompt in todo:
        out(f"\n[{done + 1}/{total}]   {prompt}")
        while True:
            try:
                key = inp("  Enter / e / s / q > ").strip().lower()
            except EOFError:
                return done
            if key == "q":
                out(f"Saved {done} of {total}. Run `skydive-local voice record` again to continue.")
                return done
            if key == "s":
                break
            said = prompt
            if key == "e":
                said = inp("  What will you say? / شو رح تحكي؟ > ").strip() or prompt
                inp("  Enter to record > ")
            rec = Recorder(auto_stop=True, silence_ms=900, max_s=10.0, target=microphone, no_speech_s=6.0)
            try:
                rec.start()
                out("  🎤 speak now / احكي هسا …")
                rec.done.wait(16)
                pcm = rec.stop()
            except SpeechError as e:
                out(f"  Microphone error: {e}")
                return done
            if not rec.heard or len(pcm) < RATE * 2 * 0.4:
                out("  I heard no speech. Again. / ما سمعت اشي، كمان مرة.")
                continue
            name = f"{int(time.time() * 1000)}.wav"
            while (CLIPS_DIR / name).exists():
                name = f"{int(name[:-4]) + 1}.wav"
            _save_wav(CLIPS_DIR / name, pcm)
            _append_meta({"file": name, "text": said, "prompt": prompt, "seconds": round(len(pcm) / 2 / RATE, 2),
                          "t": round(time.time())})
            done += 1
            out(f"  ✓ saved ({len(pcm) / 2 / RATE:.1f} s)")
            break
    out(f"\nAll {done} phrases recorded. Next: `skydive-local voice test`, then `skydive-local voice train`.")
    return done


# ------------------------------------------------------------------ evaluation
def _edit(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def meaning(text: str, kb: knowledge.Knowledge | None = None):
    """What the assistant would do for `text` (rules, then the Jordanian phrase list), comparable."""
    steps = intents.parse(text, from_voice=True)
    if steps is None:
        kb = kb or knowledge.Knowledge(memory_file=None)
        hit = kb.lookup(text)
        if hit is not None:
            if intents.is_stop(hit.entry.means):
                return ("stop",)
            steps = intents.parse(hit.entry.means, from_voice=True)
    if steps is None:
        return ("stop",) if intents.is_stop(text) else None
    return tuple((s.kind, normalize(s.target), normalize(s.text), s.keys, s.direction) for s in steps)


def _transcriber(model: str, log=print):
    from .stt_fast import FastTranscriber

    try:
        return FastTranscriber(model, device="auto", prompt=True)
    except Exception as e:  # GPU busy/out of memory: the CPU is slower but fine
        log(f"  ({model} on the GPU failed: {e}; using the CPU)")
        return FastTranscriber(model, device="cpu", prompt=True)


def evaluate(model: str, items: list[tuple[Path, str]], log=print) -> dict:
    """Character error rate and 'understood the same as what was said' rate on (wav, text) pairs."""
    import gc

    tr = _transcriber(model, log)
    kb = knowledge.Knowledge(memory_file=None)
    errs = chars = same = exact = 0
    rows = []
    t0 = time.perf_counter()
    for wav, ref in items:
        pcm = (_load_wave(wav) * 32767).astype("int16").tobytes()
        lang = "ar" if has_arabic(ref) else "en"
        hyp = tr.transcribe(pcm, "auto").text
        r, h = normalize(ref), normalize(hyp)
        e = _edit(r, h)
        errs, chars = errs + e, chars + max(1, len(r))
        ok = meaning(ref, kb) is not None and meaning(hyp, kb) == meaning(ref, kb)
        same += ok
        exact += r == h
        rows.append({"file": wav.name, "lang": lang, "ref": ref, "heard": hyp, "understood": ok})
    del tr
    gc.collect()
    n = max(1, len(items))
    return {"model": model, "clips": len(items), "cer": round(errs / chars, 4), "understood": same,
            "understood_rate": round(same / n, 3), "exact": exact, "seconds": round(time.perf_counter() - t0, 1),
            "rows": rows}


def _items(recs: list[dict]) -> list[tuple[Path, str]]:
    return [(CLIPS_DIR / r["file"], r["text"]) for r in recs]


def _held_out(rec: dict) -> bool:
    return int(hashlib.sha1(rec["file"].encode()).hexdigest(), 16) % 7 == 0  # ~15%, stable


def guard_items() -> list[tuple[Path, str]]:
    """The project's own spoken command corpus (if generated locally): catches forgetting."""
    root = Path(__file__).resolve().parents[2] / "tests/linux_local/speech/commands"
    man = root / "manifest.json"
    if not man.exists():
        return []
    data = json.loads(man.read_text("utf-8"))
    return [(root / f"{k}.wav", v["text"]) for k, v in data.items() if (root / f"{k}.wav").is_file()]


def test(log=print) -> dict:
    from .stt_fast import model_ready

    recs = clips()
    if not recs:
        log("No recordings yet. Run `skydive-local voice record` first.")
        return {}
    res = {"standard": evaluate("small", _items(recs), log)}
    if model_ready(PERSONAL):
        res["personal"] = evaluate(PERSONAL, _items(recs), log)
    for k, r in res.items():
        log(f"{k:9}: understood {r['understood']}/{r['clips']} ({r['understood_rate']:.0%}), "
            f"character errors {r['cer']:.1%}, exact {r['exact']}/{r['clips']}")
    worst = [row for row in res["standard"]["rows"] if not row["understood"]][:15]
    if worst:
        log("Misunderstood by the standard model (said → heard):")
        for row in worst:
            log(f"  {row['ref']}  →  {row['heard']}")
    return res


# ------------------------------------------------------------------ training
def base_hf() -> Path:
    from openskydive.audio.local_speech import models_root

    p = models_root() / "whisper-small-hf"
    if not (p / "model.safetensors").is_file():
        from huggingface_hub import snapshot_download

        snapshot_download("openai/whisper-small", local_dir=str(p), allow_patterns=[
            "config.json", "generation_config.json", "model.safetensors", "tokenizer.json", "tokenizer_config.json",
            "vocab.json", "merges.txt", "normalizer.json", "added_tokens.json", "special_tokens_map.json",
            "preprocessor_config.json"])
    return p


def _convert(hf_dir: Path, out_dir: Path) -> None:
    from ctranslate2.converters import TransformersConverter

    class Converter(TransformersConverter):
        def load_model(self, model_class, model_name_or_path, **kwargs):
            if "dtype" in kwargs:  # ctranslate2 4.9 passes `dtype`; transformers 4.48 calls it torch_dtype
                kwargs["torch_dtype"] = kwargs.pop("dtype")
            return model_class.from_pretrained(model_name_or_path, **kwargs)

    Converter(str(hf_dir), copy_files=["tokenizer.json", "preprocessor_config.json"]).convert(
        str(out_dir), quantization="int8", force=True)


def train(*, epochs: int = 5, lr: float = 1e-4, rank: int = 16, batch: int = 8, records: list[dict] | None = None,
          adopt: bool = True, log=print) -> dict:
    """LoRA-adapt whisper-small's decoder to the recorded clips; adopt it only if it is better."""
    from openskydive.audio.local_speech import models_root

    recs = records if records is not None else clips()
    if len(recs) < MIN_CLIPS:
        raise RuntimeError(f"Only {len(recs)} recordings; record at least {MIN_CLIPS} "
                           "(`skydive-local voice record`, ideally all of them) first.")
    try:
        import torch
        from peft import LoraConfig, get_peft_model
        from transformers import WhisperForConditionalGeneration, WhisperProcessor
    except ImportError as e:
        root = Path(__file__).resolve().parents[2]
        raise RuntimeError(f"Training needs extra libraries ({e.name}); install them once with:\n"
                           f"  {root}/.venv/bin/pip install -e '{root}[linux-local-train]'") from e
    held = [r for r in recs if _held_out(r)]
    train_recs = [r for r in recs if not _held_out(r)]
    log(f"{len(train_recs)} clips to learn from, {len(held)} kept aside to check the result.")
    torch.set_num_threads(max(1, (os.cpu_count() or 4)))
    torch.manual_seed(0)
    random.seed(0)
    t0 = time.perf_counter()
    base = base_hf()
    proc = WhisperProcessor.from_pretrained(str(base))
    model = WhisperForConditionalGeneration.from_pretrained(str(base), torch_dtype=torch.float32)
    model.eval()

    log("1/4 Listening to every clip once (frozen encoder)…")
    data = []
    tok = proc.tokenizer
    for i, r in enumerate(train_recs):
        x = _load_wave(CLIPS_DIR / r["file"])
        feats = proc.feature_extractor(x, sampling_rate=RATE, return_tensors="pt").input_features
        with torch.no_grad():
            enc = model.model.encoder(feats).last_hidden_state[0].to(torch.float16)
        tok.set_prefix_tokens(language="ar" if has_arabic(r["text"]) else "en", task="transcribe",
                              predict_timestamps=False)
        ids = tok(" " + strip_marks(r["text"]).strip()).input_ids
        data.append((enc, ids))
        if (i + 1) % 20 == 0:
            log(f"    {i + 1}/{len(train_recs)}")

    log("2/4 Training the adapter…")
    cfg = LoraConfig(r=rank, lora_alpha=32, lora_dropout=0.05, bias="none",
                     target_modules=r".*decoder\.layers\.\d+\.(self_attn|encoder_attn)\.(q_proj|v_proj)")
    pm = get_peft_model(model, cfg)
    pm.train()
    opt = torch.optim.AdamW([p for p in pm.parameters() if p.requires_grad], lr=lr, weight_decay=0.01)
    pad = tok.eos_token_id
    steps_total = epochs * ((len(data) + batch - 1) // batch)
    sched = torch.optim.lr_scheduler.LambdaLR(opt, lambda s: min(1.0, (s + 1) / 5) * max(0.05, 1 - s / steps_total))
    losses = []
    for ep in range(epochs):
        random.shuffle(data)
        ep_loss = []
        for b in range(0, len(data), batch):
            chunk = data[b:b + batch]
            enc = torch.stack([c[0] for c in chunk]).float()
            n = max(len(c[1]) for c in chunk) - 1
            dec = torch.full((len(chunk), n), pad, dtype=torch.long)
            tgt = torch.full((len(chunk), n), -100, dtype=torch.long)
            mask = torch.zeros((len(chunk), n), dtype=torch.long)
            for j, (_, ids) in enumerate(chunk):
                k = len(ids) - 1
                dec[j, :k] = torch.tensor(ids[:-1])
                tgt[j, :k] = torch.tensor(ids[1:])
                mask[j, :k] = 1
            tgt[:, :3] = -100  # language/task/no-timestamps tokens are forced at inference, not predicted
            out = pm(encoder_outputs=(enc,), decoder_input_ids=dec, decoder_attention_mask=mask)
            loss = torch.nn.functional.cross_entropy(out.logits.transpose(1, 2), tgt, ignore_index=-100)
            opt.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(pm.parameters(), 1.0)
            opt.step()
            sched.step()
            ep_loss.append(loss.item())
        losses.append(sum(ep_loss) / len(ep_loss))
        log(f"    epoch {ep + 1}/{epochs}: loss {losses[-1]:.3f}")

    log("3/4 Building the speech model…")
    root = models_root()
    work = root / "_personal-work"
    shutil.rmtree(work, ignore_errors=True)
    merged = pm.merge_and_unload()
    merged.save_pretrained(str(work / "hf"))
    proc.save_pretrained(str(work / "hf"))
    for f in ("tokenizer.json", "preprocessor_config.json"):
        if not (work / "hf" / f).exists():
            shutil.copy(base / f, work / "hf" / f)
    cand = root / "faster-whisper-small-personal-candidate"
    _convert(work / "hf", cand)
    del merged, pm, model
    shutil.rmtree(work / "hf", ignore_errors=True)

    log("4/4 Comparing with the standard model on clips it never trained on…")
    report = {"time": time.strftime("%Y-%m-%d %H:%M"), "train_clips": len(train_recs), "held_out_clips": len(held),
              "epochs": epochs, "lr": lr, "rank": rank, "losses": [round(x, 4) for x in losses],
              "train_seconds": round(time.perf_counter() - t0)}
    held_items = _items(held)
    base_h, cand_h = evaluate("small", held_items, log), evaluate(str(cand), held_items, log)
    report["held_out"] = {"standard": _summary(base_h), "personal": _summary(cand_h)}
    better = cand_h["cer"] < base_h["cer"] and cand_h["understood"] >= base_h["understood"]
    guard = guard_items()
    if guard:
        base_g, cand_g = evaluate("small", guard, log), evaluate(str(cand), guard, log)
        report["general"] = {"standard": _summary(base_g), "personal": _summary(cand_g)}
        forgot = cand_g["understood"] < base_g["understood"] - 1 or cand_g["cer"] > base_g["cer"] * 1.1 + 0.01
        better = better and not forgot
        report["forgetting"] = forgot
    report["better"] = bool(better)
    report["adopted"] = bool(better and adopt)
    if report["adopted"]:
        dest = root / f"faster-whisper-{PERSONAL}"
        if dest.exists():
            prev = root / f"faster-whisper-{PERSONAL}-previous"
            shutil.rmtree(prev, ignore_errors=True)
            dest.rename(prev)
        cand.rename(dest)
        report["model_dir"] = str(dest)
    else:
        report["model_dir"] = str(cand)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=1), "utf-8")
    h = report["held_out"]
    log(f"Held-out: standard understood {h['standard']['understood']}/{h['standard']['clips']} "
        f"(errors {h['standard']['cer']:.1%}) · yours {h['personal']['understood']}/{h['personal']['clips']} "
        f"(errors {h['personal']['cer']:.1%})")
    if "general" in report:
        g = report["general"]
        log(f"General commands: standard {g['standard']['understood']}/{g['standard']['clips']} · "
            f"yours {g['personal']['understood']}/{g['personal']['clips']}")
    if report["adopted"]:
        log("✓ Adopted: restart the app to use your personal speech model.")
    elif better:
        log(f"Better than the standard model, but not adopted (adopt=False); it is in {cand}.")
    else:
        log("Not adopted: it was not better than the standard model, which stays in use. "
            "More recordings usually help.")
    return report


def _summary(r: dict) -> dict:
    return {k: r[k] for k in ("clips", "cer", "understood", "understood_rate", "exact")}


def status(log=print) -> None:
    from .stt_fast import model_path, model_ready

    recs = clips()
    secs = sum(r.get("seconds", 0) for r in recs)
    log(f"Recordings: {len(recs)} of {len(prompts())} phrases ({secs / 60:.1f} min) in {CLIPS_DIR}")
    log(f"Personal speech model: {'yes, ' + str(model_path(PERSONAL)) if model_ready(PERSONAL) else 'not trained yet'}")
    if REPORT.exists():
        r = json.loads(REPORT.read_text("utf-8"))
        log(f"Last training {r['time']}: adopted={r['adopted']}, held-out {r['held_out']}")

