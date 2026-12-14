"""Replay manifests (T05): export one comparison as a canonical record, and check it offline.

`build_manifest` runs at the end of every comparison (routes.run_comparison) and is kept with
the job, so the manifest is a fixed function of the run: exporting it twice gives the same
bytes, and the printed document can carry its hash. `check_hashes` compares a manifest with the
report, the audit trail and the evidence files a verifier holds, without running anything.
Re-running the comparison is replay.py.

Privacy (CLAUDE.md rule 4): the manifest holds hashes, ids, versions, codes and counts. Account
names appear only as SHA-256 (the same unsalted hash the audit trail uses), and the examiner's
name and case reference are left out: replay does not need them.
"""

from __future__ import annotations

import dataclasses
import functools
import importlib.metadata
import platform
from collections.abc import Mapping
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal

from pydantic import ValidationError
from textstyle_core.ingest import PARSER_VERSION
from textstyle_core.quality import QualityConfig
from textstyle_core.quality.register import REGISTER_GATE_VERSION
from textstyle_core.schemas import ComparisonReport
from textstyle_core.schemas.reports import REPORT_SCHEMA_VERSION

from .audit import AUDIT_VERSION, canonical, sha256_hex, verify_entries
from .settings import _REPO_ROOT, build_is_pinned
from .transport import (
    EVIDENCE_CHECKS_VERSION,
    SPEC_VERSION,
    ComparisonSpec,
    Evidence,
    EvidenceFile,
    ManifestBuild,
    ManifestCheck,
    ManifestCheckCode,
    ManifestCheckName,
    ManifestInput,
    ManifestModel,
    ManifestOptions,
    ManifestResult,
    ManifestSelection,
    ReplayManifest,
)

if TYPE_CHECKING:
    from .scoring import ModelProfile

PACKAGES = ("numpy", "scipy", "scikit-learn", "torch", "transformers", "pydantic", "fastapi")

LIMITS = (
    "A local hash check attests only that the files you hold are byte-identical to those this "
    "manifest names, that the report and the audit entry you hold agree with it, and that the "
    "audit chain you hold is unbroken. Hashes are not signatures: whoever can rewrite the "
    "manifest, the report and the whole audit trail together can make them agree, so keep a "
    "copy of the trail (or its last entry hash) out of the operator's reach. A hash check does "
    "not show that the evidence is authentic, complete or lawfully obtained, that the accounts "
    "were operated by who they appear to be, or that the method is valid for this case; a "
    "replay shows only that the same inputs, profile and dependencies give the same report."
)


# -- hashing helpers shared with specs.py ------------------------------------------------------


def quality_config_sha256(q: QualityConfig) -> str:
    d = dataclasses.asdict(q)
    d["blocking_warnings"] = sorted(d["blocking_warnings"])
    return sha256_hex(canonical(d))


def profile_rules_sha256(profile: ModelProfile) -> str | None:
    rules = getattr(profile.pipeline, "rules", None) if profile.pipeline is not None else None
    return None if rules is None else sha256_hex(canonical(rules()))


def report_sha256(report: ComparisonReport | Mapping[str, Any]) -> str:
    """The report hash printed on the document: canonical JSON of the report as served."""
    body = report.model_dump(mode="json") if isinstance(report, ComparisonReport) else report
    return sha256_hex(canonical(body))


def manifest_sha256(body: Mapping[str, Any]) -> str:
    return sha256_hex(canonical({k: v for k, v in body.items() if k != "manifest_sha256"}))


# -- build -------------------------------------------------------------------------------------


@functools.cache
def _uv_lock_sha256() -> str | None:
    path = _REPO_ROOT / "uv.lock"
    return sha256_hex(path.read_bytes()) if path.is_file() else None


def _package_version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def local_build(code_version: str, api_version: str) -> ManifestBuild:
    """The build and dependency pins of this process."""
    return ManifestBuild(
        build_id=code_version,
        api_version=api_version,
        report_schema_version=REPORT_SCHEMA_VERSION,
        spec_version=SPEC_VERSION,
        audit_version=AUDIT_VERSION,
        python=platform.python_version(),
        platform=f"{platform.system()} {platform.machine()}",
        uv_lock_sha256=_uv_lock_sha256(),
        packages={p: _package_version(p) for p in PACKAGES},
    )


