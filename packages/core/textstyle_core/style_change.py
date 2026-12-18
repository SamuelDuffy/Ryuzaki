"""Within-account style-change scan (roadmap Phase 04): deterministic, exploratory.

`scan()` turns one account's evidence events plus their parsed text into a
`StyleChangePayload` (contract: `schemas/style_change.py`). Steps:

1. Partition the account's messages: undated -> omitted; assumed time without opt-in ->
   omitted; outside `[start, end)` -> outside range; scoring-ineligible (core `classify`) ->
   excluded by its code; a repeat (case/whitespace-folded text of at least `repeat_min_chars`
   seen earlier in the range) -> `repeated`. Order: UTC, then source ordinal.
2. Build windows (`windows.build_windows`) separately inside the reference interval and the
   scan interval; a window is usable with at least `min_messages_per_window` messages.
3. Fit the reference: per feature statistic, the median and MAD over usable reference windows,
   scale = max(1.4826 * MAD, fixed floor). Only reference windows enter the fit.
4. Standardize every window (clipped), and for each boundary with `side_windows` windows on both
   sides take, per statistic, |median(right) - median(left)|; average within each family, then
   the weighted mean over families. The statistic uses window ORDER only, never times.
5. Eligibility (sparse window, coverage, long gap), the run maximum (earliest on ties), the
   near-peak region, competing regions, timestamp ties, and the null lookup (abstain without
   one).

Nothing here logs, and no text leaves this module: the payload carries refs and numbers only.
"""

from __future__ import annotations

import hashlib
import itertools
import re
import statistics
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from textstyle_core.features import FEATURES, REGISTRY_VERSION, aggregate_texts
from textstyle_core.normalize import classify
from textstyle_core.schemas import EvidenceEvent, Message
from textstyle_core.schemas.evidence import canonical_json
from textstyle_core.schemas.style_change import (
    STYLE_CHANGE_WINDOWS_MAX,
    STYLE_FAMILIES,
    BoundaryIneligible,
    ExclusionCode,
    LengthBand,
    StyleChangeAbstention,
    StyleChangeBoundary,
    StyleChangeConfig,
    StyleChangeConfound,
    StyleChangeCounts,
    StyleChangeLocalization,
    StyleChangeNull,
    StyleChangeNullStratum,
    StyleChangeOutcome,
    StyleChangePayload,
    StyleChangeSelection,
    StyleChangeWindow,
    StyleFamily,
)
from textstyle_core.windows import TOKENIZER_NAME, WindowConfig, build_windows, count_tokens

STYLE_CHANGE_REVISION = "1"
"""Bump when the statistic, the partition rules or the floors change."""

_GROUP_FAMILY: dict[str, StyleFamily] = {
    "length_rhythm": "length",
    "orthographic": "casing",
    "punctuation": "punctuation",
    "emoji": "emoji",
    "function_word": "function_word",
}
# One statistic per feature: the first aggregation (median for counts, pooled for ratios).
STATS: tuple[tuple[str, StyleFamily], ...] = tuple(
    (f"{f.name}.{f.aggregations[0]}", _GROUP_FAMILY[f.group]) for f in FEATURES
)
_COUNT_FLOORS = {
    "char_count.median": 5.0,
    "token_count.median": 1.0,
    "sentence_count.median": 0.5,
    "mean_word_length.pooled": 0.25,
}
RATIO_FLOOR = 0.02
"""Fixed scale floor for every per-token or per-message share (the remaining statistics)."""
SCALE_FLOORS: dict[str, float] = {s: _COUNT_FLOORS.get(s, RATIO_FLOOR) for s, _ in STATS}
MAD_TO_SD = 1.4826
_WS = re.compile(r"\s+")


class TooManyWindows(ValueError):
    """The selection makes more than `STYLE_CHANGE_WINDOWS_MAX` windows."""


def config_sha256(config: StyleChangeConfig) -> str:
    """Digest of everything that decides the statistic: config, revision, floors, tokenizer,
    feature registry. A null calibration is only usable under the same digest."""
    body = {
        "config": config.model_dump(mode="json"),
        "revision": STYLE_CHANGE_REVISION,
        "floors": SCALE_FLOORS,
        "tokenizer": TOKENIZER_NAME,
        "registry": REGISTRY_VERSION,
    }
    return hashlib.sha256(canonical_json(body).encode()).hexdigest()


