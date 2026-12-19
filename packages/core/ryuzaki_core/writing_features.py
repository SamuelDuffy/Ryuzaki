"""Descriptive writing-feature profile (roadmap Phase 09, handoff 1).

Reuses the registry extractors unchanged: each enabled feature maps one message to a
(numerator, denominator) pair, and a zero denominator means "not applicable to this message".
This module only selects the enabled features, pools them over eligible messages, splits the
messages into predeclared chronological halves and reports both. It scores nothing and claims
nothing beyond description. Message text enters `observe` and is dropped there: observations
hold numbers and references only.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from .features.registry import FEATURES, REGISTRY_VERSION, FeatureSpec
from .features.text import TextView
from .schemas.evidence import MessageRef, Timestamp, exhibit_number
from .schemas.writing_features import (
    ExclusionCount,
    FeatureRow,
    HalfDifferenceUncertainty,
    HalfSide,
    HalfSpan,
    StabilityMethod,
    StabilityRow,
    StabilitySection,
    UnavailableReason,
    WritingFeatureRecord,
    WritingFeaturesPayload,
    WritingPolicy,
    WritingVolume,
)

WRITING_FEATURES_REVISION = "1"
"""Bump when the enabled set, pooling, halving or interval rules change."""

ENABLED_NAMES: frozenset[str] = frozenset(
    {
        # message length
        "char_count",
        "token_count",
        # terminal punctuation
        "terminal_period",
        "terminal_question",
        "terminal_exclaim",
        "terminal_ellipsis",
        "terminal_none",
        # capitalization
        "uppercase_ratio",
        "lowercase_only_message",
        "all_caps_message",
        "initial_capital_message",
        # emoji
        "emoji_count",
        "emoji_message",
        # language-supported function words
        "fw_pronoun",
        "fw_article",
        "fw_preposition",
        "fw_conjunction",
        "fw_auxiliary",
        "fw_negation",
        "fw_total",
    }
)
ENABLED: tuple[FeatureSpec, ...] = tuple(f for f in FEATURES if f.name in ENABLED_NAMES)
"""The enabled features in the registry's own order (never re-sorted)."""
if len(ENABLED) != len(ENABLED_NAMES):  # pragma: no cover - guards edits to the set
    raise RuntimeError("an enabled feature is not in the registry")

# What the registry's denominator counts, per enabled feature (a row states it beside units).
_DENOMINATOR_UNIT: dict[str, str] = {
    "char_count": "messages",
    "token_count": "messages",
    "uppercase_ratio": "cased letters",
    "lowercase_only_message": "messages with cased letters",
    "all_caps_message": "messages with 2+ cased letters",
    "initial_capital_message": "messages with cased letters",
    "emoji_count": "messages",
    "emoji_message": "messages",
}


def denominator_unit(spec: FeatureSpec) -> str:
    if spec.name in _DENOMINATOR_UNIT:
        return _DENOMINATOR_UNIT[spec.name]
    if spec.name.startswith("terminal_"):
        return "token-bearing messages"
    return "word tokens in applicable messages"


THIN_BELOW = 20
"""A row with fewer applicable messages than this is flagged `thin` (a display flag only)."""
MIN_MESSAGES_PER_HALF = 10
BLOCKS_PER_HALF = 5
MIN_MESSAGES_PER_BLOCK = 10
INTERVAL_LEVEL = 0.95
REPLICATES = 1000
SEED = 20260901
_MIN_VALID_SHARE = 0.9
"""Share of bootstrap replicates that must have a defined difference to report an interval."""


@dataclass(frozen=True)
class Observation:
    """One eligible message's measurements: references and numbers, no text."""

    ref: MessageRef
    account_ref: str
    timestamp: Timestamp
    values: Mapping[str, tuple[float, float]]
    n_tokens: int


def observe(text: str, ref: MessageRef, account_ref: str, timestamp: Timestamp) -> Observation:
    """Run the enabled registry extractors on one message (a zero denominator is zeroed)."""
    view = TextView(text)
    values: dict[str, tuple[float, float]] = {}
    for spec in ENABLED:
        num, den = spec.extract(view)
        values[spec.name] = (num, den) if den > 0 else (0.0, 0.0)
    return Observation(ref, account_ref, timestamp, values, len(view.tokens))


