# ruff: noqa: E501, RUF001, RUF002  (report wording; typographic quotes, minus and dash match the web)
"""Report wording and number formatting shared by every printed view of a comparison (T04).

The printable document (`document.py`) renders from these functions. The web views render from
`apps/web/lib/reportFormat.ts`, which mirrors this module line for line. `material_facts` lists
each piece of material information of a report as `(key, text)`. Both views mark the element
holding a fact with `data-fact="<key>"`, and the parity tests check that the printable HTML and
the web pages show exactly the texts `material_facts` gives for the synthetic fixtures under
`tests/fixtures/synthetic_only/report_parity/` (and that the TypeScript gives the same list).

Presentation only: nothing here computes, estimates or changes a number. A value missing from
the report is written as unavailable or not recorded.
"""

from __future__ import annotations

import math
from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import TYPE_CHECKING

from textstyle_core.quality.report import WARNING_TEXT

if TYPE_CHECKING:
    from textstyle_core.schemas import (
        CaseValidation,
        ComparisonReport,
        ConditionEligibility,
        ErrorRate,
        LrBounds,
        MismatchCell,
        ValidatedRate,
    )

    from .transport import Evidence, EvidenceFile, PooledAccount

Fact = tuple[str, str]

UNAVAILABLE = "unavailable"

DECISION_TITLE = {
    "SUPPORTS": "Evidence supports common authorship",
    "INCONSISTENT": "Evidence inconsistent with common authorship",
    "INCONCLUSIVE": "Inconclusive: no decision is made",
}

REASON_TEXT = {
    "insufficient_input": "One or both sides have too little usable writing.",
    "insufficient_known_text": "The known side has fewer messages than the calibration needs.",
    "insufficient_questioned_text": "The questioned side has fewer messages than the calibration needs.",
    "register_mismatch": "The two sides are different kinds of writing, so their styles can’t be compared fairly.",
    "possible_ai_assisted_text": "One side may be written or polished by AI, which can make different people look alike.",
    "no_calibration_population": "There is no calibration for this kind of writing.",
    "no_score": "The model couldn’t produce a score for these messages.",
    "evidence_between_thresholds": "The result falls between the thresholds set on validation data, so it is too close to call.",
    "no_validated_decision_policy": "This model profile has no validated decision rule (it is the placeholder model).",
    "not_validated_register": "This kind of writing has not been validated, so no decision is made. The likelihood ratio is shown with the range the validation data support.",
    "time_gap_not_validated": "The time between the two sides is not validated for an “inconsistent” result: at a gap like this one, validation either found the method wrongly separated the same person too often or had too little data to tell, so an “inconsistent” result is not given.",
    "language_not_validated": "The writing is not in English. The method has not been validated on other languages.",
    "time_gap_unknown": "The time between the two sides is not established (messages without dates). Over long gaps the method wrongly separated the same person in validation, so an “inconsistent” result is not given.",
    "message_counts_not_validated": "The number of messages in this case is not validated for the result the method reached, so no decision is made.",
    "genre_not_confirmed": "The automatic check reliably disagrees with the declared kind of writing. No likelihood ratio or decision is given until the declaration is confirmed.",
    "coverage_metadata_missing": "This model profile does not record which conditions were validated, so no decision is made. The likelihood ratio is shown.",
    "evidence_not_comparable": "The two sides are largely the same text, so comparing their style cannot test whether one person wrote both.",
    "same_conversation_not_validated": "The known and questioned writing come from the same conversation. Different writers in one conversation were not validated for a “supports” result on this route, so no decision in that direction is given. The likelihood ratio is shown.",
    "conversation_separation_unknown": "Whether the known and questioned writing come from separate conversations could not be checked. Different writers in one conversation were not validated for a “supports” result on this route, so no decision in that direction is given. The likelihood ratio is shown.",
}

SEMANTICS_LABEL = {
    "uncalibrated_similarity": "uncalibrated similarity (not a probability)",
    "uncalibrated_distance": "uncalibrated distance (not a probability)",
    "calibrated_probability": "calibrated probability",
}

