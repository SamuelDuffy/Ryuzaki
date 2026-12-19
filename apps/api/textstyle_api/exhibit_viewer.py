"""The exhibit package's static viewer (review platform RP09).

`render(manifest, manifest_sha256, payload)` returns `viewer.html`: one read-only page built
from the manifest alone. It has no script, inline styles only, and a Content-Security-Policy
(`default-src 'none'`) so opening it makes no network request. Included PNG/JPEG originals and
preview derivatives are inlined as `data:` images, each labelled original or derivative. Other
included files (message exhibits, logs) are linked by their package path and never rendered,
so the page never shows message text. Every value is escaped. The page is a fixed function of
the manifest, so the same manifest always gives the same bytes.
"""

from __future__ import annotations

import base64
import contextlib
import json
from html import escape
from typing import Any

VIEWER_REVISION = "exhibit-viewer-v1"
_INLINE_TYPES = {"image/png", "image/jpeg"}
_INLINE_MAX = 4 << 20

_CSS = """
:root{--bg:#fff;--fg:#1c1f23;--muted:#5d6670;--line:#d9dde2;--soft:#f4f6f8;--warn:#8a4b00}
@media (prefers-color-scheme:dark){:root{--bg:#15181b;--fg:#e6e9ec;--muted:#9aa4ae;
--line:#2f353b;--soft:#1d2125;--warn:#f0b35c}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);
font:14px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:1180px;margin:0 auto;padding:24px 16px 48px}
h1{font-size:20px;margin:0 0 4px}h2{font-size:16px;margin:28px 0 8px}
h3{font-size:14px;margin:18px 0 6px}p{margin:4px 0}
.muted{color:var(--muted)}.warn{color:var(--warn)}
code,.mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;
overflow-wrap:anywhere}
table{border-collapse:collapse;width:100%;margin:6px 0 12px}
th,td{text-align:left;vertical-align:top;padding:5px 8px;border-bottom:1px solid var(--line)}
th{font-weight:600;color:var(--muted);font-size:12px}
section.item{border-top:1px solid var(--line);margin-top:20px;padding-top:4px}
dl{display:grid;grid-template-columns:max-content 1fr;gap:3px 14px;margin:6px 0}
dt{color:var(--muted)}dd{margin:0;overflow-wrap:anywhere}
figure{margin:8px 0;display:inline-block;max-width:100%}
figure img{max-width:100%;height:auto;border:1px solid var(--line);background:var(--soft)}
figcaption{font-size:12px;color:var(--muted)}
pre{background:var(--soft);padding:8px;overflow:auto;font-size:12px;max-height:360px}
.label{font-size:11px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted)}
"""


def _e(v: Any) -> str:
    return escape("" if v is None else str(v), quote=True)


def _locator(ref: dict[str, Any]) -> str:
    loc = ref.get("locator") or {}
    kind = loc.get("kind")
    if kind == "message":
        return f"message row {loc.get('row_index')}"
    if kind == "record":
        line = loc.get("source_line")
        return f"record {loc.get('record_index')}" + (f" (line {line})" if line else "")
    if kind == "page":
        return f"page {loc.get('page_index')}"
    if kind == "image":
        return "image region" if loc.get("region") else "whole image"
    if kind == "whole":
        return "whole file"
    return str(kind)


def _audit(refs: list[dict[str, Any]]) -> str:
    if not refs:
        return '<p class="muted">No entries.</p>'
    rows = "".join(
        f"<tr><td>{_e(r['seq'])}</td><td>{_e(r['event'])}</td>"
        f'<td class="mono">{_e(r["entry_sha256"])}</td></tr>'
        for r in refs
    )
    return (
        '<table><thead><tr><th scope="col">Trail position</th><th scope="col">Event</th>'
        f'<th scope="col">Entry SHA-256</th></tr></thead><tbody>{rows}</tbody></table>'
    )


def _img(path: str, payload: dict[str, bytes], media_type: str, caption: str) -> str:
    data = payload.get(path)
    if data is None or media_type not in _INLINE_TYPES or len(data) > _INLINE_MAX:
        return (
            f'<p><a href="{_e(path)}">{_e(path)}</a> <span class="muted">({_e(caption)})</span></p>'
        )
    uri = f"data:{media_type};base64,{base64.b64encode(data).decode('ascii')}"
    return (
        f'<figure><img src="{uri}" alt="{_e(caption)}">'
        f"<figcaption>{_e(caption)} · <code>{_e(path)}</code></figcaption></figure>"
    )


