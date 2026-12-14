"""Verify a replay manifest and re-run its comparison (T05).

`verify_manifest` is the one entry point, for the CLI (scripts/verify_manifest.py), the API
(POST /v1/manifests/verify) and the offline demo:

- Without an environment (`env=None`) it checks hashes only: the manifest against itself, the
  supplied evidence files, the exported report, the audit trail and (optionally) the profile
  artifact. Nothing is scored.
- With an environment it also checks that the build, dependencies and quality-gate settings are
  the pinned ones, that the loaded profile is the recorded one, and then re-runs the comparison
  through `routes.run_comparison` (the service's only scoring path) on the supplied bytes, with
  the recorded options, and compares the new report's hash with the recorded one.

Account names are never supplied or stored: each input's account is found by hashing the
parsed names of its file and matching the manifest's `account_sha256`. The re-run writes only
to a scratch in-memory session store and audit log; nothing is kept.
"""

from __future__ import annotations

import json
import os
import platform
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Annotated, Any

from fastapi import File, Form, Response, UploadFile
from pydantic import TypeAdapter, ValidationError
from starlette.concurrency import run_in_threadpool
from textstyle_core.ingest import ParseResult

from .audit import AuditLog, sha256_hex
from .errors import ApiError, error_responses, not_found
from .evidence_quality import evidence_checks
from .manifest import (
    LIMITS,
    check,
    check_audit,
    check_dependencies,
    check_inputs,
    check_profile,
    check_profile_bytes,
    check_report,
    load_manifest,
    local_build,
    overall,
)
from .routes import (
    RunOptions,
    Services,
    Session,
    SideIn,
    Svc,
    _parse,
    _Pooled,
    router,
    run_comparison,
)
from .scoring import ModelProfile, default_profiles
from .sessions import SessionStore
from .settings import API_VERSION, Settings, default_code_version, utc_now
from .specs import _content_sha256
from .transport import (
    ComparisonSpec,
    FieldMapping,
    ManifestCheck,
    ManifestInput,
    ManifestVerification,
    PooledAccountIn,
    ReplayManifest,
    ReplayOutcome,
)


@dataclass(frozen=True)
class ReplayEnv:
    """Where a replay runs: the loaded profiles, the service settings and the build id."""

    profiles: Mapping[str, ModelProfile]
    settings: Settings
    code_version: str
    profile_load_failed: bool = False
    """A profile bundle was named but could not be loaded (a missing dependency or weights)."""


def local_env(bundle: Path | None = None) -> ReplayEnv:
    """This checkout's environment: the default settings and build id, and the profiles the
    service would load (the mock, plus `luar` from `bundle` or TEXTSTYLE_PROFILE_BUNDLE)."""
    saved = os.environ.get("TEXTSTYLE_PROFILE_BUNDLE")
    if bundle is not None:
        os.environ["TEXTSTYLE_PROFILE_BUNDLE"] = str(bundle)
    try:
        named = os.environ.get("TEXTSTYLE_PROFILE_BUNDLE")
        try:
            profiles, failed = default_profiles(), False
        except Exception:  # torch, the weights or the bundle missing: reported, not raised
            profiles, failed = {}, True
        if named and "luar" not in profiles:
            failed = True
        if failed:
            os.environ.pop("TEXTSTYLE_PROFILE_BUNDLE", None)
            profiles = default_profiles()
    finally:
        if saved is None:
            os.environ.pop("TEXTSTYLE_PROFILE_BUNDLE", None)
        else:
            os.environ["TEXTSTYLE_PROFILE_BUNDLE"] = saved
    return ReplayEnv(profiles, Settings(), default_code_version(), failed)


# -- accounts and spec -------------------------------------------------------------------------


@dataclass(frozen=True)
class _Resolved:
    item: ManifestInput
    data: bytes
    parsed: ParseResult
    account: str


