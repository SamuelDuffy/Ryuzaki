# ruff: noqa: E501  (HTML template prose)
"""Printable comparison report for the examiner's review and signature.

A self-contained HTML page (no external resources, print stylesheet) the examiner saves as
PDF from the browser. It states the propositions, identifies the evidence by SHA-256, gives the
result with its likelihood ratio, the validation eligibility and performance under the case's
conditions, the method and versions, the limitations, the integrity hashes and a signature block.
It contains no message text. Every value is escaped.

T04: every piece of material information is worded by `report_format.material_facts`, the same
rules the web views follow (`apps/web/lib/reportFormat.ts`), and sits in an element marked
`data-fact="<key>"` so the parity tests can compare the two.
"""

from __future__ import annotations

from html import escape
from typing import TYPE_CHECKING, Any

from textstyle_core.schemas import StyleFeatures

from .report_format import OUTCOME_COLS, OUTCOME_ROWS, material_facts

if TYPE_CHECKING:
    from .sessions import Job
    from .transport import EvidenceFile

DECISION_DETAIL = {
    "SUPPORTS": "The likelihood ratio is at or above the validated support threshold for this genre and amount of text.",
    "INCONSISTENT": "The likelihood ratio is at or below the validated threshold for different authorship. "
    "Disguise, a change of register or AI assistance can also produce this (validation X7, X8, X10).",
    "INCONCLUSIVE": "This is not a result for or against the same writer. The method does not state a conclusion for this comparison; the reason is given below.",
}


def _e(x: Any) -> str:
    return escape("" if x is None else str(x))


class _Facts:
    """The report's material facts, each rendered once inside a `data-fact` element."""

    def __init__(self, facts: list[tuple[str, str]]) -> None:
        self.text = dict(facts)

    def has(self, key: str) -> bool:
        return key in self.text

    def keys(self, prefix: str) -> list[str]:
        return [k for k in self.text if k.startswith(prefix)]

    def el(self, key: str, tag: str = "span", cls: str = "") -> str:
        if key not in self.text:
            return ""
        c = f' class="{cls}"' if cls else ""
        return f'<{tag} data-fact="{_e(key)}"{c}>{_e(self.text[key])}</{tag}>'

    def code(self, key: str) -> str:
        return self.el(key, "code")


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


def _list(fx: _Facts, prefix: str, empty: str = "") -> str:
    items = "".join(fx.el(k, "li") for k in fx.keys(prefix))
    return f"<ul>{items}</ul>" if items else empty


def _pool_rows(fx: _Facts) -> str:
    """F6b: linked accounts the examiner pooled into a side. Their assumption, not a finding."""
    a, b = fx.keys("evidence.known.pooled."), fx.keys("evidence.questioned.pooled.")
    if not a and not b:
        return ""
    none = "none (this account only)"
    return (
        '<tr><th scope="row">Linked accounts pooled in (the examiner\'s assumption that they are '
        f"one person; not established by Ryuzaki)</th><td>{_list(fx, 'evidence.known.pooled.', none)}</td>"
        f"<td>{_list(fx, 'evidence.questioned.pooled.', none)}</td></tr>"
    )


def _evidence(job: Job, fx: _Facts) -> str:
    ev = job.evidence
    if ev is None:
        return f"<p>{fx.el('evidence')}</p>"
    a, b = ev.file_a, ev.file_b
    return f"""
<table><thead><tr><th></th><th>Known writing (A)</th><th>Questioned writing (B)</th></tr></thead><tbody>
<tr><th scope="row">Speaker / account</th><td>{fx.el("evidence.known.account")}</td><td>{fx.el("evidence.questioned.account")}</td></tr>
<tr><th scope="row">File SHA-256</th><td>{fx.code("evidence.known.sha256")}</td><td>{fx.code("evidence.questioned.sha256")}</td></tr>
<tr><th scope="row">File size, format</th><td>{a.n_bytes} bytes, {_e(a.format)}</td><td>{b.n_bytes} bytes, {_e(b.format)}</td></tr>
{_mapping_rows(a, b)}
{_pool_rows(fx)}
<tr><th scope="row">Messages used</th><td>{fx.el("evidence.known.messages")}</td><td>{fx.el("evidence.questioned.messages")}</td></tr>
</tbody></table>
<p>{fx.el("evidence.genre")} {fx.el("evidence.genre_confirmed")}
To confirm these are the files examined, compute the SHA-256 of each evidence file and compare.</p>
<p>{fx.el("spec")} {fx.el("spec.screening")}</p>
{_checks(fx)}"""


