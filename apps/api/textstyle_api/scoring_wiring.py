"""Real scoring profile (W3-F): LUAR + validation-calibrated LR + decision policy + gates.

Loaded from a bundle built by scripts/build_profile.py (data/models/profile-luar-*.pkl; its
metadata JSON sits in artifacts/models/). Set TEXTSTYLE_PROFILE_BUNDLE to the .pkl path to
enable the "luar" profile; without it only the mock profile exists.

Pipeline for file A = KNOWN writing, file B = QUESTIONED writing:
 1. quality gate (both sides sufficient)                         -> else INCONCLUSIVE
 2. register gate: same kind of writing on both sides (X13)       -> else register_mismatch
 3. a calibrated policy exists for that register                  -> else no_calibration_population
 4. AI-assisted-text gate with that register's threshold (X13)    -> else possible_ai_assisted_text
 5. sizes inside the calibrated range: too few known messages     -> insufficient_known_text;
    more messages than calibrated are subsampled evenly (never extrapolated)
 6. LUAR cosine -> size-conditioned fusion -> Platt log10 LR -> DecisionPolicy (>= 5 questioned)
The report carries the log10 LR, its calibration population, component scores and versions.
"""

from __future__ import annotations

import os
import pickle
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from textstyle_core.ingest import PARSER_VERSION
from textstyle_core.schemas import (
    ComparisonReport,
    Corpus,
    Decision,
    Message,
    QualityReport,
    Scorer,
)

PROFILE_ENV = "TEXTSTYLE_PROFILE_BUNDLE"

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
    "Validation numbers are from validation splits; the sealed test has not been run.",
]


def _even_sample(msgs: Sequence[Message], n: int) -> tuple[Message, ...]:
    if len(msgs) <= n:
        return tuple(msgs)
    step = len(msgs) / n
    return tuple(msgs[int(i * step)] for i in range(n))


class LuarPipeline:
    """Callable comparison pipeline (see module docstring). `scorer` is injectable for tests."""

    def __init__(self, bundle: dict[str, Any], scorer: Scorer, model_version: str) -> None:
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
        enc = LuarEncoder()

        def windower(corpus: Corpus) -> Any:
            return build_windows(corpus.messages, corpus_id=corpus.corpus_id, config=cfg).windows

        scorer = EmbeddingCosineScorer(enc, windower, pooling="mean")
        return cls(bundle, scorer, f"profile-luar:{path.stem}:{enc.name}@{enc.revision}")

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
        )

    def __call__(
        self,
        corpus_a: Corpus,
        quality_a: QualityReport,
        corpus_b: Corpus,
        quality_b: QualityReport,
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
        register = rcheck.questioned_register
        pol = self.bundle["policies"].get(register)
        if pol is None:
            return self._report(
                "INCONCLUSIVE", "no_calibration_population", quality_a, quality_b, extra=notes
            )
        ai_gate, taus = self.bundle["ai_gate"], self.bundle["ai_gate_thresholds"][register]
        ai_col = ai_gate.classes.index("ai")
        side_scores, side_taus = [], []
        for texts in (known, questioned):
            w = 10 if len(texts) >= 10 else 5
            wins = [texts[i : i + w] for i in range(0, len(texts) - w + 1, w)] or [texts]
            side_scores.append(float(ai_gate.predict_proba(wins)[:, ai_col].mean()))
            side_taus.append(float(taus[str(w)]))
        notes.append(
            f"AI-text gate ({register}): known {side_scores[0]:.2f} "
            f"(threshold {side_taus[0]:.2f}), questioned {side_scores[1]:.2f} "
            f"(threshold {side_taus[1]:.2f})."
        )
        fitted, rng = pol["fitted"], pol["size_range"]
        if any(sc > t for sc, t in zip(side_scores, side_taus, strict=True)):
            reason = "possible_ai_assisted_text"
            decision, _ = fitted.policy.decide(None, len(questioned), len(known), ai_assisted=True)
            return self._report(decision, reason, quality_a, quality_b, extra=notes)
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
        return self._report(
            decision,
            reason,
            quality_a,
            quality_b,
            components=[comp],
            llr=llr,
            population=fitted.policy.population,
            extra=notes,
        )


def bundle_path_from_env() -> Path | None:
    p = os.environ.get(PROFILE_ENV)
    return Path(p) if p and Path(p).is_file() else None