def language_gate(spec: FeatureSpec, language: str | None) -> UnavailableReason | None:
    """Why a language-bound feature can't be shown for the declared language, else None."""
    if spec.language is None:
        return None
    if language is None:
        return "language_not_declared"
    return None if language == spec.language else "language_not_supported"


def _pool(obs: Iterable[Observation], name: str) -> tuple[float, float, int]:
    num = den = 0.0
    n = 0
    for o in obs:
        a, b = o.values[name]
        if b > 0:
            num, den, n = num + a, den + b, n + 1
    return num, den, n


def _row(spec: FeatureSpec, obs: Sequence[Observation], language: str | None) -> FeatureRow:
    gate = language_gate(spec, language)
    num, den, n = (0.0, 0.0, 0) if gate else _pool(obs, spec.name)
    ok = gate is None and den > 0
    return FeatureRow(
        name=spec.name,
        group=spec.group,
        definition=spec.definition,
        version=spec.version,
        units=spec.units,
        denominator_unit=denominator_unit(spec),
        language=spec.language,
        status="available" if ok else "unavailable",
        reason=None if ok else (gate or "no_applicable_messages"),
        numerator=num if ok else None,
        denominator=den if ok else None,
        rate=num / den if ok else None,
        n_eligible=len(obs),
        n_applicable=n,
        n_not_applicable=len(obs) - n,
        thin=n < THIN_BELOW,
    )


def _side(obs: Sequence[Observation], name: str) -> HalfSide:
    num, den, n = _pool(obs, name)
    if den <= 0:
        return HalfSide(n_applicable=n)
    return HalfSide(numerator=num, denominator=den, rate=num / den, n_applicable=n)


def _span(obs: Sequence[Observation]) -> HalfSpan:
    times = [o.timestamp.utc for o in obs if o.timestamp.utc is not None]
    return HalfSpan(
        n_messages=len(obs),
        start_utc=min(times) if times else None,
        end_utc=max(times) if times else None,
    )


def _time_key(o: Observation) -> tuple[object, int, int]:
    return (o.timestamp.utc, exhibit_number(o.ref.file_id), o.ref.row_index)


def _block_sums(half: Sequence[Observation], name: str) -> tuple[np.ndarray, np.ndarray]:
    nums, dens = [], []
    for chunk in np.array_split(np.arange(len(half)), BLOCKS_PER_HALF):
        num, den, _ = _pool((half[int(i)] for i in chunk), name)
        nums.append(num)
        dens.append(den)
    return np.asarray(nums), np.asarray(dens)


def _uncertainty(
    first: Sequence[Observation],
    second: Sequence[Observation],
    name: str,
    idx: tuple[np.ndarray, np.ndarray],
    gated: bool,
) -> HalfDifferenceUncertainty:
    def cannot(reason: str) -> HalfDifferenceUncertainty:
        return HalfDifferenceUncertainty(state="cannot_estimate", reason=reason)

    if gated:
        return cannot("feature_unavailable")
    if min(len(first), len(second)) < BLOCKS_PER_HALF * MIN_MESSAGES_PER_BLOCK:
        return cannot("too_few_blocks")
    n1, d1 = _block_sums(first, name)
    n2, d2 = _block_sums(second, name)
    i1, i2 = idx
    sd1, sd2 = d1[i1].sum(axis=1), d2[i2].sum(axis=1)
    valid = (sd1 > 0) & (sd2 > 0)
    if valid.mean() < _MIN_VALID_SHARE:
        return cannot("undefined_in_resamples")
    diff = n2[i2].sum(axis=1)[valid] / sd2[valid] - n1[i1].sum(axis=1)[valid] / sd1[valid]
    tail = (1 - INTERVAL_LEVEL) / 2 * 100
    lo, hi = np.percentile(diff, [tail, 100 - tail])
    return HalfDifferenceUncertainty(
        state="estimated", level=INTERVAL_LEVEL, lower=float(lo), upper=float(hi)
    )


