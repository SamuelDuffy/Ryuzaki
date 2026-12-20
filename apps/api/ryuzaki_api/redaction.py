"""Redacted derivatives and leakage checks (review platform RP10).

A redaction is a derivative of kind `redacted` in the RP04 derivative store: one sanitized copy
of one artifact, made from declared instructions, while the original is never written to.

- a message: UTF-16 spans of its audited view (bound to the view's hash), each replaced by a
  fixed placeholder;
- a record: column names, every named cell replaced;
- a whole image: polygons in original pixels, every touched pixel overwritten and the PNG
  rewritten with no ancillary chunk (EXIF, text and the rest are dropped).

Storage, inside the case directory (deleted with the case):

    <case>/derivatives/<id>.state.json                 the derivative-store record (RP04)
    <case>/derivatives/<id>.redaction.json             source ref, instructions, latest report
    <case>/derivatives/redacted/<file_id>/<id>.bin     the sanitized bytes

The bytes go with their exhibit (`cases.delete_file` removes `derivatives/*/<file_id>`) and on
revoke; the record and the instructions stay as provenance.

Leakage checks run when the copy is made, again on approval (a failure blocks it with 409
`leakage_check_failed`), on demand and before every export. The redacted values are re-read from
the original for each run and held in memory only; the report holds counts and fixed text.

Routes (all `no-store`):
- `POST /v1/cases/{id}/redactions {ref, spans | fields | regions}` makes a pending copy
  (`derivative_added`) and returns it with its report.
- `GET /v1/cases/{id}/redactions[?artifact_id=]` lists them (metadata and reports only).
- `POST .../redactions/{derivative_id}/check` runs the checks again.
- `POST .../redactions/{derivative_id}/content` (text or cells) and `.../image` (PNG bytes): the
  copy itself, recorded as `content_viewed` (with `derivative_kind: redacted`) first.
- `POST .../redactions/{derivative_id}/export`: an approved copy as one canonical JSON package,
  checked again and recorded as `case_exported` before it is returned.
Approval and revocation are the derivative store's own routes.
"""

from __future__ import annotations

import base64
import csv
import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any

from fastapi import Query, Response
from pydantic import ValidationError
from ryuzaki_core.ingest.image_preview import PreviewError
from ryuzaki_core.ingest.image_redact import (
    REDACT_REVISION,
    check_regions,
    chunk_types,
    contains,
    coverage,
    meets,
    redact_png,
    union,
)
from ryuzaki_core.redaction import (
    REDACTION_REVISION,
    SpanError,
    checked_values,
    count_in_bytes,
    count_values,
    redact_cells,
    redact_spans,
)
from ryuzaki_core.schemas.artifacts import ArtifactRef, ImageLocator, RecordLocator
from ryuzaki_core.schemas.evidence import DIGEST_ID_PATTERN, digest_id
from ryuzaki_core.search.query import Phrase, compile_sql, evaluate
from ryuzaki_core.search.text import tokenize

from . import derivatives, search_index
from .artifacts_routes import _kept_bytes, _record_cells
from .audit import canonical, sha256_hex
from .case_manifest import resolve_ref
from .cases import (
    CaseIdPath,
    CaseStore,
    Store,
    _audit_failed,
    _get,
    _write_atomic,
    _write_new,
    cases_router,
)
from .derivatives import DerivativeIdPath
from .errors import ApiError, error_responses
from .evidence_events import _load
from .lab import RetentionAck, enforce_retention
from .routes import Services, Svc
from .transport_redaction import (
    LeakageCheck,
    LeakageReport,
    RedactedCell,
    RedactedContent,
    Redaction,
    RedactionInstructions,
    RedactionList,
    RedactionRequest,
    RedactionTarget,
)
from .transport_search import DerivativeRecord

CHECK_REVISION = "1"
"""Bump when the checks or their report change: old reports then read as another revision."""
EXPORT_SCHEMA = "redacted-export-v1"
METHOD = "redaction"
ENGINE = "ryuzaki_api.redaction"
_MEDIA = {
    "message": "text/plain; charset=utf-8",
    "record": "application/json",
    "image": "image/png",
}
EXPORT_LIMITS = (
    "A redacted copy of one artifact. The original is unchanged and is not included: it is "
    "named by its exhibit, SHA-256 and parse revision. The instructions are positions only. "
    "The leakage report lists what was checked; a check is evidence that the listed places "
    "hold none of the redacted values, not that no other identifying content remains."
)


