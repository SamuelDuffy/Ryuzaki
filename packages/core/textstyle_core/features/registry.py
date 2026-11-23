"""Versioned registry of per-message stylometric features (outline 07.1-07.3, 07.5).

Every feature maps one message to a (numerator, denominator) pair. The per-message
value is numerator / denominator. A denominator of 0 means "not applicable to this
message" (e.g. uppercase ratio of a message with no letters). Those messages count
toward the feature's missingness instead of being filled with zero.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from .text import TextView, emoji_category

REGISTRY_VERSION = "1"

Group = Literal["length_rhythm", "orthographic", "punctuation", "emoji", "function_word"]
Aggregation = Literal["median", "q25", "q75", "pooled"]
Extractor = Callable[[TextView], tuple[float, float]]

COUNT_AGGS: tuple[Aggregation, ...] = ("median", "q25", "q75")
RATIO_AGGS: tuple[Aggregation, ...] = ("pooled", "median")
RATE_AGGS: tuple[Aggregation, ...] = ("pooled",)


@dataclass(frozen=True)
class FeatureSpec:
    name: str
    group: Group
    definition: str
    units: str
    version: str
    aggregations: tuple[Aggregation, ...]
    extract: Extractor
    language: str | None = None  # None = language-independent


# --- word lists (English) --------------------------------------------------


def _words(spaced: str) -> frozenset[str]:
    return frozenset(spaced.split())


PRONOUNS = _words(
    "i me my mine myself you your yours yourself yourselves he him his himself she her "
    "hers herself it its itself we us our ours ourselves they them their theirs "
    "themselves"
)
ARTICLES = _words("a an the")
PREPOSITIONS = _words(
    "in on at of to for with from by about into onto over after before under between "
    "through during without against among around near across behind beyond within"
)
CONJUNCTIONS = _words("and but or nor so yet because although though while if unless whereas")
AUXILIARIES = _words(
    "be am is are was were been being have has had do does did will would shall should "
    "can could may might must"
)
NEGATIONS = _words("not no never nothing nobody none neither nowhere")
FUNCTION_WORDS = PRONOUNS | ARTICLES | PREPOSITIONS | CONJUNCTIONS | AUXILIARIES | NEGATIONS
# Contractions written without the apostrophe. Ambiguous forms that are also
# ordinary words (cant, wont, its, well, were, id, ill, hell, shell, lets) are excluded.
UNAPOSTROPHED_CONTRACTIONS = _words(
    "dont didnt doesnt isnt arent wasnt werent havent hasnt hadnt couldnt wouldnt "
    "shouldnt im ive youre youve youll theyre theyve thats whats theres wouldve couldve "
    "shouldve aint"
)
UNAPOSTROPHED_NEGATIONS = frozenset(w for w in UNAPOSTROPHED_CONTRACTIONS if w.endswith("nt"))
INFORMAL_ABBREVIATIONS = _words(
    "lol lmao rofl tbh idk imo imho omg btw brb rly u ur r pls plz thx ty np ngl smh fr "
    "rn bc cuz gonna wanna gotta ya yeah yep nope k kk ok okay gr8 b4 dm irl jk nvm ppl "
    "tho"
)

_SENTENCE_END_RE = re.compile(r"[.!?\u2026]+(?=\s|$)")
_REPEATED_LETTER_RE = re.compile(r"([^\W\d_])\1{2,}", re.IGNORECASE)
_REPEATED_PUNCT_RE = re.compile(r"[!?]{2,}")
_ELLIPSIS_RE = re.compile(r"\.{3,}|\u2026")
_DASH_RE = re.compile(r"[\u2013\u2014]|--+|(?<=\s)-(?=\s)")
_DOUBLE_QUOTE_RE = re.compile('["\u201c\u201d\u201e]')


# --- helpers ---------------------------------------------------------------


def _per_token(count: int, v: TextView) -> tuple[float, float]:
    if not v.tokens:
        return 0.0, 0.0
    return float(count), float(len(v.tokens))


def _count_in(words: frozenset[str], v: TextView) -> tuple[float, float]:
    return _per_token(sum(1 for t in v.lower_tokens if t in words), v)


def _indicator(applicable: bool, value: bool) -> tuple[float, float]:
    if not applicable:
        return 0.0, 0.0
    return (1.0 if value else 0.0), 1.0


def terminal_class(v: TextView) -> str | None:
    """Terminal punctuation class of a message, ignoring trailing emoji/emoticons/space.

    Returns None when the message has no word token (not applicable). Classes:
    "ellipsis" ("..." or U+2026), "question", "exclaim", "period", "none". With
    mixed endings such as "?!" the last character decides.
    """
    if not v.tokens:
        return None
    tail = v.plain.rstrip()
    if tail.endswith("...") or tail.endswith("\u2026"):
        return "ellipsis"
    if tail.endswith("?"):
        return "question"
    if tail.endswith("!"):
        return "exclaim"
    if tail.endswith("."):
        return "period"
    return "none"


def _terminal(cls: str) -> Extractor:
    def extract(v: TextView) -> tuple[float, float]:
        got = terminal_class(v)
        return _indicator(got is not None, got == cls)

    return extract


def _sentence_count(v: TextView) -> tuple[float, float]:
    parts = _SENTENCE_END_RE.split(v.plain)
    return float(sum(1 for p in parts if TextView(p).tokens)), 1.0


def _mean_word_length(v: TextView) -> tuple[float, float]:
    return float(sum(len(t) for t in v.tokens)), float(len(v.tokens))


def _unique_fraction(v: TextView) -> tuple[float, float]:
    return float(len(set(v.lower_tokens))), float(len(v.lower_tokens))


def _first_cased_is_upper(v: TextView) -> tuple[float, float]:
    for c in v.plain:
        if c.isupper():
            return 1.0, 1.0
        if c.islower():
            return 0.0, 1.0
    return 0.0, 0.0


def _contraction_counts(v: TextView) -> tuple[int, int]:
    with_apos = sum(1 for t in v.tokens if "'" in t)
    without = sum(1 for t in v.lower_tokens if t in UNAPOSTROPHED_CONTRACTIONS)
    return with_apos, without


def _apostrophe_omission(v: TextView) -> tuple[float, float]:
    with_apos, without = _contraction_counts(v)
    return float(without), float(with_apos + without)


def _contraction_rate(v: TextView) -> tuple[float, float]:
    with_apos, without = _contraction_counts(v)
    return _per_token(with_apos + without, v)


def _negation(v: TextView) -> tuple[float, float]:
    n = sum(
        1
        for t in v.lower_tokens
        if t in NEGATIONS or t.endswith("n't") or t in UNAPOSTROPHED_NEGATIONS
    )
    return _per_token(n, v)


def _word_list(words: frozenset[str]) -> Extractor:
    return lambda v: _count_in(words, v)


def _emoji_share(category: str) -> Extractor:
    def extract(v: TextView) -> tuple[float, float]:
        n = sum(1 for e in v.emoji if emoji_category(e) == category)
        return float(n), float(len(v.emoji))

    return extract


# --- the registry ----------------------------------------------------------


def _spec(
    name: str,
    group: Group,
    definition: str,
    units: str,
    aggregations: tuple[Aggregation, ...],
    extract: Extractor,
    language: str | None = None,
) -> FeatureSpec:
    return FeatureSpec(name, group, definition, units, "1", aggregations, extract, language)


_PER_TOKEN = "count per word token"

FEATURES: tuple[FeatureSpec, ...] = (
    # 07.1 length and rhythm
    _spec(
        "char_count",
        "length_rhythm",
        "Unicode code points in the message.",
        "characters",
        COUNT_AGGS,
        lambda v: (float(len(v.text)), 1.0),
    ),
    _spec(
        "token_count",
        "length_rhythm",
        "Word tokens (letter/digit runs with internal apostrophes; emoji excluded).",
        "tokens",
        COUNT_AGGS,
        lambda v: (float(len(v.tokens)), 1.0),
    ),
    _spec(
        "sentence_count",
        "length_rhythm",
        "Segments containing a word token after splitting on runs of . ! ? or U+2026 "
        "that are followed by whitespace or end of text.",
        "sentences",
        COUNT_AGGS,
        _sentence_count,
    ),
    _spec(
        "mean_word_length",
        "length_rhythm",
        "Characters in word tokens divided by number of word tokens.",
        "characters per token",
        RATIO_AGGS,
        _mean_word_length,
    ),
    _spec(
        "unique_token_fraction",
        "length_rhythm",
        "Distinct lowercased tokens divided by tokens (length-dependent).",
        "fraction of tokens",
        RATIO_AGGS,
        _unique_fraction,
    ),
    _spec(
        "one_word_message",
        "length_rhythm",
        "1 if the message has exactly one word token. Not applicable without tokens.",
        "fraction of messages",
        RATE_AGGS,
        lambda v: _indicator(bool(v.tokens), len(v.tokens) == 1),
    ),
    # 07.2 orthographic
    _spec(
        "uppercase_ratio",
        "orthographic",
        "Uppercase letters divided by cased letters (emoji/emoticons removed).",
        "fraction of cased letters",
        RATIO_AGGS,
        lambda v: (float(v.n_upper), float(v.n_cased)),
    ),
    _spec(
        "lowercase_only_message",
        "orthographic",
        "1 if the message has cased letters and none is uppercase.",
        "fraction of messages",
        RATE_AGGS,
        lambda v: _indicator(v.n_cased > 0, v.n_upper == 0),
    ),
    _spec(
        "all_caps_message",
        "orthographic",
        "1 if the message has at least 2 cased letters and none is lowercase.",
        "fraction of messages",
        RATE_AGGS,
        lambda v: _indicator(v.n_cased >= 2, v.n_lower == 0),
    ),
    _spec(
        "initial_capital_message",
        "orthographic",
        "1 if the first cased letter of the message is uppercase.",
        "fraction of messages",
        RATE_AGGS,
        _first_cased_is_upper,
    ),
    _spec(
        "repeated_letter_rate",
        "orthographic",
        "Runs of 3+ identical letters (case-insensitive), e.g. 'sooo', per word token.",
        _PER_TOKEN,
        RATIO_AGGS,
        lambda v: _per_token(len(_REPEATED_LETTER_RE.findall(v.plain)), v),
    ),
    _spec(
        "apostrophe_omission",
        "orthographic",
        "Contractions written without apostrophe (unambiguous list, e.g. 'dont', 'im') "
        "divided by all contractions (those plus tokens containing an apostrophe).",
        "fraction of contractions",
        RATIO_AGGS,
        _apostrophe_omission,
    ),
    _spec(
        "contraction_rate",
        "orthographic",
        "Tokens containing an apostrophe plus unapostrophed contractions, per word token.",
        _PER_TOKEN,
        RATIO_AGGS,
        _contraction_rate,
        language="en",
    ),
    _spec(
        "abbreviation_rate",
        "orthographic",
        "Tokens in a fixed list of informal abbreviations/spellings (e.g. 'lol', 'tbh', "
        "'u', 'gonna'), per word token.",
        _PER_TOKEN,
        RATIO_AGGS,
        lambda v: _count_in(INFORMAL_ABBREVIATIONS, v),
        language="en",
    ),
    # 07.2 terminal punctuation
    *(
        _spec(
            f"terminal_{cls}",
            "punctuation",
            f"1 if the message's terminal class is '{cls}' (last non-space character "
            "after removing emoji/emoticons; '...'/U+2026 = ellipsis). Not applicable "
            "without word tokens.",
            "fraction of messages",
            RATE_AGGS,
            _terminal(cls),
        )
        for cls in ("period", "question", "exclaim", "ellipsis", "none")
    ),
    # 07.2 punctuation frequencies
    _spec(
        "comma_rate",
        "punctuation",
        "Commas per word token.",
        _PER_TOKEN,
        RATIO_AGGS,
        lambda v: _per_token(v.plain.count(","), v),
    ),
    _spec(
        "ellipsis_rate",
        "punctuation",
        "Runs of 3+ periods or U+2026 characters, per word token.",
        _PER_TOKEN,
        RATIO_AGGS,
        lambda v: _per_token(len(_ELLIPSIS_RE.findall(v.plain)), v),
    ),
    _spec(
        "dash_rate",
        "punctuation",
        "En/em dashes, runs of 2+ hyphens, and hyphens surrounded by whitespace, per word "
        "token (in-word hyphens are not dashes).",
        _PER_TOKEN,
        RATIO_AGGS,
        lambda v: _per_token(len(_DASH_RE.findall(v.plain)), v),
    ),
    _spec(
        "semicolon_rate",
        "punctuation",
        "Semicolons per word token.",
        _PER_TOKEN,
        RATIO_AGGS,
        lambda v: _per_token(v.plain.count(";"), v),
    ),
    _spec(
        "parenthesis_rate",
        "punctuation",
        "'(' and ')' characters (emoticons removed first) per word token.",
        _PER_TOKEN,
        RATIO_AGGS,
        lambda v: _per_token(v.plain.count("(") + v.plain.count(")"), v),
    ),
    _spec(
        "quote_rate",
        "punctuation",
        'Double-quote characters (" U+201C U+201D U+201E) per word token.',
        _PER_TOKEN,
        RATIO_AGGS,
        lambda v: _per_token(len(_DOUBLE_QUOTE_RE.findall(v.plain)), v),
    ),
    _spec(
        "exclamation_rate",
        "punctuation",
        "'!' characters per word token.",
        _PER_TOKEN,
        RATIO_AGGS,
        lambda v: _per_token(v.plain.count("!"), v),
    ),
    _spec(
        "question_rate",
        "punctuation",
        "'?' characters per word token.",
        _PER_TOKEN,
        RATIO_AGGS,
        lambda v: _per_token(v.plain.count("?"), v),
    ),
    _spec(
        "repeated_punct_rate",
        "punctuation",
        "Runs of 2+ characters from {!, ?} (e.g. '!!', '?!') per message.",
        "count per message",
        RATE_AGGS,
        lambda v: (float(len(_REPEATED_PUNCT_RE.findall(v.plain))), 1.0),
    ),
    # 07.2 emoji / emoticons
    _spec(
        "emoji_count",
        "emoji",
        "Emoji clusters (ZWJ sequences, modifiers and flags count once) per message.",
        "count per message",
        RATE_AGGS,
        lambda v: (float(len(v.emoji)), 1.0),
    ),
    _spec(
        "emoji_message",
        "emoji",
        "1 if the message contains at least one emoji cluster.",
        "fraction of messages",
        RATE_AGGS,
        lambda v: _indicator(True, bool(v.emoji)),
    ),
    _spec(
        "emoticon_count",
        "emoji",
        "Standalone ASCII emoticons (e.g. ':)', ';-P', '<3', 'xD') per message.",
        "count per message",
        RATE_AGGS,
        lambda v: (float(len(v.emoticons)), 1.0),
    ),
    *(
        _spec(
            f"emoji_share_{cat}",
            "emoji",
            f"Emoji clusters in category '{cat}' (by first code point) divided by all "
            "emoji clusters.",
            "fraction of emoji",
            RATE_AGGS,
            _emoji_share(cat),
        )
        for cat in ("face", "heart", "gesture")
    ),
    # 07.3 English function words (normalized by token count)
    *(
        _spec(
            f"fw_{label}",
            "function_word",
            f"Tokens in the English {label} list, per word token.",
            _PER_TOKEN,
            RATIO_AGGS,
            _word_list(words),
            language="en",
        )
        for label, words in (
            ("pronoun", PRONOUNS),
            ("article", ARTICLES),
            ("preposition", PREPOSITIONS),
            ("conjunction", CONJUNCTIONS),
            ("auxiliary", AUXILIARIES),
        )
    ),
    _spec(
        "fw_negation",
        "function_word",
        "Negation words (not, no, never, ...) plus tokens ending in n't and unapostrophed "
        "negative contractions (e.g. 'dont'), per word token.",
        _PER_TOKEN,
        RATIO_AGGS,
        _negation,
        language="en",
    ),
    _spec(
        "fw_total",
        "function_word",
        "Tokens in the union of the English function-word lists, per word token.",
        _PER_TOKEN,
        RATIO_AGGS,
        lambda v: _count_in(FUNCTION_WORDS, v),
        language="en",
    ),
)

REGISTRY: dict[str, FeatureSpec] = {f.name: f for f in FEATURES}
if len(REGISTRY) != len(FEATURES):  # pragma: no cover - guards edits to the table
    raise RuntimeError("duplicate feature name in registry")


def extract_message(text: str) -> dict[str, tuple[float, float]]:
    """(numerator, denominator) for every registered feature on one message.

    A zero denominator always comes with a zero numerator ("not applicable").
    """
    view = TextView(text)
    out: dict[str, tuple[float, float]] = {}
    for f in FEATURES:
        num, den = f.extract(view)
        out[f.name] = (num, den) if den > 0 else (0.0, 0.0)
    return out
