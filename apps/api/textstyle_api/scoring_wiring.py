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
 7. validated conditions (schema 1.4, I1; profiles built before it skip this step):
    - a route whose register R7 could not validate (Enron email, SMS) keeps its LR and bound but
      answers INCONCLUSIVE not_validated_register;
    - a time gap over 18 months turns INCONSISTENT into INCONCLUSIVE time_gap_not_validated
      (R7: false eliminations); SUPPORTS is unaffected;
    - the R7 cells the case falls in, and the ELUB bound of its condition, go on the report;
    - forum route only (owner decision 2026-12-14): known and questioned writing from the same
      conversation, or sides whose conversation separation cannot be established, withhold
      SUPPORTS (conversations.py; docs/notes/forum-same-conversation.md).
Non-English input (either side) is INCONCLUSIVE language_not_validated before scoring (rule 6).
The report carries the log10 LR, its calibration population, component scores and versions.

Time gap: the time between the two sides' message spans, 0 when they overlap (R7's definition:
for known-before-questioned that is first questioned minus last known), from the messages that
carry a timestamp in the samples actually scored. Without a timestamp on both sides there is no
gap check. Language: a side is non-English when more of its messages are detected as another
language (quality.language stopword-v1, incl. non-Latin scripts) than as English; undetermined
messages do not count.
Declared-only variants (W6 candidate: writing_register "email_technical" -> the ASF
technical-email calibration) are never detected automatically; they use their parent
register's AI-gate thresholds and add their own labels to the report.
"""

from __future__ import annotations

import hashlib
import os
import pickle
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from textstyle_core.ingest import PARSER_VERSION
from textstyle_core.quality.language import UNDETERMINED, detect_language
from textstyle_core.schemas import (
    CaseValidation,
    ComparisonReport,
    Corpus,
    Decision,
    Eligibility,
    Message,
    QualityReport,
    Scorer,
    StyleFeatures,
)
from textstyle_core.schemas.reports import NotValidatedReason

from . import eligibility as elig
from .conversations import FORUM_ROUTE, ConversationFacts, cell_for, forum_evidence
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
    "Imitation with access to a verifier's scores: when a small local AI model rewrote another "
    "person's forum messages over 5 rounds, using the verifier's score as feedback, false "
    "SUPPORTS against a known sample the attacker never saw rose from 1 of 40 targets to 4 of "
    "40, and the AI-text gate flagged none of the 40 in any round (red-team R8).",
]

VERBAL_SCALE_SOURCE = (
    "ENFSI Guideline for Evaluative Reporting in Forensic Science (2015), guidance note 4"
)


def time_gap_days(known: Sequence[Message], questioned: Sequence[Message]) -> float | None:
    """Days between the two sides' message spans (0 if they overlap); None unless both sides
    have at least one timestamp. Naive timestamps are read as UTC."""

    def times(ms: Sequence[Message]) -> list[datetime]:
        return [
            t if t.tzinfo else t.replace(tzinfo=UTC)
            for t in (m.timestamp_utc for m in ms)
            if t is not None
        ]

    tk, tq = times(known), times(questioned)
    if not tk or not tq:
        return None
    secs = max(0.0, (min(tq) - max(tk)).total_seconds(), (min(tk) - max(tq)).total_seconds())
    return secs / 86400.0


def mostly_non_english(texts: Sequence[str]) -> bool:
    """More messages detected as another language (or a non-Latin script) than as English."""
    langs = Counter(detect_language(t) for t in texts)
    other = sum(n for lang, n in langs.items() if lang not in ("en", UNDETERMINED))
    return other > langs["en"]


def gap_cell(cells: dict[str, Any] | None, days: float | None) -> dict[str, Any] | None:
    """The R7 time-gap cell for a measured gap (bins: upper edges in days, last open)."""
    if not cells or days is None:
        return None
    for b in cells["time_gap"]:
        if b["max_days"] is None or days < b["max_days"]:
            return dict(b["cell"])
    return None


def max_upper(bounds: dict[str, Any]) -> float:
    """The largest ELUB upper bound over the route's conditions (the pooled one if none)."""
    return float(max((b["upper"] for b in bounds["conditions"]), default=bounds["pooled"]["upper"]))