# -- storage ----------------------------------------------------------------------------------


def _meta_path(store: CaseStore, case_id: str, derivative_id: str) -> Path:
    return derivatives.derivatives_dir(store, case_id) / f"{derivative_id}.redaction.json"


def _content_path(store: CaseStore, case_id: str, file_id: str, derivative_id: str) -> Path:
    d = derivatives.derivatives_dir(store, case_id) / "redacted" / file_id
    return d / f"{derivative_id}.bin"


@dataclass
class _Meta:
    source: ArtifactRef
    target: RedactionTarget
    instructions: RedactionInstructions
    n_bytes: int
    report: LeakageReport | None = None

    def dump(self) -> bytes:
        return canonical(
            {
                "source": self.source.model_dump(mode="json"),
                "target": self.target,
                "instructions": self.instructions.model_dump(mode="json"),
                "n_bytes": self.n_bytes,
                "report": self.report.model_dump(mode="json") if self.report else None,
            }
        ).encode()


def _read_meta(store: CaseStore, case_id: str, derivative_id: str) -> _Meta | None:
    try:
        raw = json.loads(_meta_path(store, case_id, derivative_id).read_bytes())
        return _Meta(
            source=ArtifactRef.model_validate(raw["source"]),
            target=raw["target"],
            instructions=RedactionInstructions.model_validate(raw["instructions"]),
            n_bytes=int(raw["n_bytes"]),
            report=LeakageReport.model_validate(raw["report"]) if raw["report"] else None,
        )
    except (OSError, ValueError, KeyError, TypeError, ValidationError):
        return None


def _kept(store: CaseStore, case_id: str, rec: DerivativeRecord) -> bytes | None:
    try:
        data = _content_path(store, case_id, rec.file_id, rec.derivative_id).read_bytes()
    except OSError:
        return None
    return data


def discard(store: CaseStore, case_id: str, rec: DerivativeRecord) -> None:
    """Revoked: the sanitized bytes are deleted (the record and instructions stay)."""
    _content_path(store, case_id, rec.file_id, rec.derivative_id).unlink(missing_ok=True)


def alt_text(rec: DerivativeRecord, target: RedactionTarget) -> str:
    return f"Redacted copy of {target} in {rec.file_id}"


def export_name(rec: DerivativeRecord) -> str:
    return f"{rec.file_id}-redacted-{rec.derivative_id[:12]}.json"


# -- making the copy from the original --------------------------------------------------------


@dataclass
class _Made:
    target: RedactionTarget
    content: bytes
    values: list[str]
    """The removed values, in memory only (never stored, logged or returned)."""
    regions: list[list[tuple[int, int]]] = field(default_factory=list)
    dims: tuple[int, int] | None = None
    words: list[tuple[str, list[tuple[int, int]]]] = field(default_factory=list)
    """OCR words of this image revision (text, polygon), from every derivative not revoked."""


def _refused(code: str, message: str) -> ApiError:
    return ApiError(422, code, message)


def _make_message(
    svc: Services, store: CaseStore, case: dict[str, Any], ref: ArtifactRef, instr: Any
) -> _Made:
    if instr.fields or instr.regions or not instr.spans:
        raise _refused("instructions_unsupported", "A message is redacted by text spans only.")
    message_ref = ref.as_message_ref()
    assert message_ref is not None
    f = next(x for x in case["files"] if x["file_id"] == ref.file_id)
    loaded = _load(svc, store, case["case_id"], f)
    raw = (
        next((m for m in loaded.parsed.messages if m.index == message_ref.row_index), None)
        if loaded.parsed is not None and loaded.problem is None
        else None
    )
    if raw is None:
        raise ApiError(409, "source_unavailable", "The referenced exhibit can't be read now.")
    if any(s.view_sha256 != sha256_hex(raw.text) for s in instr.spans):
        raise ApiError(409, "view_changed", "A span was made on another view of this message.")
    try:
        text, values = redact_spans(raw.text, [(s.start, s.end) for s in instr.spans])
    except SpanError as e:
        raise _refused(e.code, "A span lies outside the message text.") from None
    return _Made("message", text.encode("utf-8"), values)