def _checks(fx: _Facts) -> str:
    """T07: the evidence-quality checks of the scored sides and the examiner's review of them."""
    issues = "".join(fx.el(k, "li") for k in fx.keys("checks.") if k != "checks.limits")
    return (
        f"<p>{fx.el('checks')}</p>{f'<ul>{issues}</ul>' if issues else ''}"
        f"{fx.el('checks.limits', 'p', 'small')}"
    )


def _sizes(fx: _Facts) -> str:
    def warns(side: str) -> str:
        return _list(fx, f"warning.{side}.", "none")

    rows = "".join(
        f"<tr><th scope='row'>{label}</th>{''.join(fx.el(f'sizes.{side}.{c}', 'td') for c in ('usable', 'words', 'windows'))}<td>{warns(side)}</td></tr>"
        for side, label in (("known", "Known (A)"), ("questioned", "Questioned (B)"))
    )
    return f"""<table><thead><tr><th>Side</th><th>Usable messages</th><th>Words</th><th>Windows</th>
<th>Input warnings</th></tr></thead><tbody>{rows}</tbody></table>"""


def _result(job: Job, fx: _Facts) -> str:
    r = job.report
    reason = f"<p><strong>Reason:</strong> {fx.el('reason')}</p>" if fx.has("reason") else ""
    if fx.has("lr.withheld"):
        lr = f"<p><strong>{fx.el('lr')}</strong> {fx.el('lr.withheld')}</p>"
    else:
        lr = f"""<p><strong>{fx.el("lr")}</strong>. {fx.el("lr.sentence")}</p>
<p>{fx.el("lr.verbal")} It weighs the writing only; it is not the chance that the same person wrote both.</p>
<p class="small">A likelihood ratio weighs the writing evidence only. It is not the probability that one person wrote both sides; that also depends on other evidence and is for the court.</p>
<p>Supported by validation data: {fx.el("lr.bounds")}. {fx.el("lr.bounds.position")} {fx.el("lr.bounds.basis")}</p>
{fx.el("lr.scale", "p", "small")}"""
    comps = (
        "".join(fx.el(k, "li") for k in fx.keys("component."))
        or "<li>No component was scored.</li>"
    )
    return f"""
<p class="decision">{fx.el("decision")}</p><p>{_e(DECISION_DETAIL[r.decision])}</p>{reason}{lr}
<p>Reference population: {fx.el("population")}. Calibrated score: {fx.el("calibrated_score")}.</p>
<p>Scores:</p><ul>{comps}</ul>"""


def _eligibility(fx: _Facts) -> str:
    rows = []
    i = 0
    while fx.has(f"elig.{i}.state"):
        k = f"elig.{i}"
        rows.append(
            f"<tr><th scope='row'>{fx.el(f'{k}.state')}</th><td>{fx.el(f'{k}.detail')} {fx.el(f'{k}.withheld', 'strong')}</td>"
            f"<td>{fx.el(f'{k}.rates') or 'not measured'}</td><td>{fx.el(f'{k}.source')}</td></tr>"
        )
        i += 1
    table = (
        "<table><thead><tr><th>Condition: state</th><th>Detail</th><th>Error rates in validation</th>"
        f"<th>Study</th></tr></thead><tbody>{''.join(rows)}</tbody></table>"
        if rows
        else ""
    )
    genre = f"<p>Genre check. {fx.el('genre_check')}</p>" if fx.has("genre_check") else ""
    note = (
        "<p class='small'>Rates are validation pairs with 95% intervals, counted by distinct authors. A condition that is not validated withholds the result it does not support.</p>"
        if rows
        else ""
    )
    return f"{fx.el('eligibility.coverage', 'p')}{fx.el('eligibility', 'p')}{table}{genre}{note}"


def _outcome_cells(fx: _Facts, k: str, cols: tuple[str, ...]) -> str:
    return "".join(fx.el(f"{k}.{c}", "td") for c in cols)


