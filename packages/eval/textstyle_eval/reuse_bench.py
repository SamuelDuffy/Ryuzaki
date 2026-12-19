"""Synthetic held-out passage benchmark for text reuse (roadmap Phase 03, handoffs 1 and 2).

Everything here is generated from seeds: pseudo-words built from syllables, a small list of
function words, a few multilingual and Unicode tokens. No real message text is used.

A **fixture** is one generated corpus. It holds passage **families**: an original passage
(8-40 tokens) inside a host message and 1-3 copies inside other messages, each copy edited by
the family's edit kind (exact, case/space format, Unicode, one replacement, two insertions,
one deletion, mixed three edits, heavy edits, half reordering), embedded in unrelated text.
Controls share topic words without a common passage, carry a repeated 6-token greeting or
signature (below the index floor) or common phrases. Truth is kept as code-point
`[start, end)` pairs in the display text, before any normalization.

**Splits.** Calibration and held-out fixtures use disjoint generator seeds, and a family is
generated inside one fixture only, so edits of one original never occur on both sides.

**Envelope.** A truth pair is inside the threshold envelope when its two truth spans, in
normalized tokens, are equal with at least `min_index_tokens` tokens, or have at least
`near_min_tokens` tokens each and at most `near_max_edit_ratio` token edits relative to the
longer span; reordering is outside (unsupported) whatever its edit count.

**Metrics** (pair level, one message pair counted once):
- pair precision: predicted pairs whose best hit overlaps a truth passage of a common family
  on both sides, over predicted pairs (true reuse outside the envelope is not a false
  positive);
- pair recall: in-envelope truth pairs predicted, over in-envelope truth pairs;
- span IoU: per in-envelope true positive, code-point IoU of predicted and truth spans on each
  side; the share with both sides >= 0.8;
- candidate recall: in-envelope truth pairs the exhaustive verifier (every message pair, the
  full alignment window) supports that the seeded search also returns;
- exact/normalized oracle: the set of message pairs sharing a run of `min_index_tokens` equal
  normalized tokens (brute-force longest common substring) against the pairs the search
  returns with such a run.
Intervals are 95% percentile bootstraps resampling families (the analogue of authors).
"""

from __future__ import annotations

import itertools
import random
import unicodedata
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from textstyle_core.reuse import Findings, ReuseParams, find_reuse, text_view
from textstyle_core.reuse.align import full_window, levenshtein
from textstyle_core.reuse.retrieve import verify
from textstyle_core.reuse.text import TextView

BENCH_VERSION = "reuse-bench-v1"
CALIBRATION_SEEDS = (101, 102, 103, 104)
HELDOUT_SEEDS = (201, 202, 203, 204)

COMMON = [
    "the",
    "a",
    "to",
    "and",
    "of",
    "in",
    "on",
    "at",
    "for",
    "with",
    "is",
    "was",
    "it",
    "we",
    "you",
    "they",
    "he",
    "she",
    "this",
    "that",
    "be",
    "are",
    "from",
    "by",
    "as",
    "but",
    "or",
    "not",
    "so",
    "if",
    "then",
    "there",
    "here",
    "now",
    "all",
    "any",
    "some",
    "more",
    "out",
    "up",
    "down",
    "over",
    "will",
    "can",
    "just",
    "also",
]
SYLLABLES = [
    "ka",
    "lo",
    "mi",
    "ne",
    "ru",
    "sa",
    "ti",
    "vo",
    "be",
    "da",
    "fe",
    "gu",
    "hi",
    "jo",
    "ku",
    "la",
    "mo",
    "na",
    "pe",
    "ri",
    "so",
    "tu",
    "ve",
    "wa",
    "ya",
    "zo",
]
MULTILINGUAL = [
    "λιμάνι",
    "πλοίο",
    "ομίχλη",
    "καπετάνιος",
    "θάλασσα",
    "κύμα",
    "гавань",
    "судно",
    "туман",
    "капитан",
    "причал",
    "волна",
    "Straße",
    "Fußweg",
    "groß",
    "Hafenmeister",
    "Schleuse",
    "Brücke",
    "señal",
    "muelle",
    "niebla",
    "capitán",
    "marea",
    "liman",
    "gemi",
    "sis",
    "kaptan",
    "rıhtım",  # noqa: RUF001  (Turkish dotless i is the point)
    "dalga",
]
EMOJI = ("🚢", "⚓", "🌊", "🛟", "👩🏽‍✈️")
GREETING = ["morning", "all", "hope", "everyone", "is", "well"]  # 6 tokens: below the floor
SIGNATURE = ["--", "sent", "from", "the", "harbour", "office"]  # 6 tokens
COMMON_PHRASES = (
    "let me know if you need anything",
    "as soon as we can",
    "thanks for the update on this",
)
DISCLAIMER = [
    "this",
    "message",
    "and",
    "any",
    "attachment",
    "is",
    "confidential",
    "and",
    "intended",
    "for",
    "the",
    "addressee",
    "only",
]  # 14 tokens