def _record_names(header: list[str], row: list[str]) -> list[str]:
    return [header[i] if i < len(header) else f"column {i + 1}" for i in range(len(row))]


def _make_record(store: CaseStore, case_id: str, ref: ArtifactRef, instr: Any) -> _Made:
    if instr.spans or instr.regions or not instr.fields:
        raise _refused("instructions_unsupported", "A record is redacted by fields only.")
    assert isinstance(ref.locator, RecordLocator)
    data = _kept_bytes(store, case_id, ref)
    try:
        header, row = _record_cells(data, ref.locator.record_index)
    except (UnicodeDecodeError, csv.Error):
        raise ApiError(
            409, "source_unavailable", "The referenced exhibit can't be read now."
        ) from None
    names = _record_names(header, row)
    if not set(instr.fields) <= set(names):
        raise _refused("field_unknown", "A field is not a column of this record.")
    cells, values = redact_cells(names, row, instr.fields)
    body = canonical({"columns": names, "cells": cells}).encode("utf-8")
    return _Made("record", body, values)


def _ocr_words(store: CaseStore, case_id: str, ref: ArtifactRef) -> list[tuple[str, Any]]:
    out = []
    for r in derivatives.records(store, case_id):
        if (r.kind, r.file_id, r.file_sha256, r.parse_revision) != (
            "text_ocr",
            ref.file_id,
            ref.file_sha256,
            ref.parse_revision,
        ) or r.status == "revoked":
            continue
        sc = derivatives.sidecar(store, case_id, r)
        for w in sc.words if sc else []:
            out.append((w.text, [(p.x, p.y) for p in w.polygon]))
    return out


def _make_image(store: CaseStore, case_id: str, ref: ArtifactRef, instr: Any, dims: Any) -> _Made:
    if instr.spans or instr.fields or not instr.regions:
        raise _refused("instructions_unsupported", "An image is redacted by regions only.")
    if not all(r.within(dims.width, dims.height) for r in instr.regions):
        raise _refused("region_out_of_range", "A region lies outside the image.")
    regions = [[(p.x, p.y) for p in r.points] for r in instr.regions]
    data = _kept_bytes(store, case_id, ref)
    try:
        png = redact_png(data, regions)
    except PreviewError as e:
        raise _refused(
            "image_unsupported", f"This image can't be redacted here ({e.code})."
        ) from None
    size = (dims.width, dims.height)
    covered = union(coverage(r, *size) for r in regions)
    words = _ocr_words(store, case_id, ref)
    hit = [t for t, poly in words if meets(covered, coverage(poly, *size))]
    return _Made("image", png, hit, regions, size, words)


def _make(
    svc: Services, store: CaseStore, case: dict[str, Any], ref: ArtifactRef, instr: Any
) -> _Made:
    """The sanitized copy and the removed values, from the original (resolve_ref's errors)."""
    if ref.derivative is not None:
        raise _refused("locator_unsupported", "A redaction is made from an original.")
    read = resolve_ref(svc, store, case, ref)
    kind = read.exhibit.artifact_kind
    if kind == "message" and ref.as_message_ref() is not None:
        return _make_message(svc, store, case, ref, instr)
    if kind == "record" and isinstance(ref.locator, RecordLocator):
        return _make_record(store, case["case_id"], ref, instr)
    dims = read.exhibit.dimensions
    if kind == "image" and isinstance(ref.locator, ImageLocator) and not ref.locator.region:
        if dims is None:
            raise _refused("locator_unsupported", "A redaction is made from a readable image.")
        return _make_image(store, case["case_id"], ref, instr, dims)
    raise _refused(
        "locator_unsupported", "Only a message, a record or a whole image can be redacted."
    )


# -- leakage checks ---------------------------------------------------------------------------


