"""Jordanian phrase knowledge and personal memory (local retrieval)."""

import json

import pytest

from skydive_local import intents, knowledge as K


@pytest.fixture()
def kb(tmp_path):
    return K.Knowledge(memory_file=tmp_path / "memory.jsonl")


def test_every_builtin_meaning_is_understood_by_the_rules():
    for e in K.builtin_entries():
        assert K.understood(e.means), e.means


def test_builtin_phrases_find_themselves(kb):
    for e in K.builtin_entries():
        hit = kb.lookup(e.say)
        assert hit is not None and hit.entry.means == e.means, e.say


@pytest.mark.parametrize("heard,means", [
    ("زيدلي تابب", "تاب جديد"),
    ("سكر هلتاب", "سكر التاب"),
    ("فوتني ع اليوتيوب", "افتح يوتيوب"),
    ("عليلي الصوت شوية", "علي الصوت"),
    ("خزنلي الملف", "احفظ"),
    ("رجعلي التاب الي سكرته", "رجع التاب"),
])
def test_misheard_dialect_phrases_map_to_plain_commands(kb, heard, means):
    hit = kb.lookup(heard)
    assert hit is not None and hit.entry.means == means


@pytest.mark.parametrize("text", [
    "شو رأيك بالطقس", "انا رايح عالشغل", "مرحبا كيفك", "اكتب رسالة لأحمد", "delete all my files",
    "ابعت الايميل", "امسح الملف", "سكر الجهاز", "افتح الباب", "بدي انام",
])
def test_unrelated_speech_matches_nothing(kb, text):
    assert kb.lookup(text) is None


def test_memory_is_learned_persisted_and_forgotten(tmp_path):
    f = tmp_path / "memory.jsonl"
    kb = K.Knowledge(memory_file=f)
    assert kb.recall("فتحلي البرنامج تبع الحسابات") is None
    assert kb.remember("فتحلي البرنامج تبع الحسابات", "افتح الحاسبه", how="edit")
    again = K.Knowledge(memory_file=f)
    hit = again.recall("فتحلي البرنامج تبع الحسابات")
    assert hit and hit.entry.means == "افتح الحاسبه" and hit.entry.source == "memory"
    # a slightly different hearing of the same phrase is recalled too
    assert again.recall("فتحلي البرنامج تبع الحسابا").entry.means == "افتح الحاسبه"
    assert again.forget("فتحلي البرنامج تبع الحسابات")
    assert K.Knowledge(memory_file=f).recall("فتحلي البرنامج تبع الحسابات") is None


def test_memory_only_stores_commands_the_rules_understand(kb):
    assert not kb.remember("blah", "do something vague please")
    assert not kb.remember("افتح الحاسبه", "افتح الحاسبة")  # nothing to learn
    assert not kb.remember("", "افتح الحاسبه")
    assert kb.memory == []


def test_latest_correction_wins(tmp_path):
    f = tmp_path / "memory.jsonl"
    kb = K.Knowledge(memory_file=f)
    kb.remember("شغل الاشي", "افتح الحاسبه")
    kb.remember("شغل الاشي", "افتح التيرمنال")
    assert K.Knowledge(memory_file=f).recall("شغل الاشي").entry.means == "افتح التيرمنال"


def test_corrupt_memory_lines_are_skipped(tmp_path):
    f = tmp_path / "memory.jsonl"
    f.write_text("not json\n" + json.dumps({"heard": "يلا عالحاسبه", "meant": "افتح الحاسبه"}, ensure_ascii=False) + "\n")
    assert K.Knowledge(memory_file=f).recall("يلا عالحاسبه").entry.means == "افتح الحاسبه"


def test_examples_carry_steps_for_the_planner(kb):
    ex = kb.examples("فتحلي اليوتيوب وشغل اغنيه", k=3)
    assert 1 <= len(ex) <= 3
    for say, steps in ex:
        assert steps and all(s.kind for s in steps)
    assert any("يوتيوب" in say for say, _ in ex)


def test_example_json_matches_the_planner_schema(kb):
    line = K.example_line("زيدلي تاب", intents.parse("تاب جديد", from_voice=True))
    obj = json.loads(line.split(" -> ", 1)[1])
    assert obj["steps"][0]["action"] == "key" and obj["steps"][0]["keys"] == "ctrl+t"
    assert set(obj) == {"steps", "reply"}