def _review_cell(rv: dict[str, Any]) -> str:
    parts = [
        {"needs_follow_up": "Follow-up", "not_relevant": "Not relevant"}.get(
            rv.get("state") or "", "Reviewed" if rv.get("state") == "reviewed" else "Unreviewed"
        )
    ]
    if rv.get("bookmarked"):
        parts.append("bookmarked")
    if rv.get("tags"):
        parts.append(f"{len(rv['tags'])} tag{'s' if len(rv['tags']) != 1 else ''}")
    return " · ".join(parts)


def _item_row(it: dict[str, Any]) -> str:
    ref = it["ref"]
    rv = it["review"]
    crumb = rv.get("breadcrumb")
    found = (
        f"search, result {crumb['rank']}"
        if crumb and crumb.get("rank")
        else ("search" if crumb else "—")
    )
    orig = it["original"]["status"].replace("_", " ")
    status = it["status"] + (f" ({it['reason']})" if it.get("reason") else "")
    return (
        f'<tr><td><a href="#item-{it["index"]}">{it["index"] + 1}</a></td>'
        f"<td>{_e(ref['file_id'])}</td><td>{_e(it.get('kind') or 'unknown')}</td>"
        f"<td>{_e(_locator(ref))}</td><td>{_e(status)}</td><td>{_e(_review_cell(rv))}</td>"
        f"<td>{_e(found)}</td><td>{len(rv.get('notes') or [])}</td><td>{_e(orig)}</td></tr>"
    )


def _breadcrumb(c: dict[str, Any]) -> str:
    query = (
        f"<code>{_e(c['query'])}</code>"
        if c.get("query") is not None
        else f'<span class="muted">not included (SHA-256 <code>{_e(c["query_sha256"])}</code>, '
        f"{_e(c['query_length'])} characters)</span>"
    )
    return (
        "<h3>Found by search</h3><dl>"
        f'<dt>Search run</dt><dd class="mono">{_e(c["search_id"])}</dd>'
        f"<dt>Query</dt><dd>{query}</dd>"
        f"<dt>Rank</dt><dd>{_e(c.get('rank') or 'not a hit (bookmarked from the run)')}</dd>"
        f'<dt>Scope</dt><dd class="mono">{_e(_compact(c["scope"]))}</dd>'
        f'<dt>Filters</dt><dd class="mono">{_e(_compact(c["filters"]))}</dd>'
        f'<dt>Snapshot</dt><dd class="mono">{_e(c["snapshot_id"])}</dd>'
        f'<dt>Index revision</dt><dd class="mono">{_e(c["index_revision"])}</dd>'
        f"<dt>Run at</dt><dd>{_e(c['created_at'])}</dd></dl>" + _audit(c.get("audit") or [])
    )


def _compact(v: Any) -> str:
    if isinstance(v, dict):
        return ", ".join(f"{k}={_compact(x)}" for k, x in sorted(v.items()) if x not in ([], None))
    if isinstance(v, list):
        return "[" + ", ".join(_compact(x) for x in v) + "]"
    return str(v)


def _notes(notes: list[dict[str, Any]]) -> str:
    if not notes:
        return ""
    rows = []
    for n in notes:
        body = (
            _e(n["body"])
            if n.get("body") is not None
            else f'<span class="muted">not included ({_e(n["body_length"])} characters, '
            f"SHA-256 <code>{_e(n['body_sha256'])}</code>)</span>"
        )
        anchor = _locator(n["anchor"]["ref"]) + (" · text span" if n["anchor"].get("span") else "")
        stale = " · stale anchor" if n.get("stale") else ""
        rows.append(
            f'<tr><td class="mono">{_e(n["note_id"][:12])}</td><td>{_e(anchor)}{stale}</td>'
            f"<td>{_e(n['rev'])}</td><td>{_e(n['updated'])}</td><td>{body}</td></tr>"
        )
    return (
        '<h3>Notes</h3><table><thead><tr><th scope="col">Note</th><th scope="col">Anchor</th>'
        '<th scope="col">Revision</th><th scope="col">Updated</th><th scope="col">Text</th>'
        f"</tr></thead><tbody>{''.join(rows)}</tbody></table>"
    )