def _check(
    check_id: str, target: str, n_checked: int, n_found: int, detail: str, applies: bool = True
) -> LeakageCheck:
    if not applies:
        return LeakageCheck(
            check_id=check_id,
            target=target,
            status="not_applicable",
            n_checked=0,
            n_found=0,
            detail=detail,
        )
    return LeakageCheck(
        check_id=check_id,
        target=target,
        status="fail" if n_found else "pass",
        n_checked=n_checked,
        n_found=n_found,
        detail=detail,
    )


def _units(made_target: RedactionTarget, kept: bytes) -> list[tuple[str, str]]:
    """The derivative's searchable units (field, text), as an index would hold them."""
    if made_target == "message":
        return [("text", kept.decode("utf-8", "replace"))]
    if made_target == "record":
        body = json.loads(kept)
        return [(str(c), str(v)) for c, v in zip(body["columns"], body["cells"], strict=False)]
    return []


def _index_hits(units: list[tuple[str, str]], values: list[str]) -> tuple[int, int]:
    """(word-index hits, trigram-index hits) of the values in a fresh in-memory index of the
    units, built with the case index's own tables and tokenizers."""
    db = sqlite3.connect(":memory:", isolation_level=None)
    try:
        search_index._create_index_tables(db)
        texts = {}
        for i, (f, text) in enumerate(units, start=1):
            db.execute(
                "INSERT INTO docs (rowid, artifact_id, file_id, file_sha256, parse_revision,"
                " field, match_source, derivative_id, locator) VALUES (?, '', '', '', '', ?,"
                " 'derivative:redacted', '', '{}')",
                (i, f),
            )
            db.execute("INSERT INTO w (rowid, body) VALUES (?, ?)", (i, text))
            db.execute("INSERT INTO g (rowid, body) VALUES (?, ?)", (i, text))
            texts[i] = (f, text)
        words = grams = 0
        for v in values:
            toks = tuple(t.text for t in tokenize(v))
            if toks:
                node = Phrase(toks, 0)
                sql, params = compile_sql(node)
                for row in search_index.candidates(db, sql, params):
                    f, text = texts[row.rowid]
                    if evaluate(node, f, tokenize(text)) is not None:
                        words += 1
                        break
            if len(v) >= 3:
                q = '"' + v.replace('"', '""') + '"'
                if db.execute("SELECT 1 FROM g WHERE g MATCH ? LIMIT 1", (q,)).fetchone():
                    grams += 1
        return words, grams
    finally:
        db.close()


def _case_index_rows(store: CaseStore, case_id: str, derivative_id: str) -> int:
    with search_index.open_index(store._case_dir(case_id), create=False) as db:
        if db is None:
            return 0
        got = db.execute(
            "SELECT COUNT(*) FROM docs WHERE derivative_id = ?", (derivative_id,)
        ).fetchone()
        return int(got[0])


def _package(
    case_id: str, rec: DerivativeRecord, meta: _Meta, kept: bytes, report: LeakageReport | None
) -> dict[str, Any]:
    """The export package of one redacted copy (canonical JSON; no time, no examiner)."""
    loc = meta.source.locator
    source: dict[str, Any] = {
        "file_id": rec.file_id,
        "file_sha256": rec.file_sha256,
        "parse_revision": rec.parse_revision,
        "artifact_id": meta.source.artifact_id(),
        "locator_kind": loc.kind,
    }
    if meta.target == "message":
        source["row_index"] = getattr(loc, "row_index", None)
        content: dict[str, Any] = {"text": kept.decode("utf-8")}
    elif meta.target == "record":
        source["record_index"] = getattr(loc, "record_index", None)
        content = json.loads(kept)
    else:
        content = {"png_base64": base64.b64encode(kept).decode("ascii")}
    return {
        "schema_version": EXPORT_SCHEMA,
        "case_id": case_id,
        "source": source,
        "instructions": meta.instructions.model_dump(mode="json"),
        "derivative": {
            "derivative_id": rec.derivative_id,
            "kind": rec.kind,
            "derivative_sha256": rec.derivative_sha256,
            "media_type": _MEDIA[meta.target],
            "n_bytes": len(kept),
            "method": rec.method,
            "engine_version": rec.engine_version,
            "approved_seq": rec.approved_seq,
        },
        "content": content,
        "alt_text": alt_text(rec, meta.target),
        "file_name": export_name(rec),
        "leakage_report": report.model_dump(mode="json") if report else None,
        "limits": EXPORT_LIMITS,
    }