def _resolve(
    m: ReplayManifest, inputs: Mapping[str, bytes], svc: Services
) -> tuple[dict[str, _Resolved], list[str]]:
    """Each supplied, hash-matching input parsed as recorded, with the account whose name hashes
    to its account_sha256; and the roles where no such account could be read."""
    out: dict[str, _Resolved] = {}
    lost: list[str] = []
    for item in m.inputs:
        data = inputs.get(item.role)
        if data is None or sha256_hex(data) != item.sha256:
            continue
        try:
            parsed = _parse(svc, data, item.format, item.role, item.mapping)
        except ApiError:
            lost.append(item.role)
            continue
        name = next(
            (
                n
                for n in dict.fromkeys(x.speaker for x in parsed.messages)
                if sha256_hex(n) == item.account_sha256
            ),
            None,
        )
        if name is None:
            lost.append(item.role)
            continue
        out[item.role] = _Resolved(item, data, parsed, name)
    return out, lost


def _spec_roles(m: ReplayManifest) -> list[tuple[dict[str, Any], str]]:
    assert m.spec is not None
    known = m.spec.get("known", [])
    roles = ["known"] + [f"known.pool{i}" for i in range(1, len(known))]
    return [(m.spec["questioned"], "questioned"), *zip(known, roles, strict=True)]


def _check_spec(
    m: ReplayManifest, resolved: dict[str, _Resolved]
) -> tuple[ManifestCheck, ComparisonSpec | None]:
    """Put the resolved names back into the redacted spec and recompute its hash."""
    if m.spec is None:
        return check("spec", "not_applicable", "A direct comparison: no specification."), None
    try:
        sources = _spec_roles(m)
    except (KeyError, ValueError, TypeError):
        sources = None
    by_role = {i.role: i for i in m.inputs}
    if sources is None or any(role not in by_role for _, role in sources):
        return check(
            "spec", "fail", "The specification's sources do not match the inputs.", "spec_altered"
        ), None
    if any(role not in resolved for _, role in sources):
        return check(
            "spec",
            "incomplete",
            "The specification can be checked only with every input supplied.",
            "input_missing",
        ), None
    body = json.loads(json.dumps(m.spec))
    for src, role in _spec_roles(m):
        i = by_role[role]
        same = (
            src.get("account_sha256") == i.account_sha256
            and src.get("sha256") == i.sha256
            and src.get("file_id") == i.file_id
        )
        if not same:
            return check(
                "spec",
                "fail",
                f"The specification's source for {role} differs from the manifest's input.",
                "spec_altered",
            ), None
    body["questioned"] = _named(body["questioned"], resolved["questioned"].account)
    body["known"] = [
        _named(src, resolved[role].account)
        for (src, role) in zip(body["known"], [r for _, r in _spec_roles(m)][1:], strict=True)
    ]
    try:
        spec = ComparisonSpec.model_validate(body)
    except ValidationError:
        return check("spec", "fail", "The specification is not a valid spec.", "spec_altered"), None
    sha = _content_sha256(spec.model_dump(mode="json"))
    agrees = (
        sha == spec.spec_sha256
        and spec.spec_id == sha[:32]
        and spec.model_profile == m.model.model_profile
        and spec.model_version == m.model.model_version
        and spec.declared_register == m.options.declared_register
    )
    if not agrees:
        return check(
            "spec",
            "fail",
            "The specification does not match its spec_sha256, or disagrees with the "
            "manifest's model or declared genre.",
            "spec_altered",
        ), None
    return check("spec", "pass", f"spec_sha256 {spec.spec_sha256} recomputed and matches."), spec


def _named(src: dict[str, Any], account: str) -> dict[str, Any]:
    return {k: v for k, v in src.items() if k != "account_sha256"} | {"account": account}


# -- replay ------------------------------------------------------------------------------------


def _scratch(env: ReplayEnv) -> Services:
    return Services(
        settings=env.settings,
        store=SessionStore(utc_now, timedelta(minutes=5), timedelta(minutes=5)),
        profiles=dict(env.profiles),
        audit=AuditLog(utc_now),
        code_version=env.code_version,
    )


