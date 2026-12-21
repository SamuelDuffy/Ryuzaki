"""Local Sigma and YARA rule matching (gap 13, experimental): read-only rule profiles of a case
and their runs over a bounded set of exhibits.

- `GET    /v1/cases/{case_id}/rule-profiles`: the imported profiles (every rule with its id,
  declared status, hash and load status) and whether each engine is installed as pinned.
- `POST   /v1/cases/{case_id}/rule-profiles`: import one profile (`ryuzaki-rule-profile-v1`
  YAML). A profile is never edited: a change is a new version; the same name and version with
  other bytes is refused.
- `DELETE /v1/cases/{case_id}/rule-profiles/{profile_id}`: remove one.
- `GET    /v1/cases/{case_id}/rule-profiles/{profile_id}/matches?file_id=...`: run it over the
  chosen exhibits (`RuleRunResult`, `algorithmic_candidate`). Computed per request from the
  kept bytes and the kept profile file, so the same inputs give the same `result_id`.

Storage: `<case>/rule_profiles.json` (0600, atomic, under the case lock; deleted and expired with
the case). The profile file is kept as imported and re-compiled on each run; a run refuses a
profile whose recorded engine version differs from the installed one (409
`engine_changed`). Imports and removals are audited with ids, the engine, counts and the file's
SHA-256, never the profile name, a rule or a filename. Runs return offsets only: no record
value, matched bytes or message text is returned or logged.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Annotated, Any

from fastapi import File, Query, Response, UploadFile
from fastapi import Path as PathParam
from ryuzaki_core.rule_match import sigma, yara_scan
from ryuzaki_core.rule_match.profile import (
    PROFILE_BYTES_MAX,
    ProfileError,
    current_engine,
    parse_profile,
)
from ryuzaki_core.rule_match.run import Target, run_profile
from ryuzaki_core.schemas.evidence import (
    DIGEST_ID_PATTERN,
    EVIDENCE_FILE_ID_PATTERN,
    CaseSnapshot,
    CoverageCount,
    EvidenceScope,
    digest_id,
)
from ryuzaki_core.schemas.rule_match import (
    RULE_MATCH_FEATURE,
    RULE_PROFILE_FORMAT,
    RULE_PROFILES_MAX,
    RuleProfileInfo,
    RuleRunPayload,
    RuleRunResult,
)

from .audit import canonical, sha256_hex
from .cases import (
    CaseIdPath,
    CaseStore,
    Store,
    _audit_failed,
    _get,
    _write_atomic,
    artifact_entries,
    cases_router,
)
from .device_logs import check_pin
from .errors import ApiError, error_responses, not_found
from .evidence_events import artifact_source, snapshot_source
from .log_redaction import SafeStr
from .transport_rule_match import RuleEngineStatus, RuleProfilesResponse, RuleRunResponse

log = logging.getLogger("ryuzaki_api.rule_match")

RULE_MATCH_REVISION = "1"
ProfileIdPath = Annotated[str, PathParam(pattern=DIGEST_ID_PATTERN)]


# -- storage ----------------------------------------------------------------------------------


def _path(store: CaseStore, case_id: str) -> Any:
    return store._case_dir(case_id) / "rule_profiles.json"


def _read_raw(store: CaseStore, case_id: str) -> bytes | None:
    try:
        return bytes(_path(store, case_id).read_bytes())
    except FileNotFoundError:
        return None


def _stored(store: CaseStore, case_id: str) -> list[dict[str, Any]]:
    """The kept profiles `{info, source}` in import order (`source`: the file as imported)."""
    raw = _read_raw(store, case_id)
    if raw is None:
        return []
    try:
        profiles: list[dict[str, Any]] = json.loads(raw)["profiles"]
    except (json.JSONDecodeError, KeyError, TypeError):
        log.warning("rule profiles unreadable case=%s", SafeStr(case_id))
        raise ApiError(
            500, "internal_error", "The case's rule profiles could not be read."
        ) from None
    return profiles


def _write_and_record(
    store: CaseStore,
    case_id: str,
    profiles: list[dict[str, Any]],
    event: str,
    info: RuleProfileInfo,
) -> None:
    path = _path(store, case_id)
    previous = _read_raw(store, case_id)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _write_atomic(path, json.dumps({"profiles": profiles}, ensure_ascii=False).encode())
    try:
        store.record(
            case_id,
            event,
            rule_profile_id=info.profile_id,
            rule_engine=info.engine.engine,
            rule_profile_sha256=info.file_sha256,
            n_rules=len(info.rules),
            n_rules_loaded=info.n_loaded,
        )
    except OSError:
        if previous is None:
            path.unlink(missing_ok=True)
        else:
            _write_atomic(path, previous)
        raise _audit_failed() from None


def _engines() -> list[RuleEngineStatus]:
    y = yara_scan.engine_status()
    return [
        RuleEngineStatus(
            engine="sigma",
            name=sigma.SIGMA_ENGINE,
            pinned_version=sigma.SIGMA_ENGINE_VERSION,
            available=True,
            installed_version=sigma.SIGMA_ENGINE_VERSION,
        ),
        RuleEngineStatus(
            engine="yara",
            name=yara_scan.YARA_ENGINE,
            pinned_version=yara_scan.YARA_PINNED_VERSION,
            available=y.available,
            installed_version=y.installed_version,
            library_version=y.library_version,
            reason=y.reason,
        ),
    ]


# -- running ----------------------------------------------------------------------------------


def _exhibits(case: dict[str, Any]) -> dict[str, tuple[Any, int]]:
    """Every exhibit of the case (message or not) by file id: its snapshot source and size."""
    out: dict[str, tuple[Any, int]] = {}
    for f in case["files"]:
        out[f["file_id"]] = (snapshot_source(f), int(f["preview"]["n_bytes"]))
    for a in artifact_entries(case):
        src = artifact_source(a)
        out[src.file_id] = (src, int(a["n_bytes"]))
    return out


def _kept(store: CaseStore, case_id: str, file_id: str, sha256: str) -> bytes | None:
    try:
        data = store.file_bytes(case_id, file_id)
    except OSError:
        return None
    return data if data is not None and sha256_hex(data) == sha256 else None


def run_rules(
    store: CaseStore,
    case: dict[str, Any],
    snapshot: CaseSnapshot,
    profile_id: str,
    file_ids: list[str],
) -> RuleRunResult:
    case_id = case["case_id"]
    with store._lock:
        kept = next(
            (p for p in _stored(store, case_id) if p["info"]["profile_id"] == profile_id), None
        )
    if kept is None:
        raise not_found()
    info = RuleProfileInfo.model_validate(kept["info"])
    source = str(kept["source"]).encode()
    try:
        installed = current_engine(info.engine.engine)
    except yara_scan.YaraUnavailable:
        raise ApiError(
            409,
            "engine_unavailable",
            f"The pinned YARA engine ({yara_scan.YARA_ENGINE} {yara_scan.YARA_PINNED_VERSION}) is "
            "not installed on this machine.",
        ) from None
    if installed != info.engine or sha256_hex(source) != info.file_sha256:
        raise ApiError(
            409,
            "engine_changed",
            "The installed rule engine differs from the one this profile was imported with: "
            "import the profile again to pin the new engine.",
        )
    parsed = parse_profile(source)
    if tuple(r.info for r in parsed.rules) != info.rules:
        raise ApiError(
            409, "engine_changed", "The profile no longer compiles to its recorded rules."
        )
    ids = list(dict.fromkeys(file_ids))
    if len(ids) > info.limits.max_targets:
        raise ApiError(
            422,
            "too_many_targets",
            f"This profile runs over at most {info.limits.max_targets} exhibits at a time.",
        )
    exhibits = _exhibits(case)
    if any(i not in exhibits for i in ids):
        raise ApiError(422, "unknown_exhibit", "A requested exhibit is not in this case.")
    targets = []
    for fid in ids:
        src, n_bytes = exhibits[fid]
        targets.append(
            Target(fid, src.file_sha256, n_bytes, _kept(store, case_id, fid, src.file_sha256))
        )
    out = run_profile(parsed, info.file_sha256, targets)
    reasons: list[str] = sorted({t.reason for t in out.targets if t.reason is not None})
    if out.candidates_truncated:
        reasons.append("candidates_truncated")
    payload = RuleRunPayload(
        profile=info,
        engine=installed,
        targets=out.targets,
        outcomes=out.outcomes,
        candidates=out.candidates,
        candidates_truncated=out.candidates_truncated,
    )
    scanned = sum(1 for t in out.targets if t.status == "scanned")
    coverage = (
        CoverageCount(
            name="exhibits_scanned",
            count=scanned,
            unit="exhibits",
            denominator=len(out.targets),
            denominator_name="exhibits_requested",
        ),
        CoverageCount(
            name="rules_loaded",
            count=info.n_loaded,
            unit="rules",
            denominator=len(info.rules),
            denominator_name="rules_in_profile",
        ),
        CoverageCount(name="candidates", count=len(out.candidates), unit="candidates"),
    )
    config = {
        "rule_match": RULE_MATCH_REVISION,
        "profile": [info.profile_id, info.file_sha256],
        "engine": installed.model_dump(mode="json"),
        "targets": ids,
    }
    result = RuleRunResult.seal(
        feature=RULE_MATCH_FEATURE,
        feature_revision=RULE_MATCH_REVISION,
        case_id=case_id,
        snapshot_id=snapshot.snapshot_id,
        scope=EvidenceScope(case_id=case_id, snapshot_id=snapshot.snapshot_id, file_ids=tuple(ids)),
        config_sha256=sha256_hex(canonical(config)),
        status="partial" if reasons else "ready",
        reasons=tuple(reasons),
        observation_class="algorithmic_candidate",
        coverage=coverage,
        payload=payload,
    )
    assert isinstance(result, RuleRunResult)
    return result


# -- routes -----------------------------------------------------------------------------------


@cases_router.get(
    "/{case_id}/rule-profiles",
    response_model=RuleProfilesResponse,
    responses=error_responses(400, 404),
    summary="The case's read-only Sigma and YARA rule profiles and the pinned engines",
)
def list_rule_profiles(
    case_id: CaseIdPath, response: Response, store: Store
) -> RuleProfilesResponse:
    response.headers["Cache-Control"] = "no-store"
    _get(store, case_id)
    with store._lock:
        profiles = [RuleProfileInfo.model_validate(p["info"]) for p in _stored(store, case_id)]
    return RuleProfilesResponse(
        profiles=profiles, engines=_engines(), log_schema_fields=list(sigma.SCHEMA_FIELDS)
    )


@cases_router.post(
    "/{case_id}/rule-profiles",
    status_code=201,
    response_model=RuleProfileInfo,
    responses=error_responses(400, 404, 409, 413, 422, 500),
    summary=f"Import a read-only rule profile ({RULE_PROFILE_FORMAT} YAML; kept on this machine)",
)
async def import_rule_profile(
    case_id: CaseIdPath,
    response: Response,
    store: Store,
    file: Annotated[UploadFile, File(description=f"A {RULE_PROFILE_FORMAT} YAML document.")],
) -> RuleProfileInfo:
    response.headers["Cache-Control"] = "no-store"
    _get(store, case_id)
    data = await file.read(PROFILE_BYTES_MAX + 1)
    if len(data) > PROFILE_BYTES_MAX:
        raise ApiError(413, "payload_too_large", f"A profile is at most {PROFILE_BYTES_MAX} bytes.")
    try:
        parsed = parse_profile(data)
    except ProfileError as e:
        raise ApiError(422, e.code, e.message) from None
    file_sha256 = sha256_hex(data)
    rules = tuple(r.info for r in parsed.rules)
    info = RuleProfileInfo(
        profile_id=digest_id({"case": case_id, "file_sha256": file_sha256}),
        name=parsed.name,
        version=parsed.version,
        format=RULE_PROFILE_FORMAT,
        engine=parsed.engine,
        log_schema=parsed.log_schema,
        file_sha256=file_sha256,
        limits=parsed.limits,
        rules=rules,
        n_loaded=sum(1 for r in rules if r.load_status == "loaded"),
        imported_at=store.now(),
    )
    with store._lock:
        profiles = _stored(store, case_id)
        if any(p["info"]["profile_id"] == info.profile_id for p in profiles):
            raise ApiError(409, "rule_profile_exists", "This profile is already imported.")
        if any(
            (p["info"]["name"], p["info"]["version"]) == (info.name, info.version) for p in profiles
        ):
            raise ApiError(
                409,
                "rule_profile_version_exists",
                "A different profile with this name and version is imported: a profile is "
                "read-only, so give the change a new version.",
            )
        if len(profiles) >= RULE_PROFILES_MAX:
            raise ApiError(
                409,
                "too_many_rule_profiles",
                f"A case keeps at most {RULE_PROFILES_MAX} rule profiles.",
            )
        record = {"info": info.model_dump(mode="json"), "source": data.decode("utf-8")}
        _write_and_record(store, case_id, [*profiles, record], "rule_profile_imported", info)
    log.info("rule profile imported case=%s", SafeStr(case_id))
    return info


@cases_router.delete(
    "/{case_id}/rule-profiles/{profile_id}",
    status_code=204,
    responses=error_responses(400, 404, 500),
    summary="Remove an imported rule profile",
)
def delete_rule_profile(case_id: CaseIdPath, profile_id: ProfileIdPath, store: Store) -> Response:
    _get(store, case_id)
    with store._lock:
        profiles = _stored(store, case_id)
        i = next((i for i, p in enumerate(profiles) if p["info"]["profile_id"] == profile_id), None)
        if i is None:
            raise not_found()
        info = RuleProfileInfo.model_validate(profiles[i]["info"])
        _write_and_record(
            store, case_id, profiles[:i] + profiles[i + 1 :], "rule_profile_removed", info
        )
    log.info("rule profile removed case=%s", SafeStr(case_id))
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@cases_router.get(
    "/{case_id}/rule-profiles/{profile_id}/matches",
    response_model=RuleRunResponse,
    responses=error_responses(400, 404, 409, 422),
    summary="Run a rule profile over chosen exhibits: statuses, outcomes, review candidates",
)
def rule_profile_matches(
    case_id: CaseIdPath,
    profile_id: ProfileIdPath,
    response: Response,
    store: Store,
    file_id: Annotated[
        list[str],
        Query(
            min_length=1,
            description="The exhibits to run over, in order (at most the profile's max_targets).",
        ),
    ],
    snapshot_id: Annotated[
        str | None,
        Query(
            pattern=DIGEST_ID_PATTERN,
            description="The snapshot the caller is reading; 409 snapshot_changed if the case's "
            "sources changed since.",
        ),
    ] = None,
) -> RuleRunResponse:
    response.headers["Cache-Control"] = "no-store"
    if any(not re.match(EVIDENCE_FILE_ID_PATTERN, f) for f in file_id):
        raise ApiError(400, "malformed_request", "file_id must be an exhibit id (E1, E2, ...).")
    case = _get(store, case_id)
    snapshot = check_pin(case, snapshot_id)
    return RuleRunResponse(
        snapshot=snapshot, result=run_rules(store, case, snapshot, profile_id, file_id)
    )
