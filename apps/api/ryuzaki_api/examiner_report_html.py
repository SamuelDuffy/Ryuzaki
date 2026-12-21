"""The printable page of an issued examiner report (FF12).

`render(document, files)` returns `report.html`: one read-only page built from the report
document alone. No script, inline styles, and a Content-Security-Policy (`default-src 'none'`)
so opening it makes no network request; it prints as a plain document (print CSS). Included
PNG/JPEG originals and previews of cited records are inlined as `data:` images, each labelled
original or derivative; every other file is linked by its path in the report folder, and each
citation links to its item in the exhibit package's offline viewer. Every value is escaped.
"""

from __future__ import annotations

import base64
from html import escape
from typing import Any

from .exhibit_viewer import _locator

RENDERER_REVISION = "examiner-report-html-v1"
_INLINE = {"image/png", "image/jpeg"}
_INLINE_MAX = 4 << 20

_CSS = """
:root{--bg:#fff;--fg:#1c1f23;--muted:#5d6670;--line:#d9dde2;--soft:#f4f6f8;--warn:#8a4b00}
@media (prefers-color-scheme:dark){:root{--bg:#15181b;--fg:#e6e9ec;--muted:#9aa4ae;
--line:#2f353b;--soft:#1d2125;--warn:#f0b35c}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);
font:14px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:980px;margin:0 auto;padding:28px 16px 56px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:17px;margin:30px 0 8px;padding-top:6px;
border-top:1px solid var(--line)}h3{font-size:15px;margin:20px 0 6px}p{margin:4px 0}
.muted{color:var(--muted)}.warn{color:var(--warn)}.label{font-size:11px;
text-transform:uppercase;letter-spacing:.04em;color:var(--muted);margin-top:10px}
code,.mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;
overflow-wrap:anywhere}
table{border-collapse:collapse;width:100%;margin:6px 0 12px}
th,td{text-align:left;vertical-align:top;padding:5px 8px;border-bottom:1px solid var(--line)}
th{font-weight:600;color:var(--muted);font-size:12px}
dl{display:grid;grid-template-columns:max-content 1fr;gap:3px 14px;margin:6px 0}
dt{color:var(--muted)}dd{margin:0;overflow-wrap:anywhere}
.prose{white-space:pre-wrap}
section.finding,section.record{break-inside:avoid;page-break-inside:avoid;margin-top:14px}
figure{margin:8px 0;display:inline-block;max-width:100%}
figure img{max-width:100%;max-height:320px;height:auto;border:1px solid var(--line)}
figcaption{font-size:12px;color:var(--muted)}
@media print{:root{--bg:#fff;--fg:#000;--muted:#444;--line:#bbb;--warn:#000}
main{max-width:none;padding:0}a{color:inherit;text-decoration:none}
h2{break-after:avoid}.noprint{display:none}}
"""

_STATUS = {"available": "Resolves", "unavailable": "Does not resolve"}
_REVIEW = {
    None: "Not reviewed",
    "reviewed": "Reviewed",
    "needs_follow_up": "Needs follow-up",
    "not_relevant": "Not relevant",
}


def _e(v: Any) -> str:
    return escape("" if v is None else str(v), quote=True)


def _record_label(r: dict[str, Any]) -> str:
    return f"R{r['index'] + 1}"


def _status(r: dict[str, Any]) -> str:
    if r["status"] == "available":
        return "Resolves"
    return f'<span class="warn">Does not resolve: {_e(r.get("detail") or r.get("reason"))}</span>'


def _review(r: dict[str, Any]) -> str:
    rv = r.get("review") or {}
    parts = [_REVIEW.get(rv.get("state"), str(rv.get("state")))]
    if rv.get("bookmarked"):
        parts.append("bookmarked")
    if rv.get("tags"):
        parts.append(f"{len(rv['tags'])} tag{'s' if len(rv['tags']) != 1 else ''}")
    return _e(", ".join(parts))


def _original_cell(r: dict[str, Any]) -> str:
    o = r["original"]
    if o["status"] == "included":
        return f'<a href="exhibit/{_e(o["path"])}">{_e(o["path"])}</a>'
    if o["status"] == "unavailable":
        return '<span class="warn">Requested, unavailable</span>'
    return "Not included (reference only)"


