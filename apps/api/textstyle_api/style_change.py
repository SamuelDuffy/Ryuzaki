"""Within-account writing-style change scan (roadmap Phase 04): EXPLORATORY, claim off.

`GET /v1/cases/{case_id}/style-change` scans one account of the case's current snapshot: the
reference interval `[start, reference_end)` against the later windows `[reference_end, end)`.
It returns an `AnalysisResult` (`style_change_scan`, `algorithmic_candidate`) whose payload is
a `StyleChangePayload`: ordered windows with their source rows, per-boundary statistics,
counts, confounds and an outcome. No null calibration has passed the release gate, so the
outcome is always an abstention with `null_not_calibrated` and `claim_enabled` is False.

The text is read from the exhibit's kept bytes through the same parse path as the evidence
routes and is used only inside the computation: no text is returned, logged or stored. A
`snapshot_id` from an older snapshot is refused (409 `snapshot_changed`), so a replay can never
run on revised sources. Nothing here feeds a comparison, its verdict or its report.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import Query, Response
from pydantic import ValidationError
from textstyle_core.ingest import PARSER_VERSION
from textstyle_core.ingest.projection import PROJECTION_REVISION, coverage_counts
from textstyle_core.schemas.evidence import DIGEST_ID_PATTERN
from textstyle_core.schemas.style_change import (
    STYLE_CHANGE_FEATURE,
    STYLE_CHANGE_WINDOWS_MAX,
    StyleChangeConfig,
    StyleChangePayload,
    StyleChangeResult,
    StyleChangeSelection,
)
from textstyle_core.style_change import (
    STYLE_CHANGE_REVISION,
    TooManyWindows,
    config_sha256,
    scan,
)

from .audit import canonical, sha256_hex
from .cases import CaseIdPath, Store, _get, cases_router
from .errors import ApiError, error_responses
from .evidence_events import _status, load_scope, resolve_scope
from .routes import Svc
from .transport import CaseStyleChangeResponse

INSUFFICIENT = ("insufficient_reference", "insufficient_scan", "gap_across_candidate")
"""Abstentions that mean the selection cannot be scanned (result status `insufficient`)."""


def _status_of(payload: StyleChangePayload) -> tuple[str, tuple[str, ...]]:
    reasons = tuple(a for a in payload.abstentions if a in INSUFFICIENT)
    return ("insufficient", reasons) if reasons else ("ready", ())


@cases_router.get(
    "/{case_id}/style-change",
    response_model=CaseStyleChangeResponse,
    responses=error_responses(400, 404, 409, 422),
    summary="Exploratory within-account style-change scan (no claim, no message text)",
)
def case_style_change(
    case_id: CaseIdPath,
    response: Response,
    svc: Svc,
    store: Store,
    account_ref: Annotated[
        str, Query(pattern=DIGEST_ID_PATTERN, description="The one account to scan.")
    ],
    start: Annotated[datetime, Query(description="Reference start, inclusive (UTC offset).")],
    reference_end: Annotated[
        datetime, Query(description="End of the reference interval; the scan starts here.")
    ],
    end: Annotated[datetime, Query(description="Scan end, exclusive (UTC offset).")],
    include_assumed: Annotated[
        bool, Query(description="Also use times read as UTC from a zoneless source.")
    ] = False,
    snapshot_id: Annotated[str | None, Query(pattern=DIGEST_ID_PATTERN)] = None,
) -> CaseStyleChangeResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    snapshot, scope = resolve_scope(
        case, snapshot_id, None, [account_ref], start=start, end=end, undated="include"
    )
    loaded, available = load_scope(svc, store, case, scope)
    owner = next(
        (x for x in available if any(e.account.account_ref == account_ref for e in x.events)),
        None,
    )
    if owner is None or owner.parsed is None:
        raise ApiError(409, "source_unavailable", "The account's exhibit can't be read.")
    try:
        selection = StyleChangeSelection(
            account_ref=account_ref,
            file_id=owner.source.file_id,
            start_utc=start,
            reference_end_utc=reference_end,
            end_utc=end,
            include_assumed=include_assumed,
        )
    except ValidationError:
        raise ApiError(
            400, "invalid_selection", "The selection needs start < reference_end < end."
        ) from None
    texts = {m.index: m.text for m in owner.parsed.messages}
    events = [e for e in owner.events if e.account.account_ref == account_ref]
    cfg = StyleChangeConfig()
    try:
        payload = scan(
            [(e, texts[e.ref.row_index]) for e in events],
            selection,
            importer=owner.source.importer,
            file_sha256=owner.source.file_sha256,
            parse_revision=owner.source.parse_revision,
            config=cfg,
            null=None,
        )
    except TooManyWindows:
        raise ApiError(
            400,
            "too_many_windows",
            f"The range makes more than {STYLE_CHANGE_WINDOWS_MAX} windows: choose a narrower "
            "range.",
        ) from None
    status, reasons = _status_of(payload)
    peak = payload.localization
    refs = (
        ()
        if peak is None
        else (
            payload.windows[peak.peak_boundary - 1].last_ref,
            payload.windows[peak.peak_boundary].first_ref,
        )
    )
    scoped = type(scope).model_validate({**scope.model_dump(), "file_ids": (owner.source.file_id,)})
    result = StyleChangeResult.seal(
        feature=STYLE_CHANGE_FEATURE,
        feature_revision=STYLE_CHANGE_REVISION,
        case_id=case_id,
        snapshot_id=snapshot.snapshot_id,
        scope=scoped,
        config_sha256=sha256_hex(
            canonical(
                {
                    "style_change": config_sha256(cfg),
                    "projection": PROJECTION_REVISION,
                    "parser_version": PARSER_VERSION,
                    "include_assumed": include_assumed,
                    "null": None,
                }
            )
        ),
        status=status,
        reasons=reasons,
        observation_class="algorithmic_candidate",
        coverage=coverage_counts(events, (owner.n_unparsed,)),
        evidence_refs=refs,
        payload=payload,
    )
    return CaseStyleChangeResponse(
        snapshot=snapshot, sources=[_status(x) for x in loaded], result=result
    )
