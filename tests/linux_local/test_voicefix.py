"""Voice-command repair, OCR label matching and early transcription (no models needed)."""

import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from skydive_local import intents, voicefix  # noqa: E402
from skydive_local.ocr import Line, match_lines  # noqa: E402
from skydive_local.stt import EarlyTranscriber, Transcript  # noqa: E402


def kinds(steps):
    return [(s.kind, s.keys or s.target or s.direction or "") for s in steps or []]


# Real transcripts of the command corpus (whisper-small), and what was said.
REPAIRED = [
    ("كبر الشباكة", "كبّر الشباك"),
    ("ارجع لصفحة اللي قبل", "ارجع للصفحة اللي قبل"),
    ("تود حجم الخط", "زوّد حجم الخط"),
    ("حدث الصفخة", "حدّث الصفحة"),
    ("قدش السعب", "قديش الساعة"),
    ("شن فيه على الششة", "شو في عالشاشة"),
    ("اعريت صطحة المكتب", "اعرض سطح المكتب"),
    ("خوف سكرين شوق", "خذ سكرين شوت"),
    ("جعني لأول الصفحة", "رجعني لأول الصفحة"),
    ("New tap.", "new tab"),
    ("Twitch to the terminal", "switch to the terminal"),
    ("تابن جديد", "تاب جديد"),
]


@pytest.mark.parametrize("heard,meant", REPAIRED)
def test_misheard_commands_are_repaired(heard, meant):
    # As in the engine: a step naming a window or app that doesn't exist here is not "understood".
    def resolvable(steps):
        return all(s.kind not in ("switch_window", "close_window", "open_app") or s.target in ("terminal", "التيرمنال")
                   for s in steps)

    steps, rep = voicefix.understand(heard, resolvable=resolvable)
    assert rep is not None, heard
    assert kinds(steps) == kinds(intents.parse(meant)), (heard, rep.text)


CHATTER = [
    "شو بدك تاكل اليوم", "والله ما بعرف", "كيفك يا زلمة", "مبارح كنت عند أهلي", "الجو حلو اليوم",
    "خلينا نحكي بعدين", "وين حطيت المفاتيح", "أنا تعبان شوي", "مين اللي اتصل", "طيب", "تمام",
    "how are you doing", "I'm going to the store", "did you see the game last night", "yeah", "okay",
    "I don't know", "that's funny", "let me think", "the meeting is at three",
    # Narration in the past tense is not a command.
    "سكرت الباب", "كتبت الرسالة امبارح", "فتحت الشباك الصبح",
]


@pytest.mark.parametrize("text", CHATTER)
def test_conversation_is_not_turned_into_commands(text):
    if intents.parse(text, from_voice=True):
        pytest.skip("the plain rules already accept this phrase")
    steps, rep = voicefix.understand(text)
    assert steps is None and rep is None, (text, rep)


def test_typed_text_is_never_corrected():
    steps, rep = voicefix.understand("اكتبب مرحبا يا جماعه الشباكة")
    assert steps and steps[0].kind == "type"
    assert steps[0].text == "مرحبا يا جماعه الشباكة"


def test_harmless_policy():
    assert voicefix.harmless(intents.parse("scroll down"))
    assert voicefix.harmless(intents.parse("zoom in"))
    assert not voicefix.harmless(intents.parse("close the tab"))
    assert not voicefix.harmless(intents.parse("type hello"))
    assert not voicefix.harmless(intents.parse("click send"))


def test_distance_is_arabic_aware():
    assert voicefix.distance("النصوس", "النصوص") < 0.5
    assert voicefix.distance("الشباكه", "الشباك") <= 0.5
    assert voicefix.distance("افتح", "سكر") > 2


def _line(text, x=100, y=50, w=200, h=20):
    return Line(text, x, y, w, h, 0.99)


def test_ocr_matching():
    lines = [_line("Harmless Test Button", 10), _line("زر التجربة", 300), _line("Name/الاسم", 10, 150, 200),
             _line("Delete Everything", 500)]
    m = match_lines("زر التجربة", lines)
    assert m and m[0].text == "زر التجربة" and m[0].score == 1.0
    m = match_lines("التجربه", lines)  # normalized ة/ه, part of the label
    assert m[0].text == "زر التجربة"
    m = match_lines("الاسم", lines)
    assert m[0].text == "Name/الاسم" and m[0].x > 10 + 100  # right half of an LTR-first line
    m = match_lines("Name", lines)
    assert m[0].x < 10 + 100
    assert match_lines("Submit", lines) == []
    assert match_lines("Harmles Test Buton", lines)[0].text == "Harmless Test Button"


class _FakeTr:
    def __init__(self):
        self.calls = []

    def transcribe(self, pcm, language="auto", rate=16000):
        self.calls.append(len(pcm))
        time.sleep(0.05)
        return Transcript(f"len{len(pcm)}", language, 50.0, len(pcm) / 32000)


def test_early_result_reused_when_speech_ended_at_the_pause():
    tr = _FakeTr()
    e = EarlyTranscriber(tr, "en")
    e.on_pause(b"\0" * 1000)
    out = e.final(b"\0" * 1600, voice_end=900)
    assert out.text == "len1000" and out.early and tr.calls == [1000]


def test_early_result_dropped_when_speech_resumed():
    tr = _FakeTr()
    e = EarlyTranscriber(tr, "en")
    e.on_pause(b"\0" * 1000)
    out = e.final(b"\0" * 3000, voice_end=2500)
    assert out.text == "len3000" and not out.early


def test_no_pause_means_one_normal_pass():
    tr = _FakeTr()
    out = EarlyTranscriber(tr, "ar").final(b"\0" * 800, voice_end=800)
    assert out.text == "len800" and tr.calls == [800]


def test_queued_pause_after_resumed_speech_is_used():
    tr = _FakeTr()
    e = EarlyTranscriber(tr, "en")
    e.on_pause(b"\0" * 1000)  # first pause (speech then resumes)
    e.on_pause(b"\0" * 2000)  # second pause while the first pass still runs: queued
    out = e.final(b"\0" * 2600, voice_end=1900)
    assert out.text == "len2000" and out.early and tr.calls == [1000, 2000]
