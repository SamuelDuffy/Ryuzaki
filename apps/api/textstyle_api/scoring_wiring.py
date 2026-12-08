"""Real scoring profile (W3-F): LUAR + validation-calibrated LR + decision policy + gates.

Loaded from a bundle built by scripts/build_profile.py (data/models/profile-luar-*.pkl; its
metadata JSON sits in artifacts/models/). Set TEXTSTYLE_PROFILE_BUNDLE to the .pkl path to
enable the "luar" profile; without it only the mock profile exists.

Pipeline for file A = KNOWN writing, file B = QUESTIONED writing:
 1. quality gate (both sides sufficient)                         -> else INCONCLUSIVE
 2. register gate: same kind of writing on both sides (X13)       -> else register_mismatch
 3. a calibrated policy exists for that register                  -> else no_calibration_population
 4. AI-assisted-text gate with that register's threshold (X13)    -> else possible_ai_assisted_text
 5. size band: a register may carry bands with their own calibration (W5: IRC, >= 100 known
    and >= 10 questioned); otherwise the default route. Then sizes inside the chosen range:
    too few known messages -> insufficient_known_text; more messages than calibrated are
    subsampled evenly (never extrapolated)
 6. LUAR cosine -> size-conditioned fusion -> Platt log10 LR -> DecisionPolicy (>= 5 questioned)
The report carries the log10 LR, its calibration population, component scores and versions.
Declared-only variants (W6 candidate: writing_register "email_technical" -> the ASF
technical-email calibration) are never detected automatically; they use their parent
register's AI-gate thresholds and add their own labels to the report.
"""

from __future__ import annotations

import os
import pickle
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from textstyle_core.ingest import PARSER_VERSION
from textstyle_core.schemas import (
    CaseValidation,
    ComparisonReport,
    Corpus,
    Decision,
    Message,
    QualityReport,
    Scorer,
    StyleFeatures,
)

from .explain import compare_style, topic_note, topic_overlap

PROFILE_ENV = "TEXTSTYLE_PROFILE_BUNDLE"

REGISTER_GATE_MIN_MESSAGES = 5
"""Fewest messages the register gate is asked to classify: it was fitted on 5-message windows
(scripts/register_gate.py; also the smallest questioned size the policy accepts). Below this a
preview reports the kind of writing as unknown instead of guessing."""


def lookup(tables: list[dict[str, Any]], n_known: int, n_questioned: int) -> dict[str, Any] | None:
    """The validated condition to report for a case: the largest known count <= the case's,
    then the largest questioned count <= the case's within it (never a condition with more
    text than the case had, so the reported performance is not optimistic). None if the case
    is below every validated condition."""
    ks = sorted(
        {t["condition_known_messages"] for t in tables if t["condition_known_messages"] <= n_known}
    )
    for k in reversed(ks):
        qs = [
            t
            for t in tables
            if t["condition_known_messages"] == k
            and t["condition_questioned_messages"] <= n_questioned
        ]
        if qs:
            best = max(qs, key=lambda t: t["condition_questioned_messages"])
            note = (
                f"Measured on validation pairs with {k} known and "
                f"{best['condition_questioned_messages']} questioned messages "
                f"(the largest validated condition not exceeding this case's {n_known} known and "
                f"{n_questioned} questioned). Validation authors are not the case's authors; "
                "performance on the case's own community may differ."
            )
            return {
                **best,
                "case_known_messages": n_known,
                "case_questioned_messages": n_questioned,
                "note": note,
            }
    return None


LIMITATIONS = [
    "Writing-style consistency is not identity: a result never establishes who wrote a text.",
    "The likelihood ratio is calibrated on the named reference population; it is only as "
    "relevant as that population is to the case.",
    "Validated on forum (Reddit), email (Enron), SMS and IRC chat (Ubuntu) only; other "
    "registers are answered INCONCLUSIVE.",
    "Deliberate disguise and register shifts make the true author look like a stranger "
    "(validation X7, X8): INCONSISTENT is weaker evidence than SUPPORTS.",
    "AI-assisted text can make different people look alike (validation X10b). The AI gate "
    "catches fully AI-written text reliably and light AI polishing only partly.",
    "The per-case error rates shown are from validation authors; sealed-test results on unseen "
    "authors are in the validation report (W4-A; IRC 100-known band: W5).",
    "Line breaks inside messages change the score: flattening them moved email likelihood "
    "ratios by up to 0.66 log10 in the acceptance test. Upload exports that keep the "
    "original line breaks.",
    "Deliberate imitation can fool it: when a small AI model rewrote another person's "
    "messages and LUAR picked the closest rewrites, the result was SUPPORTS for 11 of 40 "
    "forum targets (red-team X20), and the AI gate flagged none. SUPPORTS does not rule out "
    "imitation.",
]