# ENFSI Guideline for Evaluative Reporting in Forensic Science (2015), guidance note 4; the same
# bands as apps/web/lib/semantics.ts (docs/notes/I1.md).
VERBAL_SCALE_SOURCE = "ENFSI Guideline for Evaluative Reporting in Forensic Science (2015)"
STRENGTH_BANDS = (
    "weak",
    "moderate",
    "moderately strong",
    "strong",
    "very strong",
    "extremely strong",
)
BAND_EDGES = (math.log10(2), 1.0, 2.0, 3.0, 4.0, 6.0)

CONDITION_LABEL = {
    "language": "Language",
    "writing_register": "Kind of writing",
    "genre_declaration": "Declared kind of writing",
    "calibration_population": "Calibration population",
    "message_counts": "Message counts",
    "time_gap": "Time between the sides",
    "evidence_quality": "Evidence",
    "conversation": "Conversation",
}
STATE_LABEL = {
    "validated": "Validated",
    "outside_validated_scope": "Outside validated scope",
    "insufficient_validation_data": "Insufficient validation data",
    "unknown_case_conditions": "Unknown case conditions",
}
WITHHELD_LABEL = {
    "SUPPORTS": "SUPPORTS",
    "INCONSISTENT": "INCONSISTENT",
    "LIKELIHOOD_RATIO": "the likelihood ratio",
}
CELL_AXIS = {
    "register": "kind of writing",
    "time_gap": "time gap",
    "short_questioned": "short questioned sample",
    "language": "language",
}
CELL_SHORTFALL = {
    "too_few_validation_authors": "too few validation authors",
    "error_rate_above_ceiling": "an error rate above the 10% ceiling",
    "support_threshold_above_lr_bound": "its SUPPORTS threshold is above what the data support",
}
BASIS_TEXT = {
    "account_names": "similar account names",
    "case_documents": "case documents",
    "examiner_knowledge": "examiner’s own knowledge",
    "other": "other",
}
REVIEW_VIA = {
    "workspace_review": "reviewed by the examiner before comparing",
    "spec_confirmation": "reviewed by the examiner as part of the confirmed specification",
}
OUTCOME_ROWS = (("same_author", "Same writer"), ("different_author", "Different writers"))
OUTCOME_COLS = ("supports", "inconclusive", "inconsistent", "misleading_lr")

LABEL_TABLES: dict[str, dict[str, str]] = {
    "decision": DECISION_TITLE,
    "reason": REASON_TEXT,
    "semantics": SEMANTICS_LABEL,
    "condition": CONDITION_LABEL,
    "state": STATE_LABEL,
    "withheld": WITHHELD_LABEL,
    "cell_axis": CELL_AXIS,
    "cell_shortfall": CELL_SHORTFALL,
    "basis": BASIS_TEXT,
    "review_via": REVIEW_VIA,
    "warning": WARNING_TEXT,
}
"""Every wording table, compared with the TypeScript tables by the parity tests."""


# --- numbers -----------------------------------------------------------------------------------


def fixed(v: float, digits: int) -> str:
    """`v` to `digits` decimals, ties away from zero on the exact binary value (= JS toFixed).
    The precision is widened to fit every integer digit, so a large value cannot overflow."""
    d = Decimal(v)
    with localcontext() as ctx:
        ctx.prec = max(ctx.prec, d.adjusted() + digits + 2)
        return f"{d.quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP):f}"


def grouped(n: int) -> str:
    return f"{n:,}"


def num(v: int | None) -> str:
    return UNAVAILABLE if v is None else grouped(v)


def signed(v: float) -> str:
    """Two decimals with a true minus sign and no plus sign, e.g. "−1.47" and "1.14"."""
    return f"{'−' if v < 0 else ''}{fixed(abs(v), 2)}"


SCIENTIFIC_FROM = 15
"""From a ratio of 10^15 on, the ratio is written as "m × 10^e" (computed from the log, so it
never overflows); a float carries no more exact integer digits than that anyway."""


def times(log10_lr: float) -> str:
    a = abs(log10_lr)
    if a >= SCIENTIFIC_FROM:
        e = math.floor(a)
        m = fixed(10 ** (a - e), 1)
        if m == "10.0":
            e, m = e + 1, "1.0"
        return f"{m} × 10^{grouped(e)}"
    ratio = 10**a
    return grouped(int(fixed(ratio, 0))) if ratio >= 100 else fixed(ratio, 1)


