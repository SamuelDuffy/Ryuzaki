"""The opposing-expert rules (examination review ER02).

Each rule reads one kind of record the case actually holds and proposes an `Objection` when the
record shows something an opposing expert could challenge. The rules are fixed code: no
language model, no scoring, no weighting. Every objection cites what it read (`basis`), the
evidence it rests on (`exhibits`, refs built from the case's current exhibits) or the analysed
method's own recorded limitation, and a concrete test that could resolve it.

Statements carry exhibit ids, entry ids, codes and counts only (account refs are shortened
opaque digests), never message text, account names or the examiner's own entry text.

Rules (`ObjectionRule`):
- ER04 matrices: an observation shared by every hypothesis (`observation_shared_by_all`), a test
  still pending (`test_pending`), an uncertainty the examiner recorded (`uncertainty_open`).
- Comparisons kept with the case: each eligibility condition that was not validated, including
  the forum same-conversation condition (`comparison_condition_not_validated`).
- Case-wide: times read as UTC from a zoneless source (`times_assumed`), dated exhibits with no
  declared coverage for the activity views (`coverage_not_declared`), messages of one exhibit
  repeated in another (`shared_source_reuse`), a reuse search that did not complete
  (`reuse_partial_recall`).
- A style-change scan the examiner names: a measured confound that differs between the
  reference and scan windows (`style_change_confound`), and the confounds the scan does not
  measure (`style_change_confounds_not_measured`).
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from textstyle_core.schemas import AnalysisResult, EvidenceEvent, MessageRef, SnapshotSource
from textstyle_core.schemas.activity import HeatmapResult
from textstyle_core.schemas.artifacts import ArtifactRef, WholeLocator
from textstyle_core.schemas.hypotheses import HypothesisMatrix
from textstyle_core.schemas.objections import (
    CODE_PATTERN,
    EXHIBITS_MAX,
    MethodLimitation,
    Objection,
    ObjectionBasis,
    ObjectionRule,
)
from textstyle_core.schemas.reuse import ReuseResult
from textstyle_core.schemas.style_change import StyleChangeConfound, StyleChangeResult

RULES_REVISION = "er02-rules-1"

CONFOUND_RATIO = 1.5
"""A measured numeric confound (median message length, distinct conversations) is raised when
one side is at least this multiple of the other. A fixed review threshold, set a priori: it
decides when to ask the question, not whether the scan is wrong."""

_SHOWN_PAIRS = 3
"""Reuse pairs cited per shared-source objection (both sides each)."""
_SHOWN_ASSUMED = 3

_EXPECT = {"expected": "expected", "not_expected": "not expected", "indifferent": "neutral"}

_CONDITION = {
    "language": "the language",
    "writing_register": "the kind of writing (register)",
    "genre_declaration": "the declared kind of writing",
    "calibration_population": "the calibration population",
    "message_counts": "the message counts",
    "time_gap": "the time gap between the known and questioned writing",
    "evidence_quality": "the evidence checks",
    "conversation": "known and questioned writing from the same conversation",
}
_STATE = {
    "outside_validated_scope": "outside the validated scope",
    "insufficient_validation_data": "not covered by enough validation data",
    "unknown_case_conditions": "not shown by the case",
}
_CONTROL = {
    "time_gap": (
        "Re-run the comparison with known writing from {k} dated closer to the questioned "
        "writing in {q}, inside the validated time gap, and check whether the result holds."
    ),
    "conversation": (
        "Re-run the comparison with known writing taken from a different conversation than "
        "the questioned writing in {q}, and check whether the result holds."
    ),
    "message_counts": (
        "Add known messages from {k} or questioned messages from {q} until both sides reach a "
        "validated message count, then re-run the comparison."
    ),
    "language": (
        "Run the comparison with a profile validated for the language of {q} and {k}, or "
        "report the result as outside the validated scope."
    ),
    "writing_register": (
        "Confirm the kind of writing in {q} and {k} and re-run with a profile validated for "
        "that register."
    ),
    "genre_declaration": (
        "Declare and confirm the kind of writing in {q} and {k}, then re-run the comparison."
    ),
    "calibration_population": (
        "Re-run with a profile whose calibration population matches the kind of writing in "
        "{q} and {k}, or report the likelihood ratio as not calibrated for this case."
    ),
    "evidence_quality": (
        "Remove the copied, quoted or templated passages the evidence checks flagged in {q} "
        "and {k}, then re-run the comparison."
    ),
}
_CONFOUND_WHAT = {
    "platform": ("the platform export", "platform"),
    "length": ("message length", "length"),
    "conversations": ("the conversations written in", "conversation mix"),
}
_CONFOUND_TEST = {
    "length": (
        "Re-run the scan on messages of one length band on both sides of the reference end "
        "(or on windows matched for median message length) and check whether the same "
        "boundary still peaks."
    ),
    "conversations": (
        "Re-run the scan on conversations present on both sides of the reference end (or on "
        "one conversation only) and check whether the same boundary still peaks."
    ),
    "platform": (
        "Re-run the scan with the reference and scan windows taken from the same platform "
        "export and check whether the same boundary still peaks."
    ),
}
_PARTIAL = {
    "seed_budget_exhausted": "the seed budget ran out",
    "high_frequency_postings_skipped": "high-frequency passages were not expanded",
}


@dataclass
class ReviewInputs:
    """What one review reads, all from the case's current state."""

    case_id: str
    matrices: list[tuple[HypothesisMatrix, int]] = field(default_factory=list)
    comparisons: list[dict[str, Any]] = field(default_factory=list)
    sources: dict[str, SnapshotSource] = field(default_factory=dict)
    """Current exhibits (message and other), by exhibit id."""
    events: list[EvidenceEvent] = field(default_factory=list)
    """The readable message exhibits' events, whole case, in evidence order."""
    coverage: dict[str, AnalysisResult] = field(default_factory=dict)
    """Per message exhibit: its `import_coverage` result."""
    heatmap: HeatmapResult | None = None
    """The case-wide activity heatmap with the examiner's declared coverage."""
    reuse: ReuseResult | None = None
    style_changes: list[StyleChangeResult] = field(default_factory=list)