EDIT_KINDS = (
    "exact",
    "format",
    "unicode",
    "replace1",
    "insert2",
    "delete1",
    "mixed3",
    "heavy",
    "reorder",
)
LENGTH_STRATA = {"short": (8, 11), "medium": (12, 19), "long": (20, 40)}


@dataclass(frozen=True)
class Occurrence:
    family: str
    msg: int
    start: int
    end: int
    variant: str


@dataclass(frozen=True)
class Family:
    family_id: str
    kind: str
    length_stratum: str
    multilingual: bool
    template: bool = False


@dataclass
class Fixture:
    name: str
    split: str
    seed: int
    texts: list[str] = field(default_factory=list)
    times: list[datetime] = field(default_factory=list)
    occurrences: list[Occurrence] = field(default_factory=list)
    families: dict[str, Family] = field(default_factory=dict)
    n_controls: int = 0


# -- generation ---------------------------------------------------------------------------------


def _vocab(rng: random.Random, n: int) -> list[str]:
    words: set[str] = set()
    while len(words) < n:
        words.add("".join(rng.choice(SYLLABLES) for _ in range(rng.randint(2, 4))))
    return sorted(words)


class _Gen:
    def __init__(self, seed: int) -> None:
        self.rng = random.Random(seed)
        self.vocab = _vocab(self.rng, 600)

    def word(self) -> str:
        if self.rng.random() < 0.45:
            return self.rng.choice(COMMON)
        return self.rng.choice(self.vocab)

    def words(self, n: int, pool: Sequence[str] | None = None) -> list[str]:
        if pool is not None:
            return [self.rng.choice(pool) for _ in range(n)]
        out = [self.word() for _ in range(n)]
        for x in range(len(out)):
            if self.rng.random() < 0.08:
                out[x] += self.rng.choice(",.;:!?")
        return out


def _join(tokens: Sequence[str], seps: Sequence[str] | None = None) -> tuple[str, list[int]]:
    """The text and each token's start offset (code points)."""
    parts: list[str] = []
    starts: list[int] = []
    pos = 0
    for x, t in enumerate(tokens):
        if x:
            sep = seps[x - 1] if seps is not None else " "
            parts.append(sep)
            pos += len(sep)
        starts.append(pos)
        parts.append(t)
        pos += len(t)
    return "".join(parts), starts


def _edit(g: _Gen, passage: list[str], kind: str) -> tuple[list[str], list[str] | None]:
    """An edited copy of the passage tokens, and its inner separators (None = single spaces)."""
    rng = g.rng
    p = list(passage)
    n = len(p)
    if kind == "exact":
        return p, None
    if kind == "format":
        p = [
            t.upper() if rng.random() < 0.3 else (t.capitalize() if rng.random() < 0.3 else t)
            for t in p
        ]
        seps = [rng.choice(("  ", "\t", "\n", " ", " ", " ")) for _ in range(n - 1)]
        return p, seps
    if kind == "unicode":
        # The copy upper-cases the ß word (ß -> SS) and some others, and is NFC where the
        # original was decomposed; the emoji glued to a word is kept on both sides.
        return [
            unicodedata.normalize("NFC", t.upper() if "ß" in t or rng.random() < 0.2 else t)
            for t in p
        ], None
    return _token_edit(g, p, kind), None