def rate(r: ValidatedRate) -> str:
    if r.value is None:
        return UNAVAILABLE
    ci = (
        "no interval"
        if r.ci_lower is None or r.ci_upper is None
        else f"95% CI {fixed(100 * r.ci_lower, 0)}–{fixed(100 * r.ci_upper, 0)}%"
    )
    return f"{fixed(100 * r.value, 0)}% ({grouped(r.numerator)} of {grouped(r.denominator)}; {ci})"


def error_rate(e: ErrorRate | None) -> str:
    if e is None:
        return "not measured"
    return f"{rate(e.rate)}, {grouped(e.n_authors)} distinct authors"


# --- likelihood ratio --------------------------------------------------------------------------


def strength_of(log10_lr: float) -> str:
    a = abs(log10_lr)
    band = "no"
    for edge, label in zip(BAND_EDGES, STRENGTH_BANDS, strict=True):
        if a >= edge:
            band = label
    return band


def verbal_strength(log10_lr: float, bounds: LrBounds | None) -> tuple[str, bool]:
    """The ENFSI label; beyond the validated range (ELUB) it is taken at the bound, never at the
    extrapolated value. The value itself is never changed."""
    if bounds is not None and (log10_lr > bounds.upper or log10_lr < bounds.lower):
        return strength_of(bounds.upper if log10_lr > bounds.upper else bounds.lower), True
    return strength_of(log10_lr), False


def lr_sentence(log10_lr: float) -> str:
    t = times(log10_lr)
    if log10_lr >= 0:
        return f"The writing is about {t} times more likely if the same person wrote both sides than if someone else from the reference population wrote the questioned side."
    return f"The writing is about {t} times more likely if different people wrote the two sides than if the same person wrote both."


def enfsi_sentence(label: str, same_writer: bool, population: str) -> str:
    if label == "no":
        return "The findings do not support one proposition over the other."
    same = "the same person wrote both sides"
    diff = f"a different person from {population} wrote the questioned side"
    first, second = (same, diff) if same_writer else (diff, same)
    return f"The findings provide {label} support for the proposition that {first}, rather than that {second}."


def scale_text() -> str:
    return f"Verbal scale: {VERBAL_SCALE_SOURCE}. Bands: {', '.join(STRENGTH_BANDS)}; below a ratio of 2, no support."


def bound_position(log10_lr: float, bounds: LrBounds) -> str:
    label, at_bound = verbal_strength(log10_lr, bounds)
    if at_bound:
        return f"This value is outside that range, so the strength is stated at the bound ({label} support); the value beyond it rests on extrapolation."
    return "This value is inside it."


def bound_basis(b: LrBounds) -> str:
    where = (
        f"{b.condition_known_messages} known and {b.condition_questioned_messages} questioned messages"
        if b.condition_known_messages is not None and b.condition_questioned_messages is not None
        else "the sizes this calibration serves"
    )
    return (
        f"ELUB method, {grouped(b.n_same_pairs + b.n_diff_pairs)} calibration pairs "
        f"({grouped(b.n_same_pairs)} same-author, {grouped(b.n_diff_pairs)} different-author) "
        f"from {grouped(b.n_authors)} distinct authors, {where}; source {b.source_run}."
    )


# --- sections ----------------------------------------------------------------------------------


def population(r: ComparisonReport) -> str:
    return r.calibration_population or "not named (no calibrated result)"


def propositions(r: ComparisonReport) -> list[Fact]:
    h2 = (
        f"H2: the questioned writing (B) was written by a different person from the reference population: {r.calibration_population}."
        if r.calibration_population
        else "H2: the questioned writing (B) was written by a different person; no reference population is named (no calibrated result)."
    )
    return [
        (
            "propositions.h1",
            "H1: the known writing (A) and the questioned writing (B) were written by the same person.",
        ),
        ("propositions.h2", h2),
    ]


