"""Safety rules, planner output validation and text normalization."""

import json

import pytest

from skydive_local import safety
from skydive_local.planner import SCHEMA, parse_plan
from skydive_local.steps import PlanError, Step
from skydive_local.textnorm import detect_language, key_form, normalize


@pytest.mark.parametrize("text", ["ابعتلي الرسالة", "وابعتها لأحمد", "احذف الملف", "امسح كل اشي", "send the email",
                                  "delete everything", "اكتب كلمة السر", "اضغط على إرسال", "buy now", "ادفع الفاتورة"])
def test_risky_commands(text):
    assert safety.review_command(text).action == "confirm"


@pytest.mark.parametrize("text", ["افتح الفايرفوكس", "اعمل سندويش", "نزل لتحت", "open the calculator",
                                  "click the harmless test button", "زر التجربة"])
def test_safe_commands(text):
    assert safety.review_command(text).action == "allow"


def test_destructive_shell_text_denied_from_planner_anywhere():
    s = Step("type", text="sudo rm -rf /home/user/*", source="planner")
    assert safety.review_step(s, window_class="org.gnome.Nautilus").action == "deny"


def test_destructive_shell_text_denied_in_terminal():
    s = Step("type", text="rm -rf ~", source="rules")
    assert safety.review_step(s, window_class="gnome-terminal-server.Gnome-terminal").action == "deny"


def test_line_break_needs_confirmation():
    assert safety.review_step(Step("type", text="hi\nthere"), window_class="x").action == "confirm"


def test_enter_in_chat_app_needs_confirmation():
    v = safety.review_step(Step("key", keys="Return"), window_class="slack.Slack", window_title="general")
    assert v.action == "confirm"
    assert safety.review_step(Step("key", keys="Return"), window_class="gnome-calculator").action == "allow"


def test_delete_key_in_file_manager_needs_confirmation():
    assert safety.review_step(Step("key", keys="Delete"), window_class="org.gnome.Nautilus").action == "confirm"


def test_risky_click_target():
    assert safety.review_step(Step("click", target="Delete Everything")).action == "confirm"
    assert safety.review_step(Step("click", target="إرسال")).action == "confirm"
    assert safety.review_element("Password", "password text").action == "deny"


def test_parse_plan_valid():
    steps, reply = parse_plan(json.dumps({"steps": [{"action": "open_app", "target": "calculator"},
                                                    {"action": "key", "keys": "ctrl+c"},
                                                    {"action": "scroll", "direction": "down", "amount": 99}],
                                          "reply": "ok"}))
    assert [s.kind for s in steps] == ["open_app", "key", "scroll"]
    assert steps[2].amount == 30  # clamped
    assert all(s.source == "planner" for s in steps)


@pytest.mark.parametrize("payload, why", [
    ({"steps": [{"action": "run_shell", "text": "ls"}], "reply": ""}, "unknown"),
    ({"steps": [{"action": "unsupported"}], "reply": "cannot"}, "cannot"),
    ({"steps": [], "reply": ""}, "could not"),
    ({"steps": [{"action": "wait", "amount": 1000}], "reply": ""}, "could not"),
    ({"steps": [{"action": "open_url", "text": "javascript:alert(1)"}], "reply": ""}, "invalid"),
    ({"steps": [{"action": "key", "keys": "ctrl+alt+launch_missiles"}], "reply": ""}, "unknown key"),
    ({"steps": [{"action": "open_app"}], "reply": ""}, "no target"),
])
def test_parse_plan_rejects(payload, why):
    with pytest.raises(PlanError) as e:
        parse_plan(json.dumps(payload))
    assert why.lower() in str(e.value).lower()


def test_parse_plan_truncated():
    with pytest.raises(PlanError, match="ran out of tokens"):
        parse_plan('{"steps": [{"action": "op', "length")


def test_schema_lists_only_known_actions():
    enum = SCHEMA["properties"]["steps"]["items"]["properties"]["action"]["enum"]
    assert "unsupported" in enum and "run_shell" not in enum


def test_normalize():
    assert normalize("أَفْتَحُ الإعدادات") == "افتح الاعدادات"
    assert normalize("١٢٣") == "123"
    assert key_form("الآلة الحاسبة") == key_form("الاله الحاسبه")
    assert key_form("gnome-text-editor") == "gnometexteditor"
    assert detect_language("افتح Firefox") == "mixed"
    assert detect_language("open firefox") == "en"


# --- vision answer parsing (a click lands where this says) -------------------------------
from skydive_local.vision import parse_box  # noqa: E402


def test_parse_box_plain_and_fenced():
    assert parse_box('{"bbox_2d": [358, 355, 484, 392], "label": "Harmless"}') == ([358, 355, 484, 392], "Harmless")
    fenced = '```json\n{\n  "bbox_2d": [358, 355, 484, 392],\n  "label": "Harmless Test Button"\n}\n```'
    assert parse_box(fenced)[0] == [358, 355, 484, 392]


def test_parse_box_trailing_brace_does_not_shift_numbers():
    # Real qwen3-vl answer: an extra '}' made the old parser read the "2" of "bbox_2d".
    bad = '```json\n{\n  "bbox_2d": [355, 355, 485, 395], "label": "Harmless Test Button"}\n}\n```'
    assert parse_box(bad) == ([355, 355, 485, 395], "Harmless Test Button")


def test_parse_box_broken_json_uses_explicit_list_only():
    assert parse_box('"bbox_2d": [10, 20, 30, 40], "label": "OK"')[0] == [10, 20, 30, 40]
    assert parse_box("The button is at 2d 355 355 485 395") is None
    assert parse_box('{"label": "nothing"}') is None
    assert parse_box('[{"bbox_2d": [1, 2, 3, 4]}]')[0] == [1, 2, 3, 4]


# --- planner may only type what the person said ---------------------------------------
from skydive_local.planner import check_grounded  # noqa: E402
from skydive_local.steps import PlanError as _PE, Step as _St  # noqa: E402


def test_planner_type_must_be_grounded_in_command():
    # Real failure: "زوّد حجم الخط" (bigger font) was planned as typing invented words.
    with pytest.raises(_PE):
        check_grounded([_St("type", text="الحجم الرئيسي")], "زوّد حجم الخط")
    check_grounded([_St("type", text="hello world")], "write hello world in the notes")
    check_grounded([_St("type", text="مرحبا")], "اكتبلي مرحباً بالملاحظات")       # tanween/spelling variants
    check_grounded([_St("key", keys="ctrl+plus")], "زوّد حجم الخط")              # non-typing steps untouched


def test_spoken_answers_first_word_decides_and_no_wins():
    from skydive_local.gui import spoken_answer
    assert spoken_answer("نعم نفّأ") is True          # garbled second word
    assert spoken_answer("أيوه نفذ") is True
    assert spoken_answer("Yes, do it.") is True
    assert spoken_answer("لا شكرا") is False
    assert spoken_answer("No.") is False              # what Whisper made of a mis-detected "نعم": safe
    assert spoken_answer("no, yes") is False
    assert spoken_answer("بوكي") is None              # unclear -> nothing happens
    assert spoken_answer("لشكره") is False            # garbled "لا شكراً" (seen in the hands-free test)
    assert spoken_answer("لشكرا.") is False
    for yes in ("نعم، نفّذ", "نعم نفة", "يلا", "تمام", "اه نفذ", "اكيد", "ماشي", "يس", "yes do it", "okay"):
        assert spoken_answer(yes) is True, yes        # loose "no" matching never eats a yes
    assert spoken_answer("") is None
