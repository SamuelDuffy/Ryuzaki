"""Crude, dependency-free language identification for QUALITY WARNINGS only.

Method ``stopword-v1``: count hits against small function-word lists for en, es,
fr, de, pt, it, nl (words shared by several lists are removed so each hit is
distinctive). The unique top-scoring language wins; ties or zero hits give
``und`` (undetermined). Text whose letters are mostly from one non-Latin script
gets ``und-<script>`` (e.g. ``und-cyrillic``) so that a script change still shows
up as a different language. Short messages are often ``und``. This is not a
language-ID model and must not be used as a feature or reported as an accuracy.
"""

from __future__ import annotations

import unicodedata
from collections import Counter

from textstyle_core.windows import tokenize

UNDETERMINED = "und"

_RAW_STOPWORDS: dict[str, str] = {
    "en": "the and is are was were you your my this that there with have has what about "
    "just not but for of to it we they be will would can do so at on from our me he she "
    "his her been if or an all i'm it's don't",
    "es": "el los las del fue es que y por para con una pero muy estoy está como más mi "
    "yo lo al eso esto hay ser son también",
    "fr": "le les des du est était et une pour avec pas je il elle nous vous trop très "
    "mais sur dans ce cette qui au aux ça sont été c'est",
    "de": "der die das und ist nicht ich ein eine mit auch sehr war sind zu auf für den dem",
    "pt": "o os não é um uma com muito eu você foi isso mas do da em no na",
    "it": "il gli è e non che sono ho per molto io ma della nel questo",
    "nl": "de het een en niet ik je van dat met voor zijn op maar ook heel wat",
}


def _build_stopwords() -> dict[str, frozenset[str]]:
    sets = {lang: set(words.split()) for lang, words in _RAW_STOPWORDS.items()}
    shared = Counter(w for s in sets.values() for w in s)
    return {lang: frozenset(w for w in s if shared[w] == 1) for lang, s in sets.items()}


_STOPWORDS = _build_stopwords()
_SCRIPTS = (
    "CYRILLIC",
    "GREEK",
    "ARABIC",
    "HEBREW",
    "DEVANAGARI",
    "THAI",
    "HANGUL",
    "HIRAGANA",
    "KATAKANA",
    "CJK",
)


def _dominant_non_latin_script(text: str) -> str | None:
    scripts: Counter[str] = Counter()
    n_letters = 0
    for ch in text:
        if not ch.isalpha():
            continue
        n_letters += 1
        name = unicodedata.name(ch, "")
        for script in _SCRIPTS:
            if name.startswith(script):
                scripts[script] += 1
                break
    if not scripts:
        return None
    script, n = scripts.most_common(1)[0]
    return script.lower() if n * 2 > n_letters else None


def detect_language(text: str) -> str:
    script = _dominant_non_latin_script(text)
    if script is not None:
        return f"{UNDETERMINED}-{script}"
    words = [t.casefold() for t in tokenize(text) if t[0].isalnum()]
    scores = {lang: sum(w in sw for w in words) for lang, sw in _STOPWORDS.items()}
    best = max(scores.values(), default=0)
    if best == 0:
        return UNDETERMINED
    winners = [lang for lang, s in scores.items() if s == best]
    return winners[0] if len(winners) == 1 else UNDETERMINED