def decision_facts(r: ComparisonReport) -> list[Fact]:
    out: list[Fact] = [("decision", DECISION_TITLE[r.decision])]
    if r.abstention_reason:
        out.append(("reason", REASON_TEXT.get(r.abstention_reason, r.abstention_reason)))
    return out


def lr_facts(r: ComparisonReport) -> list[Fact]:
    lr = r.log10_likelihood_ratio
    if lr is None:
        withheld = next(
            (
                c.detail
                for c in (r.eligibility.conditions if r.eligibility else [])
                if "LIKELIHOOD_RATIO" in c.withholds
            ),
            "No calibrated likelihood ratio was produced for this comparison.",
        )
        return [("lr", "Likelihood ratio: unavailable."), ("lr.withheld", withheld)]
    label, _ = verbal_strength(lr, r.log10_lr_bounds)
    out: list[Fact] = [
        ("lr", f"log10 likelihood ratio {signed(lr)}"),
        ("lr.sentence", lr_sentence(lr)),
        ("lr.verbal", enfsi_sentence(label, lr >= 0, population(r))),
    ]
    b = r.log10_lr_bounds
    if b is None:
        out.append(("lr.bounds", "unavailable for this report"))
    else:
        out += [
            ("lr.bounds", f"log10 LR {signed(b.lower)} to {signed(b.upper)}"),
            ("lr.bounds.position", bound_position(lr, b)),
            ("lr.bounds.basis", bound_basis(b)),
        ]
    out.append(("lr.scale", scale_text()))
    return out


def score_facts(r: ComparisonReport) -> list[Fact]:
    cal = (
        UNAVAILABLE
        if r.calibrated_score is None
        else f"{fixed(r.calibrated_score, 3)} (calibrated on {population(r)})"
    )
    out: list[Fact] = [("population", population(r)), ("calibrated_score", cal)]
    for i, c in enumerate(r.components):
        raw = UNAVAILABLE if c.raw_score is None else fixed(c.raw_score, 3)
        out.append(
            (
                f"component.{i}",
                f"{c.name} ({c.version}): raw {raw}, {SEMANTICS_LABEL[c.score_semantics]}",
            )
        )
    return out


def condition_facts(i: int, c: ConditionEligibility) -> list[Fact]:
    k = f"elig.{i}"
    out: list[Fact] = [
        (
            f"{k}.state",
            f"{CONDITION_LABEL.get(c.condition, c.condition)}: {STATE_LABEL.get(c.state, c.state)}",
        ),
        (f"{k}.detail", c.detail),
    ]
    if c.withholds:
        out.append(
            (f"{k}.withheld", f"Not given: {', '.join(WITHHELD_LABEL[w] for w in c.withholds)}.")
        )
    if c.false_supports or c.false_inconsistent:
        out.append(
            (
                f"{k}.rates",
                f"False SUPPORTS (different writers): {error_rate(c.false_supports)}. "
                f"False INCONSISTENT (same writer): {error_rate(c.false_inconsistent)}.",
            )
        )
    out.append((f"{k}.source", f"Source: {c.source or 'none recorded'}"))
    return out


def eligibility_facts(r: ComparisonReport) -> list[Fact]:
    el = r.eligibility
    if el is None:
        return [
            (
                "eligibility",
                f"Not recorded: this report (format {r.schema_version}) predates the per-condition eligibility record, so which conditions of this case were validated is unknown.",
            )
        ]
    out: list[Fact] = []
    if not el.coverage_metadata:
        out.append(
            (
                "eligibility.coverage",
                "Coverage unknown. The model profile was built before validation coverage by condition was recorded.",
            )
        )
    if not el.conditions:
        out.append(
            (
                "eligibility",
                "No condition was assessed: the input did not pass the quality gate.",
            )
        )
    for i, c in enumerate(el.conditions):
        out += condition_facts(i, c)
    g = el.genre_check
    if g is not None:
        out.append(
            (
                "genre_check",
                f"Declared: {g.declared or 'not declared'}. Automatic check: {g.detected_known} (known), "
                f"{g.detected_questioned} (questioned). Challenged: {'yes' if g.challenged else 'no'}. "
                f"Confirmed by the examiner: {'yes' if g.confirmed else 'no'}.",
            )
        )
    return out


