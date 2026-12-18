"""Exact, normalized and near-copy reuse retrieval over one set of messages (roadmap Phase 03).

Input is a sequence of display texts (index = caller's message ordinal); output holds token
spans and indices only, never text. Stages, all deterministic:

1. **Floor.** Messages with fewer than `min_index_tokens` tokens are not indexed (counted as
   `n_below_floor`, distinct from misses).
2. **Whole messages.** Messages are grouped by the SHA-256 of their normalized view and
   equality is re-checked on the strings after lookup. Within a group a pair is `exact` when
   the display texts are equal, else `normalized`.
3. **Seeds.** An inverted index of contiguous `shingle_tokens`-token normalized shingles
   within each message. A shingle in more than `posting_cap` distinct messages is
   high-frequency: its postings are not expanded (counted, and recall is marked partial).
   Shingles are expanded rarest first; when `seed_pair_budget` offset pairs have been made,
   expansion stops (counted, partial).
4. **Verification.** Seeds of one message pair are clustered by offset diagonal and
   position; each cluster is verified by a banded Smith-Waterman alignment in a window
   around it, then `align.select_span` applies the policy: a near copy needs
   `near_min_tokens` aligned tokens on each side and at most `near_max_edit_ratio` token
   edits relative to the longer span; otherwise the longest matched run must clear the floor
   (an exact or normalized passage). Overlapping hits of one pair are deduplicated
   preferring the longer span, then fewer edits, then source order.
5. **Groups and templates.** Zero-edit passages are grouped by their normalized tokens
   (whole-message groups separately). A group with `template_min_occurrences` or more
   occurrences is a likely template. Runs of high-frequency shingles are grouped the same
   way and are templates by construction, so a passage repeated in very many messages stays
   recoverable under the template filter although its pairs were never expanded.
"""

from __future__ import annotations

import hashlib
import itertools
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Literal

from .align import Window, local_align, select_span
from .text import (
    MAX_TOKENS_PER_MESSAGE,
    NORMALIZATION_VERSION,
    TOKENIZER_VERSION,
    TextView,
    text_view,
)

REUSE_REVISION = "1"
MatchClass = Literal["exact", "normalized", "near_copy"]
Extent = Literal["whole_message", "passage"]
TemplateBasis = Literal["high_frequency_shingles", "repeated_passage"]

_POS_BITS = 20
_POS_MASK = (1 << _POS_BITS) - 1


@dataclass(frozen=True)
class ReuseParams:
    """Every setting that changes a result. Versioned together with the views."""

    normalization: str = NORMALIZATION_VERSION
    tokenizer: str = TOKENIZER_VERSION
    min_index_tokens: int = 8
    shingle_tokens: int = 4
    near_min_tokens: int = 12
    near_max_edit_ratio: float = 0.2
    mismatch_penalty: int = 1
    band: int = 2
    margin: int = 16
    posting_cap: int = 64
    seed_pair_budget: int = 2_000_000
    template_min_occurrences: int = 10
    near_copy: bool = True

    def __post_init__(self) -> None:
        if self.shingle_tokens < 1 or self.min_index_tokens < self.shingle_tokens:
            raise ValueError("the index floor must be at least one shingle")
        if not 0 <= self.near_max_edit_ratio < 1:
            raise ValueError("the edit ratio is a fraction")
        if min(self.band, self.margin, self.mismatch_penalty) < 0 or self.posting_cap < 2:
            raise ValueError("invalid search bounds")


@dataclass(frozen=True)
class Hit:
    """One verified passage shared by messages `a < b` (token spans, half-open)."""

    a: int
    b: int
    a_start: int
    a_end: int
    b_start: int
    b_end: int
    match_class: MatchClass
    extent: Extent
    edits: int
    longest_exact_run: int


@dataclass(frozen=True)
class Occurrence:
    doc: int
    start: int
    end: int