def _token_edit(g: _Gen, p: list[str], kind: str) -> list[str]:
    rng = g.rng
    n = len(p)
    if kind == "replace1":
        p[rng.randrange(n)] = g.word()
        return p
    if kind == "insert2":
        for _ in range(2):
            p.insert(rng.randrange(len(p) + 1), g.word())
        return p
    if kind == "delete1":
        del p[rng.randrange(n)]
        return p
    if kind == "mixed3":
        p[rng.randrange(n)] = g.word()
        for _ in range(2):
            p.insert(rng.randrange(len(p) + 1), g.word())
        return p
    if kind == "heavy":
        for x in rng.sample(range(n), max(3, int(0.35 * n + 0.5))):
            p[x] = g.word()
        return p
    if kind == "reorder":
        h = n // 2
        return p[h:] + p[:h]
    raise ValueError(kind)


def _place(
    fx: Fixture, g: _Gen, passage: list[str], seps: list[str] | None, fam: str, variant: str
) -> None:
    """A host message with the passage between random prefix and suffix text."""
    pre = g.words(g.rng.choice((0, 0, g.rng.randint(1, 40))))
    post = g.words(g.rng.choice((0, g.rng.randint(1, 40))))
    tokens = pre + passage + post
    inner = seps if seps is not None else [" "] * (len(passage) - 1)
    all_seps = [" "] * len(pre) + inner + [" "] * len(post)
    text, starts = _join(tokens, all_seps[: max(0, len(tokens) - 1)])
    s = starts[len(pre)]
    last = len(pre) + len(passage) - 1
    e = starts[last] + len(tokens[last])
    fx.occurrences.append(Occurrence(fam, len(fx.texts), s, e, variant))
    fx.texts.append(text)


def _passage(g: _Gen, stratum: str, multilingual: bool, kind: str) -> list[str]:
    lo, hi = LENGTH_STRATA[stratum]
    n = g.rng.randint(lo, hi)
    p = g.words(n, MULTILINGUAL) if multilingual else g.words(n)
    if kind == "unicode":
        p[g.rng.randrange(n)] = g.rng.choice(("Straße", "Fußweg", "Maßband", "Großkai"))
        p[g.rng.randrange(n)] = unicodedata.normalize("NFD", "café")  # decomposed in the source
        x = g.rng.randrange(n)
        p[x] = g.rng.choice(EMOJI) + p[x]  # an emoji glued before a word
    return p


def _controls(fx: Fixture, g: _Gen, n: int) -> None:
    topic = g.rng.sample(g.vocab, 30)
    for x in range(n):
        roll = x % 4
        body = g.words(g.rng.randint(8, 30), topic if roll == 0 else None)
        if roll == 1:
            body = GREETING + body
        elif roll == 2:
            body = body + SIGNATURE
        elif roll == 3:
            phrase = g.rng.choice(COMMON_PHRASES).split()
            at = g.rng.randrange(len(body))
            body = body[:at] + phrase + body[at:]
        fx.texts.append(_join(body)[0])
    fx.n_controls += n


