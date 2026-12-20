"""Fast-path parser: Arabic (MSA + Jordanian), English and mixed commands."""

import pytest

from skydive_local import intents
from skydive_local.steps import PlanError


def kinds(text, **kw):
    steps = intents.parse(text, **kw)
    return None if steps is None else [(s.kind, s.target or s.text or s.keys or s.direction) for s in steps]


@pytest.mark.parametrize("text, expected", [
    ("open firefox", [("open_app", "firefox")]),
    ("افتح الفايرفوكس", [("open_app", "الفايرفوكس")]),
    ("افتحلي الآلة الحاسبة لو سمحت", [("open_app", "الآلة الحاسبة")]),
    ("افتح لي الآلة الحاسبة لو سمحت", [("open_app", "الآلة الحاسبة")]),
    ("أفتحلي الآلة الحاسبة لو سمح", [("open_app", "الآلة الحاسبة")]),
    ("بدي افتح المتصفح", [("open_app", "المتصفح")]),
    ("ممكن تفتحلي التيرمنال", [("open_app", "التيرمنال")]),
    ("شغّل VS Code", [("open_app", "VS Code")]),
    ("روح عالكروم", [("switch_window", "الكروم")]),
    ("روح على الإعدادات", [("switch_window", "الإعدادات")]),
    ("switch to the text editor", [("switch_window", "text editor")]),
    ("scroll down a bit", [("scroll", "down")]),
    ("نزّل لتحت شوي", [("scroll", "down")]),
    ("انزل ٣ مرات", [("scroll", "down")]),
    ("اطلع لفوق", [("scroll", "up")]),
    ("scroll to the bottom", [("scroll", "bottom")]),
    ("press ctrl+shift+t", [("key", "ctrl+shift+t")]),
    ("اضغط كنترول سي", [("key", "ctrl+c")]),
    ("اضغط على انتر", [("key", "Return")]),
    ("Control S.", [("key", "ctrl+s")]),
    ("انسخ", [("key", "ctrl+c")]),
    ("احفظ", [("key", "ctrl+s")]),
    ("سيّف", [("key", "ctrl+s")]),
    ("سكّر التاب", [("key", "ctrl+w")]),
    ("سكّر الشباك", [("close_window", "")]),
    ("close firefox", [("close_window", "firefox")]),
    ("صغّر الشباك", [("minimize_window", "")]),
    ("كبّر الشباك", [("maximize_window", "")]),
    ("اضغط على زر التجربة", [("click", "التجربة")]),
    ("click the OK button", [("click", "ok")]),
    ("hit that harmless button for me", [("click", "harmless")]),
    ("double click Documents", [("click", "documents")]),
    ("علّي الصوت", [("volume", "up")]),
    ("وطّي الصوت", [("volume", "down")]),
    ("شو في عالشاشة", [("describe_screen", "")]),
    ("قديش الساعة", [("tell_time", "")]),
    ("افتح مجلد التنزيلات", [("open_path", "downloads")]),
    ("open github.com", [("open_url", "https://github.com")]),
    ("ابحث عن مطاعم في عمان", [("search_web", "مطاعم في عمان")]),
    ("استنى ثانيتين", [("wait", "")]),
])
def test_single(text, expected):
    got = kinds(text)
    assert got is not None, text
    assert [k for k, _ in got] == [k for k, _ in expected]
    for (_, have), (_, want) in zip(got, expected):
        if want:
            assert have.lower() == want.lower() or want.lower() in have.lower(), (text, got)


def test_multi_step_arabic():
    assert kinds("افتح محرر النصوص ثم اكتب مرحبا بالعالم") == [("open_app", "محرر النصوص"), ("type", "مرحبا بالعالم")]
    assert kinds("افتح الآلة الحاسبة وبعدين اكتب ٥+٥") == [("open_app", "الآلة الحاسبة"), ("type", "٥+٥")]
    assert kinds("افتح الملاحظات وكتب مرحباً") == [("open_app", "الملاحظات"), ("type", "مرحباً")]


def test_multi_step_mixed():
    assert kinds("افتح VS Code واكتب hello") == [("open_app", "VS Code"), ("type", "hello")]
    assert kinds("open the calculator and type 2+2") == [("open_app", "calculator"), ("type", "2+2")]


def test_typed_text_is_exact():
    assert kinds("اكتب السلام عليكم واضغط انتر") == [("type", "السلام عليكم"), ("key", "Return")]
    assert kinds("type I will see you then") == [("type", "I will see you then")]
    assert kinds("type salt and pepper") == [("type", "salt and pepper")]
    assert kinds('اكتب: "ثم بعدين" ثم اضغط إنتر') == [("type", "ثم بعدين"), ("key", "Return")]
    assert kinds("اكتب وكالة الأنباء") == [("type", "وكالة الأنباء")]
    # diacritics and Arabic-Indic digits in dictation are kept
    assert kinds("اكتب مَرحباً ١٢٣") == [("type", "مَرحباً ١٢٣")]


