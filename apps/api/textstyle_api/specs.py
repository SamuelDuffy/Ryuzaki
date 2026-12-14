"""Comparison specifications (T02): pin exactly what one comparison scores, confirm it, run it.

A spec names the ordered sources (questioned account; known accounts, the first being side A
and any others pooled into it), each pinned to its case file's SHA-256 and field mapping, the
declared genre, the resolved model profile and version, and the selection rules. Its id is
derived from its content, so a spec never changes: editing the pair makes a new spec (which
`supersedes` the old one and keeps its screening origin).

From Cross-compare, the client sends only an opaque pair reference into a recorded screen; the
files, genre and profile come from that screen as it was run, never from the client. The Bench
shows the spec, the examiner confirms it (by its hash), and the run reads the case's own bytes
again. Missing, changed or unreadable evidence, a changed mapping, parser, profile or selection
rule blocks the run with a reason (409 spec_blocked): it never falls back to something else.

The spec is kept with the case (it names accounts, like links). The audit trail gets ids,
hashes and codes only (CLAUDE.md rule 4).
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Path as PathParam
from fastapi import Response
from textstyle_core.ingest import PARSER_VERSION, ParseResult

from .audit import canonical, sha256_hex
from .cases import CaseIdPath, CaseStore, Store, _audit_failed, _get, cases_router
from .errors import ApiError, error_responses, not_found
from .evidence_quality import evidence_checks
from .manifest import profile_rules_sha256, quality_config_sha256
from .parsing import has_speaker, refine_format
from .routes import (
    _SUFFIXES,
    RunOptions,
    Services,
    Session,
    SideIn,
    Svc,
    _check_pool_sides,
    _parse,
    _Pooled,
    _status,
    check_genre_confirmation,
    run_comparison,
)
from .scoring import ModelProfile
from .transport import (
    SPEC_ID_PATTERN,
    CaseChoice,
    ChatFormat,
    ComparisonSpec,
    ComparisonSpecCreateRequest,
    ComparisonSpecResponse,
    CrossCompareRequest,
    CrossPair,
    EvidenceQuality,
    EvidenceReview,
    FieldMapping,
    JobStatusResponse,
    PooledAccountIn,
    ScreeningOrigin,
    SpecCheck,
    SpecProblem,
    SpecProblemCode,
    SpecRunRequest,
    SpecSelection,
    SpecSource,
)

SpecIdPath = Annotated[str, PathParam(pattern=SPEC_ID_PATTERN)]
_HASH_EXCLUDED = {"spec_id", "spec_sha256", "created_at"}

_MESSAGES: dict[SpecProblemCode, str] = {
    "spec_altered": "The kept specification no longer matches its own hash.",
    "evidence_missing": "This file is no longer in the case.",
    "evidence_inaccessible": "This file's bytes can no longer be read from the case.",
    "evidence_changed": "This file's content differs from the specified SHA-256.",
    "evidence_unreadable": "This file can no longer be read as specified.",
    "mapping_changed": "This file's field mapping differs from the specified one.",
    "account_missing": "A specified account has no messages in this file.",
    "parser_changed": "The parser version differs from the specified one.",
    "profile_unavailable": "The specified model profile is not loaded.",
    "profile_changed": "The loaded model profile's version differs from the specified one.",
    "selection_rules_changed": "The quality gate or the profile's size rules differ from "
    "the specified ones.",
    "evidence_checks_changed": "The evidence checks of these sources differ from the ones "
    "pinned in the specification (the checks were updated): pin a new specification and "
    "review them again.",
}


@dataclass(frozen=True)
class _Read:
    """A case file as it is now: its entry, bytes, resolved format and mapping."""

    entry: dict[str, Any]
    data: bytes
    fmt: ChatFormat
    mapping: FieldMapping | None


def _resolve_format(file_id: str, filename: str, data: bytes, mapped: bool) -> ChatFormat:
    if mapped:
        return "mapped"
    name = filename.lower()
    base = next((v for s, v in _SUFFIXES.items() if name.endswith(s)), None)
    if base is None:
        raise ApiError(415, "unsupported_media_type", f"{file_id}: unsupported file type.")
    return refine_format(base, name, data)


def _read(store: CaseStore, case: dict[str, Any], file_id: str) -> _Read:
    f = next((x for x in case["files"] if x["file_id"] == file_id), None)
    data = None if f is None else store.file_bytes(case["case_id"], file_id)
    if f is None or data is None:
        raise ApiError(404, "not_found", f"{file_id} is not a file of this case.")
    raw = f.get("mapping")
    mapping = None if raw is None else FieldMapping.model_validate(raw)
    return _Read(f, data, _resolve_format(file_id, f["filename"], data, raw is not None), mapping)


def quality_sha256(svc: Services) -> str:
    return quality_config_sha256(svc.settings.quality)


def rules_sha256(profile: ModelProfile) -> str | None:
    return profile_rules_sha256(profile)


# -- screening (called by the Cross-compare route) ---------------------------------------------


def new_screening(
    svc: Services,
    store: CaseStore,
    files: tuple[dict[str, Any], dict[str, Any]],
    body: CrossCompareRequest,
    profile: ModelProfile,
    names: tuple[list[str], list[str]],
    n_pairs: int,
) -> dict[str, Any]:
    """The pairing facts of one Cross-compare run: usable account names in order (the pair
    reference indexes them), each file's SHA-256 and mapping (`files`: taken from the exact
    bytes and mapping the run parsed, never re-read), the profile, declared genre and the
    selection rules (parser version, quality gate, profile size rules) the run applied."""
    q_facts, k_facts = files
    return {
        "screening_id": secrets.token_hex(16),
        "time": store.now().isoformat(),
        "mode": "one_vs_all" if body.account is not None else "all_vs_all",
        "questioned": dict(q_facts) | {"accounts": names[0]},
        "candidates": dict(k_facts) | {"accounts": names[1]},
        "model_profile": profile.model_profile,
        "model_version": profile.model_version,
        "declared_register": body.writing_register,
        "parser_version": PARSER_VERSION,
        "quality_config_sha256": quality_sha256(svc),
        "profile_rules_sha256": rules_sha256(profile),
        "n_pairs": n_pairs,
    }


def with_pair_refs(screening: dict[str, Any], pairs: list[CrossPair]) -> list[CrossPair]:
    qi = {n: i for i, n in enumerate(screening["questioned"]["accounts"])}
    ki = {n: i for i, n in enumerate(screening["candidates"]["accounts"])}
    sid = screening["screening_id"]
    return [
        p.model_copy(update={"pair_ref": f"{sid}.{qi[p.questioned]}.{ki[p.candidate]}"})
        for p in pairs
    ]


# -- building and checking a spec --------------------------------------------------------------


def _content_sha256(content: dict[str, Any]) -> str:
    # A spec made before T07 has no evidence checks, and one made with evidence-checks-v1 has
    # checks without `sources`: leaving the empty fields out keeps their hashes.
    checks = content.get("evidence_quality")
    if isinstance(checks, dict) and checks.get("sources") is None:
        checks = {k: v for k, v in checks.items() if k != "sources"}
    return sha256_hex(
        canonical(
            {
                k: checks if k == "evidence_quality" else v
                for k, v in content.items()
                if k not in _HASH_EXCLUDED and not (k == "evidence_quality" and v is None)
            }
        )
    )


def _spec_checks(
    svc: Services,
    sources: tuple[SpecSource, list[SpecSource]],
    parses: dict[str, ParseResult],
) -> EvidenceQuality:
    """T07: the evidence checks of the specified sides (known first account, then pooled)."""
    q, known = sources
    return evidence_checks(
        [(parses[s.file_id], s.account) for s in known],
        [(parses[q.file_id], q.account)],
        svc.settings.quality,
        ([(s.sha256, s.mapping) for s in known], [(q.sha256, q.mapping)]),
    )


def _source(read: _Read, account: str) -> SpecSource:
    return SpecSource(
        file_id=read.entry["file_id"],
        account=account,
        sha256=sha256_hex(read.data),
        n_bytes=len(read.data),
        format=read.fmt,
        mapping=read.mapping,
        mapping_source=read.entry.get("mapping_source") if read.mapping is not None else None,
    )


def _build_spec(
    svc: Services,
    store: CaseStore,
    case: dict[str, Any],
    sides: tuple[CaseChoice, list[CaseChoice]],
    options: tuple[str | None, str | None],
    origin: tuple[ScreeningOrigin | None, str | None],
) -> ComparisonSpec:
    questioned, known = sides
    register, profile_name = options
    screening, supersedes = origin
    profile = svc.profiles.get(profile_name or "")
    if profile is None:
        raise ApiError(422, "unknown_model_profile", "model_profile is not available.")
    reads: dict[str, _Read] = {}
    parses: dict[str, ParseResult] = {}
    sources: list[SpecSource] = []
    for i, choice in enumerate([questioned, *known]):
        if choice.file_id not in reads:
            reads[choice.file_id] = r = _read(store, case, choice.file_id)
            parses[choice.file_id] = _parse(svc, r.data, r.fmt, choice.file_id, r.mapping)
        if not has_speaker(parses[choice.file_id], choice.account):
            # Exact name only; the name is not echoed back.
            side = "questioned" if i == 0 else f"known[{i - 1}]"
            raise ApiError(422, "speaker_not_found", f"{side} has no messages in its file.")
        sources.append(_source(reads[choice.file_id], choice.account))
    q, *k = sources
    if (q.sha256, q.account) in {(s.sha256, s.account) for s in k}:
        raise ApiError(422, "same_account", "The questioned account is also on the known side.")
    _check_pool_sides(
        [(s.sha256, s.account) for s in k], [(q.sha256, q.account)], pooled=len(k) > 1
    )
    content: dict[str, Any] = {
        "spec_version": "comparison-spec-v1",
        "case_id": case["case_id"],
        "questioned": q.model_dump(mode="json"),
        "known": [s.model_dump(mode="json") for s in k],
        "declared_register": register,
        "model_profile": profile.model_profile,
        "model_version": profile.model_version,
        "is_mock": profile.is_mock,
        "selection": SpecSelection(
            parser_version=PARSER_VERSION,
            known_side="pooled_union_dedup" if len(k) > 1 else "single_account",
            quality_config_sha256=quality_sha256(svc),
            profile_rules_sha256=rules_sha256(profile),
        ).model_dump(mode="json"),
        "screening": None if screening is None else screening.model_dump(mode="json"),
        "supersedes": supersedes,
        "evidence_quality": _spec_checks(svc, (q, k), parses).model_dump(mode="json"),
    }
    sha = _content_sha256(content)
    return ComparisonSpec.model_validate(
        content | {"spec_id": sha[:32], "spec_sha256": sha, "created_at": store.now()}
    )


def _check_file(
    svc: Services, store: CaseStore, case: dict[str, Any], src: SpecSource
) -> tuple[_Read, ParseResult] | SpecProblemCode:
    """One specified source file as it is now, or why it can't be read as specified."""
    f = next((x for x in case["files"] if x["file_id"] == src.file_id), None)
    if f is None:
        return "evidence_missing"
    try:
        data = store.file_bytes(case["case_id"], src.file_id)
    except OSError:  # unreadable (permissions, I/O): blocks the run, never a server error
        data = None
    if data is None:
        return "evidence_inaccessible"
    if sha256_hex(data) != src.sha256:
        return "evidence_changed"
    if f.get("mapping") != (None if src.mapping is None else src.mapping.model_dump()):
        return "mapping_changed"
    try:
        parsed = _parse(svc, data, src.format, src.file_id, src.mapping)
    except ApiError:
        return "evidence_unreadable"
    return _Read(f, data, src.format, src.mapping), parsed