def validation_facts(cv: CaseValidation | None) -> list[Fact]:
    if cv is None:
        return [
            (
                "validation",
                "Unavailable: no validation results match this comparison’s conditions.",
            )
        ]
    out: list[Fact] = [
        (
            "validation.condition",
            f"{cv.writing_register.replace('_', ' ')} validation pairs with {cv.condition_known_messages} known and "
            f"{cv.condition_questioned_messages} questioned messages (this case: {cv.case_known_messages} and "
            f"{cv.case_questioned_messages}). Calibrated on {cv.calibration_population}. Run {cv.validated_run}.",
        )
    ]
    for side, _ in OUTCOME_ROWS:
        o = getattr(cv, side)
        out += [
            (f"validation.{side}.n_authors", grouped(o.n_authors)),
            (f"validation.{side}.n_pairs", grouped(o.n_pairs)),
        ]
        out += [(f"validation.{side}.{col}", rate(getattr(o, col))) for col in OUTCOME_COLS]
    cllr = UNAVAILABLE if cv.cllr is None else f"{fixed(cv.cllr, 2)} bits"
    split = (
        f": {fixed(cv.cllr_min, 2)} from discrimination (Cllr_min), {fixed(cv.cllr_cal, 2)} from calibration (Cllr_cal)."
        if cv.cllr_min is not None and cv.cllr_cal is not None
        else "."
    )
    out.append(("validation.cllr", f"Cllr {cllr} (0 is perfect, 1 tells you nothing){split}"))
    if cv.note:
        out.append(("validation.note", cv.note))
    return out


def schema_before(version: str, than: tuple[int, int]) -> bool:
    """True for a report format older than `than`; an unreadable version counts as older."""
    try:
        major, minor = (int(x) for x in version.split(".")[:2])
    except ValueError:
        return True
    return (major, minor) < than


def cell_title(c: MismatchCell) -> str:
    axis = CELL_AXIS.get(c.axis, c.axis)
    what = (
        f"{axis} ({c.writing_register.replace('_', ' ')})"
        if c.axis == "register"
        else f"{axis}: {c.cell}"
    )
    if c.status == "validated":
        return f"Validated for this condition: {what}"
    why = (
        "no data"
        if c.status == "no_data"
        else "; ".join(CELL_SHORTFALL.get(x, x.replace("_", " ")) for x in c.reasons)
    )
    return f"Not validated for this condition: {what} ({why})"


def cell_facts(r: ComparisonReport) -> list[Fact]:
    cells = r.mismatch_conditions
    if cells is None:
        if not schema_before(r.schema_version, (1, 4)):
            return []  # schema 1.4+: no validation cell applies beyond the size condition
        return [
            (
                "cells",
                f"Not recorded: this report (format {r.schema_version}) predates the per-condition validation cells.",
            )
        ]
    out: list[Fact] = []
    for i, c in enumerate(cells):
        k = f"cell.{i}"
        out.append((f"{k}.title", cell_title(c)))
        if c.status == "no_data":
            out.append((f"{k}.data", "No validation pairs exist for this condition."))
            out.append((f"{k}.source", f"Source: {c.source_analysis}"))
            continue
        for side, _ in OUTCOME_ROWS:
            o = c.same_author if side == "same_author" else c.different_author
            if o is None:
                out.append((f"{k}.{side}", "no data"))
                continue
            out.append((f"{k}.{side}.n_authors", grouped(o.n_authors)))
            out += [
                (f"{k}.{side}.{col}", rate(getattr(o, col)))
                for col in ("supports", "inconclusive", "inconsistent")
            ]
        out.append((f"{k}.source", f"Source: {c.source_analysis}"))
    return out


def pooled_text(p: PooledAccount) -> str:
    dups = p.n_duplicates_removed
    removed = (
        f"; {grouped(dups)} repeated message{'' if dups == 1 else 's'} removed" if dups else ""
    )
    where = f" in {p.file_id}" if p.file_id else ""
    basis = BASIS_TEXT[p.link_basis] if p.link_basis else "not recorded"
    return (
        f"{p.speaker}{where}: {grouped(p.n_messages_used)} messages, "
        f"file SHA-256 {p.sha256}, link basis: {basis}{removed}"
    )