def bound_for(bounds: dict[str, Any] | None, cv: dict[str, Any] | None) -> dict[str, Any] | None:
    """The ELUB bound of the case's validated condition, else the route's pooled bound."""
    if not bounds:
        return None
    if cv is not None:
        for b in bounds["conditions"]:
            if (b["condition_known_messages"], b["condition_questioned_messages"]) == (
                cv["condition_known_messages"],
                cv["condition_questioned_messages"],
            ):
                return dict(b)
    return dict(bounds["pooled"])


def assess_conditions(
    decision: Decision,
    reason: str | None,
    *,
    route: dict[str, Any],
    register: str,
    support: float,
    conditions: dict[str, Any] | None,
    known: Sequence[Message],
    questioned: Sequence[Message],
    cv: dict[str, Any] | None,
    extra: Sequence[dict[str, Any]] = (),
) -> tuple[Decision, str | None, list[dict[str, Any]], list[str], list[dict[str, Any]]]:
    """Step 7: the R7 cells this scored case falls in (schema 1.4), one eligibility state per
    condition (schema 1.5, T03: kind of writing, message counts, time gap) and the decision
    they allow. A condition that is not validated withholds the decision(s) it governs: a
    not-validated register both (an abstention for too little text keeps its own reason), the
    time gap INCONSISTENT only. A profile without coverage metadata (built before I1) records
    that and gives no decision; its LR is still shown. `extra`: further conditions of the
    route (the forum conversation condition), applied with the others."""
    mcells = route.get("mismatch")
    rule = (conditions or {}).get("decision_rule") or elig.R7_RULE
    cells: list[dict[str, Any]] = []
    notes: list[str] = []
    entries: list[dict[str, Any]] = []
    days = time_gap_days(known, questioned)
    if not mcells or not conditions:
        entries.append(
            elig.entry(
                "writing_register",
                "insufficient_validation_data",
                "coverage_metadata_missing",
                "This model profile was built before validation coverage by condition was "
                "recorded, so it cannot show which conditions of this case were validated. No "
                "decision is given; the likelihood ratio is shown.",
                withholds=elig.BOTH,
            )
        )
        entries.append(_counts_entry(None, cv, questioned, rule))
        entries.append(elig.time_gap_entry(days, known, questioned, None, rule))
    else:
        entries.append(elig.register_entry(mcells["register"], register))
        if mcells["register"]["status"] != "validated":
            cells.append(mcells["register"])
            bounds = route.get("lr_bounds")
            upper = max_upper(bounds) if bounds else None
            notes.append(not_validated_note(register, mcells["register"], support, upper))
        gc = gap_cell(mcells, days)
        if gc is not None:
            cells.append(gc)
        short = mcells.get("short_questioned") if len(questioned) < 10 else None
        if short:
            cells.append(short)
        entries.append(_counts_entry(short, cv, questioned, rule))
        entries.append(elig.time_gap_entry(days, known, questioned, mcells["time_gap"], rule))
    entries.extend(extra)
    out, why, by = elig.withhold(decision, reason, entries)
    if by is not None:
        long_gap = days is not None and conditions and days > conditions["long_gap_days"]
        if by["condition"] == "time_gap" and long_gap and conditions:
            notes.append(long_gap_note(days or 0.0, conditions))
        elif by["condition"] == "time_gap":
            notes.append(f"Time gap: {by['detail']}")
        elif by["condition"] != "writing_register" or not mcells:
            notes.append(f"Not validated for this condition: {by['detail']}")
    return cast(Decision, out), why, cells, notes, entries


def _counts_entry(
    short: dict[str, Any] | None,
    cv: dict[str, Any] | None,
    questioned: Sequence[Message],
    rule: dict[str, Any],
) -> dict[str, Any]:
    """The message-count condition: R7's 5-to-9-questioned cell when it applies, else the
    case-validation table of the case's size condition (schema 1.2). Both go through the
    same per-error rule (T03), so a table withholds the decision whose error rate fails."""
    if short is not None:
        return elig.cell_entry(
            "message_counts", short, rule, elig.BOTH, f"{len(questioned)} questioned messages"
        )
    if cv is not None:
        size = (
            f"{cv['condition_known_messages']} known and "
            f"{cv['condition_questioned_messages']} questioned messages"
        )
        e = elig.cell_entry("message_counts", cv, rule, elig.BOTH, size)
        e["source"] = cv["validated_run"]
        if e["state"] == "validated":
            e["detail"] = (
                f"Measured on validation pairs with {size}, the largest validated condition "
                "not above this case's."
            )
        return e
    return elig.entry(
        "message_counts",
        "insufficient_validation_data",
        "no_matching_size_condition",
        "No validation results match this case's message counts." + " A SUPPORTS or "
        "INCONSISTENT result is not given.",
        withholds=elig.BOTH,
    )