# -- helpers ----------------------------------------------------------------------------------


def _make(
    inp: ReviewInputs,
    rule: ObjectionRule,
    subject: Sequence[str],
    statement: str,
    basis: ObjectionBasis,
    test: str,
    exhibits: Iterable[ArtifactRef] = (),
    limitation: MethodLimitation | None = None,
) -> Objection:
    seen: dict[str, ArtifactRef] = {}
    for r in exhibits:
        seen.setdefault(r.artifact_id(), r)
    subj = tuple(subject)
    return Objection(
        objection_id=Objection.compute_id(inp.case_id, rule, subj),
        case_id=inp.case_id,
        rule=rule,
        rules_revision=RULES_REVISION,
        subject=subj,
        statement=statement,
        basis=basis,
        exhibits=tuple(seen.values())[:EXHIBITS_MAX],
        limitation=limitation,
        proposed_test=test,
    )


def _ids(xs: Sequence[str]) -> str:
    xs = list(xs)
    return xs[0] if len(xs) == 1 else f"{', '.join(xs[:-1])} and {xs[-1]}"


def _code(x: str, default: str) -> str:
    return x if re.match(CODE_PATTERN, x) else default


def _ref(r: MessageRef) -> ArtifactRef:
    return ArtifactRef.from_message_ref(r)


def _whole(case_id: str, src: SnapshotSource) -> ArtifactRef:
    return ArtifactRef(
        case_id=case_id,
        file_id=src.file_id,
        file_sha256=src.file_sha256,
        parse_revision=src.parse_revision,
        locator=WholeLocator(),
    )


def _account(ref: str) -> str:
    return f"account {ref[:8]}"


# -- ER04 hypothesis matrices -----------------------------------------------------------------


def _matrix_basis(m: HypothesisMatrix, rev: int, entry: str, code: str) -> ObjectionBasis:
    return ObjectionBasis(
        kind="hypothesis_entry",
        feature="hypothesis_matrix",
        record_id=m.matrix_id,
        record_revision=rev,
        entry_id=entry,
        code=code,
    )


def _no_source(entry: str, what: str) -> MethodLimitation:
    return MethodLimitation(
        method="hypothesis_matrix",
        code="no_source_cited",
        statement=f"{entry} cites no source in the evidence{what}.",
    )