@dataclass(frozen=True)
class _Used:
    event: EvidenceEvent
    utc: datetime
    text: str

    def __repr__(self) -> str:  # never expose text
        return f"_Used(row={self.event.ref.row_index})"


@dataclass(frozen=True)
class _Win:
    role: str
    msgs: tuple[_Used, ...]
    n_tokens: int
    values: dict[str, float | None]


def _fold(text: str) -> str:
    return _WS.sub(" ", text.casefold()).strip()


def _partition(
    items: Sequence[tuple[EvidenceEvent, str]], sel: StyleChangeSelection, cfg: StyleChangeConfig
) -> tuple[list[_Used], list[_Used], int, Counter[ExclusionCode]]:
    excluded: Counter[ExclusionCode] = Counter()
    outside = 0
    dated: list[tuple[datetime, int, EvidenceEvent, str]] = []
    for event, text in items:
        ts = event.timestamp
        if ts.utc is None:
            excluded["undated"] += 1
        elif ts.status == "assumed" and not sel.include_assumed:
            excluded["assumed_time"] += 1
        elif not sel.start_utc <= ts.utc < sel.end_utc:
            outside += 1
        else:
            dated.append((ts.utc, event.ref.row_index, event, text))
    dated.sort(key=lambda x: (x[0], x[1]))
    seen: set[str] = set()
    ref: list[_Used] = []
    scan: list[_Used] = []
    for utc, _, event, text in dated:
        if not event.text.eligible:
            reason = event.text.exclusion_reason
            excluded[_CLASSIFY_CODES.get(reason or "", "system")] += 1
            continue
        authored = classify(text).text
        key = _fold(authored)
        if len(key) >= cfg.repeat_min_chars:
            if key in seen:
                excluded["repeated"] += 1
                continue
            seen.add(key)
        (ref if utc < sel.reference_end_utc else scan).append(_Used(event, utc, authored))
    return ref, scan, outside, excluded


_CLASSIFY_CODES: dict[str, ExclusionCode] = {
    c: c for c in ("system", "bot", "quote", "forward", "empty", "media")
}


def _windows(
    msgs: list[_Used], role: str, cfg: StyleChangeConfig
) -> tuple[list[_Win], int, int, int]:
    """Windows of one interval; (windows, used, dropped tail, capped)."""
    wcfg = WindowConfig(
        target_tokens=cfg.target_tokens,
        max_message_tokens=cfg.max_message_tokens,
        min_window_fraction=cfg.min_window_fraction,
    )
    as_messages = [
        Message(message_id=str(i), author_id="account", platform="case", text=m.text)
        for i, m in enumerate(msgs)
    ]
    res = build_windows(as_messages, corpus_id=role, config=wcfg)
    out: list[_Win] = []
    for w in res.windows:
        group = tuple(msgs[int(i)] for i in w.message_ids)
        agg = aggregate_texts(m.text for m in group)
        out.append(_Win(role, group, w.n_tokens, {s: agg.values.get(s) for s, _ in STATS}))
    used = sum(len(w.msgs) for w in out)
    return out, used, res.n_dropped_messages, res.n_capped_messages


def _fit(ref: list[_Win]) -> dict[str, tuple[float, float]]:
    """Reference median and scale per statistic (statistics defined in < 3 windows are left
    out). Only reference windows are read."""
    fit: dict[str, tuple[float, float]] = {}
    for s, _ in STATS:
        xs = [v for w in ref if (v := w.values[s]) is not None]
        if len(xs) < 3:
            continue
        med = statistics.median(xs)
        mad = statistics.median(abs(x - med) for x in xs)
        fit[s] = (med, max(MAD_TO_SD * mad, SCALE_FLOORS[s]))
    return fit


def _z(w: _Win, fit: dict[str, tuple[float, float]], clip: float) -> dict[str, float | None]:
    out: dict[str, float | None] = {}
    for s, _ in STATS:
        v = w.values[s]
        if v is None or s not in fit:
            out[s] = None
            continue
        med, scale = fit[s]
        out[s] = max(-clip, min(clip, (v - med) / scale))
    return out


def _family_mean(
    per_stat: dict[str, float | None], cfg: StyleChangeConfig
) -> dict[StyleFamily, float | None]:
    fams: dict[StyleFamily, float | None] = {}
    for fam in STYLE_FAMILIES:
        names = [s for s, f in STATS if f == fam]
        vals = [v for s in names if (v := per_stat[s]) is not None]
        ok = vals and len(vals) / len(names) >= cfg.min_family_feature_fraction
        fams[fam] = statistics.fmean(vals) if ok else None
    return fams