def _finding(f: dict[str, Any], records: list[dict[str, Any]]) -> str:
    x = f["finding"]
    n = f["number"]
    rows = "".join(
        f'<tr><td><a href="#record-{records[i]["index"]}">{_record_label(records[i])}</a></td>'
        f"<td>{_e(records[i]['ref']['file_id'])}</td>"
        f"<td>{_e(records[i].get('artifact_kind') or 'unknown')}</td>"
        f"<td>{_e(_locator(records[i]['ref']))}</td>"
        f"<td>{_status(records[i])}</td><td>{_review(records[i])}</td>"
        f'<td><a href="exhibit/{_e(records[i]["viewer_anchor"])}">package item</a></td></tr>'
        for i in f["record_indexes"]
    )
    lead = (
        f'<p class="muted">Started from the promoted lead review <code>'
        f"{_e(x['from_lead_review'])}</code>; the statement is the examiner's own.</p>"
        if x.get("from_lead_review")
        else ""
    )
    oq = (
        f'<p class="label">Open questions</p><p class="prose">{_e(x["open_questions"])}</p>'
        if x.get("open_questions")
        else ""
    )
    return (
        f'<section class="finding" id="finding-{n}" aria-labelledby="finding-{n}-h">'
        f'<h3 id="finding-{n}-h">Finding {n}</h3>'
        f'<p class="prose">{_e(x["statement"])}</p>'
        f'<p class="label">Rationale</p><p class="prose">{_e(x["rationale"])}</p>'
        f'<p class="label">Uncertainty</p><p class="prose">{_e(x["uncertainty"])}</p>'
        f"{oq}{lead}"
        f'<table aria-label="Citations of finding {n}"><thead><tr>'
        '<th scope="col">Record</th><th scope="col">Exhibit</th><th scope="col">Type</th>'
        '<th scope="col">Position</th><th scope="col">Status at issue</th>'
        '<th scope="col">Disposition</th><th scope="col">Offline</th></tr></thead>'
        f"<tbody>{rows}</tbody></table>"
        f'<p class="muted">Revision {_e(f["revision"])}, saved {_e(f["saved_at"])}</p>'
        "</section>"
    )


def _notes(r: dict[str, Any], with_text: bool) -> str:
    notes = (r.get("review") or {}).get("notes") or []
    if not notes:
        return '<p class="muted">No notes.</p>'
    out = []
    for nt in notes:
        stale = " (its anchor changed since)" if nt.get("stale") else ""
        if with_text and nt.get("body") is not None:
            out.append(f'<p class="prose">{_e(nt["body"])}</p><p class="muted">{stale}</p>')
        else:
            out.append(
                f'<p class="muted">Note not included: SHA-256 <code>{_e(nt["body_sha256"])}'
                f"</code>, {_e(nt['body_length'])} characters{stale}.</p>"
            )
    return "".join(out)


def _image(path: str, data: bytes | None, media: str | None, caption: str) -> str:
    if data is None or media not in _INLINE or len(data) > _INLINE_MAX:
        return ""
    b64 = base64.b64encode(data).decode("ascii")
    return (
        f'<figure><img src="data:{_e(media)};base64,{b64}" alt="{_e(caption)}">'
        f"<figcaption>{_e(caption)}: <code>{_e(path)}</code></figcaption></figure>"
    )


def _record(r: dict[str, Any], files: dict[str, bytes], with_text: bool) -> str:
    ref = r["ref"]
    o = r["original"]
    imgs = ""
    if o["status"] == "included":
        imgs += _image(
            o["path"],
            files.get(f"exhibit/{o['path']}"),
            o.get("media_type"),
            "Original exhibit bytes",
        )
    ders = []
    for d in r.get("derivatives") or []:
        if not d.get("included") or not d.get("path"):
            continue
        ders.append(
            f'<li>{_e(d["label"])}: <a href="exhibit/{_e(d["path"])}">{_e(d["path"])}</a></li>'
        )
        if d["kind"] == "preview":
            imgs += _image(d["path"], files.get(f"exhibit/{d['path']}"), "image/png", d["label"])
    der_html = f"<ul>{''.join(ders)}</ul>" if ders else '<p class="muted">None included.</p>'
    return (
        f'<section class="record" id="record-{r["index"]}" aria-labelledby="record-{r["index"]}-h">'
        f'<h3 id="record-{r["index"]}-h">{_record_label(r)}: exhibit {_e(ref["file_id"])}, '
        f"{_e(_locator(ref))}</h3>"
        f"<dl><dt>Status at issue</dt><dd>{_status(r)}</dd>"
        f"<dt>Type</dt><dd>{_e(r.get('artifact_kind') or 'unknown')}</dd>"
        f"<dt>Cited by</dt><dd>{_e(', '.join(f'Finding {n}' for n in r['cited_by']))}</dd>"
        f'<dt>Exhibit SHA-256</dt><dd class="mono">{_e(ref["file_sha256"])}</dd>'
        f'<dt>Reading revision</dt><dd class="mono">{_e(ref["parse_revision"])}</dd>'
        f'<dt>Reference id</dt><dd class="mono">{_e(r["artifact_id"])}</dd>'
        f"<dt>Disposition</dt><dd>{_review(r)}</dd>"
        f"<dt>Original</dt><dd>{_original_cell(r)}</dd>"
        f'<dt>In the package</dt><dd><a href="exhibit/{_e(r["viewer_anchor"])}">'
        f"exhibit/{_e(r['viewer_anchor'])}</a></dd></dl>"
        f'<p class="label">Derivatives (not the original)</p>{der_html}'
        f'<p class="label">Examiner notes</p>{_notes(r, with_text)}'
        f"{imgs}</section>"
    )


