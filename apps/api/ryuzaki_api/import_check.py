"""Import check and the original source jump (competitor gaps M1; contract
`ryuzaki_core.schemas.import_check`).

- `GET /v1/cases/{case_id}/import-check`: every exhibit of the case snapshot reconciled against
  its kept bytes by its format's adapter (counts per outcome and reason, the three checks, the
  listed skipped/unknown/malformed units), every other exhibit with the fixed reason it is not
  reconciled, and every intake item that never became an exhibit. Metadata only: nothing is
  shown, so nothing is recorded as viewed.
- `POST /v1/cases/{case_id}/import-check/source`: the stored units of one item (an ArtifactRef,
  resolved with `resolve_ref`) or of one listed unit, plus context, with their positions and the
  digest of the cited bytes. Recorded (`content_viewed`, kind `import_source`) before it is
  returned; 500 and no text when the trail cannot be written.

Adapters are keyed by the exhibit's importer. The first one reads WhatsApp text exports
(`ryuzaki_core.ingest.whatsapp_lines`). Errors use the repository envelope with fixed codes.
"""

from __future__ import annotations

import unicodedata
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from fastapi import Response
from ryuzaki_core.ingest import ParseConfig, ParseError, ParseResult
from ryuzaki_core.ingest.whatsapp_lines import (
    SCAN_REVISION,
    WhatsAppLineMap,
    agrees_with_importer,
    scan_whatsapp,
)
from ryuzaki_core.normalize import classify
from ryuzaki_core.schemas.artifacts import ManifestExhibit, MessageLocator
from ryuzaki_core.schemas.import_check import (
    ISSUES_MAX,
    SOURCE_CONTEXT_UNITS,
    SOURCE_UNIT_MAX_CHARS,
    SOURCE_UNITS_MAX,
    CaseImportCheck,
    ExhibitImportCheck,
    ImportChecks,
    ImportCounts,
    ImportIssue,
    ImportSourceRequest,
    ImportSourceView,
    IssueCategory,
    PendingIntakeItem,
    SourceSpan,
    SourceUnitView,
)

from .audit import sha256_hex
from .case_manifest import build_manifest, resolve_ref
from .cases import CaseIdPath, CaseStore, Store, _audit_failed, _get, cases_router
from .errors import ApiError, error_responses
from .evidence_events import _load, snapshot_source
from .intake import IntakeRunner, Runner
from .routes import Services, Svc

_PENDING_STATES = frozenset({"committed"})

# -- the WhatsApp text adapter ----------------------------------------------------------------

_WA_ISSUE: dict[str, tuple[IssueCategory, str]] = {
    "system_notice": ("skipped", "system_notice"),
    "unrecognised": ("unknown", "before_first_header"),
}


@dataclass(frozen=True)
class _Scanned:
    line_map: WhatsAppLineMap
    counts: ImportCounts
    importer_agrees: bool
    issues: list[ImportIssue]
    notes: tuple[str, ...]


def _span(line_map: WhatsAppLineMap, first: int, last: int) -> SourceSpan:
    a, b = line_map.lines[first - 1], line_map.lines[last - 1]
    return SourceSpan(
        unit="line", start=first, end=last, byte_start=a.byte_start, byte_end=b.byte_end
    )


def _scan_whatsapp(data: bytes, parsed: ParseResult, max_bytes: int) -> _Scanned:
    cfg = ParseConfig(max_bytes=max_bytes)
    line_map = scan_whatsapp(data, cfg)
    classes = Counter(x.kind for x in line_map.lines)
    issues: list[ImportIssue] = []
    for x in line_map.lines:
        if x.kind in _WA_ISSUE:
            cat, reason = _WA_ISSUE[x.kind]
            issues.append(
                ImportIssue(category=cat, reason=reason, span=_span(line_map, x.number, x.number))
            )
    for o in line_map.observations:
        issues.append(
            ImportIssue(
                category="malformed",
                reason=o.kind,
                span=_span(line_map, o.line, o.line),
                row_index=o.row_index,
            )
        )
    issues.sort(key=lambda i: i.span.start)
    excluded: Counter[str] = Counter()
    for raw in parsed.messages:
        why = classify(raw.text, raw.speaker).reason
        if why is not None:
            excluded[why] += 1
    malformed = Counter(o.kind for o in line_map.observations)
    counts = ImportCounts(
        unit="line",
        n_source_units=len(line_map.lines),
        n_parsed=classes["message_start"],
        n_skipped=classes["system_notice"],
        n_unknown=classes["unrecognised"],
        n_malformed=sum(malformed.values()),
        skipped_reasons={"system_notice": classes["system_notice"]}
        if classes["system_notice"]
        else {},
        unknown_reasons={"before_first_header": classes["unrecognised"]}
        if classes["unrecognised"]
        else {},
        malformed_reasons=dict(sorted(malformed.items())),
        unit_classes={
            k: classes[k]
            for k in ("message_start", "continuation", "system_notice", "unrecognised", "blank")
        },
        excluded=dict(sorted(excluded.items())),
        n_eligible=len(parsed.messages) - sum(excluded.values()),
    )
    notes: tuple[str, ...] = ("day_first" if line_map.day_first else "month_first",)
    if not line_map.byte_offsets:
        notes += ("no_byte_offsets",)
    return _Scanned(
        line_map, counts, agrees_with_importer(data, line_map, parsed, cfg), issues, notes
    )


