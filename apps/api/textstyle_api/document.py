# ruff: noqa: E501  (HTML template prose)
"""Printable comparison report for the examiner's review and signature.

A self-contained HTML page (no external resources, print stylesheet) the examiner saves as
PDF from the browser. It states the propositions, identifies the evidence by SHA-256, gives the
result with its likelihood ratio, the validation performance under the case's conditions, the
method and versions, the limitations, the integrity hashes and a signature block. It contains
no message text. Every value is escaped.
"""

from __future__ import annotations

from html import escape
from typing import TYPE_CHECKING, Any

from textstyle_core.schemas import CaseValidation, QualityReport, StyleFeatures, ValidatedRate

if TYPE_CHECKING:
    from .sessions import Job
    from .transport import Evidence, EvidenceFile

DECISION_TEXT = {
    "SUPPORTS": (
        "The writing evidence supports common authorship",
        "The likelihood ratio is at or above the validated support threshold for this genre and amount of text.",
    ),
    "INCONSISTENT": (
        "The writing evidence supports different authorship",
        "The likelihood ratio is at or below the validated threshold for different authorship. "
        "Disguise, a change of register or AI assistance can also produce this (validation X7, X8, X10).",
    ),
    "INCONCLUSIVE": (
        "No conclusion",
        "The method does not state a conclusion for this comparison. The reason is given below.",
    ),
}

REASON_TEXT = {
    "insufficient_input": "too little usable text on at least one side",
    "insufficient_known_text": "too little known writing for a validated comparison",
    "insufficient_questioned_text": "too little questioned writing for a validated comparison",
    "register_mismatch": "the known and questioned writing are different kinds of writing (e.g. email vs chat), for which the method is not valid",
    "no_calibration_population": "no validated reference population exists for this kind of writing",
    "possible_ai_assisted_text": "at least one side may be AI-assisted, for which the calibration is not valid",
    "no_score": "the model could not score this input",
    "evidence_between_thresholds": "the likelihood ratio does not reach the validated thresholds for a categorical conclusion. The likelihood ratio below still weighs the evidence; for genres with few validation authors (email, SMS) the thresholds are deliberately strict (ADR-thresholds-authors)",
    # T03 (schema 1.5): validation eligibility; the condition's detail is in the limitations.
    "time_gap_unknown": "the time between the two sides is not established, and long gaps produced false eliminations in validation",
    "message_counts_not_validated": "the case's message counts are not validated for the result the method reached",
    "genre_not_confirmed": "the automatic check reliably disagrees with the declared kind of writing and the declaration was not confirmed",
    "coverage_metadata_missing": "the model profile does not record which conditions were validated",
    "evidence_not_comparable": "the two sides are largely the same text, so a style comparison cannot test the propositions",
}


def verbal_lr(log10_lr: float) -> str:
    """ENFSI-style verbal equivalent for |log10 LR|, with direction stated."""
    mag = abs(log10_lr)
    band = (
        "weak"
        if mag < 1
        else "moderate"
        if mag < 2
        else "moderately strong"
        if mag < 3
        else "strong"
        if mag < 4
        else "very strong"
    )
    ratio = 10**mag
    times = f"{ratio:,.0f}" if ratio >= 100 else f"{ratio:.1f}"
    if log10_lr >= 0:
        return (
            f"The observed writing is about {times} times more probable if the same person wrote "
            f"both sides than if a different member of the reference population wrote the questioned side ({band} support for common authorship)."
        )
    return (
        f"The observed writing is about {times} times more probable if different people wrote "
        f"the two sides than if one person wrote both ({band} support for different authorship)."
    )


def _e(x: Any) -> str:
    return escape("" if x is None else str(x))


def _rate(r: ValidatedRate) -> str:
    if r.value is None:
        return "unavailable"
    ci = (
        "no CI"
        if r.ci_lower is None or r.ci_upper is None
        else f"95% CI {100 * r.ci_lower:.0f} to {100 * r.ci_upper:.0f}%"
    )
    return f"{100 * r.value:.0f}% ({r.numerator}/{r.denominator}; {ci})"