def choose_route(pol: dict[str, Any], n_known: int, n_questioned: int) -> dict[str, Any]:
    """The calibration a case uses: the first size band (W5) whose minimums the case meets on
    BOTH sides, else the register's default route. Shared with the sealed-test scripts so they
    score exactly as the API does."""
    for band in pol.get("bands") or []:
        if n_known >= band["min_known"] and n_questioned >= band["min_questioned"]:
            return {
                "fitted": band["fitted"],
                "size_range": band["size_range"],
                "case_validation": band["case_validation"],
                "band": band,
            }
    return {
        "fitted": pol["fitted"],
        "size_range": pol["size_range"],
        "case_validation": pol.get("case_validation") or [],
        "band": None,
    }


def _even_sample(msgs: Sequence[Message], n: int) -> tuple[Message, ...]:
    if len(msgs) <= n:
        return tuple(msgs)
    step = len(msgs) / n
    return tuple(msgs[int(i * step)] for i in range(n))


class LuarPipeline:
    """Callable comparison pipeline (see module docstring). `scorer` is injectable for tests."""

    def __init__(self, bundle: dict[str, Any], scorer: Scorer, model_version: str) -> None:
        # Fail at startup, not per case: every calibrated genre needs an AI-gate threshold per
        # window size (a mis-built profile once carried one float per genre; 2026-11-29).
        # A declared-only variant (W6) uses its parent register's thresholds.
        taus = bundle.get("ai_gate_thresholds", {})
        for reg, pol in bundle.get("policies", {}).items():
            t = taus.get(pol.get("variant_of") or reg)
            if not isinstance(t, dict) or not {"5", "10"} <= set(t):
                raise ValueError(f"profile: AI-gate thresholds for {reg!r} need keys '5' and '10'")
        self.bundle = bundle
        self.scorer = scorer
        self.model_version = model_version

    @classmethod
    def from_bundle(cls, path: Path) -> LuarPipeline:
        with path.open("rb") as f:
            bundle = pickle.load(f)  # our own artifact; the path is set by the operator
        from textstyle_core.encoders import LuarEncoder
        from textstyle_core.scoring import EmbeddingCosineScorer
        from textstyle_core.windows import WindowConfig, build_windows

        params = bundle["comparator"]["params"]
        cfg = WindowConfig(
            target_tokens=int(params["window_tokens"]),
            min_window_fraction=float(params["min_window_fraction"]),
        )
        from .embed_cache import CachingEncoder

        # Cached: a cross-comparison scores each account against many others.
        enc = CachingEncoder(LuarEncoder())

        def windower(corpus: Corpus) -> Any:
            return build_windows(corpus.messages, corpus_id=corpus.corpus_id, config=cfg).windows

        scorer = EmbeddingCosineScorer(enc, windower, pooling="mean")
        return cls(bundle, scorer, f"profile-luar:{path.stem}:{enc.name}@{enc.revision}")

    def rules(self) -> dict[str, Any]:
        """What each calibrated kind of writing needs and uses, read from the bundle (no text,
        no metrics): the rules a client must show before a comparison, never a copy of them."""
        out: dict[str, Any] = {}
        for reg, pol in sorted(self.bundle.get("policies", {}).items()):
            policy = pol["fitted"].policy
            sr = pol["size_range"]
            out[reg] = {
                "calibration_population": policy.population,
                "min_known": int(sr["known"][0]),
                "min_questioned": int(policy.min_questioned_messages),
                "max_known_used": int(sr["known"][1]),
                "max_questioned_used": int(sr["questioned"][1]),
                "bands": [
                    {
                        "min_known": int(b["min_known"]),
                        "min_questioned": int(b["min_questioned"]),
                        "max_known_used": int(b["size_range"]["known"][1]),
                        "max_questioned_used": int(b["size_range"]["questioned"][1]),
                        "calibration_population": b["fitted"].policy.population,
                    }
                    for b in pol.get("bands") or []
                ],
            }
        return out

    def detect_registers(self, sides: Sequence[Sequence[str]]) -> list[tuple[str, float]]:
        """Per message collection: the register gate's top class and the gate classifier's
        output for that class (an uncalibrated logistic-regression class share, not a
        probability that the text is that kind of writing). The same gate call the comparison
        makes on each side; nothing here is logged or kept."""
        if not sides:
            return []
        gate = self.bundle["register_gate"]
        proba = gate.predict_proba([list(texts) for texts in sides])
        classes = gate.classes
        return [(str(classes[int(p.argmax())]), float(p.max())) for p in proba]

    def calibrated_registers(self) -> set[str]:
        """Kinds of writing this profile has a calibrated policy for."""
        return set(self.bundle.get("policies", {}))

    def _report(
        self,
        decision: Decision,
        reason: str | None,
        quality_a: QualityReport,
        quality_b: QualityReport,
        *,
        components: list[Any] | None = None,
        llr: float | None = None,
        population: str | None = None,
        extra: list[str] | None = None,
        case_validation: dict[str, Any] | None = None,
        style_features: StyleFeatures | None = None,
    ) -> ComparisonReport:
        return ComparisonReport(
            decision=decision,
            abstention_reason=reason,
            components=components or [],
            log10_likelihood_ratio=llr,
            calibration_population=population,
            quality_a=quality_a,
            quality_b=quality_b,
            model_versions={"scorer": self.model_version, "parser": PARSER_VERSION},
            limitations=LIMITATIONS + (extra or []),
            case_validation=None
            if case_validation is None
            else CaseValidation.model_validate(case_validation),
            style_features=style_features,
        )

    def __call__(
        self,
        corpus_a: Corpus,
        quality_a: QualityReport,
        corpus_b: Corpus,
        quality_b: QualityReport,
        *,
        declared_register: str | None = None,
    ) -> ComparisonReport:
        if not (quality_a.sufficient and quality_b.sufficient):
            return self._report("INCONCLUSIVE", "insufficient_input", quality_a, quality_b)
        known = [m.text for m in corpus_a.messages]
        questioned = [m.text for m in corpus_b.messages]
        rcheck = self.bundle["register_gate"].check(known, questioned)
        thr = self.bundle["register_gate_threshold"]
        notes = [
            f"Register gate: known={rcheck.known_register}, "
            f"questioned={rcheck.questioned_register}, distance={rcheck.distance:.2f} "
            f"(mismatch at >= {thr})."
        ]
        if rcheck.distance >= thr:
            return self._report(
                "INCONCLUSIVE", "register_mismatch", quality_a, quality_b, extra=notes
            )
        detected = rcheck.questioned_register
        register = declared_register or detected
        pol = self.bundle["policies"].get(register)
        # A declared-only variant (W6: email_technical) is a calibration population inside a
        # register-gate class; the gate cannot tell it from its parent.
        variant_of = (pol or {}).get("variant_of")
        notes.append(_genre_note(declared_register, detected, variant_of))
        if pol is None:
            return self._report(
                "INCONCLUSIVE", "no_calibration_population", quality_a, quality_b, extra=notes
            )
        notes.extend(pol.get("labels") or [])  # route labels (W6: possible pretraining overlap)
        taus = self.bundle["ai_gate_thresholds"][variant_of or register]
        side_scores, side_taus = zip(
            *(_ai_score(self.bundle["ai_gate"], texts, taus) for texts in (known, questioned)),
            strict=True,
        )
        gate_name = register if variant_of is None else f"{register}, {variant_of} thresholds"
        notes.append(
            f"AI-text gate ({gate_name}): known {side_scores[0]:.2f} "
            f"(threshold {side_taus[0]:.2f}), questioned {side_scores[1]:.2f} "
            f"(threshold {side_taus[1]:.2f})."
        )
        fitted, rng = pol["fitted"], pol["size_range"]
        if any(sc > t for sc, t in zip(side_scores, side_taus, strict=True)):
            reason = "possible_ai_assisted_text"
            decision, _ = fitted.policy.decide(None, len(questioned), len(known), ai_assisted=True)
            return self._report(decision, reason, quality_a, quality_b, extra=notes)
        route = choose_route(pol, len(known), len(questioned))
        fitted, rng, cv_tables = route["fitted"], route["size_range"], route["case_validation"]
        if route["band"] is not None:
            notes.append(
                f"Calibration band for at least {route['band']['min_known']} known and "
                f"{route['band']['min_questioned']} questioned messages: "
                f"{fitted.policy.population}."
            )
        k_min, k_max = rng["known"]
        if len(known) < k_min:
            return self._report(
                "INCONCLUSIVE", "insufficient_known_text", quality_a, quality_b, extra=notes
            )
        q_max = rng["questioned"][1]
        ca = corpus_a.model_copy(update={"messages": _even_sample(corpus_a.messages, k_max)})
        cb = corpus_b.model_copy(update={"messages": _even_sample(corpus_b.messages, q_max)})
        if len(ca.messages) < len(corpus_a.messages) or len(cb.messages) < len(corpus_b.messages):
            notes.append(
                f"Subsampled to the calibrated range ({len(ca.messages)} known, "
                f"{len(cb.messages)} questioned messages); larger samples are not extrapolated."
            )
        comp = self.scorer.score(ca, cb)
        if comp.raw_score is None:
            return self._report(
                "INCONCLUSIVE", "no_score", quality_a, quality_b, components=[comp], extra=notes
            )
        llr = fitted.log10_lr({"E2": comp.raw_score}, len(ca.messages), len(cb.messages))
        decision, reason = fitted.policy.decide(llr, len(cb.messages), len(ca.messages))
        # Validation performance under this case's conditions (schema 1.2); profiles built
        # before 1.2 have no tables, which leaves the field empty.
        cv = lookup(cv_tables, len(ca.messages), len(cb.messages))
        # Readable habits confirmed for this genre (schema 1.3, X16); illustration only.
        sf = compare_style(pol.get("style_features"), register, ca, cb)
        # Topic-overlap caution (X18); only profiles that carry the validated table emit it.
        tn = topic_note(
            pol.get("topic_warning"),
            topic_overlap([m.text for m in ca.messages], [m.text for m in cb.messages]),
        )
        if tn:
            notes.append(tn)
        return self._report(
            decision,
            reason,
            quality_a,
            quality_b,
            components=[comp],
            llr=llr,
            population=fitted.policy.population,
            extra=notes,
            case_validation=cv,
            style_features=sf,
        )