def hypothesis_rules(inp: ReviewInputs) -> list[Objection]:
    out: list[Objection] = []
    for m, rev in inp.matrices:
        hyps = [h.hypothesis_id for h in m.hypotheses]
        entries = {o.observation_id: list(o.sources) for o in m.observations}
        entries |= {t.test_id: list(t.sources) for t in m.tests}
        for o in m.observations:
            named = {e.hypothesis_id for e in o.expectations}
            if o.role != "shared" or len(hyps) < 2 or named != set(hyps):
                continue
            oid = o.observation_id
            exp = _EXPECT[o.expectations[0].expectation]
            out.append(
                _make(
                    inp,
                    "observation_shared_by_all",
                    (m.matrix_id, oid),
                    f"{oid} has the same expectation ({exp}) under every hypothesis "
                    f"({_ids(hyps)}). It does not tell them apart, so it cannot be counted as "
                    "support for any one of them.",
                    _matrix_basis(m, rev, oid, "shared"),
                    f"Find an observation that {_ids(hyps)} predict differently, look for it in "
                    f"the evidence{' cited for ' + oid if o.sources else ''}, and record it as "
                    f"discriminating; until then, leave {oid} out of the support for any "
                    "hypothesis.",
                    o.sources,
                    None if o.sources else _no_source(oid, ""),
                )
            )
        for t in m.tests:
            if t.status != "pending":
                continue
            tid = t.test_id
            on = _ids(list(t.hypothesis_ids)) if t.hypothesis_ids else "the question"
            told = [x.hypothesis_id for x in t.expected_outcomes]
            out.append(
                _make(
                    inp,
                    "test_pending",
                    (m.matrix_id, tid),
                    f"{tid} is recorded as pending. Any conclusion on {on} reached now assumes "
                    "its outcome.",
                    _matrix_basis(m, rev, tid, "pending"),
                    f"Run {tid} as recorded and enter its outcome, then compare it with "
                    + (
                        f"the outcome recorded for {_ids(told)}."
                        if told
                        else f"what each of {_ids(hyps) if hyps else on} predicts."
                    ),
                    t.sources,
                    None if t.sources else _no_source(tid, " to run it on"),
                )
            )
        for u in m.uncertainties:
            uid = u.uncertainty_id
            targets = _ids(list(u.applies_to)) if u.applies_to else "the whole question"
            refs = [r for x in u.applies_to for r in entries.get(x, [])]
            out.append(
                _make(
                    inp,
                    "uncertainty_open",
                    (m.matrix_id, uid),
                    f"{uid} is recorded against {targets} and is not resolved.",
                    _matrix_basis(m, rev, uid, "recorded"),
                    f"State what result would remove {uid} and obtain it; if it cannot be "
                    f"obtained, report {uid} as a limit of any conclusion on {targets}.",
                    refs,
                    None
                    if refs
                    else MethodLimitation(
                        method="hypothesis_matrix",
                        code="uncertainty_recorded",
                        statement=f"{uid} is the examiner's recorded uncertainty; the entries "
                        "it applies to cite no source.",
                    ),
                )
            )
    return out


# -- comparisons kept with the case -----------------------------------------------------------


def comparison_rules(inp: ReviewInputs) -> list[Objection]:
    out: list[Objection] = []
    for c in inp.comparisons:
        facts = c.get("review")
        if not isinstance(facts, dict):
            continue  # kept before ER02: its conditions were not recorded with the case
        job = str(c["job_id"])
        q = str(c["questioned"]["file_id"])
        ks = list(dict.fromkeys(str(k["file_id"]) for k in c["known"]))
        k = _ids(ks)
        shas: dict[str, str] = facts.get("exhibit_sha256", {})
        exhibits = [
            _whole(inp.case_id, inp.sources[f])
            for f in [q, *ks]
            if f in inp.sources and inp.sources[f].file_sha256 == shas.get(f)
        ]
        for cond in facts.get("conditions", []):
            name = str(cond["condition"])
            withholds = list(cond.get("withholds", []))
            held = (
                f" It withholds {_ids([w.replace('_', ' ').lower() for w in withholds])}."
                if withholds
                else ""
            )
            reason = _code(str(cond["reason"]), "condition_not_validated")
            out.append(
                _make(
                    inp,
                    "comparison_condition_not_validated",
                    (job, name),
                    f"Comparison {job[:8]} ({q} against {k}, answered {c['decision']}) ran "
                    f"outside validated conditions: {_CONDITION.get(name, name)} is "
                    f"{_STATE.get(str(cond['state']), str(cond['state']))} "
                    f"({reason}).{held}",
                    ObjectionBasis(
                        kind="comparison",
                        feature="comparison",
                        record_id=job,
                        code=_code(name, "condition"),
                    ),
                    _CONTROL.get(
                        name,
                        "Re-run the comparison of {q} against {k} under a validated condition "
                        "and check whether the result holds.",
                    ).format(q=q, k=k),
                    exhibits,
                    MethodLimitation(
                        method="comparison",
                        code=reason,
                        statement=f"The comparison's validation does not cover "
                        f"{_CONDITION.get(name, name)} in this case.",
                    ),
                )
            )
    return out