@dataclass(frozen=True)
class Group:
    """Occurrences of one canonical (normalized) passage."""

    key: str
    """Digest of the normalized tokens (identifies the canonical passage, not its text)."""
    match_class: Literal["exact", "normalized"]
    extent: Extent
    n_tokens: int
    occurrences: tuple[Occurrence, ...]
    template: bool
    template_basis: TemplateBasis | None
    pairs_enumerated: bool
    """False for high-frequency template runs: pair edges are implied, not verified one by one."""


@dataclass
class Work:
    n_messages: int = 0
    n_below_floor: int = 0
    n_indexed: int = 0
    n_shingle_postings: int = 0
    n_distinct_shingles: int = 0
    max_shingle_df: int = 0
    n_high_frequency_shingles: int = 0
    n_postings_skipped: int = 0
    n_seed_pairs: int = 0
    n_candidate_pairs: int = 0
    n_candidate_regions: int = 0
    n_alignment_cells: int = 0
    n_verified_hits: int = 0
    seed_budget_exhausted: bool = False

    @property
    def partial_reasons(self) -> tuple[str, ...]:
        out: list[str] = []
        if self.n_postings_skipped:
            out.append("high_frequency_postings_skipped")
        if self.seed_budget_exhausted:
            out.append("seed_budget_exhausted")
        return tuple(out)


@dataclass(frozen=True)
class Findings:
    views: tuple[TextView, ...]
    hits: tuple[Hit, ...]
    groups: tuple[Group, ...]
    hit_groups: dict[int, int] = field(default_factory=dict)
    """Hit index -> group index, for zero-edit hits."""
    work: Work = field(default_factory=Work)


def _key(tokens: Sequence[str]) -> str:
    return hashlib.sha256("\x1f".join(tokens).encode()).hexdigest()[:32]


def _whole_groups(
    views: Sequence[TextView], indexed: Sequence[int], anchor: int | None
) -> list[list[int]]:
    """Messages with equal normalized views (two or more), in source order."""
    by_digest: dict[str, list[int]] = defaultdict(list)
    for i in indexed:
        by_digest[hashlib.sha256(views[i].normalized.encode()).hexdigest()].append(i)
    groups: list[list[int]] = []
    for members in by_digest.values():
        # Equality is checked on the strings after lookup, not trusted from the digest.
        classes: list[list[int]] = []
        for i in members:
            same = next((c for c in classes if views[c[0]].normalized == views[i].normalized), None)
            if same is None:
                classes.append([i])
            else:
                same.append(i)
        groups.extend(c for c in classes if len(c) >= 2 and (anchor is None or anchor in c))
    return groups


def _whole_hits(views: Sequence[TextView], members: list[int], anchor: int | None) -> list[Hit]:
    out: list[Hit] = []
    for a, b in itertools.combinations(members, 2):
        if anchor is not None and anchor not in (a, b):
            continue
        n = len(views[a].tokens)
        cls: MatchClass = "exact" if views[a].display == views[b].display else "normalized"
        out.append(Hit(a, b, 0, n, 0, n, cls, "whole_message", 0, n))
    return out


def _index(
    views: Sequence[TextView], indexed: Sequence[int], k: int
) -> dict[tuple[str, ...], list[int]]:
    index: dict[tuple[str, ...], list[int]] = {}
    for d in indexed:
        toks = views[d].tokens
        for p in range(min(len(toks), MAX_TOKENS_PER_MESSAGE) - k + 1):
            index.setdefault(toks[p : p + k], []).append((d << _POS_BITS) | p)
    return index


def _distinct_docs(postings: list[int]) -> int:
    n, last = 0, -1
    for x in postings:  # appended in document order
        d = x >> _POS_BITS
        if d != last:
            n, last = n + 1, d
    return n