def make_fixture(split: str, seed: int, n_families: int = 27, n_controls: int = 30) -> Fixture:
    """One corpus: `n_families` families (edit kinds and length strata cycled, a fifth
    multilingual) plus controls, shuffled, with times over one week."""
    g = _Gen(seed)
    fx = Fixture(name=f"{split}-s{seed}", split=split, seed=seed)
    strata = list(LENGTH_STRATA)
    for f in range(n_families):
        kind = EDIT_KINDS[f % len(EDIT_KINDS)]
        stratum = strata[(f // len(EDIT_KINDS)) % len(strata)]
        multilingual = f % 5 == 4 and kind not in ("unicode",)
        fam = f"{fx.name}-f{f:02d}"
        fx.families[fam] = Family(fam, kind, stratum, multilingual)
        original = _passage(g, stratum, multilingual, kind)
        _place(fx, g, original, None, fam, "original")
        for _ in range(g.rng.randint(1, 3)):
            copy, seps = _edit(g, original, kind)
            _place(fx, g, copy, seps, fam, kind)
    _controls(fx, g, n_controls)
    _shuffle_and_time(fx, g)
    return fx


def make_template_fixture(
    split: str, seed: int, n_template: int = 200, n_other: int = 40
) -> Fixture:
    """The 14-token disclaimer in `n_template` messages plus unrelated messages."""
    g = _Gen(seed)
    fx = Fixture(name=f"{split}-template-s{seed}", split=split, seed=seed)
    fam = f"{fx.name}-disclaimer"
    fx.families[fam] = Family(fam, "exact", "medium", False, template=True)
    for _ in range(n_template):
        _place(fx, g, list(DISCLAIMER), None, fam, "template")
    _controls(fx, g, n_other)
    _shuffle_and_time(fx, g)
    return fx


def _shuffle_and_time(fx: Fixture, g: _Gen) -> None:
    order = list(range(len(fx.texts)))
    g.rng.shuffle(order)
    new_pos = {old: new for new, old in enumerate(order)}
    fx.texts = [fx.texts[o] for o in order]
    fx.occurrences = [
        Occurrence(o.family, new_pos[o.msg], o.start, o.end, o.variant) for o in fx.occurrences
    ]
    t0 = datetime(2026, 3, 1, tzinfo=UTC)
    fx.times = sorted(t0 + timedelta(seconds=g.rng.randrange(7 * 86400)) for _ in fx.texts)


# -- truth ----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class TruthPair:
    a: int
    b: int
    family: str
    a_span: tuple[int, int]
    b_span: tuple[int, int]
    in_envelope: bool
    edits: int


def _span_tokens(view: TextView, s: int, e: int) -> tuple[str, ...]:
    return tuple(
        t
        for t, ts, te in zip(view.tokens, view.starts, view.ends, strict=True)
        if ts >= s and te <= e
    )


def truth_pairs(fx: Fixture, params: ReuseParams) -> list[TruthPair]:
    views = [text_view(t) for t in fx.texts]
    by_family: dict[str, list[Occurrence]] = defaultdict(list)
    for o in fx.occurrences:
        by_family[o.family].append(o)
    out: list[TruthPair] = []
    for fam, occ in by_family.items():
        for x, y in itertools.combinations(sorted(occ, key=lambda o: o.msg), 2):
            if x.msg == y.msg:
                continue
            ta = _span_tokens(views[x.msg], x.start, x.end)
            tb = _span_tokens(views[y.msg], y.start, y.end)
            ed = levenshtein(ta, tb)
            la, lb = len(ta), len(tb)
            env = (ed == 0 and min(la, lb) >= params.min_index_tokens) or (
                min(la, lb) >= params.near_min_tokens
                and ed <= params.near_max_edit_ratio * max(la, lb) + 1e-9
            )
            if "reorder" in (x.variant, y.variant):
                env = False
            out.append(TruthPair(x.msg, y.msg, fam, (x.start, x.end), (y.start, y.end), env, ed))
    return out


# -- predictions ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Pred:
    a: int
    b: int
    a_span: tuple[int, int]
    b_span: tuple[int, int]
    match_class: str
    rank_key: tuple[int, int]
    implied: bool = False


def predictions(f: Findings) -> list[Pred]:
    """One entry per hit, plus the implied pairs of high-frequency template groups."""
    out: list[Pred] = []
    for h in f.hits:
        va, vb = f.views[h.a], f.views[h.b]
        out.append(
            Pred(
                h.a,
                h.b,
                va.display_interval(h.a_start, h.a_end),
                vb.display_interval(h.b_start, h.b_end),
                h.match_class,
                (-max(h.a_end - h.a_start, h.b_end - h.b_start), h.edits),
            )
        )
    for g in f.groups:
        if g.pairs_enumerated:
            continue
        for x, y in itertools.combinations(g.occurrences, 2):
            if x.doc == y.doc:
                continue
            a, b = (x, y) if x.doc < y.doc else (y, x)
            out.append(
                Pred(
                    a.doc,
                    b.doc,
                    f.views[a.doc].display_interval(a.start, a.end),
                    f.views[b.doc].display_interval(b.start, b.end),
                    g.match_class,
                    (-g.n_tokens, 0),
                    implied=True,
                )
            )
    return out


def _iou(p: tuple[int, int], t: tuple[int, int]) -> float:
    inter = max(0, min(p[1], t[1]) - max(p[0], t[0]))
    union = max(p[1], t[1]) - min(p[0], t[0])
    return inter / union if union else 0.0


# -- oracles -------------------------------------------------------------------------------------


def exhaustive_pairs(texts: Sequence[str], params: ReuseParams) -> set[tuple[int, int]]:
    """Message pairs the verifier supports when every pair is aligned in full."""
    views = [text_view(t) for t in texts]
    idx = [i for i, v in enumerate(views) if len(v.tokens) >= params.min_index_tokens]
    out: set[tuple[int, int]] = set()
    for a, b in itertools.combinations(idx, 2):
        va, vb = views[a], views[b]
        if verify(va, vb, full_window(len(va.tokens), len(vb.tokens)), params) is not None:
            out.add((a, b))
    return out


def _longest_common_run(a: Sequence[str], b: Sequence[str]) -> int:
    best = 0
    prev = [0] * (len(b) + 1)
    for x in range(1, len(a) + 1):
        cur = [0] * (len(b) + 1)
        ax = a[x - 1]
        for y in range(1, len(b) + 1):
            if ax == b[y - 1]:
                cur[y] = prev[y - 1] + 1
                if cur[y] > best:
                    best = cur[y]
        prev = cur
    return best


def exact_oracle(texts: Sequence[str], params: ReuseParams) -> set[tuple[int, int]]:
    """Pairs sharing at least `min_index_tokens` consecutive equal normalized tokens."""
    views = [text_view(t) for t in texts]
    idx = [i for i, v in enumerate(views) if len(v.tokens) >= params.min_index_tokens]
    return {
        (a, b)
        for a, b in itertools.combinations(idx, 2)
        if _longest_common_run(views[a].tokens, views[b].tokens) >= params.min_index_tokens
    }


def retrieved_exact_pairs(f: Findings, params: ReuseParams) -> set[tuple[int, int]]:
    out = {(h.a, h.b) for h in f.hits if h.longest_exact_run >= params.min_index_tokens}
    for g in f.groups:
        if not g.pairs_enumerated:
            docs = sorted({o.doc for o in g.occurrences})
            out.update(itertools.combinations(docs, 2))
    return out


# -- evaluation ----------------------------------------------------------------------------------


@dataclass
class PairOutcome:
    family: str | None
    """The truth family of a predicted pair (None: no truth relation)."""
    tp: bool
    in_envelope: bool
    iou_ok: bool | None
    iou_min: float | None
    rank: tuple[int, int]


@dataclass
class FixtureEval:
    name: str
    n_messages: int
    n_families: int
    preds: list[PairOutcome]
    truth: list[TruthPair]
    found: set[tuple[int, int]]
    candidate_oracle: set[tuple[int, int]] | None
    exact_oracle_equal: bool | None
    exact_oracle_diff: int | None
    work: dict[str, Any]
    review: dict[str, Any]


def evaluate_fixture(
    fx: Fixture,
    params: ReuseParams,
    *,
    oracles: bool = True,
    oracle_cache: dict[str, Any] | None = None,
) -> FixtureEval:
    f = find_reuse(fx.texts, params)
    preds = predictions(f)
    truth = truth_pairs(fx, params)
    by_pair: dict[tuple[int, int], list[TruthPair]] = defaultdict(list)
    for t in truth:
        by_pair[(t.a, t.b)].append(t)
    best: dict[tuple[int, int], PairOutcome] = {}
    for p in preds:
        key = (p.a, p.b)
        cands = by_pair.get(key, [])
        outcome = PairOutcome(None, False, False, None, None, p.rank_key)
        for t in cands:
            ia, ib = _iou(p.a_span, t.a_span), _iou(p.b_span, t.b_span)
            if ia > 0 and ib > 0:
                m = min(ia, ib)
                if outcome.iou_min is None or m > outcome.iou_min:
                    outcome = PairOutcome(t.family, True, t.in_envelope, m >= 0.8, m, p.rank_key)
        prev = best.get(key)
        if (
            prev is None
            or (outcome.tp and not prev.tp)
            or (outcome.tp and prev.tp and (outcome.iou_min or 0) > (prev.iou_min or 0))
        ):
            best[key] = outcome
    found = {k for k, o in best.items() if o.tp}
    cand: set[tuple[int, int]] | None = None
    eq: bool | None = None
    diff: int | None = None
    if oracles:
        ck = f"{fx.name}:{params.mismatch_penalty}:{params.min_index_tokens}:{params.near_copy}"
        if oracle_cache is not None and ck in oracle_cache:
            cand, exact = oracle_cache[ck]
        else:
            cand, exact = exhaustive_pairs(fx.texts, params), exact_oracle(fx.texts, params)
            if oracle_cache is not None:
                oracle_cache[ck] = (cand, exact)
        got = retrieved_exact_pairs(f, params)
        eq, diff = got == exact, len(got ^ exact)
    return FixtureEval(
        fx.name,
        len(fx.texts),
        len(fx.families),
        list(best.values()),
        truth,
        found,
        cand,
        eq,
        diff,
        asdict(f.work) | {"partial_reasons": list(f.work.partial_reasons)},
        _review(fx, best, truth),
    )


def _review(
    fx: Fixture, best: dict[tuple[int, int], PairOutcome], truth: Sequence[TruthPair]
) -> dict[str, Any]:
    """Pairs inspected to recover the tool's in-envelope true pairs: tool ranking (longer
    span, fewer edits) against chronological review (each message against every earlier one,
    oldest first)."""
    truth_env = {(t.a, t.b) for t in truth if t.in_envelope}
    ranked = sorted(best.items(), key=lambda kv: (kv[1].rank, kv[0]))
    target = sum(1 for k, o in ranked if o.tp and k in truth_env)
    if target == 0:
        return {"target_true_pairs": 0, "tool_pairs": None, "chronological_pairs": None}
    seen = tool = 0
    for k, o in ranked:
        tool += 1
        seen += o.tp and k in truth_env
        if seen == target:
            break
    order = sorted(range(len(fx.texts)), key=lambda i: (fx.times[i], i))
    chrono = seen = 0
    for x, j in enumerate(order):
        for i in order[:x]:
            chrono += 1
            seen += (min(i, j), max(i, j)) in truth_env
            if seen == target:
                return {
                    "target_true_pairs": target,
                    "tool_pairs": tool,
                    "chronological_pairs": chrono,
                }
    return {"target_true_pairs": target, "tool_pairs": tool, "chronological_pairs": chrono}


# -- aggregation ---------------------------------------------------------------------------------


def _ratio(num: float, den: float) -> float | None:
    return num / den if den else None


def _units(
    evals: Sequence[FixtureEval], fixtures: Sequence[Fixture]
) -> dict[str, dict[str, float]]:
    """Per family (and per false-positive pair) counts for the grouped bootstrap."""
    units: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for ev, fx in zip(evals, fixtures, strict=True):
        for n, o in enumerate(ev.preds):
            u = units[o.family if o.family else f"{ev.name}-fp{n}"]
            u["pred"] += 1
            u["tp"] += o.tp
            if o.tp and o.in_envelope:
                u["tp_env"] += 1
                u["iou_ok"] += bool(o.iou_ok)
        for t in ev.truth:
            if not t.in_envelope or fx.families[t.family].template:
                continue
            u = units[t.family]
            u["env"] += 1
            u["env_found"] += (t.a, t.b) in ev.found
            if ev.candidate_oracle is not None and (t.a, t.b) in ev.candidate_oracle:
                u["cand_env"] += 1
                u["cand_found"] += (t.a, t.b) in ev.found
    return units


METRICS = {
    "pair_precision": ("tp", "pred"),
    "pair_recall": ("env_found", "env"),
    "span_iou_share": ("iou_ok", "tp_env"),
    "candidate_recall": ("cand_found", "cand_env"),
}


def summarize(
    evals: Sequence[FixtureEval], fixtures: Sequence[Fixture], n_boot: int = 2000, seed: int = 0
) -> dict[str, Any]:
    units = _units(evals, fixtures)
    keys = sorted(units)
    tot = {
        k: sum(units[u][k] for u in keys)
        for k in ("pred", "tp", "tp_env", "iou_ok", "env", "env_found", "cand_env", "cand_found")
    }
    rng = random.Random(seed)
    boots: dict[str, list[float]] = defaultdict(list)
    for _ in range(n_boot):
        sample = [units[keys[rng.randrange(len(keys))]] for _ in keys]
        for name, (num, den) in METRICS.items():
            r = _ratio(sum(s[num] for s in sample), sum(s[den] for s in sample))
            if r is not None:
                boots[name].append(r)
    out: dict[str, Any] = {}
    for name, (num, den) in METRICS.items():
        val = _ratio(tot[num], tot[den])
        b = sorted(boots[name])
        ci = [b[int(0.025 * (len(b) - 1))], b[int(0.975 * (len(b) - 1))]] if b else None
        out[name] = {
            "value": val,
            "numerator": int(tot[num]),
            "denominator": int(tot[den]),
            "ci95": ci,
        }
    out["n_bootstrap"] = n_boot
    out["n_units"] = len(keys)
    out["n_families"] = sum(len(fx.families) for fx in fixtures)
    out["n_messages"] = sum(len(fx.texts) for fx in fixtures)
    out["n_predicted_pairs"] = int(tot["pred"])
    out["n_false_positive_pairs"] = int(tot["pred"] - tot["tp"])
    return out


def strata(evals: Sequence[FixtureEval], fixtures: Sequence[Fixture]) -> dict[str, Any]:
    """Recall per edit kind, length stratum and multilingual flag (all truth pairs, with the
    in-envelope count beside)."""
    rows: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for ev, fx in zip(evals, fixtures, strict=True):
        for t in ev.truth:
            info = fx.families[t.family]
            labels = [
                f"kind:{info.kind}",
                f"length:{info.length_stratum}",
                f"multilingual:{info.multilingual}",
            ]
            if info.template:
                labels = ["template"]
            for lab in labels:
                r = rows[lab]
                r["truth_pairs"] += 1
                r["found"] += (t.a, t.b) in ev.found
                r["in_envelope"] += t.in_envelope
                r["in_envelope_found"] += t.in_envelope and (t.a, t.b) in ev.found
    return {k: dict(v) for k, v in sorted(rows.items())}


def gate(summary: dict[str, Any], exact_equal: bool) -> dict[str, Any]:
    """The roadmap's initial gate on held-out results."""
    checks = {
        "exact_normalized_oracle_equality": exact_equal,
        "candidate_recall>=0.95": _ge(summary["candidate_recall"]["value"], 0.95),
        "pair_precision>=0.95": _ge(summary["pair_precision"]["value"], 0.95),
        "pair_recall>=0.85": _ge(summary["pair_recall"]["value"], 0.85),
        "span_iou>=0.8_for>=0.9_of_tp": _ge(summary["span_iou_share"]["value"], 0.90),
    }
    return {"checks": checks, "passed": all(checks.values())}


def _ge(v: float | None, t: float) -> bool:
    return v is not None and v >= t