def _side_facts(side: str, f: EvidenceFile) -> list[Fact]:
    out: list[Fact] = [
        (f"evidence.{side}.account", f.speaker),
        (f"evidence.{side}.sha256", f.sha256),
        (f"evidence.{side}.messages", grouped(f.n_messages_used)),
    ]
    out += [(f"evidence.{side}.pooled.{j}", pooled_text(p)) for j, p in enumerate(f.pooled_with)]
    return out


def checks_facts(ev: Evidence) -> list[Fact]:
    q, rv = ev.evidence_quality, ev.evidence_review
    if q is None:
        return [("checks", "Evidence checks: not recorded for this comparison.")]
    status = (
        "no issues found"
        if not q.issues
        else "not reviewed by the examiner"
        if rv is None
        else REVIEW_VIA[rv.via]
    )
    out: list[Fact] = [
        ("checks", f"Evidence checks ({q.checks_version}, SHA-256 {q.checks_sha256}): {status}.")
    ]
    reviewed = set(rv.reviewed) if rv is not None else set()
    for i, issue in enumerate(q.issues):
        state = (
            "reviewed"
            if issue.code in reviewed
            else "for information"
            if issue.severity == "info"
            else "needs review, not reviewed"
        )
        out.append((f"checks.{i}", f"{issue.message} {issue.effect_text} ({issue.code}; {state})"))
    out.append(("checks.limits", q.limits))
    return out


def evidence_facts(ev: Evidence | None) -> list[Fact]:
    if ev is None:
        return [("evidence", "Evidence identification unavailable for this report.")]
    out = _side_facts("known", ev.file_a) + _side_facts("questioned", ev.file_b)
    declared = (
        f"declared by the examiner as {ev.declared_register}"
        if ev.declared_register
        else "not declared (detected automatically)"
    )
    out.append(("evidence.genre", f"Kind of writing: {declared}."))
    if ev.genre_confirmed:
        out.append(
            (
                "evidence.genre_confirmed",
                f"The examiner confirmed the declared kind of writing ({ev.genre_confirmed}) for this comparison.",
            )
        )
    spec = (
        f"{ev.spec_id} (SHA-256 {ev.spec_sha256 or UNAVAILABLE}), confirmed by the examiner"
        if ev.spec_id
        else "none recorded: a direct comparison of uploaded files, or a comparison from before specifications were recorded"
    )
    out.append(("spec", f"Comparison specification: {spec}."))
    if ev.screening_id:
        out.append(("spec.screening", f"Pair picked from exploratory screen {ev.screening_id}."))
    return out + checks_facts(ev)


def size_facts(r: ComparisonReport) -> list[Fact]:
    out: list[Fact] = []
    for side, label, q in (
        ("known", "Known side", r.quality_a),
        ("questioned", "Questioned side", r.quality_b),
    ):
        out += [
            (f"sizes.{side}.usable", grouped(q.eligible_messages)),
            (f"sizes.{side}.words", grouped(q.total_tokens)),
            (f"sizes.{side}.windows", grouped(q.n_windows)),
        ]
        out += [
            (f"warning.{side}.{i}", f"{label}: {WARNING_TEXT.get(w, w)}")
            for i, w in enumerate(q.warnings)
        ]
    return out


def version_facts(r: ComparisonReport) -> list[Fact]:
    out: list[Fact] = [(f"version.{k}", v) for k, v in sorted(r.model_versions.items())]
    return [*out, ("schema_version", r.schema_version)]


def limitation_facts(r: ComparisonReport) -> list[Fact]:
    return [(f"limitation.{i}", x) for i, x in enumerate(r.limitations)]


def material_facts(r: ComparisonReport, ev: Evidence | None) -> list[Fact]:
    """Every piece of material information in the report, as the views must show it."""
    return [
        *propositions(r),
        *decision_facts(r),
        *lr_facts(r),
        *score_facts(r),
        *eligibility_facts(r),
        *validation_facts(r.case_validation),
        *cell_facts(r),
        *evidence_facts(ev),
        *size_facts(r),
        *version_facts(r),
        *limitation_facts(r),
    ]