def _combine(fams: dict[StyleFamily, float | None], cfg: StyleChangeConfig) -> float | None:
    weights = dict(cfg.family_weights)
    valid = [(weights[f], v) for f, v in fams.items() if v is not None and weights[f] > 0]
    if len(valid) < cfg.min_families:
        return None
    return sum(w * v for w, v in valid) / sum(w for w, _ in valid)


def _boundary_stat(
    zs: list[dict[str, float | None]], wins: list[_Win], b: int, cfg: StyleChangeConfig
) -> tuple[float | None, dict[StyleFamily, float | None]]:
    k = cfg.side_windows
    left = [i for i in range(b - k, b) if _usable(wins[i], cfg)]
    right = [i for i in range(b, b + k) if _usable(wins[i], cfg)]
    per_stat: dict[str, float | None] = {}
    for s, _ in STATS:
        lv = [v for i in left if (v := zs[i][s]) is not None]
        rv = [v for i in right if (v := zs[i][s]) is not None]
        if min(len(lv), len(rv)) < cfg.min_valid_windows_per_side:
            per_stat[s] = None
        else:
            per_stat[s] = abs(statistics.median(rv) - statistics.median(lv))
    fams = _family_mean(per_stat, cfg)
    return _combine(fams, cfg), fams


def _usable(w: _Win, cfg: StyleChangeConfig) -> bool:
    return len(w.msgs) >= cfg.min_messages_per_window


def _max_gap(wins: list[_Win]) -> timedelta:
    times = [m.utc for w in wins for m in w.msgs]
    return max((b - a for a, b in itertools.pairwise(times)), default=timedelta(0))


def _band(median_tokens: float, cfg: StyleChangeConfig) -> LengthBand:
    lo, hi = cfg.length_bands
    return "short" if median_tokens < lo else "long" if median_tokens >= hi else "medium"


def _stratum(
    null: StyleChangeNull, band: LengthBand, n_eligible: int, n_ref: int
) -> StyleChangeNullStratum | None:
    for s in null.strata:
        if (
            s.length_band == band
            and s.min_eligible_boundaries <= n_eligible <= s.max_eligible_boundaries
            and n_ref >= s.min_reference_windows
        ):
            return s
    return None


def _round(x: float | None) -> float | None:
    return None if x is None else round(x, 9)


def _fmt(x: float) -> str:
    return f"{x:.1f}"


def _boundaries(
    wins: list[_Win], zs: list[dict[str, float | None]], n_ref: int, cfg: StyleChangeConfig
) -> list[StyleChangeBoundary]:
    """Every boundary at or after the reference end with `side_windows` windows per side."""
    k = cfg.side_windows
    gap_limit = timedelta(days=cfg.max_gap_days)
    out: list[StyleChangeBoundary] = []
    for b in range(max(n_ref, k), len(wins) - k + 1):
        span = wins[b - k : b + k]
        stat, fams = _boundary_stat(zs, wins, b, cfg)
        reason: BoundaryIneligible | None = None
        if not all(_usable(w, cfg) for w in span):
            reason = "sparse_window"
        elif stat is None:
            reason = "coverage"
        elif _max_gap(span) > gap_limit:
            reason = "gap"
        out.append(
            StyleChangeBoundary(
                index=b,
                statistic=_round(stat),
                family_statistics=tuple((f, _round(v)) for f, v in fams.items()),
                eligible=reason is None,
                ineligible_reason=reason,
                tied_timestamp=wins[b - 1].msgs[-1].utc == wins[b].msgs[0].utc,
            )
        )
    return out


def _decide(
    null: StyleChangeNull | None,
    band: LengthBand | None,
    n_eligible: int,
    n_ref_usable: int,
    scan_value: float | None,
    abstain: list[StyleChangeAbstention],
) -> tuple[float | None, StyleChangeOutcome]:
    """The null-calibrated score and outcome; appends to `abstain`. No null: abstain."""
    if null is None:
        abstain.append("null_not_calibrated")
        return None, "abstain"
    if scan_value is None or band is None:
        return None, "abstain"
    stratum = _stratum(null, band, n_eligible, n_ref_usable)
    if stratum is None:
        bands = {s.length_band for s in null.strata}
        abstain.append("unsupported_length_band" if band not in bands else "insufficient_scan")
        return None, "abstain"
    score = sum(m >= scan_value for m in stratum.maxima) / len(stratum.maxima)
    if abstain:
        return score, "abstain"
    return score, "possible_style_change" if scan_value > stratum.cutoff else "no_supported_change"