def render(doc: dict[str, Any], files: dict[str, bytes]) -> bytes:
    """`report.html` for a report document (`files`: the report's other files, by path)."""
    inc = doc["inclusions"]
    m = doc["method"]
    records = doc["records"]
    shown = [
        f"note text ({inc['n_notes']} notes)" if inc["note_text"] else "",
        f"{inc['n_originals']} original exhibits" if inc["n_originals"] else "",
        f"{inc['n_previews']} previews" if inc["n_previews"] else "",
        f"{inc['n_redacted']} redacted copies" if inc["n_redacted"] else "",
    ]
    included = ", ".join(s for s in shown if s) or "findings and references only"
    excl = "".join(
        f"<tr><td>{_e(x['what'].replace('_', ' '))}</td><td>{_e(x['n_items'])}</td>"
        f"<td>{_e(x['rule'])}</td></tr>"
        for x in inc["excluded"]
    )
    unavailable = (
        f'<p class="warn" role="note">{_e(doc["n_unavailable"])} cited record'
        f"{'s' if doc['n_unavailable'] != 1 else ''} did not resolve in the case when this "
        "report was issued. Each is listed with its reason; the examiner issued the report "
        "with them listed.</p>"
        if doc["n_unavailable"]
        else ""
    )
    message = (
        '<p class="warn">An included original holds message text.</p>'
        if inc["contains_message_text"]
        else "<p>No message text is copied into this report.</p>"
    )
    csp = (
        "default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'; "
        "form-action 'none'"
    )
    exp = m["export"]
    html = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        f'<meta http-equiv="Content-Security-Policy" content="{csp}">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="referrer" content="no-referrer">'
        f"<title>Examiner report {_e(doc['report_id'][:12])}</title>"
        f"<style>{_CSS}</style></head><body><main>"
        f"<h1>Examiner report: {_e(doc['case_name'])}</h1>"
        f'<p class="muted">Investigator findings with their cited records. Issued '
        f"{_e(doc['issued_at'])} (UTC).</p>"
        f"<dl><dt>Case</dt><dd><code>{_e(doc['case_id'])}</code></dd>"
        f'<dt>Report</dt><dd class="mono" data-testid="report-id">{_e(doc["report_id"])}</dd>'
        f"<dt>Snapshot</dt><dd><code>{_e(doc['snapshot']['snapshot_id'])}</code></dd>"
        f"<dt>Findings</dt><dd>{len(doc['findings'])}</dd>"
        f"<dt>Cited records</dt><dd>{len(records)}</dd>"
        f"<dt>Exhibit package</dt><dd>manifest SHA-256 <code>"
        f"{_e(doc['exhibit']['manifest_sha256'])}</code></dd></dl>"
        f"{unavailable}{message}"
        '<p class="noprint">Verify offline: <code>python -m ryuzaki_api.report_verify '
        "&lt;report.zip&gt; --expect-package-sha256 &lt;hash from the case history&gt;</code>. "
        "Follow a citation: its &quot;package item&quot; link opens the record in "
        "<code>exhibit/viewer.html</code>.</p>"
        "<h2>What the report includes</h2>"
        f"<p>Included: {_e(included)}.</p>"
        '<table aria-label="Left out of this report"><thead><tr><th scope="col">Left out</th>'
        '<th scope="col">Records</th><th scope="col">Rule</th></tr></thead>'
        f"<tbody>{excl}</tbody></table>"
        "<h2>Findings</h2>"
        + "".join(_finding(f, records) for f in doc["findings"])
        + "<h2>Cited records</h2>"
        + "".join(_record(r, files, inc["note_text"]) for r in records)
        + "<h2>Method</h2><dl>"
        f"<dt>Report</dt><dd>{_e(m['report_version'])}, {_e(m['renderer_revision'])}</dd>"
        f"<dt>Citations</dt><dd>{_e(m['citation_contract'])} (shared resolver)</dd>"
        f"<dt>Exhibit package</dt><dd>{_e(m['exhibit_package_version'])}, "
        f"{_e(m['viewer_revision'])}, {_e(m['preview_revision'])}</dd>"
        f"<dt>Readers</dt><dd>parser {_e(exp['parser_version'])}, projection "
        f"{_e(exp['projection_revision'])}, timeline {_e(exp['timeline_revision'])}</dd>"
        f"<dt>Build</dt><dd>{_e(exp['build_id'])}, API {_e(exp['api_version'])}</dd></dl>"
        f"<h2>Limits</h2><p>{_e(doc['limits'])}</p>"
        "</main></body></html>\n"
    )
    return html.encode("utf-8")