def redact_spec(spec: ComparisonSpec) -> dict[str, Any]:
    """The spec as kept, with each source's account replaced by its SHA-256."""

    def source(s: dict[str, Any]) -> dict[str, Any]:
        out = {k: v for k, v in s.items() if k != "account"}
        return out | {"account_sha256": sha256_hex(s["account"])}

    body = spec.model_dump(mode="json")
    body["questioned"] = source(body["questioned"])
    body["known"] = [source(s) for s in body["known"]]
    return body


def _side_inputs(side: str, f: EvidenceFile, file_id: str | None) -> list[ManifestInput]:
    own = ManifestInput(
        role=side,
        file_id=file_id,
        sha256=f.sha256,
        n_bytes=f.n_bytes,
        format=f.format,
        account_sha256=sha256_hex(f.speaker),
        mapping=f.mapping,
        mapping_source=f.mapping_source,
    )
    return [own] + [
        ManifestInput(
            role=f"{side}.pool{i}",
            file_id=p.file_id,
            sha256=p.sha256,
            n_bytes=p.n_bytes,
            format=p.format,
            account_sha256=sha256_hex(p.speaker),
            link_basis=p.link_basis,
        )
        for i, p in enumerate(f.pooled_with, start=1)
    ]


@dataclasses.dataclass(frozen=True)
class RunFacts:
    """What run_comparison knows about one finished comparison."""

    job_id: str
    analysed_at: datetime
    report: ComparisonReport
    evidence: Evidence
    profile: ModelProfile
    spec: ComparisonSpec | None
    file_ids: tuple[str | None, str | None]
    """(known, questioned) case exhibits, when named."""
    quality: QualityConfig
    build: ManifestBuild
    report_sha256: str
    audit_entry_sha256: str
    audit_persistent: bool


def build_manifest(run: RunFacts) -> ReplayManifest:
    ev, r = run.evidence, run.report
    checks, review = ev.evidence_quality, ev.evidence_review
    body: dict[str, Any] = {
        "job_id": run.job_id,
        "analysed_at": run.analysed_at,
        "spec": None if run.spec is None else redact_spec(run.spec),
        "inputs": _side_inputs("known", ev.file_a, run.file_ids[0])
        + _side_inputs("questioned", ev.file_b, run.file_ids[1]),
        "options": ManifestOptions(
            declared_register=ev.declared_register,
            genre_confirmed=ev.genre_confirmed,
            evidence_checks_sha256=None if checks is None else checks.checks_sha256,
            evidence_issues=[] if checks is None else [i.code for i in checks.issues],
            evidence_review=review,
        ),
        "selection": ManifestSelection(
            parser_version=PARSER_VERSION,
            known_side="pooled_union_dedup" if ev.file_a.pooled_with else "single_account",
            questioned_side="pooled_union_dedup" if ev.file_b.pooled_with else "single_account",
            quality_config_sha256=quality_config_sha256(run.quality),
            profile_rules_sha256=profile_rules_sha256(run.profile),
            evidence_checks_version=EVIDENCE_CHECKS_VERSION,
            register_gate_version=REGISTER_GATE_VERSION,
        ),
        "model": ManifestModel(
            model_profile=run.profile.model_profile,
            model_version=run.profile.model_version,
            is_mock=run.profile.is_mock,
            profile_sha256=run.profile.profile_sha256,
            calibration_population=r.calibration_population,
            component_versions=dict(r.model_versions),
        ),
        "build": run.build,
        "result": ManifestResult(
            report_sha256=run.report_sha256,
            decision=r.decision,
            abstention_reason=r.abstention_reason,
            log10_likelihood_ratio=r.log10_likelihood_ratio,
            audit_entry_sha256=run.audit_entry_sha256,
            audit_persistent=run.audit_persistent,
        ),
        "limits": LIMITS,
    }
    draft = ReplayManifest.model_validate(body | {"manifest_sha256": "0" * 64})
    dumped = draft.model_dump(mode="json")
    return draft.model_copy(update={"manifest_sha256": manifest_sha256(dumped)})


# -- offline hash checks -----------------------------------------------------------------------


def check(
    name: ManifestCheckName,
    status: str,
    detail: str,
    code: ManifestCheckCode | None = None,
) -> ManifestCheck:
    return ManifestCheck.model_validate(
        {"name": name, "status": status, "code": code, "detail": detail}
    )