def _validation(cv: CaseValidation | None) -> str:
    if cv is None:
        return "<p><strong>Unavailable.</strong> No validation results match this comparison's conditions (no conclusion was scored).</p>"
    rows = "".join(
        f"<tr><th scope='row'>{label}</th><td>{o.n_authors}</td><td>{_rate(o.supports)}</td>"
        f"<td>{_rate(o.inconclusive)}</td><td>{_rate(o.inconsistent)}</td><td>{_rate(o.misleading_lr)}</td></tr>"
        for label, o in (
            ("Same author", cv.same_author),
            ("Different authors", cv.different_author),
        )
    )
    cllr = "unavailable" if cv.cllr is None else f"{cv.cllr:.2f} bits"
    return f"""
<p>How this method, with these thresholds, performed on <strong>{_e(cv.writing_register)}</strong> validation
pairs with {cv.condition_known_messages} known and {cv.condition_questioned_messages} questioned messages
(this case: {cv.case_known_messages} and {cv.case_questioned_messages}). Reference population:
{_e(cv.calibration_population)}. Validation run: <code>{_e(cv.validated_run)}</code>.</p>
<table><thead><tr><th>Validation pairs</th><th>Authors</th><th>Supports</th><th>No conclusion</th>
<th>Inconsistent</th><th>LR pointed the wrong way</th></tr></thead><tbody>{rows}</tbody></table>
<p class="small">Errors: "Supports" on different-author pairs is a false association; "Inconsistent" on
same-author pairs is a false exclusion. Cllr {cllr} (0 = perfect, 1 = uninformative). {_e(cv.note)}</p>"""


_DIFF = {
    "similar": "similar",
    "within_normal_variation": "within normal variation for one writer",
    "unusually_different": "unusually different for one writer",
}


def _style(sf: StyleFeatures | None) -> str:
    if sf is None:
        return "<p>No readable feature has been confirmed on held-out validation authors for this kind of writing, or the comparison was not scored.</p>"
    rows = "".join(
        f"<tr><th scope='row'>{_e(f.label)}{' <em>(shared unusual habit)</em>' if f.shared_unusual else ''}<br><span class='small'>{_e(f.units)}</span></th>"
        f"<td>{f.value_known:.2f} ({f.percentile_known:.0f})</td><td>{f.value_questioned:.2f} ({f.percentile_questioned:.0f})</td>"
        f"<td>{_e(_DIFF[f.difference])}</td><td>{f.validated_auc:.2f} ({f.validated_auc_ci_lower:.2f} to {f.validated_auc_ci_upper:.2f}; {f.validated_n_authors} authors)</td></tr>"
        for f in sf.features
    )
    return f"""<table><thead><tr><th>Habit</th><th>Known (percentile)</th><th>Questioned (percentile)</th>
<th>Difference</th><th>Validated AUC</th></tr></thead><tbody>{rows}</tbody></table>
<p class="small">Percentile = position among reference {_e(sf.writing_register)} writers. Difference is judged against
same-author validation pairs. Source: <code>{_e(sf.source_analysis)}</code>. {_e(sf.note)}</p>"""


MAPPING_ROLES = (
    ("speaker", "Author (who wrote each message)"),
    ("text", "Message text"),
    ("timestamp", "Time"),
    ("conversation_id", "Conversation"),
)
MAPPING_SOURCE_TEXT = {
    "assistant": "suggested by the local assistant, checked and approved by the examiner",
    "heuristic": "suggested by fixed rules, checked and approved by the examiner",
    "examiner": "chosen by the examiner",
}


def _fields_used(f: EvidenceFile) -> str:
    if f.mapping is None:
        return "not a mapped file (format read directly)"
    m = f.mapping.model_dump()
    return "<br>".join(
        f"{label}: <code>{_e(m[role])}</code>" for role, label in MAPPING_ROLES if m.get(role)
    )


def _mapping_source(f: EvidenceFile) -> str:
    if f.mapping is None:
        return "not applicable"
    return _e(MAPPING_SOURCE_TEXT.get(f.mapping_source or "", "not recorded"))


def _mapping_rows(a: EvidenceFile, b: EvidenceFile) -> str:
    """Rows for CSV / JSON records read with a field mapping: which field was read as what
    (field paths only, never values) and where the mapping came from."""
    if a.mapping is None and b.mapping is None:
        return ""
    return (
        f'<tr><th scope="row">Fields used</th><td>{_fields_used(a)}</td><td>{_fields_used(b)}</td></tr>'
        f'<tr><th scope="row">Field mapping source</th><td>{_mapping_source(a)}</td><td>{_mapping_source(b)}</td></tr>'
    )


def _pooled(f: EvidenceFile) -> str:
    if not f.pooled_with:
        return "none (this account only)"
    items = "".join(
        f"<li>{_e(p.speaker)}{' in ' + _e(p.file_id) if p.file_id else ''}: "
        f"{p.n_messages_used} messages, file SHA-256 <code>{_e(p.sha256)}</code>, basis of the "
        f"link: {_e(p.link_basis or 'not recorded')}"
        f"{f'; {p.n_duplicates_removed} repeated messages removed' if p.n_duplicates_removed else ''}"
        "</li>"
        for p in f.pooled_with
    )
    return f"<ul>{items}</ul>"