def test_voice_trailing_period_dropped_only_for_voice():
    assert kinds("Type hello.", from_voice=True) == [("type", "hello")]
    assert kinds("Type hello.") == [("type", "hello.")]


def test_unknown_goes_to_planner():
    assert intents.parse("send the email to Ahmad") is None
    assert intents.parse("can you make the window bigger") is None
    assert intents.parse("") is None


def test_refuses_shutdown():
    with pytest.raises(PlanError):
        intents.parse("طفي الكمبيوتر")
    with pytest.raises(PlanError):
        intents.parse("shut down the computer")


def test_stop_words():
    for w in ("stop", "وقف", "بطّل", "خلص", "cancel", "توقف"):
        assert intents.is_stop(w)
    assert not intents.is_stop("stop the music player")


@pytest.mark.parametrize("text, keys", [
    ("ctrl+c", "ctrl+c"), ("Ctrl Shift T", "ctrl+shift+t"), ("alt tab", "alt+Tab"), ("f5", "F5"),
    ("كنترول شفت تي", "ctrl+shift+t"), ("انتر", "Return"), ("page down", "Next"), ("super", "super"),
])
def test_parse_keys(text, keys):
    assert intents.parse_keys(text.lower()) == keys


def test_bare_letter_is_not_a_shortcut():
    assert intents.parse_keys("a") is None


def test_phrases_found_while_writing_the_docs():
    def one(text):
        steps = intents.parse(text)
        assert steps and len(steps) == 1, (text, steps)
        return steps[0]
    s = one("go to the bottom of the page")
    assert (s.kind, s.direction) == ("scroll", "bottom")
    s = one("go to the top of the page")
    assert (s.kind, s.direction) == ("scroll", "top")
    assert one("ارجع للصفحة اللي قبل").keys == "alt+Left"
    assert one("روح للصفحة اللي بعدها").keys == "alt+Right"
    s = one("اسكت الصوت")
    assert (s.kind, s.direction) == ("volume", "mute")
    assert one("زوّد حجم الخط").keys == "ctrl+plus"
    assert one("صغّر حجم الخط").keys == "ctrl+minus"
    assert one("go to the calculator").kind in ("switch_window", "open_app")   # switching still works


# Real hands-free commands from daily use that used to fail ("No installed application matches …")
# or went to the planner (and so asked "was this meant for me?").
@pytest.mark.parametrize("text,want", [
    ("افتح لتابت يوتيوب", [("open_url", "https://www.youtube.com/")]),
    ("افتح تابت Youtube", [("open_url", "https://www.youtube.com/")]),
    ("فتحلي بنيوتاب بموقع يوتيوب", [("open_url", "https://www.youtube.com/")]),
    ("افتح يوتيوب في تاب جديد", [("open_url", "https://www.youtube.com/")]),
    ("open youtube in a new tab", [("open_url", "https://www.youtube.com/")]),
    ("افتح gmail.com في تاب جديد", [("open_url", "https://gmail.com")]),
    ("افتح new tab", [("key", "ctrl+t")]),
    ("عالتاب الموجود حالياً افتح على www.example.com", [("open_url", "https://www.example.com")]),
    ("في كروم ابحث عن اخر اخبار الذكاء الاصطناعي", [("search_web", "اخر اخبار الذكاء الاصطناعي")]),
    ("in chrome search for cheap flights", [("search_web", "cheap flights")]),
])
def test_browser_tab_and_site_phrases(text, want):
    steps = intents.parse(text, from_voice=True)
    assert steps, text
    assert [(s.kind, s.keys or s.text) for s in steps] == want


def test_youtube_channel_and_chain():
    steps = intents.parse("Open Google Chrome and open a new tab and open a YouTube channel.", from_voice=True)
    assert [s.kind for s in steps] == ["open_app", "key", "open_url"]
    assert steps[2].text == "https://www.youtube.com/"


def test_browser_prefix_keeps_typed_text_exact():
    steps = intents.parse("في كروم اكتب مرحبا يا جماعة", from_voice=True)
    assert [(s.kind, s.text) for s in steps] == [("type", "مرحبا يا جماعة")]


def test_tab_words_do_not_swallow_ordinary_commands():
    assert intents.parse("Open the tab that have the picture.") is None  # left to the planner
    assert [s.kind for s in intents.parse("وافتح الحاسبة")] == ["open_app"]
    assert [s.kind for s in intents.parse("افتح التنزيلات")] == ["open_path"]
    assert [(s.kind, s.target) for s in intents.parse("open the text editor")] == [("open_app", "text editor")]


def test_browser_name_is_context_for_tabs_but_google_is_a_site():
    assert [s.keys for s in intents.parse("open a new tab in chrome")] == ["ctrl+t"]
    assert [s.keys for s in intents.parse("افتح تاب جديد بالكروم")] == ["ctrl+t"]
    assert [s.text for s in intents.parse("افتح جوجل في تاب جديد")] == ["https://www.google.com/"]
