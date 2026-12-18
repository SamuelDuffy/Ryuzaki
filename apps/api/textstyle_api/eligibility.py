"""Validation eligibility per case condition (schema 1.5, T03).

For each condition that applies to a case (language, kind of writing, the declared genre, the
calibration population, message counts, time gap), one of four states:
- validated: validation covered this condition;
- outside_validated_scope: validation measured it and an error rate is above the ceiling;
- insufficient_validation_data: too few validation authors, no pairs, or no coverage recorded;
- unknown_case_conditions: the case does not show which condition it is in.

Each state names its reason and study source, and carries the measured false-SUPPORTS
(different-author pairs answered SUPPORTS) and false-INCONSISTENT (same-author pairs answered
INCONSISTENT) rates with their counts, authors and intervals where they were measured. Rates
are copied from the profile's validation tables (R7 cells, case-validation tables); nothing is
recomputed or estimated here. A condition that is not validated `withholds` the categorical
decision(s) it governs, and a calibration population that may not apply withholds the LR.

The per-error-type check is R7's predeclared cell rule (docs/notes/R7.md, matrix.json
`decision_rule`): at least 30 distinct authors in the class and an upper 95% CI of at most 10%.
Bundles built after T03 carry their own copy in `conditions["decision_rule"]`.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from textstyle_core.schemas import Message

R7_RULE = {
    "min_distinct_authors_per_class": 30,
    "false_supports_upper_ci_max": 0.1,
    "false_inconsistent_upper_ci_max": 0.1,
}
"""R7's predeclared rule, for I1 bundles that predate `conditions["decision_rule"]`."""

BOTH = ("SUPPORTS", "INCONSISTENT")

# The abstention reason a withholding condition gives (schema NotValidatedReason).
_ABSTAIN = {
    "language": "language_not_validated",
    "writing_register": "not_validated_register",
    "genre_declaration": "genre_not_confirmed",
    "calibration_population": "genre_not_confirmed",
    "message_counts": "message_counts_not_validated",
    "time_gap": "time_gap_not_validated",
    "evidence_quality": "evidence_not_comparable",
    "conversation": "same_conversation_not_validated",
}


def entry(
    condition: str,
    state: str,
    reason: str,
    detail: str,
    *,
    source: str | None = None,
    false_supports: dict[str, Any] | None = None,
    false_inconsistent: dict[str, Any] | None = None,
    withholds: Sequence[str] = (),
) -> dict[str, Any]:
    """A schema-1.5 ConditionEligibility dict."""
    return {
        "condition": condition,
        "state": state,
        "reason": reason,
        "detail": detail,
        "source": source,
        "false_supports": false_supports,
        "false_inconsistent": false_inconsistent,
        "withholds": list(withholds),
    }


def _er(side: dict[str, Any] | None, key: str) -> dict[str, Any] | None:
    """One error type of a validation class, as an ErrorRate dict (None if not measured)."""
    if not side or key not in side:
        return None
    return {"rate": dict(side[key]), "n_authors": int(side["n_authors"])}


def _verdict(er: dict[str, Any] | None, rule: dict[str, Any], ceiling_key: str) -> str:
    """ "ok", "too_few" (fewer authors than the rule, or no interval) or "above" the ceiling."""
    if er is None or er["n_authors"] < rule["min_distinct_authors_per_class"]:
        return "too_few"
    hi = er["rate"].get("ci_upper")
    if hi is None or er["rate"].get("value") is None:
        return "too_few"
    return "above" if hi > rule[ceiling_key] else "ok"