def _method() -> StabilityMethod:
    return StabilityMethod(
        min_messages_per_half=MIN_MESSAGES_PER_HALF,
        blocks_per_half=BLOCKS_PER_HALF,
        min_messages_per_block=MIN_MESSAGES_PER_BLOCK,
        level=INTERVAL_LEVEL,
        replicates=REPLICATES,
        seed=SEED,
    )


def usable_time(o: Observation, include_assumed: bool) -> bool:
    ts = o.timestamp
    return ts.utc is not None and (ts.status == "explicit" or include_assumed)


def _stability(
    obs: Sequence[Observation], policy: WritingPolicy, rows: Sequence[FeatureRow]
) -> StabilitySection:
    dated = sorted((o for o in obs if usable_time(o, policy.include_assumed_times)), key=_time_key)
    half = len(dated) // 2
    first, second = dated[:half], dated[len(dated) - half :]
    common = {
        "method": _method(),
        "n_dated_used": 2 * half,
        "n_undated_or_unusable": len(obs) - len(dated),
        "n_dropped_middle": len(dated) - 2 * half,
        "first_half": _span(first),
        "second_half": _span(second),
    }
    if half < MIN_MESSAGES_PER_HALF:
        return StabilitySection(
            status="insufficient_dated_messages",
            reason=f"fewer than {MIN_MESSAGES_PER_HALF} messages with a usable time per half",
            **common,
        )
    rng = np.random.default_rng(SEED)
    shape = (REPLICATES, BLOCKS_PER_HALF)
    idx = (
        rng.integers(0, BLOCKS_PER_HALF, size=shape),
        rng.integers(0, BLOCKS_PER_HALF, size=shape),
    )
    out: list[StabilityRow] = []
    for spec, row in zip(ENABLED, rows, strict=True):
        gated = row.reason in ("language_not_declared", "language_not_supported")
        a, b = (
            (HalfSide(n_applicable=0),) * 2
            if gated
            else (_side(first, spec.name), _side(second, spec.name))
        )
        diff = None if a.rate is None or b.rate is None else b.rate - a.rate
        out.append(
            StabilityRow(
                name=spec.name,
                first=a,
                second=b,
                difference=diff,
                uncertainty=_uncertainty(first, second, spec.name, idx, gated or diff is None),
            )
        )
    return StabilitySection(status="available", rows=tuple(out), **common)


def build_payload(
    obs: Sequence[Observation],
    *,
    n_parsed_in_scope: int,
    exclusions: Mapping[str, int],
    policy: WritingPolicy,
) -> WritingFeaturesPayload:
    """The profile over the eligible observations (in any order; rows follow the registry)."""
    rows = tuple(_row(spec, obs, policy.language) for spec in ENABLED)
    counts = Counter(exclusions)
    volume = WritingVolume(
        n_parsed_in_scope=n_parsed_in_scope,
        n_eligible=len(obs),
        n_excluded=sum(counts.values()),
        exclusions=tuple(ExclusionCount(reason=r, count=c) for r, c in sorted(counts.items())),
        n_tokens=sum(o.n_tokens for o in obs),
        n_accounts=len({o.account_ref for o in obs}),
    )
    return WritingFeaturesPayload(
        registry_version=REGISTRY_VERSION,
        policy=policy,
        thin_below=THIN_BELOW,
        volume=volume,
        features=rows,
        stability=_stability(obs, policy, rows),
    )


def feature_spec(name: str) -> FeatureSpec | None:
    return next((s for s in ENABLED if s.name == name), None)


def feature_records(obs: Iterable[Observation], name: str) -> list[WritingFeatureRecord]:
    """Every observation's numerator and denominator for one enabled feature."""
    return [
        WritingFeatureRecord(
            ref=o.ref,
            account_ref=o.account_ref,
            timestamp=o.timestamp,
            numerator=o.values[name][0],
            denominator=o.values[name][1],
            applicable=o.values[name][1] > 0,
        )
        for o in obs
    ]