def _derivatives(ds: list[dict[str, Any]], payload: dict[str, bytes]) -> str:
    if not ds:
        return ""
    out = ['<h3>Derivatives <span class="label">not the original</span></h3>']
    rows = []
    for d in ds:
        engine = " ".join(x for x in (d.get("engine"), d.get("engine_version")) if x)
        rows.append(
            f"<tr><td>{_e(d['label'])}</td><td>{_e(d['status'])}</td>"
            f'<td class="mono">{_e(d["derivative_sha256"])}</td><td>{_e(engine or "—")}</td>'
            f"<td>{'included' if d['included'] else 'not included'}</td></tr>"
        )
    out.append(
        '<table><thead><tr><th scope="col">Derivative</th><th scope="col">Status</th>'
        '<th scope="col">SHA-256</th><th scope="col">Engine</th><th scope="col">Bytes</th>'
        f"</tr></thead><tbody>{''.join(rows)}</tbody></table>"
    )
    for d in ds:
        if not (d["included"] and d.get("path")):
            continue
        if d["kind"] == "redacted":
            out.append(_redacted(d, payload))
        else:
            out.append(_img(d["path"], payload, "image/png", d["label"]))
    return "".join(out)


def _redacted(d: dict[str, Any], payload: dict[str, bytes]) -> str:
    """An approved redacted copy (RP10), shown in place of the original: text and record copies
    as escaped text, an image copy inlined. Labelled, with what it was made from."""
    r = d["redaction"]
    head = (
        f'<h3 class="warn">{_e(r["label"])}</h3><dl>'
        f"<dt>Made from</dt><dd>exhibit {_e(r['original_file_id'])}, SHA-256 "
        f"<code>{_e(r['original_file_sha256'])}</code> (the original, not shown here)</dd>"
        f'<dt>Copy SHA-256</dt><dd class="mono">{_e(d["derivative_sha256"])}</dd>'
        f"<dt>Leakage checks</dt><dd>{'all passed' if r['passed'] else 'failed'} "
        f"({_e(r['n_checks'])} checks, revision {_e(r['check_revision'])}), report "
        f"<code>{_e(r['report_sha256'])}</code></dd>"
        f'<dt>Instructions and report</dt><dd><a href="{_e(r["sidecar_path"])}">'
        f"{_e(r['sidecar_path'])}</a></dd>"
        + (
            f"<dt>Approval</dt><dd>trail position {_e(r['approval_audit']['seq'])}, "
            f"<code>{_e(r['approval_audit']['entry_sha256'])}</code></dd>"
            if r.get("approval_audit")
            else ""
        )
        + "</dl>"
    )
    if r["target"] == "image":
        return head + _img(d["path"], payload, "image/png", d["label"])
    data = payload.get(d["path"], b"")
    if len(data) > _INLINE_MAX:
        return head + f'<p><a href="{_e(d["path"])}">{_e(d["path"])}</a></p>'
    text = data.decode("utf-8", errors="replace")
    if r["target"] == "record":
        with contextlib.suppress(ValueError):
            text = _pretty(json.loads(text))
    return (
        head + f'<figure><pre aria-label="{_e(d["label"])}">{_e(text)}</pre>'
        f"<figcaption>{_e(d['label'])} · <code>{_e(d['path'])}</code></figcaption></figure>"
    )