def _pool_rows(a: EvidenceFile, b: EvidenceFile) -> str:
    """F6b: linked accounts the examiner pooled into a side. Their assumption, not a finding."""
    if not a.pooled_with and not b.pooled_with:
        return ""
    return (
        '<tr><th scope="row">Linked accounts pooled in (the examiner\'s assumption that they are '
        f"one person; not established by Ryuzaki)</th><td>{_pooled(a)}</td><td>{_pooled(b)}</td></tr>"
    )


def _evidence_checks(ev: Evidence) -> str:
    """T07: the evidence-quality checks of the scored sides and the examiner's review of them."""
    q, r = ev.evidence_quality, ev.evidence_review
    if q is None:
        return "<p>Evidence checks: not recorded for this comparison.</p>"
    items = "".join(
        f"<li>{_e(i.message)} {_e(i.effect_text)} <span class='small'>({_e(i.code)})</span></li>"
        for i in q.issues
    )
    review = (
        "not reviewed by the examiner"
        if r is None
        else "reviewed by the examiner as part of the confirmed specification"
        if r.via == "spec_confirmation"
        else "reviewed by the examiner before comparing"
    )
    return (
        f"<p>Evidence checks ({_e(q.checks_version)}, SHA-256 <code>{_e(q.checks_sha256)}</code>): "
        f"{'no issues found' if not q.issues else review}.</p>"
        f"{f'<ul>{items}</ul>' if items else ''}<p class='small'>{_e(q.limits)}</p>"
    )


def _quality(q: QualityReport) -> str:
    warns = ", ".join(q.warnings) or "none"
    return (
        f"{q.eligible_messages} eligible messages, {q.total_tokens} tokens; warnings: {_e(warns)}"
    )


def _manifest_item(job: Job) -> str:
    """T05: the replay manifest's hash and where to get and check it."""
    if job.manifest is None:
        return "<li>Replay manifest: unavailable for this job.</li>"
    return (
        f"<li>Replay manifest SHA-256: <code>{_e(job.manifest.manifest_sha256)}</code> "
        f"(<code>GET /v1/comparisons/{_e(job.job_id)}/manifest</code>; check and re-run it with "
        "<code>scripts/verify_manifest.py</code>)</li>"
    )


def render_document(
    job: Job, *, code_version: str, exported_at: str, audit_persistent: bool
) -> str:
    r, ev = job.report, job.evidence
    title, detail = DECISION_TEXT[r.decision]
    reason = (
        f"<p><strong>Reason:</strong> {_e(REASON_TEXT.get(r.abstention_reason or '', r.abstention_reason))}.</p>"
        if r.abstention_reason
        else ""
    )
    lr = (
        f"<p><strong>log10 likelihood ratio: {r.log10_likelihood_ratio:+.2f}</strong>. {_e(verbal_lr(r.log10_likelihood_ratio))}</p>"
        f"<p class='small'>A likelihood ratio weighs the writing evidence only. It is not the probability that one person wrote both sides; that also depends on other evidence and is for the court.</p>"
        if r.log10_likelihood_ratio is not None
        else "<p>No validation-calibrated likelihood ratio was produced.</p>"
    )
    banners = []
    if job.model_version.startswith("mock") or job.warnings:
        banners.append("MOCK OR UNVALIDATED MODEL: NOT A RESULT. DO NOT USE IN CASEWORK.")
    if not audit_persistent:
        banners.append(
            "The audit trail of this service is held in memory only (TEXTSTYLE_AUDIT_LOG not set): the entry below cannot be verified later."
        )
    banner = "".join(f"<p class='banner'>{_e(b)}</p>" for b in banners)
    if ev is not None:
        evidence = f"""
<table><thead><tr><th></th><th>Known writing (A)</th><th>Questioned writing (B)</th></tr></thead><tbody>
<tr><th scope="row">Speaker / account</th><td>{_e(ev.file_a.speaker)}</td><td>{_e(ev.file_b.speaker)}</td></tr>
<tr><th scope="row">File SHA-256</th><td><code>{_e(ev.file_a.sha256)}</code></td><td><code>{_e(ev.file_b.sha256)}</code></td></tr>
<tr><th scope="row">File size, format</th><td>{ev.file_a.n_bytes} bytes, {_e(ev.file_a.format)}</td><td>{ev.file_b.n_bytes} bytes, {_e(ev.file_b.format)}</td></tr>
{_mapping_rows(ev.file_a, ev.file_b)}
{_pool_rows(ev.file_a, ev.file_b)}
<tr><th scope="row">Messages used</th><td>{ev.file_a.n_messages_used}</td><td>{ev.file_b.n_messages_used}</td></tr>
<tr><th scope="row">Input quality</th><td>{_quality(r.quality_a)}</td><td>{_quality(r.quality_b)}</td></tr>
</tbody></table>
<p>Kind of writing: {"declared by the examiner as <strong>" + _e(ev.declared_register) + "</strong>" if ev.declared_register else "not declared (detected automatically)"}.
To confirm these are the files examined, compute the SHA-256 of each evidence file and compare.</p>
{_evidence_checks(ev)}"""
    else:
        evidence = "<p>Evidence identification unavailable for this job.</p>"
    versions = "".join(
        f"<li>{_e(k)}: <code>{_e(v)}</code></li>" for k, v in sorted(r.model_versions.items())
    )
    comps = (
        "".join(
            f"<li>{_e(c.name)} ({_e(c.version)}): raw {_e('unavailable' if c.raw_score is None else f'{c.raw_score:.4f}')} ({_e(c.score_semantics.replace('_', ' '))}, not a probability)</li>"
            for c in r.components
        )
        or "<li>No component was scored.</li>"
    )
    limitations = "".join(f"<li>{_e(x)}</li>" for x in r.limitations)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Writing-style comparison {_e(job.case_reference or job.job_id)}</title>