def scan(
    items: Sequence[tuple[EvidenceEvent, str]],
    selection: StyleChangeSelection,
    *,
    importer: str,
    file_sha256: str,
    parse_revision: str,
    config: StyleChangeConfig | None = None,
    null: StyleChangeNull | None = None,
) -> StyleChangePayload:
    """Scan one account. `items` are that account's events (any order) with their parsed text;
    every event must belong to `selection.account_ref`."""
    cfg = config or StyleChangeConfig()
    if any(e.account.account_ref != selection.account_ref for e, _ in items):
        raise ValueError("every event belongs to the selected account")
    if null is not None and null.config_sha256 != config_sha256(cfg):
        raise ValueError("the null calibration was computed under another config")
    ref_msgs, scan_msgs, outside, excluded = _partition(items, selection, cfg)
    ref_w, ref_used, ref_drop, ref_cap = _windows(ref_msgs, "reference", cfg)
    scan_w, scan_used, scan_drop, scan_cap = _windows(scan_msgs, "scan", cfg)
    wins = ref_w + scan_w
    if len(wins) > STYLE_CHANGE_WINDOWS_MAX:
        raise TooManyWindows
    n_ref = len(ref_w)
    n_ref_usable = sum(_usable(w, cfg) for w in ref_w)

    abstain: list[StyleChangeAbstention] = []
    fit = _fit([w for w in ref_w if _usable(w, cfg)]) if n_ref_usable else {}
    zs = [_z(w, fit, cfg.clip) for w in wins]
    ref_tokens = [count_tokens(m.text) for w in ref_w if _usable(w, cfg) for m in w.msgs]
    band = _band(statistics.median(ref_tokens), cfg) if ref_tokens else None

    boundaries: list[StyleChangeBoundary] = []
    if n_ref_usable < cfg.min_reference_windows:
        abstain.append("insufficient_reference")
    else:
        boundaries = _boundaries(wins, zs, n_ref, cfg)
    eligible = [x for x in boundaries if x.eligible]
    if n_ref_usable >= cfg.min_reference_windows and not eligible:
        has_gap = any(x.ineligible_reason == "gap" for x in boundaries)
        abstain.append("gap_across_candidate" if has_gap else "insufficient_scan")

    scan_value: float | None = None
    localization: StyleChangeLocalization | None = None
    if eligible:
        peak = max(eligible, key=lambda x: (x.statistic, -x.index))  # earliest on equal peaks
        assert peak.statistic is not None
        scan_value = peak.statistic
        localization, loc_abstain = _localize(boundaries, peak, wins, cfg, null)
        abstain += loc_abstain

    null_score, outcome = _decide(null, band, len(eligible), n_ref_usable, scan_value, abstain)
    abstentions = tuple(dict.fromkeys(abstain))

    windows = tuple(_window_out(i, w, zs[i], cfg) for i, w in enumerate(wins))
    inel = Counter(x.ineligible_reason for x in boundaries if x.ineligible_reason is not None)
    counts = StyleChangeCounts(
        n_account_messages=len(items),
        n_outside_range=outside,
        n_excluded=tuple(sorted(excluded.items())),
        n_reference_used=ref_used,
        n_scan_used=scan_used,
        n_reference_dropped_tail=ref_drop,
        n_scan_dropped_tail=scan_drop,
        n_capped=ref_cap + scan_cap,
        n_reference_windows=n_ref,
        n_reference_windows_usable=n_ref_usable,
        n_scan_windows=len(scan_w),
        n_boundaries=len(boundaries),
        n_boundaries_eligible=len(eligible),
        n_boundaries_ineligible=tuple(sorted(inel.items())),
    )
    return StyleChangePayload(
        selection=selection,
        config=cfg,
        tokenizer=TOKENIZER_NAME,
        feature_registry_version=REGISTRY_VERSION,
        file_sha256=file_sha256,
        parse_revision=parse_revision,
        counts=counts,
        length_band=band,
        windows=windows,
        boundaries=tuple(boundaries),
        scan_value=scan_value,
        localization=localization,
        null_run_id=None if null_score is None or null is None else null.run_id,
        null_population=None if null_score is None or null is None else null.population,
        null_score=_round(null_score),
        outcome=outcome,
        abstentions=abstentions if outcome == "abstain" else (),
        confounds=_confounds(ref_w, scan_w, importer),
    )