def _check_method(svc: Services, spec: ComparisonSpec) -> SpecProblemCode | None:
    if spec.selection.parser_version != PARSER_VERSION:
        return "parser_changed"
    profile = svc.profiles.get(spec.model_profile)
    if profile is None:
        return "profile_unavailable"
    if profile.model_version != spec.model_version or profile.is_mock != spec.is_mock:
        return "profile_changed"
    if quality_sha256(svc) != spec.selection.quality_config_sha256 or (
        rules_sha256(profile) != spec.selection.profile_rules_sha256
    ):
        return "selection_rules_changed"
    return None


def check_spec(
    svc: Services, store: CaseStore, case: dict[str, Any], spec: ComparisonSpec
) -> tuple[SpecCheck, dict[str, tuple[_Read, ParseResult]]]:
    """Every reason the spec cannot be scored exactly as specified now (none = ready), and the
    sources read for the run."""
    problems: list[SpecProblem] = []

    def problem(code: SpecProblemCode, file_id: str | None = None) -> None:
        problems.append(SpecProblem(code=code, file_id=file_id, message=_MESSAGES[code]))

    if _content_sha256(spec.model_dump(mode="json")) != spec.spec_sha256:
        problem("spec_altered")
    ok: dict[str, tuple[_Read, ParseResult]] = {}
    sources = [spec.questioned, *spec.known]
    for src in {s.file_id: s for s in reversed(sources)}.values():
        got = _check_file(svc, store, case, src)
        if isinstance(got, str):
            problem(got, src.file_id)
        else:
            ok[src.file_id] = got
    for src in sources:
        if src.file_id in ok and not has_speaker(ok[src.file_id][1], src.account):
            problem("account_missing", src.file_id)
    if spec.evidence_quality is not None and not problems:
        parses = {f: parsed for f, (_, parsed) in ok.items()}
        live = _spec_checks(svc, (spec.questioned, spec.known), parses)
        if live.checks_sha256 != spec.evidence_quality.checks_sha256:
            problem("evidence_checks_changed")
    method = _check_method(svc, spec)
    if method is not None:
        problem(method)
    status = "blocked" if problems else "ready"
    return SpecCheck(status=status, problems=problems), ok