def load_manifest(raw: Mapping[str, Any]) -> tuple[ReplayManifest | None, ManifestCheck]:
    """The manifest, if it is well formed and matches its own hash."""
    try:
        m = ReplayManifest.model_validate(raw)
    except ValidationError:
        return None, check(
            "manifest",
            "fail",
            "Not a replay-manifest-v1 document (unknown version, missing or extra fields).",
            "manifest_invalid",
        )
    problem = _structure_problem(m)
    if problem is not None:
        return None, check("manifest", "fail", problem, "manifest_invalid")
    leaked = m.spec is not None and any(
        "account" in s for s in [m.spec["questioned"], *m.spec["known"]]
    )
    if leaked:
        return None, check(
            "manifest", "fail", "The manifest's spec holds account names.", "manifest_invalid"
        )
    # Hash the document as supplied, so an edit the model would normalise away still shows.
    if (
        manifest_sha256(raw) != m.manifest_sha256
        or manifest_sha256(m.model_dump(mode="json")) != m.manifest_sha256
    ):
        return m, check(
            "manifest",
            "fail",
            "The manifest's content does not match its manifest_sha256 (edited).",
            "manifest_altered",
        )
    return m, check("manifest", "pass", f"manifest_sha256 {m.manifest_sha256} matches.")


def _structure_problem(m: ReplayManifest) -> str | None:
    """What makes a schema-valid manifest unusable: the roles every check relies on (exactly one
    `known` and one `questioned`, no role twice) and the redacted spec's shape (a `questioned`
    source object and a non-empty list of `known` source objects)."""
    roles = [i.role for i in m.inputs]
    if len(set(roles)) != len(roles):
        return "The manifest names an input role more than once."
    if roles.count("known") != 1 or roles.count("questioned") != 1:
        return "The manifest needs exactly one `known` and one `questioned` input."
    if m.spec is None:
        return None
    known, questioned = m.spec.get("known"), m.spec.get("questioned")
    if (
        not isinstance(questioned, dict)
        or not isinstance(known, list)
        or not known
        or not all(isinstance(s, dict) for s in known)
    ):
        return (
            "The manifest's spec is not a redacted specification (a `questioned` source and a "
            "non-empty list of `known` sources)."
        )
    return None


def check_inputs(m: ReplayManifest, inputs: Mapping[str, bytes]) -> ManifestCheck:
    """Each role's supplied bytes against the recorded SHA-256 and size."""
    changed = [
        i.role for i in m.inputs if i.role in inputs and sha256_hex(inputs[i.role]) != i.sha256
    ]
    missing = [i.role for i in m.inputs if i.role not in inputs]
    if changed:
        return check(
            "inputs",
            "fail",
            f"Content differs from the recorded SHA-256: {', '.join(changed)}.",
            "input_changed",
        )
    if missing:
        return check(
            "inputs", "incomplete", f"Not supplied: {', '.join(missing)}.", "input_missing"
        )
    return check("inputs", "pass", f"All {len(m.inputs)} input(s) match their SHA-256.")


def check_report(m: ReplayManifest, supplied: Mapping[str, Any] | None) -> ManifestCheck:
    """An exported report (GET /v1/comparisons/{job}/report, or its `report` object alone)."""
    if supplied is None:
        return check("report", "incomplete", "No exported report was supplied.", "report_missing")
    body = supplied.get("report", supplied) if isinstance(supplied, Mapping) else None
    if not isinstance(body, Mapping) or report_sha256(body) != m.result.report_sha256:
        return check(
            "report",
            "fail",
            "The report's canonical SHA-256 differs from the manifest's report_sha256.",
            "report_changed",
        )
    envelope = {
        "job_id": m.job_id,
        "report_sha256": m.result.report_sha256,
        "audit_entry_sha256": m.result.audit_entry_sha256,
    }
    wrong = [k for k, v in envelope.items() if k in supplied and supplied[k] != v]
    # The manifest's copies of the report's material facts must be the report's own.
    claims: dict[str, tuple[Any, Any]] = {
        "result.decision": (m.result.decision, body.get("decision")),
        "result.abstention_reason": (m.result.abstention_reason, body.get("abstention_reason")),
        "result.log10_likelihood_ratio": (
            m.result.log10_likelihood_ratio,
            body.get("log10_likelihood_ratio"),
        ),
        "model.calibration_population": (
            m.model.calibration_population,
            body.get("calibration_population"),
        ),
        "model.component_versions": (m.model.component_versions, body.get("model_versions") or {}),
    }
    wrong += [k for k, (claimed, actual) in claims.items() if claimed != actual]
    ev = supplied.get("evidence")
    if ev is not None and not isinstance(ev, Mapping):
        wrong.append("evidence")
    if isinstance(ev, Mapping):
        by_role = {i.role: i.sha256 for i in m.inputs}
        for side, role in (("file_a", "known"), ("file_b", "questioned")):
            f = ev.get(side) or {}
            if not isinstance(f, Mapping):
                wrong.append(f"evidence.{side}")
                continue
            if f.get("sha256") != by_role[role]:
                wrong.append(f"evidence.{side}.sha256")
            if sha256_hex(str(f.get("speaker", ""))) != _account(m, role):
                wrong.append(f"evidence.{side}.speaker")
        if (ev.get("spec_sha256") or None) != (m.spec or {}).get("spec_sha256"):
            wrong.append("evidence.spec_sha256")
    if wrong:
        return check(
            "report",
            "fail",
            f"The exported report disagrees with the manifest on: {', '.join(wrong)}.",
            "report_mismatch",
        )
    return check("report", "pass", "The report matches report_sha256 and the manifest's inputs.")