<style>
body{{font:11pt/1.45 Georgia,"Times New Roman",serif;max-width:46rem;margin:2rem auto;padding:0 1rem;color:#111;background:#fff}}
h1{{font-size:17pt;margin:0 0 .3rem}} h2{{font-size:12.5pt;margin:1.6rem 0 .4rem;border-bottom:1px solid #999;padding-bottom:.15rem}}
table{{border-collapse:collapse;width:100%;font-size:9.5pt;margin:.4rem 0}} th,td{{border:1px solid #bbb;padding:.25rem .4rem;text-align:left;vertical-align:top}}
code{{font:8.5pt ui-monospace,Menlo,Consolas,monospace;word-break:break-all}} .small{{font-size:9pt;color:#333}}
.banner{{border:2px solid #000;padding:.4rem .6rem;font-weight:bold}} .decision{{font-size:13pt;font-weight:bold}}
.sig td{{height:2.2rem}} @media print{{body{{margin:0;max-width:none}} h2{{break-after:avoid}} table,.sig{{break-inside:avoid}}}}
</style></head><body>
{banner}
<h1>Writing-style comparison report</h1>
<p class="small">Case reference: <strong>{_e(job.case_reference or "not given")}</strong> · Examiner: <strong>{_e(job.examiner or "not given")}</strong><br>
Analysis: {_e(job.created_at.isoformat())} · This document exported: {_e(exported_at)} · Job {_e(job.job_id)}</p>

<h2>1. Question addressed</h2>
<p>Two propositions are compared, on writing style only:</p>
<ul><li><strong>H1:</strong> the known writing (A) and the questioned writing (B) were written by the same person.</li>
<li><strong>H2:</strong> the questioned writing (B) was written by a different person, from the reference population: {_e(r.calibration_population or "none (no calibrated result)")}.</li></ul>
<p class="small">The method compares writing style. It does not identify anyone, and cannot establish who operated an account.</p>

<h2>2. Evidence examined</h2>{evidence}

<h2>3. Result</h2>
<p class="decision">{_e(title)}</p><p>{_e(detail)}</p>{reason}{lr}

<h2>4. Validation under this case's conditions</h2>{_validation(r.case_validation)}

<h2>5. Readable style habits (illustration only)</h2>{_style(r.style_features)}

<h2>6. Method and versions</h2>
<ul><li>Model profile: <code>{_e(job.model_profile)}</code>, version <code>{_e(job.model_version)}</code></li>{versions}
<li>Report schema {_e(r.schema_version)}; service <code>{_e(code_version)}</code></li></ul>
<p>Scores:</p><ul>{comps}</ul>

<h2>7. Limitations</h2><ul>{limitations}</ul>

<h2>8. Integrity</h2>
<ul><li>Report SHA-256 (canonical JSON of the result): <code>{_e(job.report_sha256)}</code></li>
<li>Audit-trail entry SHA-256: <code>{_e(job.audit_entry_sha256)}</code></li>{_manifest_item(job)}</ul>
<p class="small">The audit trail is hash-chained: any edit, removal or reordering of entries is detected by
<code>scripts/verify_audit_log.py</code>. The entry above records the evidence hashes, the versions and this result.</p>

<h2>9. Examiner's declaration</h2>
<p>I have reviewed the inputs, the result, the validation performance for these conditions and the limitations
above. The interpretation of this result in the context of the case is my own.</p>
<table class="sig"><tbody><tr><th scope="row" style="width:25%">Name</th><td>{_e(job.examiner or "")}</td></tr>
<tr><th scope="row">Signature</th><td></td></tr><tr><th scope="row">Date</th><td></td></tr></tbody></table>
</body></html>
"""