def bundle_path_from_env() -> Path | None:
    p = os.environ.get(PROFILE_ENV)
    return Path(p) if p and Path(p).is_file() else None


def _genre_note(declared: str | None, detected: str, variant_of: str | None) -> str:
    """How the calibration population's kind of writing was chosen, for the report."""
    if declared is None:
        return (
            f"Genre detected automatically as '{detected}' and used to choose the calibration "
            "population. The detector misassigns some SMS and email (acceptance test "
            "2026-11-25); declare the genre to avoid this."
        )
    if declared == detected:
        return f"Declared genre '{declared}' agrees with the automatic check."
    if variant_of == detected:
        return (
            f"Declared genre '{declared}' is a kind of '{detected}', which the "
            "automatic check agrees with; the check cannot tell the two apart, so the "
            "examiner's declaration chooses the calibration population."
        )
    return (
        f"GENRE CHECK DISAGREES: the examiner declared '{declared}', the "
        f"automatic check suggests '{detected}'. The declared genre's calibration is "
        "used; confirm the declaration."
    )


def _ai_score(gate: Any, texts: list[str], taus: dict[str, float]) -> tuple[float, float]:
    """One side's mean AI-text score over windows of 10 messages (5 for short sides), and the
    threshold for that window size."""
    w = 10 if len(texts) >= 10 else 5
    wins = [texts[i : i + w] for i in range(0, len(texts) - w + 1, w)] or [texts]
    score = float(gate.predict_proba(wins)[:, gate.classes.index("ai")].mean())
    return score, float(taus[str(w)])