def _seeds(
    index: dict[tuple[str, ...], list[int]],
    params: ReuseParams,
    anchor: int | None,
    work: Work,
) -> tuple[dict[tuple[int, int], list[tuple[int, int]]], list[tuple[str, ...]]]:
    """Seed offset pairs per message pair, and the high-frequency shingles."""
    order: list[tuple[int, int, tuple[str, ...]]] = []
    hf: list[tuple[str, ...]] = []
    for sh, postings in index.items():
        work.n_shingle_postings += len(postings)
        if len(postings) < 2:
            continue
        df = _distinct_docs(postings)
        work.max_shingle_df = max(work.max_shingle_df, df)
        if df < 2:
            continue
        if df > params.posting_cap:
            hf.append(sh)
            work.n_postings_skipped += len(postings)
            continue
        order.append((df, postings[0], sh))
    work.n_distinct_shingles = len(index)
    work.n_high_frequency_shingles = len(hf)
    order.sort()
    seeds: dict[tuple[int, int], list[tuple[int, int]]] = defaultdict(list)
    budget = params.seed_pair_budget
    for n, (_, _, sh) in enumerate(order):
        postings = index[sh]
        made = 0
        for x, y in itertools.combinations(postings, 2):
            da, db = x >> _POS_BITS, y >> _POS_BITS
            if da == db or (anchor is not None and anchor not in (da, db)):
                continue
            seeds[(da, db)].append((x & _POS_MASK, y & _POS_MASK))
            made += 1
        work.n_seed_pairs += made
        if work.n_seed_pairs >= budget:
            work.seed_budget_exhausted = True
            work.n_postings_skipped += sum(len(index[s]) for _, _, s in order[n + 1 :])
            break
    return seeds, hf


def _clusters(pairs: list[tuple[int, int]], band: int, gap: int) -> list[list[tuple[int, int]]]:
    """Seeds of one message pair grouped by nearby diagonal and position (greedy, in order)."""
    out: list[list[tuple[int, int]]] = []
    for pa, pb in sorted(set(pairs)):
        d = pb - pa
        for c in out:
            la, lb = c[-1]
            if pa - la <= gap and abs(d - (lb - la)) <= band:
                c.append((pa, pb))
                break
        else:
            out.append([(pa, pb)])
    return out


def _window(c: list[tuple[int, int]], la: int, lb: int, params: ReuseParams) -> Window:
    k, m, band = params.shingle_tokens, params.margin, params.band
    diags = [pb - pa for pa, pb in c]
    return Window(
        a_lo=max(0, min(pa for pa, _ in c) - m),
        a_hi=min(la, max(pa for pa, _ in c) + k + m),
        b_lo=max(0, min(pb for _, pb in c) - m),
        b_hi=min(lb, max(pb for _, pb in c) + k + m),
        d_lo=min(diags) - band,
        d_hi=max(diags) + band,
    )


def verify(
    va: TextView, vb: TextView, window: Window, params: ReuseParams, work: Work | None = None
) -> tuple[int, int, int, int, MatchClass, int, int] | None:
    """Align inside `window` and apply the policy: (a0, a1, b0, b1, class, edits, run)."""
    path, _ = local_align(va.tokens, vb.tokens, window, params.mismatch_penalty)
    if work is not None:
        work.n_alignment_cells += window.cells
    span = select_span(
        va.tokens,
        vb.tokens,
        path,
        near_min_tokens=params.near_min_tokens,
        near_max_edit_ratio=params.near_max_edit_ratio,
        min_exact_tokens=params.min_index_tokens,
        near_copy=params.near_copy,
    )
    if span is None:
        return None
    if span.edits:
        cls: MatchClass = "near_copy"
    elif va.display_substring(span.a_start, span.a_end) == vb.display_substring(
        span.b_start, span.b_end
    ):
        cls = "exact"
    else:
        cls = "normalized"
    return (
        span.a_start,
        span.a_end,
        span.b_start,
        span.b_end,
        cls,
        span.edits,
        span.longest_exact_run,
    )


def _overlap(s0: int, e0: int, s1: int, e1: int) -> bool:
    return s0 < e1 and s1 < e0