def _localize(
    boundaries: list[StyleChangeBoundary],
    peak: StyleChangeBoundary,
    wins: list[_Win],
    cfg: StyleChangeConfig,
    null: StyleChangeNull | None,
) -> tuple[StyleChangeLocalization, list[StyleChangeAbstention]]:
    assert peak.statistic is not None
    by_index = {x.index: x for x in boundaries}
    thresh = cfg.near_peak_fraction * peak.statistic

    def near(i: int) -> bool:
        x = by_index.get(i)
        return x is not None and x.eligible and x.statistic is not None and x.statistic >= thresh

    lo = hi = peak.index
    while near(lo - 1):
        lo -= 1
    while near(hi + 1):
        hi += 1
    competing = any(near(x.index) and not lo <= x.index <= hi for x in boundaries)
    abstain: list[StyleChangeAbstention] = []
    status = "localized"
    if competing:
        status = "ambiguous_peaks"
        abstain.append("ambiguous_peaks")
    elif peak.tied_timestamp:
        status = "unresolved_chronology"
        abstain.append("unresolved_chronology")
    margin = None if null is None else null.localization_margin_windows
    first, last = boundaries[0].index, boundaries[-1].index
    r_lo, r_hi = max(first, lo - (margin or 0)), min(last, hi + (margin or 0))
    return (
        StyleChangeLocalization(
            status=status,
            peak_boundary=peak.index,
            region_first=lo,
            region_last=hi,
            margin_windows=margin,
            range_first=r_lo,
            range_last=r_hi,
            width_windows=r_hi - r_lo + 1,
            peak_before_utc=wins[peak.index - 1].msgs[-1].utc,
            peak_after_utc=wins[peak.index].msgs[0].utc,
        ),
        abstain,
    )


def _window_out(
    i: int,
    w: _Win,
    z: dict[str, float | None],
    cfg: StyleChangeConfig,
) -> StyleChangeWindow:
    fam_dev: dict[StyleFamily, float | None] = {}
    for fam in STYLE_FAMILIES:
        vals = [abs(v) for s, f in STATS if f == fam and (v := z[s]) is not None]
        fam_dev[fam] = _round(statistics.fmean(vals)) if vals else None
    convs = {m.event.conversation.conversation_ref if m.event.conversation else "" for m in w.msgs}
    return StyleChangeWindow(
        index=i,
        role=w.role,
        usable=_usable(w, cfg),
        n_messages=len(w.msgs),
        n_tokens=w.n_tokens,
        start_utc=w.msgs[0].utc,
        end_utc=w.msgs[-1].utc,
        row_indices=tuple(m.event.ref.row_index for m in w.msgs),
        first_ref=w.msgs[0].event.ref,
        last_ref=w.msgs[-1].event.ref,
        median_tokens_per_message=float(statistics.median(count_tokens(m.text) for m in w.msgs)),
        family_deviation=tuple(fam_dev.items()),
        n_conversations=len(convs),
    )


def _confounds(
    ref: list[_Win], scan_w: list[_Win], importer: str
) -> tuple[StyleChangeConfound, ...]:
    def med_tokens(ws: list[_Win]) -> str | None:
        xs = [count_tokens(m.text) for w in ws for m in w.msgs]
        return _fmt(float(statistics.median(xs))) if xs else None

    def n_convs(ws: list[_Win]) -> str | None:
        refs = {
            m.event.conversation.conversation_ref if m.event.conversation else ""
            for w in ws
            for m in w.msgs
        }
        return str(len(refs)) if refs else None

    out = [
        StyleChangeConfound(
            name="platform",
            status="measured",
            reference_value=importer,
            scan_value=importer,
            unit="importer",
        )
    ]
    for name, fn, unit in (
        ("length", med_tokens, "median tokens per message"),
        ("conversations", n_convs, "distinct conversations"),
    ):
        rv, sv = fn(ref), fn(scan_w)
        if rv is None:
            out.append(StyleChangeConfound(name=name, status="not_measured"))
        else:
            out.append(
                StyleChangeConfound(
                    name=name,
                    status="measured",
                    reference_value=rv,
                    scan_value=sv,
                    unit=unit,
                )
            )
    out += [
        StyleChangeConfound(name=n, status="not_measured") for n in ("topic", "register", "device")
    ]
    return tuple(out)