@dataclass(frozen=True)
class _Adapter:
    format: str
    revision: str
    time_basis: str | None
    scan: Callable[[bytes, ParseResult, int], _Scanned]


ADAPTERS: dict[str, _Adapter] = {
    "whatsapp": _Adapter("whatsapp_txt", SCAN_REVISION, "zoneless", _scan_whatsapp),
}


# -- the check --------------------------------------------------------------------------------


def _exhibit_check(
    svc: Services, store: CaseStore, case: dict[str, Any], x: ManifestExhibit
) -> ExhibitImportCheck:
    n_artifacts = x.n_artifacts
    src = x.source
    base: dict[str, Any] = {
        "file_id": src.file_id,
        "file_sha256": src.file_sha256,
        "parse_revision": src.parse_revision,
        "importer": src.importer,
        "n_bytes": x.n_bytes,
        "manifest_n_artifacts": n_artifacts,
    }
    if x.state == "unsupported":
        return ExhibitImportCheck(**base, status="unsupported", reason="no_reader_for_type")
    if x.state != "readable":
        return ExhibitImportCheck(**base, status="unavailable", reason=x.state)
    adapter = ADAPTERS.get(src.importer)
    f = next((y for y in case["files"] if y["file_id"] == src.file_id), None)
    if adapter is None or f is None:
        return ExhibitImportCheck(**base, status="not_covered", reason="no_adapter_for_format")
    loaded = _load(svc, store, case["case_id"], f)
    if loaded.problem is not None or loaded.parsed is None:
        return ExhibitImportCheck(**base, status="unavailable", reason="source_unreadable")
    try:
        scanned = adapter.scan(loaded.data, loaded.parsed, svc.settings.max_file_bytes)
    except ParseError:
        return ExhibitImportCheck(**base, status="unavailable", reason="source_unreadable")
    c = scanned.counts
    checks = ImportChecks(
        units_balance=sum(c.unit_classes.values()) == c.n_source_units,
        importer_agrees=scanned.importer_agrees,
        manifest_agrees=n_artifacts == c.n_parsed,
    )
    ok = checks.units_balance and checks.importer_agrees and checks.manifest_agrees
    return ExhibitImportCheck(
        **base,
        status="reconciled" if ok else "mismatch",
        format=adapter.format,
        adapter_revision=adapter.revision,
        counts=c,
        checks=checks,
        time_basis=adapter.time_basis,
        notes=scanned.notes,
        issues=tuple(scanned.issues[:ISSUES_MAX]),
        n_issues=len(scanned.issues),
    )


def _pending(runner: IntakeRunner, case_id: str) -> list[PendingIntakeItem]:
    out: list[PendingIntakeItem] = []
    for b in runner.batches(case_id):
        for it in b["items"]:
            if it["state"] in _PENDING_STATES:
                continue
            out.append(
                PendingIntakeItem(
                    batch_id=b["batch_id"],
                    item_id=it["item_id"],
                    client_name=it["client_name"][-255:],
                    state=it["state"],
                    failure_code=it.get("failure_code"),
                    detected_type=it.get("detected_type"),
                    sha256=it.get("sha256"),
                    n_bytes=it.get("n_bytes"),
                )
            )
    return out


@cases_router.get(
    "/{case_id}/import-check",
    response_model=CaseImportCheck,
    responses=error_responses(400, 404),
    summary="Reconcile every exhibit against its kept bytes: parsed, skipped, unknown, malformed",
)
def case_import_check(
    case_id: CaseIdPath, response: Response, svc: Svc, store: Store, runner: Runner
) -> CaseImportCheck:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    runner.access(case_id)
    manifest = build_manifest(svc, store, case)
    return CaseImportCheck(
        case_id=case_id,
        snapshot=manifest.snapshot,
        formats_covered=tuple(sorted(a.format for a in ADAPTERS.values())),
        exhibits=tuple(_exhibit_check(svc, store, case, x) for x in manifest.exhibits),
        intake=tuple(_pending(runner, case_id)),
    )


# -- the source jump --------------------------------------------------------------------------


def _not_found() -> ApiError:
    return ApiError(404, "ref_not_found", "No item or unit has that reference.")