def _kept_spec(case: dict[str, Any], spec_id: str) -> ComparisonSpec:
    raw = case.get("specs", {}).get(spec_id)
    if raw is None:
        raise not_found()
    return ComparisonSpec.model_validate(raw)


def _from_screening(
    svc: Services, store: CaseStore, case: dict[str, Any], ref: str
) -> ComparisonSpec:
    screening_id, qi, ki = ref.split(".")
    run = next((x for x in case.get("screenings", []) if x["screening_id"] == screening_id), None)
    if run is None:
        raise ApiError(
            404,
            "screening_not_found",
            "That Cross-compare run is no longer kept with the case. Run it again.",
        )
    q_side, k_side = run["questioned"], run["candidates"]
    q_names, k_names = q_side["accounts"], k_side["accounts"]
    if int(qi) >= len(q_names) or int(ki) >= len(k_names):
        raise ApiError(422, "unknown_pair", "screening_pair is not a pair of that run.")
    q = CaseChoice(file_id=q_side["file_id"], account=q_names[int(qi)])
    k = CaseChoice(file_id=k_side["file_id"], account=k_names[int(ki)])
    if q == k:
        raise ApiError(422, "unknown_pair", "screening_pair is not a pair of that run.")
    origin = ScreeningOrigin(
        screening_id=screening_id, time=run["time"], mode=run["mode"], n_pairs=run["n_pairs"]
    )
    spec = _build_spec(
        svc,
        store,
        case,
        (q, [k]),
        (run["declared_register"], run["model_profile"]),
        (origin, None),
    )
    # The spec must describe what was screened: same bytes, mappings, model and selection rules.
    # A screen kept before the rules were recorded can't show it used these rules: stale.
    rules = ("parser_version", "quality_config_sha256", "profile_rules_sha256")
    pinned = spec.selection.model_dump()
    stale = (
        spec.model_version != run["model_version"]
        or any(k not in run or run[k] != pinned[k] for k in rules)
        or any(
            src.sha256 != side["sha256"]
            or (None if src.mapping is None else src.mapping.model_dump()) != side["mapping"]
            for src, side in ((spec.questioned, q_side), (spec.known[0], k_side))
        )
    )
    if stale:
        raise ApiError(
            409,
            "screening_stale",
            "A file, its mapping, the model or the selection rules changed since that "
            "Cross-compare run. Run it again before taking a pair to the Bench.",
        )
    return spec