def _item(it: dict[str, Any], payload: dict[str, bytes]) -> str:
    ref = it["ref"]
    ex = it["exhibit"]
    src = ex.get("in_snapshot") or {}
    o = it["original"]
    if o["status"] == "included":
        if o.get("media_type") in _INLINE_TYPES:
            original = _img(o["path"], payload, o["media_type"], "Original exhibit bytes")
        else:
            original = (
                f'<p>Included as <a href="{_e(o["path"])}">{_e(o["path"])}</a> '
                '<span class="muted">(not shown here)</span></p>'
            )
    elif o["status"] == "unavailable":
        original = (
            f'<p class="warn">Requested but unavailable ({_e(o.get("reason"))}). Kept as a '
            f"reference: exhibit {_e(o['file_id'])}, SHA-256 "
            f"<code>{_e(o['file_sha256'])}</code>.</p>"
        )
    else:
        original = '<p class="muted">Not included (reference only).</p>'
    rv = it["review"]
    tags = ", ".join(t.get("tag") or t["tag_id"][:12] for t in rv.get("tags") or [])
    return (
        f'<section class="item" id="item-{it["index"]}" aria-labelledby="item-{it["index"]}-h">'
        f'<h2 id="item-{it["index"]}-h">Item {it["index"] + 1}: {_e(ref["file_id"])}, '
        f"{_e(_locator(ref))}</h2><dl>"
        f'<dt>Artifact id</dt><dd class="mono">{_e(it["artifact_id"])}</dd>'
        f"<dt>Type</dt><dd>{_e(it.get('kind') or 'unknown')}</dd>"
        f"<dt>Status</dt><dd>{_e(it['status'])}"
        f"{' (' + _e(it['reason']) + ')' if it.get('reason') else ''}</dd>"
        f'<dt>Exhibit SHA-256</dt><dd class="mono">{_e(ref["file_sha256"])}</dd>'
        f'<dt>Reading revision</dt><dd class="mono">{_e(ref["parse_revision"])}</dd>'
        f"<dt>In the case now</dt><dd>{'yes' if src else 'no'}"
        f"{', ' + _e(ex.get('media_type')) if ex.get('media_type') else ''}"
        f"{', ' + _e(ex.get('n_bytes')) + ' bytes' if ex.get('n_bytes') is not None else ''}</dd>"
        f"<dt>Review</dt><dd>{_e(_review_cell(rv))} (revision {_e(rv.get('rev', 0))})</dd>"
        + (f"<dt>Tags</dt><dd>{_e(tags)}</dd>" if tags else "")
        + (
            f"<dt>Case export entry</dt><dd>{_e(it['export_index'] + 1)}</dd>"
            if it.get("export_index") is not None
            else ""
        )
        + "</dl><h3>Original</h3>"
        + original
        + (_breadcrumb(rv["breadcrumb"]) if rv.get("breadcrumb") else "")
        + _notes(rv.get("notes") or [])
        + _derivatives(it.get("derivatives") or [], payload)
        + '<h3>Provenance</h3><p class="muted">Trail entries that added or deleted the exhibit.</p>'
        + _audit([*ex.get("added", []), *ex.get("deleted", [])])
        + '<h3>Item audit</h3><p class="muted">Viewings, review operations and note events.</p>'
        + _audit(it.get("audit") or [])
        + "</section>"
    )


def _results(export: dict[str, Any] | None) -> str:
    if not export:
        return ""
    rows = []
    blocks = []
    for x in export.get("items", []):
        result = x.get("result") or {}
        rows.append(
            f"<tr><td>{x['index'] + 1}</td><td>{_e(x['kind'])}</td><td>{_e(x['status'])}"
            f"{' (' + _e(x['reason']) + ')' if x.get('reason') else ''}</td>"
            f"<td>{_e(x['observation_class'])}</td>"
            f'<td class="mono">{_e(result.get("result_id", "—"))}</td></tr>'
        )
        if x["kind"] != "message":
            blocks.append(
                f"<details><summary>Entry {x['index'] + 1}: {_e(x['kind'])} result</summary>"
                f"<pre>{_e(_pretty(x))}</pre></details>"
            )
    return (
        '<h2 id="results">Case export (selected messages and analysis results)</h2>'
        '<p class="muted">The Phase 01 export, embedded unchanged: ids, hashes, counts and codes, '
        "never message text.</p>"
        '<table><thead><tr><th scope="col">Entry</th><th scope="col">Kind</th>'
        '<th scope="col">Status</th><th scope="col">Observation class</th>'
        f'<th scope="col">Result id</th></tr></thead><tbody>{"".join(rows)}</tbody></table>'
        + "".join(blocks)
    )


def _pretty(v: Any) -> str:
    return json.dumps(v, indent=1, sort_keys=True, ensure_ascii=False)