def _replay(
    m: ReplayManifest,
    resolved: dict[str, _Resolved],
    spec: ComparisonSpec | None,
    svc: Services,
) -> tuple[ManifestCheck, ReplayOutcome | None]:
    profile = svc.profiles[m.model.model_profile]

    def side(role: str) -> SideIn:
        r = resolved[role]
        return SideIn(
            r.data, r.item.format, r.parsed, r.account, r.item.mapping, r.item.mapping_source
        )

    def pool(side_name: str) -> list[_Pooled]:
        roles = [i.role for i in m.inputs if i.role.startswith(f"{side_name}.pool")]
        return [
            _Pooled(
                PooledAccountIn(
                    file=n,
                    speaker=resolved[role].account,
                    file_id=resolved[role].item.file_id,
                    link_basis=resolved[role].item.link_basis,
                ),
                resolved[role].parsed,
                resolved[role].data,
                resolved[role].item.format,
            )
            for n, role in enumerate(roles)
        ]

    def files(side_name: str) -> list[tuple[str, FieldMapping | None]]:
        roles = [side_name] + [i.role for i in m.inputs if i.role.startswith(f"{side_name}.pool")]
        return [(sha256_hex(resolved[r].data), resolved[r].item.mapping) for r in roles]

    known, questioned = side("known"), side("questioned")
    pooled = (pool("known"), pool("questioned"))
    checks = evidence_checks(
        [(known.parsed, known.speaker)] + [(p.parsed, p.item.speaker) for p in pooled[0]],
        [(questioned.parsed, questioned.speaker)] + [(p.parsed, p.item.speaker) for p in pooled[1]],
        svc.settings.quality,
        (files("known"), files("questioned")),
    )
    recorded = m.options.evidence_checks_sha256
    try:
        job = run_comparison(
            svc,
            "manifest-replay",
            None,
            profile,
            (known, questioned),
            pooled,
            RunOptions(
                writing_register=m.options.declared_register,
                spec=spec,
                genre_confirmed=m.options.genre_confirmed,
                evidence=None if recorded is None else (checks, m.options.evidence_review),
            ),
        )
    except ApiError:
        return check(
            "replay",
            "incomplete",
            "The pipeline could not run here (a dependency or the model weights are missing).",
            "dependency_missing",
        ), None
    assert job.report_sha256 is not None
    r = job.report
    outcome = ReplayOutcome(
        report_sha256=job.report_sha256,
        decision=r.decision,
        abstention_reason=r.abstention_reason,
        log10_likelihood_ratio=r.log10_likelihood_ratio,
        evidence_checks_sha256=checks.checks_sha256,
        matches=job.report_sha256 == m.result.report_sha256,
    )
    if recorded is not None and checks.checks_sha256 != recorded:
        return check(
            "replay",
            "fail",
            "The evidence checks of the supplied inputs differ from the recorded ones.",
            "evidence_checks_changed",
        ), outcome
    if not outcome.matches and m.build.platform != _this_platform():
        # Floating point can differ across OS/CPU, so a mismatch here proves nothing either way.
        return check(
            "replay",
            "incomplete",
            f"The re-run gave a different report_sha256 on {_this_platform()}; the original ran "
            f"on {m.build.platform}, so the replay must be repeated on that platform.",
            "replay_platform_differs",
        ), outcome
    if not outcome.matches:
        return check(
            "replay",
            "fail",
            f"The re-run gave report_sha256 {outcome.report_sha256}, not the recorded "
            f"{m.result.report_sha256}.",
            "replay_mismatch",
        ), outcome
    return check(
        "replay", "pass", f"The re-run reproduced report_sha256 {outcome.report_sha256}."
    ), outcome


def _this_platform() -> str:
    """Same format as the manifest's build.platform."""
    return f"{platform.system()} {platform.machine()}"