def _audit_spec(store: CaseStore, spec: ComparisonSpec) -> None:
    store.record(
        spec.case_id,
        "comparison_specified",
        spec_id=spec.spec_id,
        spec_sha256=spec.spec_sha256,
        questioned_file_id=spec.questioned.file_id,
        questioned_file_sha256=spec.questioned.sha256,
        questioned_account_sha256=sha256_hex(spec.questioned.account),
        known_file_id=spec.known[0].file_id,
        known=[
            {"file_id": s.file_id, "file_sha256": s.sha256, "account_sha256": sha256_hex(s.account)}
            for s in spec.known
        ],
        declared_register=spec.declared_register,
        model_profile=spec.model_profile,
        model_version=spec.model_version,
        screening_id=None if spec.screening is None else spec.screening.screening_id,
        supersedes=spec.supersedes,
    )


# -- HTTP --------------------------------------------------------------------------------------

_SPEC_ERRORS = error_responses(400, 404, 409, 415, 422, 500)


@cases_router.post(
    "/{case_id}/specs",
    status_code=201,
    response_model=ComparisonSpecResponse,
    responses=_SPEC_ERRORS,
    summary="Pin a comparison specification (from a Cross-compare pair, or an edited pair)",
)
def create_spec(
    case_id: CaseIdPath, body: ComparisonSpecCreateRequest, svc: Svc, store: Store
) -> ComparisonSpecResponse:
    case = _get(store, case_id)
    explicit = (body.questioned, body.known, body.declared_register, body.model_profile)
    if body.screening_pair is not None:
        if any(x is not None for x in explicit) or body.supersedes is not None:
            raise ApiError(
                400,
                "malformed_request",
                "screening_pair takes no other fields: they come from the screen.",
            )
        spec = _from_screening(svc, store, case, body.screening_pair)
    else:
        if body.questioned is None or body.known is None or body.model_profile is None:
            raise ApiError(
                400,
                "malformed_request",
                "Send screening_pair, or questioned, known and model_profile.",
            )
        screening = None
        if body.supersedes is not None:
            screening = _kept_spec(case, body.supersedes).screening
        spec = _build_spec(
            svc,
            store,
            case,
            (body.questioned, body.known),
            (body.declared_register, body.model_profile),
            (screening, body.supersedes),
        )

    def audit() -> None:
        try:
            _audit_spec(store, spec)
        except OSError:
            raise _audit_failed() from None

    try:
        # The audit entry is written under the store lock; if it fails, the case is restored
        # as it was, including any spec evicted at the SPECS_KEPT limit.
        kept, _ = store.add_spec(case_id, spec.model_dump(mode="json"), audit=audit)
    except FileNotFoundError:
        raise not_found() from None
    except OSError:
        raise _audit_failed() from None
    spec = ComparisonSpec.model_validate(kept)
    return ComparisonSpecResponse(spec=spec, check=check_spec(svc, store, case, spec)[0])