def _report(
    svc: Services, store: CaseStore, case: dict[str, Any], rec: DerivativeRecord, meta: _Meta
) -> LeakageReport:
    case_id = case["case_id"]
    checks: list[LeakageCheck] = []
    kept = _kept(store, case_id, rec)
    try:
        made = _make(svc, store, case, meta.source, meta.instructions)
    except ApiError as e:
        made = None
        checks.append(
            _check(
                "source_readable",
                "the original, to re-read the redacted values",
                1,
                1,
                f"The original can't be read ({e.code}): nothing can be verified.",
            )
        )
    if kept is None:
        checks.append(
            _check(
                "derivative_kept",
                "the sanitized copy's bytes",
                1,
                1,
                "The copy's bytes are missing (revoked or its exhibit removed).",
            )
        )
    if made is None or kept is None:
        return _seal(rec, meta, 0, checks)
    values = checked_values(made.values)
    nv = len(values)
    has = nv > 0
    none = "No text value is known for these regions (no OCR derivative covers them)."
    checks.append(
        _check(
            "derivative_matches",
            "the copy's bytes against the instructions applied to the original",
            1,
            int(sha256_hex(kept) != rec.derivative_sha256 or kept != made.content),
            "The kept bytes are exactly what the instructions give from the original.",
        )
    )
    if made.target == "image":
        checks.append(
            _check("content", "the copy's text", 0, 0, "An image copy holds no text.", False)
        )
    else:
        hay = "\n".join(t for _, t in _units(made.target, kept))
        checks.append(
            _check(
                "content",
                "the copy's text",
                nv,
                count_values(hay, values),
                "Each redacted value, case-folded, in the copy's text.",
                has,
            )
        )
    checks.append(
        _check(
            "bytes",
            "the copy's raw bytes",
            nv,
            count_in_bytes(kept, values),
            "Each redacted value as UTF-8 anywhere in the stored file.",
            has,
        )
    )
    metadata = canonical(
        {
            "record": rec.model_dump(mode="json"),
            "instructions": meta.instructions.model_dump(mode="json"),
            "media_type": _MEDIA[made.target],
        }
    )
    checks.append(
        _check(
            "metadata",
            "the derivative record, instructions and media type",
            nv,
            count_values(metadata, values),
            "Each redacted value in the copy's metadata.",
            has,
        )
    )
    checks.append(
        _check(
            "alt_text",
            "the copy's alt text",
            nv,
            count_values(alt_text(rec, made.target), values),
            "Each redacted value in the text shown for the copy.",
            has,
        )
    )
    names = " ".join(
        [_content_path(store, case_id, rec.file_id, rec.derivative_id).name, export_name(rec)]
    )
    checks.append(
        _check(
            "file_names",
            "the stored and exported file names",
            nv,
            count_values(names, values),
            "Each redacted value in a file name.",
            has,
        )
    )
    units = _units(made.target, kept)
    words, grams = _index_hits(units, values) if units else (0, 0)
    checks.append(
        _check(
            "search_words",
            "a word index of the copy (the case index's tokenizer)",
            nv,
            words,
            "Each redacted value as a phrase query.",
            has and bool(units),
        )
    )
    checks.append(
        _check(
            "search_substring",
            "a trigram index of the copy",
            nv,
            grams,
            "Each redacted value of 3+ characters as a substring query.",
            has and bool(units),
        )
    )
    checks.append(
        _check(
            "case_index",
            "the case's search index",
            1,
            _case_index_rows(store, case_id, rec.derivative_id),
            "Rows of this copy in the case index (a redacted copy is never indexed).",
        )
    )
    package = _package(case_id, rec, meta, kept, None)
    package["content"].pop("png_base64", None)
    checks.append(
        _check(
            "export_package",
            "the export package (content, provenance, names)",
            nv,
            count_values(canonical(package), values),
            "Each redacted value in the exported document.",
            has,
        )
    )
    if made.target == "image" and made.dims is not None:
        types = chunk_types(kept)
        extra = [t for t in types if t not in ("IHDR", "IDAT", "IEND")]
        checks.append(
            _check(
                "png_chunks",
                "the PNG's chunks (EXIF, text and other metadata)",
                len(types),
                len(extra),
                "Only IHDR, IDAT and IEND may remain.",
            )
        )
        n, bad = check_regions(kept, made.regions)
        checks.append(
            _check(
                "pixels",
                "every pixel each region touches, decoded from the copy",
                n,
                bad,
                "Pixels in a region that are not overwritten.",
            )
        )
        size = made.dims
        covered = union(coverage(r, *size) for r in made.regions)
        touched = [c for c in (coverage(p, *size) for _, p in made.words) if meets(covered, c)]
        checks.append(
            _check(
                "ocr_words",
                "OCR words the regions touch",
                len(touched),
                sum(1 for c in touched if not contains(covered, c)),
                "OCR words only partly covered (still partly legible)." if made.words else none,
                bool(made.words),
            )
        )
    return _seal(rec, meta, nv, checks)