def verify_manifest(
    manifest: Mapping[str, Any],
    *,
    inputs: Mapping[str, bytes] | None = None,
    report: Mapping[str, Any] | None = None,
    audit: list[dict[str, Any]] | None = None,
    env: ReplayEnv | None = None,
    profile_bytes: bytes | None = None,
) -> ManifestVerification:
    """Check a manifest against what the verifier holds; with `env`, also replay it.

    inputs: evidence file bytes by manifest role (`known`, `questioned`, `known.pool1`, ...).
    report: the exported report JSON (GET /v1/comparisons/{job}/report) or its `report` object.
    audit: the audit trail's entries (JSONL lines, parsed).
    env: where to replay (`local_env()`); None = hash checks only.
    profile_bytes: hash-only mode: the profile artifact (bundle file) to check."""
    scope = "hashes" if env is None else "hashes_and_replay"
    m, first = load_manifest(manifest)
    if m is None:
        return ManifestVerification(
            status="failed", scope=scope, manifest_sha256=None, checks=[first], limits=LIMITS
        )
    supplied = dict(inputs or {})
    svc = _scratch(env or ReplayEnv({}, Settings(), default_code_version()))
    resolved, lost = _resolve(m, supplied, svc)
    inputs_check = check_inputs(m, supplied)
    if inputs_check.status == "pass" and lost:
        inputs_check = check(
            "inputs",
            "fail",
            f"No account in the file hashes to the recorded account_sha256: {', '.join(lost)}.",
            "account_not_found",
        )
    spec_check, spec = _check_spec(m, resolved)
    checks = [first, inputs_check, spec_check, check_report(m, report), check_audit(m, audit)]
    outcome = None
    if env is None:
        checks.append(check_profile_bytes(m, profile_bytes))
    else:
        profile = env.profiles.get(m.model.model_profile)
        prof = check_profile(m, profile, env.profile_load_failed)
        deps = check_dependencies(
            m, local_build(env.code_version, API_VERSION), env.settings.quality
        )
        checks += [prof, deps]
        blockers = [c for c in (first, inputs_check, spec_check, prof, deps) if c.status != "pass"]
        if spec_check.status == "not_applicable":
            blockers = [c for c in blockers if c is not spec_check]
        if blockers:
            checks.append(
                check(
                    "replay",
                    "incomplete",
                    "Not re-run until these pass: "
                    + ", ".join(f"{c.name} ({c.code})" for c in blockers)
                    + ".",
                    "replay_not_run",
                )
            )
        else:
            replay_check, outcome = _replay(m, resolved, spec, svc)
            checks.append(replay_check)
    return ManifestVerification(
        status=overall(checks),
        scope=scope,
        manifest_sha256=m.manifest_sha256,
        checks=checks,
        replay=outcome,
        limits=LIMITS,
    )


def read_audit_lines(text: str) -> list[dict[str, Any]] | None:
    """JSONL entries; None if a line is not a JSON object (reported as a broken chain)."""
    try:
        entries = [json.loads(x) for x in text.splitlines() if x.strip()]
    except json.JSONDecodeError:
        return None
    return entries if all(isinstance(e, dict) for e in entries) else None


def verify_paths(
    manifest: Path,
    *,
    inputs: Mapping[str, Path],
    report: Path | None = None,
    audit: Path | None = None,
    env: ReplayEnv | None = None,
    profile_file: Path | None = None,
) -> ManifestVerification:
    """`verify_manifest` on local files (for scripts). A named file that does not exist counts
    as not supplied. A supplied file that is corrupted (not UTF-8, not JSON, or not a JSON
    object) gives a structured failure, never an exception: the manifest `manifest_invalid`,
    the report `report_changed`, the audit trail `audit_chain_broken`."""

    def read(p: Path | None) -> bytes | None:
        return p.read_bytes() if p is not None and p.is_file() else None

    def json_object(data: bytes) -> dict[str, Any] | None:
        try:
            obj = json.loads(data)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return None
        return obj if isinstance(obj, dict) else None

    scope = "hashes" if env is None else "hashes_and_replay"
    raw_manifest = read(manifest)
    doc = None if raw_manifest is None else json_object(raw_manifest)
    if doc is None:
        unreadable = "not found" if raw_manifest is None else "not a readable JSON object"
        return ManifestVerification(
            status="failed",
            scope=scope,
            manifest_sha256=None,
            checks=[
                check("manifest", "fail", f"The manifest file is {unreadable}.", "manifest_invalid")
            ],
            limits=LIMITS,
        )
    raw_report, raw_audit = read(report), read(audit)
    report_doc = None if raw_report is None else json_object(raw_report)
    try:
        text = None if raw_audit is None else raw_audit.decode("utf-8")
    except UnicodeDecodeError:
        text = None
    entries = None if text is None else read_audit_lines(text)
    if raw_audit is not None and entries is None:
        entries = [{"unreadable": True}]  # fails the chain check
    result = verify_manifest(
        doc,
        inputs={k: b for k, p in inputs.items() if (b := read(p)) is not None},
        report=report_doc,
        audit=entries,
        env=env,
        profile_bytes=read(profile_file),
    )
    if raw_report is not None and report_doc is None:
        bad = check(
            "report",
            "fail",
            "The supplied report file is not a readable JSON object (truncated, not UTF-8, or "
            "not a report).",
            "report_changed",
        )
        checks = [bad if c.name == "report" else c for c in result.checks]
        result = result.model_copy(update={"checks": checks, "status": overall(checks)})
    return result