def _account(m: ReplayManifest, role: str) -> str:
    return next(i.account_sha256 for i in m.inputs if i.role == role)


def check_audit(m: ReplayManifest, entries: list[dict[str, Any]] | None) -> ManifestCheck:
    """The audit trail (JSONL entries): chain intact, the run's entry present and in agreement,
    and every recorded export of this manifest naming the same manifest_sha256."""
    if entries is None:
        return check("audit", "incomplete", "No audit trail was supplied.", "audit_missing")
    problems = verify_entries(entries)
    if problems:
        return check(
            "audit",
            "fail",
            f"The audit chain is broken ({len(problems)} problem(s), first: {problems[0]}).",
            "audit_chain_broken",
        )
    entry = next((e for e in entries if e.get("entry_sha256") == m.result.audit_entry_sha256), None)
    if entry is None:
        return check(
            "audit",
            "incomplete",
            "This audit trail is intact but has no entry with the manifest's "
            "audit_entry_sha256 (another service's trail, or a copy taken earlier).",
            "audit_entry_not_found",
        )
    by_role = {i.role: i for i in m.inputs}
    want: dict[str, Any] = {
        "event": "comparison_created",
        "job_id": m.job_id,
        "report_sha256": m.result.report_sha256,
        "decision": m.result.decision,
        "log10_likelihood_ratio": m.result.log10_likelihood_ratio,
        "model_profile": m.model.model_profile,
        "model_version": m.model.model_version,
        "code_version": m.build.build_id,
        "declared_register": m.options.declared_register,
        "file_a_sha256": by_role["known"].sha256,
        "file_b_sha256": by_role["questioned"].sha256,
        "speaker_a_sha256": by_role["known"].account_sha256,
        "speaker_b_sha256": by_role["questioned"].account_sha256,
    }
    if m.spec is not None:
        want["spec_sha256"] = m.spec.get("spec_sha256")
    if m.options.evidence_checks_sha256 is not None:
        want["evidence_checks"] = (entry.get("evidence_checks") or {}) | {
            "checks_sha256": m.options.evidence_checks_sha256
        }
    wrong = [k for k, v in want.items() if entry.get(k) != v]
    exports = [
        e for e in entries if e.get("event") == "manifest_exported" and e.get("job_id") == m.job_id
    ]
    if any(e.get("manifest_sha256") != m.manifest_sha256 for e in exports):
        wrong.append("manifest_exported.manifest_sha256")
    if wrong:
        return check(
            "audit",
            "fail",
            f"The audit entry disagrees with the manifest on: {', '.join(wrong)}.",
            "audit_entry_mismatch",
        )
    return check(
        "audit",
        "pass",
        f"Chain intact ({len(entries)} entries); entry seq {entry.get('seq')} agrees, "
        f"{len(exports)} recorded export(s) of this manifest.",
    )