# -- case-wide observed facts and measurements ------------------------------------------------


def _count(result: AnalysisResult, name: str) -> tuple[int, int]:
    c = next(x for x in result.coverage if x.name == name)
    return c.count, c.denominator or 0


def coverage_rules(inp: ReviewInputs) -> list[Objection]:
    out: list[Objection] = []
    by_file: defaultdict[str, list[EvidenceEvent]] = defaultdict(list)
    for e in inp.events:
        by_file[e.ref.file_id].append(e)
    for fid, result in inp.coverage.items():
        n, total = _count(result, "timestamp_assumed")
        if n == 0:
            continue
        refs = [_ref(e.ref) for e in by_file[fid] if e.timestamp.status == "assumed"]
        out.append(
            _make(
                inp,
                "times_assumed",
                (fid,),
                f"{n} of {total} messages in {fid} have times read as UTC because the source "
                "states no time zone. Any time-based result that includes them (timeline, "
                "activity, ordering, time gaps) depends on that assumption.",
                ObjectionBasis(
                    kind="analysis_result",
                    feature=result.feature,
                    record_id=result.result_id,
                    code="timestamp_assumed",
                ),
                f"Establish the time zone of {fid} from a zone-bearing export or the device "
                "settings, then re-run the time-based results with assumed times excluded and "
                "compare.",
                refs[:_SHOWN_ASSUMED],
                MethodLimitation(
                    method="import_coverage",
                    code="timestamp_assumed",
                    statement="The source gives no time zone; these times were read as UTC.",
                ),
            )
        )
    hm = inp.heatmap
    if hm is not None and hm.payload.coverage_status != "declared_common":
        declared = {c.file_id for c in hm.payload.declared_coverage}
        for fid in sorted(inp.coverage, key=lambda f: int(f[1:])):
            dated = [e for e in by_file[fid] if e.timestamp.status != "unknown"]
            if not dated or fid in declared or fid not in inp.sources:
                continue
            out.append(
                _make(
                    inp,
                    "coverage_not_declared",
                    (fid,),
                    f"No recording coverage is declared for {fid}. In the activity views an "
                    "hour or a day with no messages from it may be a gap in what was "
                    "collected, not a time of no activity, and no rate is compared for it.",
                    ObjectionBasis(
                        kind="analysis_result",
                        feature=hm.feature,
                        record_id=hm.result_id,
                        code=hm.payload.coverage_status,
                    ),
                    f"Declare when the export of {fid} was recording (its coverage window) "
                    "from its collection record, re-run the activity views, and read only the "
                    "hours inside the declared coverage.",
                    [_whole(inp.case_id, inp.sources[fid])],
                    MethodLimitation(
                        method="activity_rates",
                        code="coverage_not_declared",
                        statement="Activity counts without declared coverage are not rates.",
                    ),
                )
            )
    return out


def reuse_rules(inp: ReviewInputs) -> list[Objection]:
    r = inp.reuse
    if r is None:
        return []
    out: list[Objection] = []
    pairs: defaultdict[tuple[str, str], list[Any]] = defaultdict(list)
    for p in r.payload.pairs:
        if p.template or p.match_class == "near_copy":
            continue
        a, b = p.left.ref.file_id, p.right.ref.file_id
        if a != b:
            pairs[(a, b)].append(p)
    for (a, b), ps in sorted(pairs.items(), key=lambda x: (int(x[0][0][1:]), int(x[0][1][1:]))):
        n_exact = sum(p.match_class == "exact" for p in ps)
        at_least = "at least " if r.payload.truncated else ""
        refs = [_ref(x) for p in ps[:_SHOWN_PAIRS] for x in (p.left.ref, p.right.ref)]
        out.append(
            _make(
                inp,
                "shared_source_reuse",
                (a, b),
                f"{at_least}{len(ps)} messages of {a} reappear in {b} as exact or normalized "
                f"copies ({n_exact} exact). If {b} is a copy or re-export of {a} (or both come "
                "from one source), results that count both exhibits count one source twice, "
                "and their agreement is not independent corroboration.",
                ObjectionBasis(
                    kind="analysis_result",
                    feature=r.feature,
                    record_id=r.result_id,
                    code="exact" if n_exact else "normalized",
                ),
                f"Treat {a} and {b} as one source: re-run each count, timeline or comparison "
                f"that uses both with {b} excluded and check whether it still holds; compare "
                "their native message ids and export metadata to establish which derives "
                "from which.",
                refs,
            )
        )
    w = r.payload.work
    if w.partial_recall:
        why = _ids([_PARTIAL.get(x, x.replace("_", " ")) for x in w.partial_reasons])
        out.append(
            _make(
                inp,
                "reuse_partial_recall",
                ("text_reuse",),
                f"The case-wide reuse search did not complete ({why}): a repeated passage may "
                "be missing, so the absence of a match between two exhibits is not "
                "established.",
                ObjectionBasis(
                    kind="analysis_result",
                    feature=r.feature,
                    record_id=r.result_id,
                    code="partial_recall",
                ),
                "Narrow the reuse scope (fewer exhibits, a shorter time range, or templates "
                "excluded) until the search completes with nothing skipped, and re-run.",
                limitation=MethodLimitation(
                    method="text_reuse",
                    code="partial_recall",
                    statement=f"The search records partial recall ({why}).",
                ),
            )
        )
    return out