@cases_router.get(
    "/{case_id}/specs/{spec_id}",
    response_model=ComparisonSpecResponse,
    responses=error_responses(400, 404),
    summary="A comparison specification and whether it can be scored now",
)
def get_spec(
    case_id: CaseIdPath, spec_id: SpecIdPath, svc: Svc, store: Store
) -> ComparisonSpecResponse:
    case = _get(store, case_id)
    spec = _kept_spec(case, spec_id)
    return ComparisonSpecResponse(spec=spec, check=check_spec(svc, store, case, spec)[0])


@cases_router.post(
    "/{case_id}/specs/{spec_id}/comparisons",
    status_code=201,
    response_model=JobStatusResponse,
    responses=_SPEC_ERRORS,
    summary="Score a confirmed specification from the case's own files",
)
def run_spec(
    case_id: CaseIdPath,
    spec_id: SpecIdPath,
    body: SpecRunRequest,
    response: Response,
    svc: Svc,
    sid: Session,
    store: Store,
) -> JobStatusResponse:
    case = _get(store, case_id)
    spec = _kept_spec(case, spec_id)
    if body.confirmed_spec_sha256 != spec.spec_sha256:
        raise ApiError(
            409, "spec_not_confirmed", "Confirm the specification as it is now before comparing."
        )
    check_genre_confirmation(body.confirm_declared_register, spec.declared_register)
    check, read = check_spec(svc, store, case, spec)
    if check.status == "blocked":
        codes = ", ".join(p.code + (f" ({p.file_id})" if p.file_id else "") for p in check.problems)
        raise ApiError(409, "spec_blocked", f"This specification cannot be scored: {codes}.")
    profile = svc.profiles[spec.model_profile]
    # T07: the checks pinned in the spec (equal to the live ones, or the check above blocks) were
    # shown with it, so confirming its hash is the examiner's review of them. A spec made before
    # T07 is scored with its live checks recorded, as not reviewed.
    checks = spec.evidence_quality
    review = None
    if checks is None:
        checks = _spec_checks(
            svc, (spec.questioned, spec.known), {f: p for f, (_, p) in read.items()}
        )
    else:
        review = EvidenceReview(
            checks_sha256=checks.checks_sha256,
            reviewed=[i.code for i in checks.issues],
            via="spec_confirmation",
        )

    def side(src: SpecSource) -> SideIn:
        r, parsed = read[src.file_id]
        return SideIn(r.data, src.format, parsed, src.account, src.mapping, src.mapping_source)

    first, *rest = spec.known
    pooled = [
        _Pooled(
            PooledAccountIn(file=i, speaker=src.account, file_id=src.file_id),
            read[src.file_id][1],
            read[src.file_id][0].data,
            src.format,
        )
        for i, src in enumerate(rest)
    ]
    job = run_comparison(
        svc,
        sid,
        store,
        profile,
        (side(first), side(spec.questioned)),
        (pooled, []),
        RunOptions(
            writing_register=spec.declared_register,
            case_id=case_id,
            known_file_id=first.file_id,
            questioned_file_id=spec.questioned.file_id,
            spec=spec,
            genre_confirmed=body.confirm_declared_register,
            evidence=(checks, review),
        ),
    )
    response.headers["Location"] = f"/v1/comparisons/{job.job_id}"
    return _status(job)