def _target(
    svc: Services, store: CaseStore, case: dict[str, Any], body: ImportSourceRequest
) -> tuple[dict[str, Any], int | None, int | None]:
    """The exhibit entry and the item row or unit number the request names (checked)."""
    if body.ref is not None:
        if not isinstance(body.ref.locator, MessageLocator) or body.ref.derivative is not None:
            raise ApiError(422, "locator_unsupported", "Only a message reference has source lines.")
        resolve_ref(svc, store, case, body.ref)
        f = next(x for x in case["files"] if x["file_id"] == body.ref.file_id)
        return f, body.ref.locator.row_index, None
    u = body.unit
    assert u is not None
    f2 = next((x for x in case["files"] if x["file_id"] == u.file_id), None)
    if f2 is None:
        raise ApiError(409, "source_deleted", "The referenced exhibit is no longer in the case.")
    src = snapshot_source(f2)
    if (u.file_sha256, u.parse_revision) != (src.file_sha256, src.parse_revision):
        raise ApiError(
            409,
            "revision_incompatible",
            "The reference names another revision of this exhibit (its bytes or reading differ).",
        )
    return f2, None, u.unit


def _bounds(line_map: WhatsAppLineMap, row: int | None, unit: int | None) -> tuple[int, int]:
    if row is not None:
        mine = line_map.message_lines(row)
        if not mine:
            raise _not_found()
        first, last = mine[0].number, mine[-1].number
    else:
        assert unit is not None
        if unit > len(line_map.lines):
            raise _not_found()
        first = last = unit
    return first, min(last, first + SOURCE_UNITS_MAX - 1)


@cases_router.post(
    "/{case_id}/import-check/source",
    response_model=ImportSourceView,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="The stored source units of one item or listed unit (recorded as viewed first)",
)
def import_source(
    case_id: CaseIdPath, body: ImportSourceRequest, response: Response, svc: Svc, store: Store
) -> ImportSourceView:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    f, row, unit = _target(svc, store, case, body)
    src = snapshot_source(f)
    adapter = ADAPTERS.get(src.importer)
    if adapter is None:
        raise ApiError(422, "locator_unsupported", "No import-check adapter reads this exhibit.")
    loaded = _load(svc, store, case_id, f)
    if loaded.problem is not None or loaded.parsed is None:
        raise ApiError(409, "source_unavailable", "The exhibit can't be read as it was added.")
    data = loaded.data
    try:
        line_map = adapter.scan(data, loaded.parsed, svc.settings.max_file_bytes).line_map
    except ParseError:
        raise ApiError(
            409, "source_unavailable", "The exhibit can't be read as it was added."
        ) from None
    first, last = _bounds(line_map, row, unit)
    if row is None:
        row = line_map.lines[first - 1].row_index
    span = _span(line_map, first, last)
    raw_lines = _raw_lines(data, line_map)
    lo = max(1, first - SOURCE_CONTEXT_UNITS)
    hi = min(len(line_map.lines), last + SOURCE_CONTEXT_UNITS)
    units = tuple(
        SourceUnitView(
            number=n,
            kind=line_map.lines[n - 1].kind,
            byte_start=line_map.lines[n - 1].byte_start,
            in_span=first <= n <= last,
            text=raw_lines[n - 1][:SOURCE_UNIT_MAX_CHARS],
            truncated=len(raw_lines[n - 1]) > SOURCE_UNIT_MAX_CHARS,
        )
        for n in range(lo, hi + 1)
    )
    b0, b1 = span.byte_start, span.byte_end
    try:  # recorded before anything is returned: no unrecorded viewing
        store.record(
            case_id,
            "content_viewed",
            kind="import_source",
            file_id=f["file_id"],
            file_sha256=src.file_sha256,
            parse_revision=src.parse_revision,
            n_shown=len(units),
            unit="line",
            unit_start=first,
            unit_end=last,
            **({"row_index": row} if row is not None else {}),
        )
    except OSError:
        raise _audit_failed() from None
    return ImportSourceView(
        file_id=f["file_id"],
        file_sha256=src.file_sha256,
        parse_revision=src.parse_revision,
        format=adapter.format,
        row_index=row,
        span=span,
        span_sha256=sha256_hex(data[b0:b1]) if b0 is not None and b1 is not None else None,
        view_differs=any(
            unicodedata.normalize("NFC", raw_lines[n - 1]) != raw_lines[n - 1]
            for n in range(first, last + 1)
        ),
        units=units,
        n_units_in_span=last - first + 1,
    )


def _raw_lines(data: bytes, line_map: WhatsAppLineMap) -> list[str]:
    """Each line as stored, decoded without normalization."""
    if line_map.byte_offsets:
        return [
            data[x.byte_start : x.byte_end].decode("utf-8", errors="replace")
            for x in line_map.lines
            if x.byte_start is not None and x.byte_end is not None
        ]
    text = data.decode("utf-16").replace("\r\n", "\n").replace("\r", "\n").lstrip("﻿")
    return text.split("\n")[: len(line_map.lines)]