def _seal(
    rec: DerivativeRecord, meta: _Meta, n_values: int, checks: list[LeakageCheck]
) -> LeakageReport:
    body = {
        "check_revision": CHECK_REVISION,
        "derivative_id": rec.derivative_id,
        "derivative_sha256": rec.derivative_sha256,
        "source_file_sha256": meta.source.file_sha256,
        "n_values": n_values,
        "checks": [c.model_dump(mode="json") for c in checks],
        "passed": all(c.status != "fail" for c in checks),
    }
    return LeakageReport.model_validate({**body, "report_sha256": sha256_hex(canonical(body))})


def _run(
    svc: Services, store: CaseStore, case: dict[str, Any], rec: DerivativeRecord, meta: _Meta
) -> LeakageReport:
    meta.report = _report(svc, store, case, rec, meta)
    _write_atomic(_meta_path(store, case["case_id"], rec.derivative_id), meta.dump())
    return meta.report


def require_clean(
    svc: Services, store: CaseStore, case: dict[str, Any], rec: DerivativeRecord
) -> LeakageReport:
    """Run the checks again (the report is kept); 409 `leakage_check_failed` unless all pass."""
    meta = _read_meta(store, case["case_id"], rec.derivative_id)
    if meta is None:
        raise ApiError(409, "leakage_check_failed", "This redaction's instructions are missing.")
    report = _run(svc, store, case, rec, meta)
    if not report.passed:
        raise ApiError(
            409, "leakage_check_failed", "A leakage check failed: the copy can't be approved."
        )
    return report


# -- routes -----------------------------------------------------------------------------------


def _out(store: CaseStore, case_id: str, rec: DerivativeRecord, meta: _Meta) -> Redaction:
    assert meta.report is not None
    return Redaction(
        derivative=rec,
        source=meta.source,
        source_artifact_id=meta.source.artifact_id(),
        target=meta.target,
        instructions=meta.instructions,
        media_type=_MEDIA[meta.target],
        n_bytes=meta.n_bytes,
        available=_content_path(store, case_id, rec.file_id, rec.derivative_id).is_file(),
        alt_text=alt_text(rec, meta.target),
        report=meta.report,
    )


def _one(store: CaseStore, case_id: str, derivative_id: str) -> tuple[DerivativeRecord, _Meta]:
    rec = derivatives._get_record(store, case_id, derivative_id)
    meta = _read_meta(store, case_id, derivative_id) if rec.kind == "redacted" else None
    if meta is None:
        raise ApiError(404, "derivative_not_found", "No redacted copy has that id.")
    return rec, meta