def render(manifest: dict[str, Any], manifest_sha256: str, payload: dict[str, bytes]) -> bytes:
    pol = manifest["policy"]
    items = manifest["items"]
    included = [*pol["included"]]
    if pol["n_originals"]:
        included.append(f"original bytes of {pol['n_originals']} item(s)")
    if pol["n_previews"]:
        included.append(f"preview derivatives of {pol['n_previews']} item(s)")
    if pol.get("n_redacted"):
        included.append(f"redacted copies of {pol['n_redacted']} item(s)")
    shown = ", ".join(i.replace("_", " ") for i in included)
    excl = "".join(
        f"<tr><td>{_e(x['what'].replace('_', ' '))}</td><td>{_e(x['n_items'])}</td>"
        f"<td>{_e(x['rule'])}</td></tr>"
        for x in pol["excluded"]
    )
    files = "".join(
        f'<tr><td><a href="{_e(f["path"])}">{_e(f["path"])}</a></td><td>{_e(f["label"])}</td>'
        f'<td class="mono">{_e(f["sha256"])}</td><td>{_e(f["n_bytes"])}</td></tr>'
        for f in manifest["files"]
    )
    text_note = (
        '<p class="warn">This package holds message text inside included original exhibit '
        "bytes. They are linked below, not shown on this page.</p>"
        if pol["contains_message_text"]
        else "<p>This package holds no message text.</p>"
    ) + (
        '<p class="warn">Redacted copies are shown in place of the originals, labelled '
        "&quot;Redacted copy — not the original&quot;. Any text in them is the redacted text.</p>"
        if pol.get("n_redacted")
        else ""
    )
    csp = (
        "default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'; "
        "form-action 'none'"
    )
    html = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        f'<meta http-equiv="Content-Security-Policy" content="{csp}">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="referrer" content="no-referrer">'
        f"<title>Exhibit package {_e(manifest['case_id'][:8])}</title>"
        f"<style>{_CSS}</style></head><body><main>"
        f'<h1>Exhibit package</h1><p class="muted">Read-only offline view of '
        f"<code>manifest.json</code>. Case <code>{_e(manifest['case_id'])}</code>, snapshot "
        f"<code>{_e(manifest['snapshot']['snapshot_id'])}</code>.</p>"
        f'<dl><dt>Manifest SHA-256</dt><dd class="mono" data-testid="manifest-sha256">'
        f"{_e(manifest_sha256)}</dd>"
        f"<dt>Package version</dt><dd>{_e(manifest['package_version'])}</dd>"
        f"<dt>Items</dt><dd>{len(items)}</dd>"
        f"<dt>Selection</dt><dd>{_e(manifest['selection']['mode'])}, SHA-256 "
        f"<code>{_e(manifest['selection']['selection_sha256'])}</code></dd></dl>"
        + text_note
        + "<p>Verify offline: <code>python -m textstyle_api.exhibit_verify &lt;package&gt; "
        "--expect-manifest-sha256 &lt;hash from the case history&gt;</code></p>"
        "<h2>Included and excluded</h2>"
        f"<p>Included: {_e(shown or 'metadata only')}.</p>"
        '<table aria-label="Excluded from this package"><thead><tr><th scope="col">Excluded</th>'
        '<th scope="col">Items</th><th scope="col">Rule</th></tr></thead>'
        f"<tbody>{excl}</tbody></table>"
        '<h2>Items</h2><table aria-label="Exhibit items"><thead><tr><th scope="col">#</th>'
        '<th scope="col">Exhibit</th><th scope="col">Type</th><th scope="col">Locator</th>'
        '<th scope="col">Status</th><th scope="col">Review</th><th scope="col">Found by</th>'
        '<th scope="col">Notes</th><th scope="col">Original</th></tr></thead><tbody>'
        + "".join(_item_row(it) for it in items)
        + "</tbody></table>"
        + "".join(_item(it, payload) for it in items)
        + _results(manifest.get("export"))
        + "<h2>Files</h2>"
        + (
            '<table aria-label="Package files"><thead><tr><th scope="col">Path</th>'
            '<th scope="col">Label</th><th scope="col">SHA-256</th><th scope="col">Bytes</th>'
            f"</tr></thead><tbody>{files}</tbody></table>"
            if files
            else '<p class="muted">No original or derivative bytes: references only.</p>'
        )
        + f"<h2>Limits</h2><p>{_e(manifest['limits'])}</p>"
        "</main></body></html>\n"
    )
    return html.encode("utf-8")
