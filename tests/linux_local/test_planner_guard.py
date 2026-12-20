"""The planner may not invent window actions the user never asked for (seen in real use)."""

import pytest

from skydive_local.planner import check_actions
from skydive_local.steps import PlanError, Step


def kinds(steps):
    return [s.kind for s in steps]


@pytest.mark.parametrize("command,plan,want", [
    ("اعمل سكرول للصفحة", [Step("minimize_window")], None),  # "scroll" became minimize
    ("ارجع عليها مش اتسكرها يا غبي", [Step("close_window"), Step("key", keys="Return")], ["key"]),
    ("ارجع لجوجل كروم على اليوتيوب", [Step("open_url", text="https://www.youtube.com/"),
                                     Step("switch_window", target="chrome"), Step("close_window")],
     ["open_url", "switch_window"]),
    ("في جوجل كروم افتح موقى يوتيوب", [Step("open_app", target="chrome"), Step("open_path", target="videos")],
     ["open_app"]),
    ("don't close it, just scroll", [Step("close_window"), Step("scroll", direction="down")], ["scroll"]),
    ("سكر الشباك هاد", [Step("close_window")], ["close_window"]),
    ("وسكّر الكروم", [Step("close_window", target="chrome")], ["close_window"]),
    ("خليها فل سكرين", [Step("maximize_window")], ["maximize_window"]),
    ("افتح مجلد التنزيلات", [Step("open_path", target="downloads")], ["open_path"]),
    ("شو في عالشاشة", [Step("describe_screen")], ["describe_screen"]),
    ("ابحث عن الطقس", [Step("search_web", text="الطقس"), Step("key", keys="Return")], ["search_web"]),
])
def test_unasked_actions_are_dropped(command, plan, want):
    if want is None:
        with pytest.raises(PlanError):
            check_actions(plan, command)
    else:
        assert kinds(check_actions(plan, command)) == want


@pytest.mark.parametrize("command,plan,want", [
    ("ارجع عليها مش اتسكرها", [Step("switch_window", target="Ubuntu")], None),
    ("افتع لأي اكونت فيهم", [Step("open_app", target="chrome"), Step("scroll", direction="bottom")], None),
    ("Open the first result.", [Step("open_url", text="https://duckduckgo.com/?q=Open+Skydive+Linux+Local")], None),
    ("ممكن تفتحلي الكالكوليتر وتحسب ١٢ ضرب ٨", [Step("open_app", target="calculator"), Step("type", text="12*8"),
                                              Step("key", keys="Return")], ["open_app", "type", "key"]),
    ("افتح الجيميل", [Step("open_url", text="https://mail.google.com/")], ["open_url"]),
    ("افتح لعب التابل فيها صورة", [Step("open_path", target="pictures"), Step("scroll", direction="right"),
                                  Step("click", target="Open Skydive Linux Local"), Step("scroll", direction="left")], None),
])
def test_targets_must_come_from_the_command(command, plan, want):
    if want is None:
        with pytest.raises(PlanError):
            check_actions(plan, command)
    else:
        assert kinds(check_actions(plan, command)) == want