def _pct(r: dict[str, Any]) -> str:
    ci = (
        ""
        if r.get("ci_lower") is None or r.get("ci_upper") is None
        else f", 95% CI {100 * r['ci_lower']:.1f}-{100 * r['ci_upper']:.1f}%"
    )
    return f"{r['numerator']} of {r['denominator']} ({100 * r['value']:.1f}%{ci})"


_REGISTER_WORDS = {"irc": "IRC chat", "email_technical": "technical email"}


def long_gap_note(days: float, conditions: dict[str, Any]) -> str:
    """Why an INCONSISTENT is withheld, citing the measured R7 false-elimination rates."""
    ev = "; ".join(
        f"{_REGISTER_WORDS.get(e['register'], e['register'])}: {_pct(e)} same-person pairs"
        for e in conditions["long_gap_evidence"]
    )
    return (
        f"Time gap: the known and questioned writing are {days / 30.44:.0f} months apart "
        f"(more than {conditions['long_gap_days'] / 30.44:.0f}). In validation, gaps over 18 "
        f"months made the same person look like a stranger: {ev} came out INCONSISTENT "
        f"({conditions['source_analysis']}). An INCONSISTENT result is therefore not given."
    )


def not_validated_note(
    register: str, cell: dict[str, Any], support: float, upper: float | None
) -> str:
    """Plain statement of why a register's route answers INCONCLUSIVE, from its R7 cell."""
    if cell["status"] == "no_data":
        return (
            f"Not validated for this condition: {register} writing has no validation pairs "
            f"({cell['source_analysis']}), so there is insufficient validation data. The "
            "likelihood ratio is shown with its bound, but no decision is made."
        )
    parts = []
    if "too_few_validation_authors" in cell["reasons"]:
        s, d = cell.get("same_author"), cell.get("different_author")
        n = min(x["n_authors"] if x else 0 for x in (s, d))
        parts.append(
            f"its validation data have {n} people per class, fewer than the 30 the validation "
            "rule needs"
        )
    if "error_rate_above_ceiling" in cell["reasons"]:
        parts.append("an error rate on its validation data is above the 10% ceiling")
    if "support_threshold_above_lr_bound" in cell["reasons"] and upper is not None:
        parts.append(
            f"its SUPPORTS threshold (log10 LR {support:.2f}) is above the largest log10 LR its "
            f"calibration data support in any condition it serves ({upper:.2f})"
        )
    return (
        f"Not validated for this condition: {register} writing cannot be validated with the "
        f"data available: {'; '.join(parts)} ({cell['source_analysis']}). The likelihood ratio "
        "is shown with its bound, but no decision is made."
    )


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

    def __init__(
        self,
        bundle: dict[str, Any],
        scorer: Scorer,
        model_version: str,
        bundle_sha256: str | None = None,
    ) -> None:
        """`bundle_sha256`: the bundle file's SHA-256, which selects the forum re-check results
        measured on this exact profile (conversations.forum_evidence); None = not measured."""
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
        self.bundle_sha256 = bundle_sha256
        self.forum_conversation = forum_evidence(bundle_sha256)

    @classmethod
    def from_bundle(cls, path: Path) -> LuarPipeline:
        raw = path.read_bytes()
        bundle = pickle.loads(raw)  # our own artifact; the path is set by the operator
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
        return cls(
            bundle,
            scorer,
            f"profile-luar:{path.stem}:{enc.name}@{enc.revision}",
            hashlib.sha256(raw).hexdigest(),
        )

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
        bounds: dict[str, Any] | None = None,
        cells: list[dict[str, Any]] | None = None,
        eligibility: dict[str, Any] | None = None,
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
            log10_lr_bounds=bounds,
            mismatch_conditions=cells or None,
            eligibility=None if eligibility is None else Eligibility.model_validate(eligibility),
        )

    def __call__(
        self,
        corpus_a: Corpus,
        quality_a: QualityReport,
        corpus_b: Corpus,
        quality_b: QualityReport,
        *,
        declared_register: str | None = None,
        genre_confirmed: bool = False,
        conversation: ConversationFacts | None = None,
    ) -> ComparisonReport:
        """`genre_confirmed`: the examiner confirmed `declared_register` for this comparison
        after the automatic check challenged it (T03); the caller records the confirmation.
        `conversation`: whether the sides share a conversation, from the parsed exhibits
        (conversations.facts_for). None = not established (forum: SUPPORTS withheld)."""
        conditions = self.bundle.get("conditions")
        el: dict[str, Any] = {"coverage_metadata": bool(conditions), "conditions": []}
        entries: list[dict[str, Any]] = el["conditions"]
        if not (quality_a.sufficient and quality_b.sufficient):
            return self._report(
                "INCONCLUSIVE", "insufficient_input", quality_a, quality_b, eligibility=el
            )
        known = [m.text for m in corpus_a.messages]
        questioned = [m.text for m in corpus_b.messages]
        src = conditions["source_analysis"] if conditions else None
        if mostly_non_english(known) or mostly_non_english(questioned):
            lang: NotValidatedReason = "language_not_validated"
            entries.append(
                elig.entry(
                    "language",
                    "insufficient_validation_data",
                    "no_validation_pairs",
                    "Most messages on a side are in another language. Every validation corpus "
                    "is English, so no likelihood ratio or decision is given.",
                    source=src,
                    withholds=[*elig.BOTH, "LIKELIHOOD_RATIO"],
                )
            )
            return self._report(
                "INCONCLUSIVE",
                lang,
                quality_a,
                quality_b,
                cells=[conditions["language_cell"]] if conditions else None,
                eligibility=el,
            )
        entries.append(
            elig.entry(
                "language",
                "validated",
                "english",
                "Neither side is mostly in another language (stopword check); the validation "
                "corpora are English.",
                source=src,
            )
        )
        rcheck = self.bundle["register_gate"].check(known, questioned)
        thr = self.bundle["register_gate_threshold"]
        notes = [
            f"Register gate: known={rcheck.known_register}, "
            f"questioned={rcheck.questioned_register}, distance={rcheck.distance:.2f} "
            f"(mismatch at >= {thr})."
        ]
        if rcheck.distance >= thr:
            entries.append(
                elig.entry(
                    "writing_register",
                    "insufficient_validation_data",
                    "cross_register",
                    "The two sides look like different kinds of writing. One person writing in "
                    "two kinds of writing was not measured in validation, so no likelihood "
                    "ratio or decision is given.",
                    source=src,
                    withholds=[*elig.BOTH, "LIKELIHOOD_RATIO"],
                )
            )
            return self._report(
                "INCONCLUSIVE",
                "register_mismatch",
                quality_a,
                quality_b,
                extra=notes,
                eligibility=el,
            )
        detected = rcheck.questioned_register
        register = declared_register or detected
        pol = self.bundle["policies"].get(register)
        # A declared-only variant (W6: email_technical) is a calibration population inside a
        # register-gate class; the gate cannot tell it from its parent.
        variant_of = (pol or {}).get("variant_of")
        check = genre_check(
            declared_register, rcheck, variant_of, (len(known), len(questioned)), genre_confirmed
        )
        el["genre_check"] = check
        notes.append(_genre_note(declared_register, detected, variant_of, check))
        entries.append(_genre_entry(check, variant_of))
        if pol is None:
            entries.append(
                elig.entry(
                    "calibration_population",
                    "insufficient_validation_data",
                    "no_calibration_population",
                    f"No calibration population exists for {register.replace('_', ' ')} "
                    "writing, so no likelihood ratio or decision is given.",
                    withholds=[*elig.BOTH, "LIKELIHOOD_RATIO"],
                )
            )
            return self._report(
                "INCONCLUSIVE",
                "no_calibration_population",
                quality_a,
                quality_b,
                extra=notes,
                eligibility=el,
            )
        if check["challenged"] and not genre_confirmed:
            entries.append(
                elig.entry(
                    "calibration_population",
                    "unknown_case_conditions",
                    "genre_challenged",
                    f"The calibration population ({pol['fitted'].policy.population}) was "
                    "chosen by the declared genre, which the automatic check challenges. It may "
                    "not apply, so no likelihood ratio is given until the examiner confirms the "
                    "declaration.",
                    withholds=["LIKELIHOOD_RATIO"],
                )
            )
            nc: NotValidatedReason = "genre_not_confirmed"
            return self._report(
                "INCONCLUSIVE", nc, quality_a, quality_b, extra=notes, eligibility=el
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
        fitted = pol["fitted"]
        if any(sc > t for sc, t in zip(side_scores, side_taus, strict=True)):
            reason = "possible_ai_assisted_text"
            decision, _ = fitted.policy.decide(None, len(questioned), len(known), ai_assisted=True)
            entries.append(_population_entry(pol, fitted.policy.population))
            return self._report(decision, reason, quality_a, quality_b, extra=notes, eligibility=el)
        return self._scored(
            (corpus_a, quality_a), (corpus_b, quality_b), pol, register, notes, el, conversation
        )

    def _scored(
        self,
        side_a: tuple[Corpus, QualityReport],
        side_b: tuple[Corpus, QualityReport],
        pol: dict[str, Any],
        register: str,
        notes: list[str],
        el: dict[str, Any],
        conversation: ConversationFacts | None = None,
    ) -> ComparisonReport:
        """Steps 5-7 for a case that passed the gates: route, sizes, score, LR, decision and
        the validated conditions."""
        (corpus_a, quality_a), (corpus_b, quality_b) = side_a, side_b
        known, questioned = corpus_a.messages, corpus_b.messages
        conditions = self.bundle.get("conditions")
        entries: list[dict[str, Any]] = el["conditions"]
        route = choose_route(pol, len(known), len(questioned))
        fitted, rng, cv_tables = route["fitted"], route["size_range"], route["case_validation"]
        route_src = route["band"] or pol
        entries.append(_population_entry(route_src, fitted.policy.population))
        if route["band"] is not None:
            notes.append(
                f"Calibration band for at least {route['band']['min_known']} known and "
                f"{route['band']['min_questioned']} questioned messages: "
                f"{fitted.policy.population}."
            )
        k_min, k_max = rng["known"]
        if len(known) < k_min:
            return self._report(
                "INCONCLUSIVE",
                "insufficient_known_text",
                quality_a,
                quality_b,
                extra=notes,
                eligibility=el,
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
                "INCONCLUSIVE",
                "no_score",
                quality_a,
                quality_b,
                components=[comp],
                extra=notes,
                eligibility=el,
            )
        llr = fitted.log10_lr({"E2": comp.raw_score}, len(ca.messages), len(cb.messages))
        decision, reason = fitted.policy.decide(llr, len(cb.messages), len(ca.messages))
        # Validation performance under this case's conditions (schema 1.2); profiles built
        # before 1.2 have no tables, which leaves the field empty.
        cv = lookup(cv_tables, len(ca.messages), len(cb.messages))
        # Schema 1.4 (I1): the data-supported LR range and the validated conditions.
        bound = bound_for(route_src.get("lr_bounds"), cv)
        extra = (
            [self._conversation_entry(conversation, len(ca.messages), len(cb.messages))]
            if register == FORUM_ROUTE
            else []
        )
        decision, why, cells, cnotes, centries = assess_conditions(
            decision,
            reason,
            route=route_src,
            register=register,
            support=fitted.policy.support_log10_lr,
            conditions=conditions,
            known=ca.messages,
            questioned=cb.messages,
            cv=cv,
            extra=extra,
        )
        entries.extend(centries)
        notes.extend(cnotes)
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
            why,
            quality_a,
            quality_b,
            components=[comp],
            llr=llr,
            population=fitted.policy.population,
            extra=notes,
            case_validation=cv,
            style_features=sf,
            bounds=bound,
            cells=cells,
            eligibility=el,
        )

    def _conversation_entry(
        self, facts: ConversationFacts | None, n_known: int, n_questioned: int
    ) -> dict[str, Any]:
        """The forum route's conversation condition (owner decision 2026-12-14). The rate cited
        is the re-check's for this profile at the case's scored size condition."""
        ev = self.forum_conversation
        cell = None if ev is None else cell_for(ev, n_known, n_questioned)
        if facts is None:
            return elig.conversation_entry("ids_missing", 0, None, ev, None)
        status, n_shared = facts.status()
        k, q = facts.known, facts.questioned
        counts = ((k.n_messages, k.n_without), (q.n_messages, q.n_without))
        return elig.conversation_entry(
            status, n_shared, counts, ev, cell if status == "shared" else None
        )