def check_profile(
    m: ReplayManifest, profile: ModelProfile | None, load_error: bool
) -> ManifestCheck:
    """A loaded profile against the manifest's name, version, mock flag, artifact hash and rules."""
    want = m.model
    if profile is None:
        if load_error:
            return check(
                "profile",
                "incomplete",
                f"Profile {want.model_profile!r} could not be loaded here (a dependency, the "
                "bundle or the model weights are missing).",
                "dependency_missing",
            )
        return check(
            "profile",
            "incomplete",
            f"Profile {want.model_profile!r} is not loaded (supply its bundle).",
            "profile_missing",
        )
    differs = [
        k
        for k, a, b in (
            ("model_version", profile.model_version, want.model_version),
            ("is_mock", profile.is_mock, want.is_mock),
            ("profile_sha256", profile.profile_sha256, want.profile_sha256),
            (
                "profile_rules_sha256",
                profile_rules_sha256(profile),
                m.selection.profile_rules_sha256,
            ),
        )
        if a != b
    ]
    if differs:
        return check(
            "profile",
            "fail",
            f"The loaded profile differs from the manifest's: {', '.join(differs)}.",
            "profile_changed",
        )
    if want.profile_sha256 is None and not want.is_mock:
        return check(
            "profile",
            "incomplete",
            "The manifest records no artifact hash for this profile, so its identity rests on "
            "the version string alone.",
            "profile_unhashed",
        )
    basis = (
        f"profile_sha256 {want.profile_sha256}"
        if want.profile_sha256
        else "a code-defined mock pinned by the build"
    )
    return check("profile", "pass", f"{want.model_profile} {want.model_version}: {basis}.")


def check_profile_bytes(m: ReplayManifest, data: bytes | None) -> ManifestCheck:
    """Hash-only mode: a profile artifact file against profile_sha256."""
    if m.model.profile_sha256 is None:
        return check(
            "profile",
            "pass" if m.model.is_mock else "incomplete",
            "Mock profile: no artifact to hash."
            if m.model.is_mock
            else "The manifest records no artifact hash for this profile.",
            None if m.model.is_mock else "profile_unhashed",
        )
    if data is None:
        return check(
            "profile", "incomplete", "No profile artifact was supplied.", "profile_missing"
        )
    if sha256_hex(data) != m.model.profile_sha256:
        return check(
            "profile",
            "fail",
            "The profile artifact's SHA-256 differs from profile_sha256.",
            "profile_changed",
        )
    return check("profile", "pass", f"profile_sha256 {m.model.profile_sha256} matches.")


def check_dependencies(
    m: ReplayManifest, local: ManifestBuild, quality: QualityConfig
) -> ManifestCheck:
    """Whether this process runs the pinned build and dependencies (needed for a replay)."""
    if m.build.uv_lock_sha256 is None:
        return check(
            "dependencies",
            "incomplete",
            "The manifest pins no uv.lock: the dependencies of the original run are unknown.",
            "dependencies_unpinned",
        )
    if not build_is_pinned(m.build.build_id):
        return check(
            "dependencies",
            "incomplete",
            f"The run's build id {m.build.build_id!r} is the API version, not a code pin "
            "(TEXTSTYLE_BUILD_COMMIT was not set): the replayed code cannot be shown to be the "
            "same.",
            "build_unpinned",
        )
    rec, now = m.build.model_dump(), local.model_dump()
    differs = [k for k in rec if k != "platform" and rec[k] != now[k]]
    if m.selection.parser_version != PARSER_VERSION:
        differs.append("parser_version")
    if m.selection.evidence_checks_version != EVIDENCE_CHECKS_VERSION:
        differs.append("evidence_checks_version")
    if m.selection.register_gate_version != REGISTER_GATE_VERSION:
        differs.append("register_gate_version")
    if differs:
        return check(
            "dependencies",
            "incomplete",
            f"This environment differs from the pinned one: {', '.join(differs)}.",
            "dependencies_differ",
        )
    if quality_config_sha256(quality) != m.selection.quality_config_sha256:
        return check(
            "dependencies",
            "incomplete",
            "The quality-gate configuration differs from the one the run applied.",
            "selection_rules_differ",
        )
    note = "" if rec["platform"] == now["platform"] else f" (platform differs: {now['platform']})"
    return check(
        "dependencies", "pass", f"Build {local.build_id}, uv.lock and packages match{note}."
    )


def overall(checks: list[ManifestCheck]) -> Literal["verified", "failed", "incomplete"]:
    if any(c.status == "fail" for c in checks):
        return "failed"
    if any(c.status == "incomplete" for c in checks):
        return "incomplete"
    return "verified"