# -- HTTP --------------------------------------------------------------------------------------


@router.get(
    "/comparisons/{job_id}/manifest",
    response_model=ReplayManifest,
    responses=error_responses(400, 404),
    tags=["comparisons"],
    summary="Replay manifest of a comparison (hashes, ids and versions; no text or names)",
)
def get_manifest(job_id: str, response: Response, svc: Svc, sid: Session) -> ReplayManifest:
    job = svc.store.get_job(job_id, sid)
    if job is None or job.manifest is None:
        raise not_found()
    svc.audit.append(
        "manifest_exported", job_id=job.job_id, manifest_sha256=job.manifest.manifest_sha256
    )
    response.headers["Content-Disposition"] = f'attachment; filename="manifest-{job.job_id}.json"'
    response.headers["Cache-Control"] = "no-store"
    return job.manifest


_ROLES: TypeAdapter[list[str]] = TypeAdapter(list[str])


async def _read_small(f: UploadFile | None, field: str, limit: int) -> bytes | None:
    if f is None:
        return None
    data = await f.read(limit + 1)
    if len(data) > limit:
        raise ApiError(413, "payload_too_large", f"{field} exceeds {limit} bytes.")
    return data


def _json_object(data: bytes | None, field: str) -> dict[str, Any] | None:
    if data is None:
        return None
    try:
        obj = json.loads(data)
    except (json.JSONDecodeError, UnicodeDecodeError):
        obj = None
    if not isinstance(obj, dict):
        raise ApiError(400, "malformed_request", f"{field}: expected a JSON object.")
    return obj


@router.post(
    "/manifests/verify",
    response_model=ManifestVerification,
    responses=error_responses(400, 413),
    tags=["comparisons"],
    summary="Verify a replay manifest against supplied files and re-run it with this service",
)
async def verify_manifest_route(
    svc: Svc,
    manifest: Annotated[UploadFile, File(description="The manifest JSON.")],
    report: Annotated[
        UploadFile | None, File(description="The exported report JSON (optional).")
    ] = None,
    audit_log: Annotated[
        UploadFile | None, File(description="The audit trail, JSONL (optional).")
    ] = None,
    inputs: Annotated[
        list[UploadFile] | None,
        File(description="Evidence files, in the order of input_roles."),
    ] = None,
    input_roles: Annotated[
        str | None,
        Form(
            max_length=1000,
            description='JSON array of manifest roles, one per input file (["known", '
            '"questioned", "known.pool1", ...]).',
        ),
    ] = None,
    replay: Annotated[
        bool, Form(description="Re-run the comparison with this service's profiles.")
    ] = True,
) -> ManifestVerification:
    limit = svc.settings.max_file_bytes
    raw = _json_object(await _read_small(manifest, "manifest", limit), "manifest")
    assert raw is not None
    try:
        roles = _ROLES.validate_json(input_roles or "[]")
    except ValidationError:
        raise ApiError(400, "malformed_request", "input_roles: expected a JSON array.") from None
    files = inputs or []
    if len(roles) != len(files) or len(set(roles)) != len(roles):
        raise ApiError(
            400, "malformed_request", "input_roles must name each input file once, in order."
        )
    supplied = {}
    for role, f in zip(roles, files, strict=True):
        data = await _read_small(f, "inputs", limit)
        assert data is not None
        supplied[role] = data
    audit_raw = await _read_small(audit_log, "audit_log", 4 * limit)
    entries = None
    if audit_raw is not None:
        entries = read_audit_lines(audit_raw.decode("utf-8", errors="replace"))
        if entries is None:
            entries = [{"unreadable": True}]
    env = ReplayEnv(svc.profiles, svc.settings, svc.code_version) if replay else None
    report_obj = _json_object(await _read_small(report, "report", 4 * limit), "report")
    # Parsing and the replay's scoring are CPU-bound: off the event loop, as cross.py does.
    result = await run_in_threadpool(
        verify_manifest, raw, inputs=supplied, report=report_obj, audit=entries, env=env
    )
    svc.audit.append(
        "manifest_verified",
        manifest_sha256=result.manifest_sha256,
        status=result.status,
        scope=result.scope,
        codes=[c.code for c in result.checks if c.code is not None],
    )
    return result