@cases_router.post(
    "/{case_id}/redactions",
    status_code=201,
    response_model=Redaction,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Make a redacted copy of one artifact (pending, with its leakage report)",
)
def create_redaction(
    case_id: CaseIdPath, body: RedactionRequest, response: Response, svc: Svc, store: Store
) -> Redaction:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    instr = RedactionInstructions(
        spans=body.spans, fields=sorted(set(body.fields)), regions=body.regions
    )
    made = _make(svc, store, case, body.ref, instr)
    existing = derivatives.records(store, case_id)
    if len(existing) >= derivatives.DERIVATIVES_MAX:
        raise ApiError(409, "case_full", "This case holds the most derivatives it can.")
    base = {
        "source": body.ref.artifact_id(),
        "instructions": instr.model_dump(mode="json"),
        "revision": [REDACTION_REVISION, REDACT_REVISION],
    }
    same = [
        r
        for r in existing
        if r.kind == "redacted"
        and (m := _read_meta(store, case_id, r.derivative_id))
        and m.source == body.ref
        and m.instructions == instr
    ]
    if any(r.status != "revoked" for r in same):
        raise ApiError(409, "conflict", "A redacted copy with these instructions exists.")
    derivative_id = digest_id({**base, "attempt": len(same)})
    rec = DerivativeRecord(
        derivative_id=derivative_id,
        kind="redacted",
        derivative_sha256=sha256_hex(made.content),
        file_id=body.ref.file_id,
        file_sha256=body.ref.file_sha256,
        parse_revision=body.ref.parse_revision,
        method=METHOD,
        engine=ENGINE,
        engine_version=f"{REDACTION_REVISION}.{REDACT_REVISION}",
        n_words=len(instr.spans) + len(instr.fields) + len(instr.regions),
        status="pending",
        added_at=store.now(),
        added_seq=0,
    )
    meta = _Meta(body.ref, made.target, instr, len(made.content))
    path = _content_path(store, case_id, rec.file_id, derivative_id)
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        _write_new(path, made.content)
        _write_atomic(_meta_path(store, case_id, derivative_id), meta.dump())
    except FileExistsError:
        raise ApiError(409, "conflict", "A redacted copy with these instructions exists.") from None
    except OSError:
        raise _audit_failed() from None
    rec = rec.model_copy(
        update={"added_seq": derivatives._audit(store, case_id, "derivative_added", rec)}
    )
    derivatives._save(store, case_id, rec)
    _run(svc, store, case, rec, meta)
    return _out(store, case_id, rec, meta)


@cases_router.get(
    "/{case_id}/redactions",
    response_model=RedactionList,
    responses=error_responses(400, 404),
    summary="The case's redacted copies (instructions, status and reports; never content)",
)
def list_redactions(
    case_id: CaseIdPath,
    response: Response,
    store: Store,
    artifact_id: Annotated[str | None, Query(pattern=DIGEST_ID_PATTERN)] = None,
) -> RedactionList:
    response.headers["Cache-Control"] = "no-store"
    _get(store, case_id)
    out = []
    for rec in derivatives.records(store, case_id):
        if rec.kind != "redacted":
            continue
        meta = _read_meta(store, case_id, rec.derivative_id)
        if meta is None or meta.report is None:
            continue
        if artifact_id is None or meta.source.artifact_id() == artifact_id:
            out.append(_out(store, case_id, rec, meta))
    return RedactionList(redactions=out)


@cases_router.post(
    "/{case_id}/redactions/{derivative_id}/check",
    response_model=Redaction,
    responses=error_responses(400, 404, 500),
    summary="Run a redacted copy's leakage checks again (the report is kept)",
)
def check_redaction(
    case_id: CaseIdPath,
    derivative_id: DerivativeIdPath,
    response: Response,
    svc: Svc,
    store: Store,
) -> Redaction:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    rec, meta = _one(store, case_id, derivative_id)
    _run(svc, store, case, rec, meta)
    return _out(store, case_id, rec, meta)


def _viewable(
    store: CaseStore, case_id: str, derivative_id: str
) -> tuple[DerivativeRecord, _Meta, bytes]:
    rec, meta = _one(store, case_id, derivative_id)
    kept = _kept(store, case_id, rec) if rec.status != "revoked" else None
    if kept is None:
        raise ApiError(409, "derivative_state", "This redacted copy is no longer kept.")
    if sha256_hex(kept) != rec.derivative_sha256:
        raise ApiError(409, "derivative_changed", "This redacted copy's bytes changed.")
    return rec, meta, kept


