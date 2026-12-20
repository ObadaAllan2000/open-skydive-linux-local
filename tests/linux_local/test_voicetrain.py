"""Voice enrollment bookkeeping and scoring (no microphone or training here)."""

import json
import threading

import pytest

from skydive_local import stt, voicetrain as vt


@pytest.fixture()
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(vt, "DATA_DIR", tmp_path)
    monkeypatch.setattr(vt, "CLIPS_DIR", tmp_path / "clips")
    monkeypatch.setattr(vt, "META", tmp_path / "clips.jsonl")
    return tmp_path


class FakeRecorder:
    said = b"\x10\x00" * 16000  # 1 s

    def __init__(self, **kw):
        self.done = threading.Event()
        self.heard = True

    def start(self):
        self.done.set()

    def stop(self):
        return self.said


def test_prompts_cover_jordanian_and_english_without_duplicates():
    p = vt.prompts()
    assert len(p) >= 150
    assert len({vt.normalize(x) for x in p}) == len(p)
    assert any(vt.has_arabic(x) for x in p) and any(not vt.has_arabic(x) for x in p)
    assert all("ّ" not in x for x in p)  # shadda stripped: Whisper does not write it


def test_record_saves_clips_resumes_and_accepts_own_wording(data, monkeypatch):
    monkeypatch.setattr(stt, "Recorder", FakeRecorder)
    keys = iter(["", "e", "شغلي الكروم يا زلمه", "", "s", "q"])
    out = []
    done = vt.record(inp=lambda _p="": next(keys), out=out.append)
    recs = vt.clips()
    assert done == 2 and len(recs) == 2
    first, second = recs
    assert first["text"] == first["prompt"] == vt.prompts()[0]
    assert second["text"] == "شغلي الكروم يا زلمه" and second["prompt"] == vt.prompts()[1]
    assert all((vt.CLIPS_DIR / r["file"]).stat().st_size > 30000 for r in recs)
    # resuming starts after what is already recorded (the skipped one comes back)
    keys = iter(["q"])
    out.clear()
    vt.record(inp=lambda _p="": next(keys), out=out.append)
    assert any(vt.prompts()[2] in line for line in out)


def test_silence_is_not_saved(data, monkeypatch):
    class Silent(FakeRecorder):
        def __init__(self, **kw):
            super().__init__(**kw)
            self.heard = False

    monkeypatch.setattr(stt, "Recorder", Silent)
    keys = iter(["", "q"])
    vt.record(inp=lambda _p="": next(keys), out=lambda *_: None)
    assert vt.clips() == []


def test_deleted_and_missing_clips_are_ignored(data):
    (data / "clips").mkdir()
    (data / "clips" / "a.wav").write_bytes(b"x")
    lines = [{"file": "a.wav", "text": "افتح الحاسبه"}, {"file": "b.wav", "text": "missing file"},
             {"file": "a.wav", "deleted": True}]
    (data / "clips.jsonl").write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\nnot json\n")
    assert vt.clips() == []


def test_meaning_compares_what_the_assistant_would_do():
    assert vt.meaning("افتح الحاسبة") == vt.meaning("افتح الحاسبه")
    assert vt.meaning("زيدلي تاب") == vt.meaning("تاب جديد")  # Jordanian phrase list
    assert vt.meaning("سكر الشباك") != vt.meaning("صغر الشباك")
    assert vt.meaning("مرحبا كيف حالك") is None
    assert vt.meaning("وقف") == ("stop",)


def test_edit_distance():
    assert vt._edit("", "abc") == 3
    assert vt._edit("kitten", "sitting") == 3
    assert vt._edit("سكر", "سكر") == 0


def test_held_out_split_is_stable_and_about_fifteen_percent():
    recs = [{"file": f"{i}.wav"} for i in range(700)]
    held = [r for r in recs if vt._held_out(r)]
    assert 70 <= len(held) <= 130
    assert held == [r for r in recs if vt._held_out(r)]


def test_training_refuses_too_few_clips(data):
    with pytest.raises(RuntimeError, match="record at least"):
        vt.train(records=[{"file": "a.wav", "text": "x"}] * 3, log=lambda *_: None)
