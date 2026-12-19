"""Normalization for matching Arabic (MSA and Levantine) and English commands.

Only used to *match* commands. Text that will be typed (dictation) is never
normalized: it is taken from the original command so Arabic is typed exactly.
"""

from __future__ import annotations

import re
import unicodedata

# Harakat, tanween, shadda, sukun, superscript alef, Quranic marks.
_TASHKEEL = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]")
_TATWEEL = "\u0640"
_BIDI_CONTROLS = re.compile(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069\u061c\ufeff]")
_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_PUNCT = re.compile(r"[\"'`«»“”‘’!?؟.,،؛;:()\[\]{}…]+")
_SPACES = re.compile(r"\s+")


def has_arabic(text: str) -> bool:
    return bool(re.search(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]", text))


def detect_language(text: str) -> str:
    """'ar', 'en' or 'mixed' (both scripts), by letters present."""
    ar = len(re.findall(r"[\u0600-\u06FF]", text))
    en = len(re.findall(r"[A-Za-z]", text))
    if ar and en:
        return "mixed" if min(ar, en) >= 2 else ("ar" if ar > en else "en")
    return "ar" if ar else "en"


def strip_marks(text: str) -> str:
    """Remove harakat, tatweel and invisible bidi controls; keep letters as typed."""
    text = _BIDI_CONTROLS.sub("", text)
    return _TASHKEEL.sub("", text).replace(_TATWEEL, "")


def normalize(text: str) -> str:
    """Lower-case, unify Arabic letter variants, Arabic-Indic digits, punctuation."""
    text = unicodedata.normalize("NFKC", strip_marks(text))
    text = text.translate(_AR_DIGITS).lower()
    text = re.sub("[أإآٱ]", "ا", text)
    text = text.replace("ى", "ي").replace("ؤ", "و").replace("ئ", "ي").replace("ة", "ه")
    text = text.replace("گ", "ك").replace("پ", "ب").replace("ڤ", "ف").replace("چ", "ج")
    text = _PUNCT.sub(" ", text)
    return _SPACES.sub(" ", text).strip()


def strip_article(word: str) -> str:
    """Drop the Arabic definite article (and 'wal', 'bil', 'lil' forms) from one word."""
    for prefix in ("وال", "بال", "فال", "كال", "لل", "ال"):
        if word.startswith(prefix) and len(word) > len(prefix) + 1:
            return word[len(prefix):]
    return word


def key_form(text: str) -> str:
    """Normalized, article-free, space-free form for fuzzy app/window matching."""
    words = [strip_article(w) for w in normalize(text).split()]
    return re.sub(r"[\W_]+", "", "".join(words))