def rates(cell: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """(false SUPPORTS, false INCONSISTENT) of a validation cell or case-validation table."""
    return _er(cell.get("different_author"), "supports"), _er(
        cell.get("same_author"), "inconsistent"
    )


def bad_types(cell: dict[str, Any], rule: dict[str, Any], governs: Sequence[str]) -> dict[str, str]:
    """The governed decisions this cell does not support, with why ("too_few" / "above")."""
    if cell.get("status") == "no_data":
        return dict.fromkeys(governs, "too_few")
    fs, fi = rates(cell)
    v = {
        "SUPPORTS": _verdict(fs, rule, "false_supports_upper_ci_max"),
        "INCONSISTENT": _verdict(fi, rule, "false_inconsistent_upper_ci_max"),
    }
    return {d: v[d] for d in governs if v[d] != "ok"}


def _state_of(bad: dict[str, str]) -> tuple[str, str]:
    if not bad:
        return "validated", "validated"
    if "too_few" in bad.values():
        return "insufficient_validation_data", "too_few_validation_authors"
    return "outside_validated_scope", "error_rate_above_ceiling"


def cell_entry(
    condition: str, cell: dict[str, Any], rule: dict[str, Any], governs: Sequence[str], what: str
) -> dict[str, Any]:
    """An R7 cell as a ConditionEligibility for the decisions this condition governs."""
    bad = bad_types(cell, rule, governs)
    state, reason = _state_of(bad)
    if cell.get("status") == "no_data":
        reason = "no_validation_pairs"
    fs, fi = (None, None) if cell.get("status") == "no_data" else rates(cell)
    if not bad:
        detail = f"Validated for {what}."
    elif reason == "no_validation_pairs":
        detail = f"No validation pairs exist for {what}."
    elif reason == "too_few_validation_authors":
        detail = (
            f"Too few validation authors for {what} (the rule needs "
            f"{rule['min_distinct_authors_per_class']} per class)."
        )
    else:
        detail = (
            f"Measured for {what}, and an error rate's upper 95% bound is above the "
            f"{100 * rule['false_supports_upper_ci_max']:.0f}% ceiling."
        )
    return entry(
        condition,
        state,
        reason,
        detail + _withheld_words(list(bad)),
        source=cell.get("source_analysis"),
        false_supports=fs,
        false_inconsistent=fi,
        withholds=[d for d in governs if d in bad],
    )


def _withheld_words(ds: list[str]) -> str:
    if not ds:
        return ""
    words = " or ".join(d for d in BOTH if d in ds)
    return f" A {words} result is not given."


# --- time gap --------------------------------------------------------------------------------


def dated(ms: Sequence[Message]) -> int:
    return sum(m.timestamp_utc is not None for m in ms)


def time_gap_entry(
    days: float | None,
    known: Sequence[Message],
    questioned: Sequence[Message],
    gap_cells: list[dict[str, Any]] | None,
    rule: dict[str, Any],
) -> dict[str, Any]:
    """The time-gap condition. It governs INCONSISTENT only: R7 found long gaps produce false
    eliminations while false SUPPORTS stayed at or below about 5% (docs/notes/R7.md).

    With undated messages on a side, the gap measured from the dated ones is an UPPER bound on
    the true gap (more messages can only widen the spans), so every gap bin from zero up to the
    measured one must be validated before an INCONSISTENT can stand."""
    nk, nq, dk, dq = len(known), len(questioned), dated(known), dated(questioned)
    coverage = f"{dk} of {nk} known and {dq} of {nq} questioned messages carry a time."
    if days is None:
        return entry(
            "time_gap",
            "unknown_case_conditions",
            "dates_missing",
            f"The time between the two sides is unknown: {coverage} Long gaps made the same "
            "person look like a stranger in validation, so an INCONSISTENT result is not given.",
            withholds=["INCONSISTENT"],
        )
    months = days / 30.44
    if not gap_cells:
        return entry(
            "time_gap",
            "insufficient_validation_data",
            "coverage_metadata_missing",
            f"The sides are about {months:.0f} months apart ({coverage}) This model profile "
            "records no validation by time gap.",
            withholds=["INCONSISTENT"],
        )
    idx = next(i for i, b in enumerate(gap_cells) if b["max_days"] is None or days < b["max_days"])
    partial = dk < nk or dq < nq
    span = gap_cells[: idx + 1] if partial else [gap_cells[idx]]
    measured = gap_cells[idx]["cell"]
    e = cell_entry("time_gap", measured, rule, ("INCONSISTENT",), f"a gap of {measured['cell']}")
    if partial:
        bad = any(bad_types(b["cell"], rule, ("INCONSISTENT",)) for b in span)
        state, reason = (
            ("validated", "dates_partial")
            if not bad
            else ("unknown_case_conditions", "dates_partial")
        )
        e |= {
            "state": state,
            "reason": reason,
            "withholds": ["INCONSISTENT"] if bad else [],
            "detail": (
                f"Some messages carry no time ({coverage}) The dated ones are at most "
                f"{months:.0f} months apart, so the true gap is somewhere up to that. "
                + (
                    "Not every gap in that range is validated for eliminations, so an "
                    "INCONSISTENT result is not given."
                    if bad
                    else "Every gap in that range is validated for eliminations."
                )
            ),
        }
        return e
    e["detail"] = f"The sides are about {months:.0f} months apart ({coverage}) " + e["detail"]
    return e


# --- applying the states ---------------------------------------------------------------------


def abstention_code(c: dict[str, Any]) -> str:
    if c["reason"] == "coverage_metadata_missing" and c["condition"] == "writing_register":
        return "coverage_metadata_missing"
    if c["condition"] == "time_gap" and c["reason"] in ("dates_missing", "dates_partial"):
        return "time_gap_unknown"
    if c["condition"] == "conversation" and c["state"] == "unknown_case_conditions":
        return "conversation_separation_unknown"
    return _ABSTAIN[c["condition"]]


# --- conversation separation (forum route; owner decision 2026-12-14) ------------------------


def conversation_entry(
    status: str,
    n_shared: int,
    counts: tuple[tuple[int, int], tuple[int, int]] | None,
    evidence: dict[str, Any] | None,
    cell: dict[str, Any] | None,
) -> dict[str, Any]:
    """Whether the known and questioned writing come from the same conversation (forum route
    only). Same conversation is NOT validated for SUPPORTS: the forum re-check measured it and
    its false-SUPPORTS upper bound fails the predeclared rule. A shared conversation is outside
    validated scope, and a case that cannot show separation is unknown; both withhold SUPPORTS
    only (the LR and INCONSISTENT stay). The measured rate is copied from the re-check artifact
    (`evidence`, `cell`: conversations.forum_evidence / cell_for); None where not measured.

    `status`: conversations.ConversationFacts.status(); `counts`: ((known messages, without an
    id), (questioned messages, without an id)), None when the caller supplied no conversation
    metadata at all."""
    source = None if evidence is None else evidence["source"]
    if evidence is None:
        measured = (
            "The forum re-check did not measure this model profile; it found this condition "
            "outside validated scope for the forum routes it did measure."
        )
    else:
        n_fail = sum(not c["passes"] for c in evidence["cells"])
        measured = (
            "In the forum re-check of this profile, different writers whose messages come from "
            "one conversation were answered SUPPORTS too often: the upper 95% bound of that "
            f"rate is above {100 * evidence['max_upper_ci']:.0f}% in {n_fail} of "
            f"{len(evidence['cells'])} size conditions."
        )
        if cell is not None:
            measured += (
                f" The rate shown is for {cell['known']} known and {cell['questioned']} "
                "questioned messages."
            )
    rate = (
        None
        if cell is None
        else {"rate": dict(cell["false_supports"]), "n_authors": int(cell["n_authors"])}
    )
    tail = " A SUPPORTS result is not given; the likelihood ratio is shown."
    if status == "shared":
        return entry(
            "conversation",
            "outside_validated_scope",
            "same_conversation",
            f"The known and questioned writing share {n_shared} conversation"
            f"{'' if n_shared == 1 else 's'} in the same exhibit. {measured}{tail}",
            source=source,
            false_supports=rate,
            withholds=["SUPPORTS"],
        )
    if status == "ids_missing":
        if counts is None:
            why = "no conversation metadata was supplied for this comparison"
        else:
            (nk, wk), (nq, wq) = counts
            why = (
                f"{wk} of {nk} known and {wq} of {nq} questioned messages carry no conversation id"
            )
        return entry(
            "conversation",
            "unknown_case_conditions",
            "conversation_ids_missing",
            f"Conversation separation could not be checked: {why}, so the two sides may come "
            f"from the same conversation. {measured}{tail}",
            source=source,
            withholds=["SUPPORTS"],
        )
    if status == "ids_repeat_across_exhibits":
        return entry(
            "conversation",
            "unknown_case_conditions",
            "conversation_ids_repeat_across_exhibits",
            "Conversation separation could not be checked: the sides come from different "
            "exhibits that use the same conversation id. Ids are not matched across exhibits, "
            f"so whether this is one conversation is not established. {measured}{tail}",
            source=source,
            withholds=["SUPPORTS"],
        )
    return entry(
        "conversation",
        "validated",
        "separate_conversations",
        "Every message carries a conversation id, and the known and questioned writing share "
        "no conversation.",
        source=source,
    )


def withhold(
    decision: str, reason: str | None, conditions: list[dict[str, Any]]
) -> tuple[str, str | None, dict[str, Any] | None]:
    """The decision the conditions allow, its reason, and the condition that withheld it.
    A between-thresholds abstention takes the reason of a condition that withholds both
    decisions (as `not_validated_register` did in 1.4); too-little-text reasons are kept."""
    for c in conditions:
        w = c["withholds"]
        if decision in w:
            return "INCONCLUSIVE", abstention_code(c), c
        between = decision == "INCONCLUSIVE" and reason == "evidence_between_thresholds"
        if between and all(d in w for d in BOTH):
            return "INCONCLUSIVE", abstention_code(c), None
    return decision, reason, None


def register_entry(cell: dict[str, Any], register: str) -> dict[str, Any]:
    """The kind-of-writing condition from the route's R7 register cell. A register that is not
    validated withholds both decisions (I1); its LR is still shown with its bound."""
    fs, fi = (None, None) if cell["status"] == "no_data" else rates(cell)
    what = register.replace("_", " ")
    if cell["status"] == "validated":
        return entry(
            "writing_register",
            "validated",
            "validated",
            f"Validated for {what} writing.",
            source=cell["source_analysis"],
            false_supports=fs,
            false_inconsistent=fi,
        )
    reasons = cell.get("reasons") or []
    if cell["status"] == "no_data":
        state, reason = "insufficient_validation_data", "no_validation_pairs"
    elif "too_few_validation_authors" in reasons:
        state, reason = "insufficient_validation_data", "too_few_validation_authors"
    else:
        state, reason = "outside_validated_scope", reasons[0]
    return entry(
        "writing_register",
        state,
        reason,
        f"{what.capitalize()} writing is not validated for decisions with the data available."
        + _withheld_words(list(BOTH)),
        source=cell["source_analysis"],
        false_supports=fs,
        false_inconsistent=fi,
        withholds=BOTH,
    )


# --- evidence-quality checks (T07) -----------------------------------------------------------

_SIDE = {"known": "the known side", "questioned": "the questioned side", "both": "both sides"}


def _where(issue: dict[str, Any]) -> str:
    return _SIDE.get(issue["side"], "across the two sides")


def apply_evidence(
    report: dict[str, Any], issues: list[dict[str, Any]], reviewed: set[str] | None
) -> dict[str, Any]:
    """Fold the T07 evidence checks of exactly the scored sides into a report dict (schema
    1.5). Conservative, and no rates: the checks are review prompts, not validated measurements.

    - not_comparable: an evidence_quality condition outside validated scope (validation pairs
      never share their messages) that withholds both decisions and the LR.
    - conditions_unknown: a time gap the scored subsample showed as fully dated becomes unknown
      when the whole evidence is not (dates_missing / dates_partial). A gap already bounded from
      partial dates keeps its state.
    - outside_scope_possible: the message-count condition is the validated range; if it is not
      validated it already withholds. Word balance itself was not validated: a caveat.
    - may_inflate_similarity / distorts_sample not reviewed by the examiner: a caveat.
    Reports without eligibility (the mock profile, older reports) get the caveats only."""
    el = report.get("eligibility")
    conds: list[dict[str, Any]] = el["conditions"] if el else []
    notes: list[str] = []
    by_effect: dict[str, list[dict[str, Any]]] = {}
    for i in issues:
        by_effect.setdefault(i["effect"], []).append(i)
    if el and by_effect.get("not_comparable"):
        codes = ", ".join(sorted({i["code"] for i in by_effect["not_comparable"]}))
        conds.append(
            entry(
                "evidence_quality",
                "outside_validated_scope",
                by_effect["not_comparable"][0]["code"],
                f"The evidence checks found the two sides largely the same text ({codes}). "
                "Validation pairs never share their messages, so a style comparison of this "
                "pair is outside what was validated: no likelihood ratio or decision is given.",
                withholds=[*BOTH, "LIKELIHOOD_RATIO"],
            )
        )
    gap = next((c for c in conds if c["condition"] == "time_gap"), None)
    unknown = by_effect.get("conditions_unknown") or []
    if gap is not None and unknown and gap["state"] == "validated" and gap["reason"] == "validated":
        code = (
            "dates_missing"
            if any(i["code"] == "dates_missing" for i in unknown)
            else ("dates_partial")
        )
        gap |= {
            "state": "unknown_case_conditions",
            "reason": code,
            "withholds": ["INCONSISTENT"],
            "detail": f"The scored messages are dated, but the evidence checks found messages "
            f"without a date on {_where(unknown[0])} ({code}), so the time between the sides "
            "is not established. An INCONSISTENT result is not given.",
        }
    for i in by_effect.get("outside_scope_possible") or []:
        counts = next((c for c in conds if c["condition"] == "message_counts"), None)
        within = counts is not None and counts["state"] == "validated"
        notes.append(
            f"Evidence check ({i['code']}): the two sides differ greatly in size. "
            + (
                "Their message counts are within a validated condition, but the balance of "
                "words between the sides was not validated as such."
                if within
                else "Whether their sizes are within the validated conditions is shown under "
                "message counts."
            )
        )
    for effect in ("may_inflate_similarity", "distorts_sample"):
        for i in by_effect.get(effect) or []:
            if reviewed is not None and i["code"] in reviewed:
                continue
            notes.append(
                f"Evidence check ({i['code']}, not reviewed by the examiner): {i['effect_text']}"
            )
    decision, reason, by = withhold(report["decision"], report.get("abstention_reason"), conds)
    out = dict(report)
    if any("LIKELIHOOD_RATIO" in c["withholds"] for c in conds):
        out |= {"log10_likelihood_ratio": None, "log10_lr_bounds": None, "calibrated_score": None}
    if by is not None or reason != report.get("abstention_reason"):
        by = by or next(c for c in conds if all(d in c["withholds"] for d in BOTH))
        notes.append(f"Not validated for this condition: {by['detail']}")
    out |= {
        "decision": decision,
        "abstention_reason": reason,
        "limitations": [*report["limitations"], *notes],
    }
    return out