# -- a style-change scan the examiner names ---------------------------------------------------


def _differs(c: StyleChangeConfound) -> bool:
    if c.status != "measured" or c.reference_value is None or c.scan_value is None:
        return False
    if c.name == "platform":
        return c.reference_value != c.scan_value
    try:
        a, b = float(c.reference_value), float(c.scan_value)
    except ValueError:
        return False
    lo, hi = sorted((a, b))
    return hi > 0 and (lo <= 0 or hi / lo >= CONFOUND_RATIO)


def style_change_rules(inp: ReviewInputs) -> list[Objection]:
    out: list[Objection] = []
    for r in inp.style_changes:
        p = r.payload
        s = p.selection
        subject = (
            s.file_id,
            s.account_ref,
            s.start_utc.isoformat(),
            s.reference_end_utc.isoformat(),
            s.end_utc.isoformat(),
        )
        ref_w = [w for w in p.windows if w.role == "reference"]
        scan_w = [w for w in p.windows if w.role == "scan"]
        refs = [_ref(x) for ws in (ref_w, scan_w) if ws for x in (ws[0].first_ref, ws[-1].last_ref)]
        where = f"the style-change scan of {_account(s.account_ref)} in {s.file_id}"
        for c in p.confounds:
            if not _differs(c):
                continue
            what, short = _CONFOUND_WHAT[c.name]
            unit = f" {c.unit}" if c.unit else ""
            out.append(
                _make(
                    inp,
                    "style_change_confound",
                    (*subject, c.name),
                    f"In {where}, the reference and scan windows differ in {short}: "
                    f"{c.reference_value} against {c.scan_value}{unit}. The scan statistic "
                    f"moves with {what} as well as with the writer, so a change it shows may "
                    "be this difference.",
                    ObjectionBasis(
                        kind="analysis_result",
                        feature=r.feature,
                        record_id=r.result_id,
                        code=c.name,
                    ),
                    _CONFOUND_TEST[c.name],
                    refs,
                    None
                    if refs
                    else MethodLimitation(
                        method="style_change_scan",
                        code="confound_measured",
                        statement=f"The scan records {short} as a measured confound.",
                    ),
                )
            )
        unmeasured = [c.name for c in p.confounds if c.status == "not_measured"]
        if unmeasured:
            names = _ids(unmeasured)
            out.append(
                _make(
                    inp,
                    "style_change_confounds_not_measured",
                    subject,
                    f"{where[0].upper()}{where[1:]} does not measure {names}. A difference in "
                    "any of them between the reference and scan windows would move its "
                    "statistic and would not show in the result.",
                    ObjectionBasis(
                        kind="analysis_result",
                        feature=r.feature,
                        record_id=r.result_id,
                        code="not_measured",
                    ),
                    f"Label the {names} of the messages in the reference and scan windows, "
                    "and re-run the scan on windows matched for them.",
                    refs,
                    MethodLimitation(
                        method="style_change_scan",
                        code="confounds_not_measured",
                        statement=f"The scan records {names} as not measured.",
                    ),
                )
            )
    return out


def propose(inp: ReviewInputs) -> list[Objection]:
    """Every objection the rules raise, in rule order (deterministic for the same inputs)."""
    out: list[Objection] = []
    for rule in (hypothesis_rules, comparison_rules, coverage_rules, reuse_rules):
        out += rule(inp)
    out += style_change_rules(inp)
    first: dict[str, Objection] = {}
    for o in out:
        first.setdefault(o.objection_id, o)
    return list(first.values())