def dedupe(hits: Iterable[Hit]) -> list[Hit]:
    """Per message pair: longer supported span first, then fewer edits, then source order;
    a hit overlapping a kept one on both sides is dropped."""
    kept: list[Hit] = []
    ranked = sorted(
        hits,
        key=lambda h: (
            h.a,
            h.b,
            -max(h.a_end - h.a_start, h.b_end - h.b_start),
            h.edits,
            h.a_start,
            h.b_start,
        ),
    )
    for h in ranked:
        if any(
            k.a == h.a
            and k.b == h.b
            and _overlap(k.a_start, k.a_end, h.a_start, h.a_end)
            and _overlap(k.b_start, k.b_end, h.b_start, h.b_end)
            for k in kept[-16:]
        ):
            continue
        kept.append(h)
    return kept


def _hf_runs(
    views: Sequence[TextView],
    indexed: Sequence[int],
    hf: Sequence[tuple[str, ...]],
    index: dict[tuple[str, ...], list[int]],
    k: int,
) -> dict[tuple[str, ...], list[Occurrence]]:
    """Maximal runs of high-frequency shingles per message, grouped by normalized tokens."""
    marked: dict[int, set[int]] = defaultdict(set)
    for sh in hf:
        for x in index[sh]:
            marked[x >> _POS_BITS].add(x & _POS_MASK)
    out: dict[tuple[str, ...], list[Occurrence]] = defaultdict(list)
    for d in indexed:
        ps = sorted(marked.get(d, ()))
        for _, run in itertools.groupby(enumerate(ps), key=lambda t: t[1] - t[0]):
            pos = [p for _, p in run]
            s, e = pos[0], pos[-1] + k
            out[views[d].tokens[s:e]].append(Occurrence(d, s, e))
    return out


def _group_class(
    views: Sequence[TextView], occ: Sequence[Occurrence]
) -> Literal["exact", "normalized"]:
    first = views[occ[0].doc].display_substring(occ[0].start, occ[0].end)
    same = all(views[o.doc].display_substring(o.start, o.end) == first for o in occ)
    return "exact" if same else "normalized"


def _whole_stage(
    views: Sequence[TextView], indexed: Sequence[int], p: ReuseParams, anchor: int | None
) -> tuple[list[Hit], list[Group], set[tuple[int, int]]]:
    hits: list[Hit] = []
    groups: list[Group] = []
    pairs: set[tuple[int, int]] = set()
    for members in _whole_groups(views, indexed, anchor):
        occ = tuple(Occurrence(d, 0, len(views[d].tokens)) for d in members)
        enumerate_pairs = len(members) <= p.posting_cap
        template = len(members) >= p.template_min_occurrences
        groups.append(
            Group(
                key=_key(views[members[0]].tokens),
                match_class=_group_class(views, occ),
                extent="whole_message",
                n_tokens=len(views[members[0]].tokens),
                occurrences=occ,
                template=template,
                template_basis="repeated_passage" if template else None,
                pairs_enumerated=enumerate_pairs,
            )
        )
        pairs.update(itertools.combinations(members, 2))
        if enumerate_pairs:
            hits.extend(_whole_hits(views, members, anchor))
    return hits, groups, pairs


def _passage_stage(
    views: Sequence[TextView],
    seeds: dict[tuple[int, int], list[tuple[int, int]]],
    skip: set[tuple[int, int]],
    p: ReuseParams,
    work: Work,
) -> list[Hit]:
    gap = p.shingle_tokens + 2 * p.margin
    work.n_candidate_pairs = len(seeds)
    out: list[Hit] = []
    for (a, b), pairs in sorted(seeds.items()):
        if (a, b) in skip:
            continue
        va, vb = views[a], views[b]
        for c in _clusters(pairs, p.band, gap):
            work.n_candidate_regions += 1
            got = verify(va, vb, _window(c, len(va.tokens), len(vb.tokens), p), p, work)
            if got is not None:
                a0, a1, b0, b1, cls, edits, run = got
                out.append(Hit(a, b, a0, a1, b0, b1, cls, "passage", edits, run))
    return dedupe(out)