def genre_check(
    declared: str | None,
    rcheck: Any,
    variant_of: str | None,
    sizes: tuple[int, int],
    confirmed: bool,
) -> dict[str, Any]:
    """Schema 1.5 GenreCheck. The automatic check challenges a declaration only where it is
    reliable: both sides have at least REGISTER_GATE_MIN_MESSAGES messages (the size the gate
    was fitted on), its top class is the same on both sides, and that class is neither the
    declared genre nor the register the declared variant belongs to."""
    k, q = str(rcheck.known_register), str(rcheck.questioned_register)
    challenged = (
        declared is not None
        and k == q
        and q not in (declared, variant_of)
        and min(sizes) >= REGISTER_GATE_MIN_MESSAGES
    )
    return {
        "declared": declared,
        "detected_known": k,
        "detected_questioned": q,
        "challenged": challenged,
        "confirmed": bool(challenged and confirmed),
    }


def _genre_entry(check: dict[str, Any], variant_of: str | None) -> dict[str, Any]:
    """The genre-declaration condition (schema 1.5): known, challenged or confirmed."""
    declared, detected = check["declared"], check["detected_questioned"]
    if declared is None:
        state, reason = "validated", "detected_automatically"
        detail = f"Not declared; detected automatically as '{detected}'."
    elif check["challenged"] and check["confirmed"]:
        state, reason = "validated", "confirmed_by_examiner"
        detail = (
            f"The automatic check suggests '{detected}' on both sides, not the declared "
            f"'{declared}'. The examiner confirmed '{declared}' for this comparison, and the "
            "confirmation is recorded with it."
        )
    elif check["challenged"]:
        state, reason = "unknown_case_conditions", "genre_challenged"
        detail = (
            f"The automatic check suggests '{detected}' on both sides, not the declared "
            f"'{declared}'. Until the examiner confirms the declaration the kind of writing is "
            "unknown, and no decision is given."
        )
    elif detected == declared:
        state, reason = "validated", "declared_agrees"
        detail = f"Declared '{declared}'; the automatic check agrees."
    elif detected == variant_of:
        state, reason = "validated", "declared_variant"
        detail = f"Declared '{declared}', a kind of '{detected}', which the automatic check finds."
    else:
        state, reason = "validated", "check_not_conclusive"
        detail = (
            f"Declared '{declared}'. The automatic check is not reliable here (the sides differ "
            "or a side is short), so it does not challenge the declaration."
        )
    withholds = elig.BOTH if reason == "genre_challenged" else ()
    return elig.entry("genre_declaration", state, reason, detail, withholds=withholds)


def _population_entry(route_src: dict[str, Any], population: str) -> dict[str, Any]:
    bounds = route_src.get("lr_bounds") or {}
    return elig.entry(
        "calibration_population",
        "validated",
        "population_applies",
        f"The likelihood ratio is calibrated on {population}, the population for this case's "
        "kind of writing.",
        source=(bounds.get("pooled") or {}).get("source_run"),
    )


def bundle_path_from_env() -> Path | None:
    p = os.environ.get(PROFILE_ENV)
    return Path(p) if p and Path(p).is_file() else None


def _genre_note(
    declared: str | None, detected: str, variant_of: str | None, check: dict[str, Any]
) -> str:
    """How the calibration population's kind of writing was chosen, for the report."""
    if check["challenged"]:
        then = (
            "The examiner confirmed the declared genre for this comparison (recorded with it); "
            "its calibration is used."
            if check["confirmed"]
            else "No likelihood ratio or decision is given until the examiner confirms the "
            "declaration."
        )
        return (
            f"GENRE CHECK DISAGREES: the examiner declared '{declared}', the automatic check "
            f"suggests '{detected}' on both sides. {then}"
        )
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