def _validation(fx: _Facts) -> str:
    if not fx.has("validation.condition"):
        return f"<p>{fx.el('validation', 'strong')}</p>"
    rows = "".join(
        f"<tr><th scope='row'>{label}</th>{_outcome_cells(fx, f'validation.{side}', ('n_authors', 'n_pairs', *OUTCOME_COLS))}</tr>"
        for side, label in OUTCOME_ROWS
    )
    return f"""
<p>How this method, with these thresholds, performed: {fx.el("validation.condition")}</p>
<table><thead><tr><th>Validation pairs</th><th>Distinct authors</th><th>Pairs</th><th>Supports</th><th>Inconclusive</th>
<th>Inconsistent</th><th>Pointed the wrong way</th></tr></thead><tbody>{rows}</tbody></table>
<p class="small">Errors: "Supports" on different-author pairs is a false association; "Inconsistent" on
same-author pairs is a false exclusion. Intervals are 95%. {fx.el("validation.cllr")} {fx.el("validation.note")}</p>"""


def _cells(fx: _Facts) -> str:
    if fx.has("cells"):
        return f"<p>{fx.el('cells')}</p>"
    out = []
    i = 0
    while fx.has(f"cell.{i}.title"):
        k = f"cell.{i}"
        if fx.has(f"{k}.data"):
            body = f"<p>{fx.el(f'{k}.data')}</p>"
        else:
            rows = "".join(
                f"<tr><th scope='row'>{label}</th>"
                + (
                    f"<td colspan='4'>{fx.el(f'{k}.{side}')}</td>"
                    if fx.has(f"{k}.{side}")
                    else _outcome_cells(
                        fx, f"{k}.{side}", ("n_authors", "supports", "inconclusive", "inconsistent")
                    )
                )
                + "</tr>"
                for side, label in OUTCOME_ROWS
            )
            body = (
                "<table><thead><tr><th>Validation pairs</th><th>Distinct authors</th><th>Supports</th>"
                f"<th>Inconclusive</th><th>Inconsistent</th></tr></thead><tbody>{rows}</tbody></table>"
            )
        out.append(
            f"<p><strong>{fx.el(f'{k}.title')}</strong></p>{body}{fx.el(f'{k}.source', 'p', 'small')}"
        )
        i += 1
    return f"<h3>Conditions of this case</h3>{''.join(out)}" if out else ""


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
    r = job.report
    fx = _Facts(material_facts(r, job.evidence))
    banners = []
    if job.model_version.startswith("mock") or job.warnings:
        banners.append("MOCK OR UNVALIDATED MODEL: NOT A RESULT. DO NOT USE IN CASEWORK.")
    if not audit_persistent:
        banners.append(
            "The audit trail of this service is held in memory only (TEXTSTYLE_AUDIT_LOG not set): the entry below cannot be verified later."
        )
    banner = "".join(f"<p class='banner'>{_e(b)}</p>" for b in banners)
    versions = "".join(
        f"<li>{_e(k.removeprefix('version.'))}: {fx.code(k)}</li>" for k in fx.keys("version.")
    )
    limitations = "".join(fx.el(k, "li") for k in fx.keys("limitation."))
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Writing-style comparison {_e(job.case_reference or job.job_id)}</title>
<style>
body{{font:11pt/1.45 Georgia,"Times New Roman",serif;max-width:46rem;margin:2rem auto;padding:0 1rem;color:#111;background:#fff}}
h1{{font-size:17pt;margin:0 0 .3rem}} h2{{font-size:12.5pt;margin:1.6rem 0 .4rem;border-bottom:1px solid #999;padding-bottom:.15rem}}
h3{{font-size:11pt;margin:1rem 0 .3rem}}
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
<ul>{fx.el("propositions.h1", "li")}{fx.el("propositions.h2", "li")}</ul>
<p class="small">The method compares writing style. It does not identify anyone, and cannot establish who operated an account.</p>

<h2>2. Evidence examined</h2>{_evidence(job, fx)}
{_sizes(fx)}

<h2>3. Result</h2>{_result(job, fx)}

<h2>4. Validation under this case's conditions</h2>
<h3>Validation eligibility</h3>{_eligibility(fx)}
<h3>Performance on similar validation cases</h3>{_validation(fx)}
{_cells(fx)}

<h2>5. Readable style habits (illustration only)</h2>{_style(r.style_features)}

<h2>6. Method and versions</h2>
<ul><li>Model profile: <code>{_e(job.model_profile)}</code>, version <code>{_e(job.model_version)}</code></li>{versions}
<li>Report schema {fx.el("schema_version")}; service <code>{_e(code_version)}</code></li></ul>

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