def _record_viewed(store: CaseStore, case_id: str, rec: DerivativeRecord, meta: _Meta) -> None:
    kind = {"message": "evidence_message", "record": "artifact_record", "image": "artifact_image"}
    fields: dict[str, Any] = {
        "kind": kind[meta.target],
        "file_id": rec.file_id,
        "file_sha256": rec.file_sha256,
        "parse_revision": rec.parse_revision,
        "artifact_id": meta.source.artifact_id(),
        "derivative_id": rec.derivative_id,
        "derivative_kind": "redacted",
        "n_shown": 1,
    }
    if meta.target == "message":
        fields["row_index"] = getattr(meta.source.locator, "row_index", None)
    try:
        store.record(case_id, "content_viewed", **fields)
    except OSError:
        raise _audit_failed() from None


@cases_router.post(
    "/{case_id}/redactions/{derivative_id}/content",
    response_model=RedactedContent,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="A redacted text or record copy (recorded as viewed before it is returned)",
)
def redaction_content(
    case_id: CaseIdPath, derivative_id: DerivativeIdPath, response: Response, store: Store
) -> RedactedContent:
    response.headers["Cache-Control"] = "no-store"
    _get(store, case_id)
    rec, meta, kept = _viewable(store, case_id, derivative_id)
    if meta.target == "image":
        raise _refused("content_unsupported", "An image copy is read from its image route.")
    _record_viewed(store, case_id, rec, meta)
    units = _units(meta.target, kept)
    return RedactedContent(
        derivative_id=rec.derivative_id,
        target=meta.target,
        text=units[0][1] if meta.target == "message" else None,
        cells=[RedactedCell(column=c, value=v) for c, v in units]
        if meta.target == "record"
        else None,
        alt_text=alt_text(rec, meta.target),
    )


@cases_router.post(
    "/{case_id}/redactions/{derivative_id}/image",
    response_class=Response,
    responses={
        200: {"content": {"image/png": {}}, "description": "The redacted PNG"},
        **error_responses(400, 404, 409, 422, 500),
    },
    summary="A redacted image copy's PNG (recorded as viewed before it is returned)",
)
def redaction_image(case_id: CaseIdPath, derivative_id: DerivativeIdPath, store: Store) -> Response:
    _get(store, case_id)
    rec, meta, kept = _viewable(store, case_id, derivative_id)
    if meta.target != "image":
        raise _refused("content_unsupported", "Only an image copy has an image.")
    _record_viewed(store, case_id, rec, meta)
    return Response(
        content=kept,
        media_type="image/png",
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox",
        },
    )


def approved_package(
    svc: Services, store: CaseStore, case: dict[str, Any], derivative_id: str
) -> tuple[DerivativeRecord, dict[str, Any]]:
    """The export package of an approved copy, after its checks pass again (409 otherwise).
    RP09 calls this for each selected copy, in place of the original."""
    rec, meta, kept = _viewable(store, case["case_id"], derivative_id)
    if rec.status != "approved":
        raise ApiError(409, "derivative_state", "Only an approved redacted copy is exported.")
    report = _run(svc, store, case, rec, meta)
    if not report.passed:
        raise ApiError(409, "leakage_check_failed", "A leakage check failed: nothing exported.")
    return rec, _package(case["case_id"], rec, meta, kept, report)


@cases_router.post(
    "/{case_id}/redactions/{derivative_id}/export",
    response_class=Response,
    responses={
        200: {"content": {"application/json": {}}, "description": "The export package"},
        **error_responses(400, 404, 409, 500),
    },
    summary="Export an approved redacted copy (checked again; recorded before it is returned)",
)
def export_redaction(
    case_id: CaseIdPath,
    derivative_id: DerivativeIdPath,
    svc: Svc,
    store: Store,
    retention_ack: RetentionAck = False,
) -> Response:
    case = _get(store, case_id)
    enforce_retention(store, case_id, "share", retention_ack)
    rec, package = approved_package(svc, store, case, derivative_id)
    body = canonical(package).encode("utf-8")
    try:
        store.record(
            case_id,
            "case_exported",
            export_sha256=sha256_hex(body),
            n_items=1,
            file_id=rec.file_id,
            derivative_id=rec.derivative_id,
            derivative_kind="redacted",
        )
    except OSError:
        raise _audit_failed() from None
    return Response(
        body,
        media_type="application/json",
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": f'attachment; filename="{export_name(rec)}"',
        },
    )