def _passage_groups(
    views: Sequence[TextView], hits: Sequence[Hit], p: ReuseParams
) -> dict[tuple[str, ...], Group]:
    """Canonical passage groups of the zero-edit passage hits, by normalized tokens."""
    by_tokens: dict[tuple[str, ...], dict[Occurrence, None]] = defaultdict(dict)
    for h in hits:
        if h.edits == 0:
            toks = views[h.a].tokens[h.a_start : h.a_end]
            by_tokens[toks][Occurrence(h.a, h.a_start, h.a_end)] = None
            by_tokens[toks][Occurrence(h.b, h.b_start, h.b_end)] = None
    out: dict[tuple[str, ...], Group] = {}
    for toks, occ_d in by_tokens.items():
        occ = tuple(sorted(occ_d, key=lambda o: (o.doc, o.start)))
        template = len(occ) >= p.template_min_occurrences
        out[toks] = Group(
            key=_key(toks),
            match_class=_group_class(views, occ),
            extent="passage",
            n_tokens=len(toks),
            occurrences=occ,
            template=template,
            template_basis="repeated_passage" if template else None,
            pairs_enumerated=True,
        )
    return out


def _template_runs(
    views: Sequence[TextView],
    indexed: Sequence[int],
    hf: Sequence[tuple[str, ...]],
    index: dict[tuple[str, ...], list[int]],
    p: ReuseParams,
    anchor: int | None,
) -> list[Group]:
    """High-frequency runs: templates whose pairs were not expanded."""
    out: list[Group] = []
    for toks, occ_l in _hf_runs(views, indexed, hf, index, p.shingle_tokens).items():
        docs = {o.doc for o in occ_l}
        if len(docs) < 2 or len(toks) < p.min_index_tokens:
            continue
        if anchor is not None and anchor not in docs:
            continue
        occ = tuple(sorted(occ_l, key=lambda o: (o.doc, o.start)))
        out.append(
            Group(
                key=_key(toks),
                match_class=_group_class(views, occ),
                extent="passage",
                n_tokens=len(toks),
                occurrences=occ,
                template=True,
                template_basis="high_frequency_shingles",
                pairs_enumerated=False,
            )
        )
    return out


def find_reuse(
    texts: Sequence[str], params: ReuseParams | None = None, anchor: int | None = None
) -> Findings:
    """Every verified reuse among `texts` (or, with `anchor`, involving that message)."""
    p = params or ReuseParams()
    views = tuple(text_view(t) for t in texts)
    work = Work(n_messages=len(views))
    indexed = [i for i, v in enumerate(views) if len(v.tokens) >= p.min_index_tokens]
    work.n_below_floor = len(views) - len(indexed)
    work.n_indexed = len(indexed)
    if anchor is not None and anchor not in indexed:
        return Findings(views, (), (), {}, work)

    hits, groups, whole_pairs = _whole_stage(views, indexed, p, anchor)
    whole_of = {o.doc: g for g, grp in enumerate(groups) for o in grp.occurrences}
    hit_groups = {x: whole_of[h.a] for x, h in enumerate(hits)}

    index = _index(views, indexed, p.shingle_tokens)
    seeds, hf = _seeds(index, p, anchor, work)
    passage_hits = _passage_stage(views, seeds, whole_pairs, p, work)
    work.n_verified_hits = len(hits) + len(passage_hits)

    by_tokens = _passage_groups(views, passage_hits, p)
    group_index = {toks: len(groups) + n for n, toks in enumerate(by_tokens)}
    groups.extend(by_tokens.values())
    for h in passage_hits:
        if h.edits == 0:
            hit_groups[len(hits)] = group_index[views[h.a].tokens[h.a_start : h.a_end]]
        hits.append(h)
    groups.extend(_template_runs(views, indexed, hf, index, p, anchor))
    return Findings(views, tuple(hits), tuple(groups), hit_groups, work)
