"""T05 manifest-verifier regression: a reference run verifies and replays; every tamper case
fails with its own code; every missing input or dependency gives its own incomplete code.
All text is synthetic."""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import importlib.util
import json
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog
from textstyle_api.manifest import manifest_sha256
from textstyle_api.replay import ReplayEnv, verify_manifest, verify_paths
from textstyle_api.scoring import MockScorer, ModelProfile, default_profiles
from textstyle_api.scoring_wiring import LuarPipeline
from textstyle_api.settings import Settings, default_code_version
from textstyle_core.quality import QualityConfig

from .conftest import FakeClock, make_chat
from .test_scoring_wiring import _bundle, _forum, _StubScorer

MARK = f"zqxman{uuid.uuid4().hex[:12]}"
PROFILE_ARTIFACT = b"synthetic profile bundle bytes v1"
ROOT = Path(__file__).resolve().parents[2]


def _chat(speakers: dict[str, list[str]], day: int = 1) -> str:
    lines, k = [], 0
    for name, texts in speakers.items():
        for t in texts:
            lines.append(f"[2026-01-{day:02d} 10:{k // 60:02d}:{k % 60:02d}] {name}: {t}")
            k += 1
    return "\n".join(lines) + "\n"


KNOWN = _chat({"Ana Synth": [f"{_forum(i)} {MARK}" for i in range(40)], "Bo Synth": ["hi"] * 5})
ALIAS = _chat({"ana.synth": [_forum(i + 200) for i in range(20)]}, day=2)
QUEST = _chat({"Cy Synth": [_forum(i + 500) for i in range(20)]}, day=3)
BUILD_COMMIT = "0" * 39 + "1"  # a synthetic commit id: the build every test run is pinned to


@pytest.fixture(autouse=True)
def _pinned_build(monkeypatch: pytest.MonkeyPatch) -> None:
    """Runs record a pinned build, as a deployment with TEXTSTYLE_BUILD_COMMIT does (without it
    a replay is `build_unpinned`: test_unpinned_build_is_incomplete)."""
    monkeypatch.setenv("TEXTSTYLE_BUILD_COMMIT", BUILD_COMMIT)


def _profile(
    value: float = 0.9, sha: str | None = None, version: str = "test-profile"
) -> ModelProfile:
    pipe = LuarPipeline(_bundle(), _StubScorer(value), version)
    digest = hashlib.sha256(PROFILE_ARTIFACT).hexdigest() if sha is None else sha
    return ModelProfile(
        "real", version, False, "synthetic", MockScorer(), pipeline=pipe, profile_sha256=digest
    )


@dataclasses.dataclass
class Ref:
    client: TestClient
    audit_path: Path
    job_id: str
    manifest: dict[str, Any]
    report: dict[str, Any]
    inputs: dict[str, bytes]
    profiles: dict[str, ModelProfile]

    def audit(self) -> list[dict[str, Any]]:
        return [json.loads(x) for x in self.audit_path.read_text().splitlines() if x]

    def env(self, **changes: Any) -> ReplayEnv:
        base = ReplayEnv(self.profiles, Settings(), default_code_version())
        return dataclasses.replace(base, **changes)

    def verify(self, **override: Any) -> Any:
        manifest = override.pop("manifest", self.manifest)
        kwargs: dict[str, Any] = {
            "inputs": self.inputs,
            "report": self.report,
            "audit": self.audit(),
            "env": self.env(),
        }
        kwargs.update(override)
        return verify_manifest(manifest, **kwargs)


def _codes(result: Any) -> dict[str, str | None]:
    return {c.name: c.code for c in result.checks if c.status in ("fail", "incomplete")}


@pytest.fixture
def ref(make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock) -> Ref:
    """A pooled direct comparison on a calibrated (stub) profile, exported."""
    profiles = default_profiles() | {"real": _profile()}
    audit_path = tmp_path / "audit.jsonl"
    c = make_client(
        settings=Settings(cases_dir=tmp_path / "store"),
        audit=AuditLog(clock, audit_path),
        profiles=profiles,
    )
    files = [
        ("file_a", ("a.txt", KNOWN.encode(), "text/plain")),
        ("file_b", ("b.txt", QUEST.encode(), "text/plain")),
        ("pool_files", ("c.txt", ALIAS.encode(), "text/plain")),
    ]
    data = {
        "speaker_a": "Ana Synth",
        "speaker_b": "Cy Synth",
        "model_profile": "real",
        "writing_register": "forum",
        "case_reference": "CASE-SECRET-REF",
        "examiner": "Examiner Synth",
        "pool_a": json.dumps(
            [{"file": 0, "speaker": "ana.synth", "file_id": "E3", "link_basis": "case_documents"}]
        ),
    }
    r = c.post("/v1/comparisons", files=files, data=data)
    assert r.status_code == 201, r.text
    job = r.json()["job_id"]
    m = c.get(f"/v1/comparisons/{job}/manifest")
    assert m.status_code == 200, m.text
    report = c.get(f"/v1/comparisons/{job}/report").json()
    return Ref(
        c,
        audit_path,
        job,
        m.json(),
        report,
        {"known": KNOWN.encode(), "questioned": QUEST.encode(), "known.pool1": ALIAS.encode()},
        profiles,
    )


def _rehash(m: dict[str, Any]) -> dict[str, Any]:
    m["manifest_sha256"] = manifest_sha256(m)
    return m


# -- the reference run -------------------------------------------------------------------------


def test_reference_run_verifies_and_replays(ref: Ref) -> None:
    m = ref.manifest
    assert m["manifest_version"] == "replay-manifest-v1"
    assert [i["role"] for i in m["inputs"]] == ["known", "known.pool1", "questioned"]
    assert m["result"]["report_sha256"] == ref.report["report_sha256"]
    assert m["result"]["audit_entry_sha256"] == ref.report["audit_entry_sha256"]
    assert m["model"]["profile_sha256"] == hashlib.sha256(PROFILE_ARTIFACT).hexdigest()
    assert m["selection"]["known_side"] == "pooled_union_dedup"
    assert (
        m["build"]["uv_lock_sha256"] == hashlib.sha256((ROOT / "uv.lock").read_bytes()).hexdigest()
    )
    assert ref.report["report"]["decision"] != "INCONCLUSIVE"  # a calibrated result to replay

    res = ref.verify()
    assert res.status == "verified", res.checks
    assert res.scope == "hashes_and_replay"
    assert {c.name for c in res.checks} == {
        "manifest", "inputs", "spec", "report", "audit", "profile", "dependencies", "replay",
    }  # fmt: skip
    assert res.replay is not None and res.replay.matches
    assert res.replay.report_sha256 == m["result"]["report_sha256"]
    assert res.replay.decision == ref.report["report"]["decision"]

    # Hash-only mode: nothing is run; the profile is checked from its artifact bytes.
    res = ref.verify(env=None, profile_bytes=PROFILE_ARTIFACT)
    assert res.status == "verified" and res.scope == "hashes" and res.replay is None
    assert _codes(ref.verify(env=None)) == {"profile": "profile_missing"}


def test_manifest_holds_no_text_names_or_examiner(ref: Ref) -> None:
    text = json.dumps(ref.manifest)
    for secret in (MARK, "Ana Synth", "ana.synth", "Cy Synth", "Examiner Synth", "CASE-SECRET"):
        assert secret not in text
    assert ref.manifest["inputs"][0]["account_sha256"] == hashlib.sha256(b"Ana Synth").hexdigest()


def test_export_is_deterministic_and_audited(ref: Ref) -> None:
    again = ref.client.get(f"/v1/comparisons/{ref.job_id}/manifest").json()
    assert again == ref.manifest
    exports = [e for e in ref.audit() if e["event"] == "manifest_exported"]
    assert len(exports) == 2
    assert {e["manifest_sha256"] for e in exports} == {ref.manifest["manifest_sha256"]}
    assert ref.client.get("/v1/comparisons/nope/manifest").status_code == 404


# -- tampering: each must fail with its own code ---------------------------------------------


def test_changed_input_fails(ref: Ref) -> None:
    for role in ("known", "questioned", "known.pool1"):
        changed = ref.inputs | {role: ref.inputs[role].replace(b"Honestly", b"Frankly", 1)}
        res = ref.verify(inputs=changed)
        assert res.status == "failed"
        assert _codes(res)["inputs"] == "input_changed"
        assert _codes(res)["replay"] == "replay_not_run"


def test_changed_profile_fails(ref: Ref) -> None:
    for other in (_profile(sha="0" * 64), _profile(version="test-profile-2")):
        res = ref.verify(env=ref.env(profiles=ref.profiles | {"real": other}))
        assert res.status == "failed" and _codes(res)["profile"] == "profile_changed"
    res = ref.verify(env=None, profile_bytes=PROFILE_ARTIFACT + b" edited")
    assert res.status == "failed" and _codes(res) == {"profile": "profile_changed"}


def test_profile_that_scores_differently_under_the_same_label_fails_replay(ref: Ref) -> None:
    """Same name, version and hash, different behaviour: only the re-run can see it."""
    res = ref.verify(env=ref.env(profiles=ref.profiles | {"real": _profile(value=0.2)}))
    assert res.status == "failed" and _codes(res) == {"replay": "replay_mismatch"}
    assert res.replay is not None and not res.replay.matches


def test_mismatch_on_another_platform_is_incomplete(
    ref: Ref, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Owner decision 2026-12-13: floating point may differ across OS/CPU, so a mismatching
    replay on another platform is incomplete (repeat it there), not evidence of tampering."""
    from textstyle_api import replay

    monkeypatch.setattr(replay, "_this_platform", lambda: "OtherOS othercpu")
    res = ref.verify(env=ref.env(profiles=ref.profiles | {"real": _profile(value=0.2)}))
    assert res.status == "incomplete" and _codes(res) == {"replay": "replay_platform_differs"}


def test_edited_manifest_fails(ref: Ref) -> None:
    m = copy.deepcopy(ref.manifest)
    m["result"]["decision"] = "INCONSISTENT"  # not re-hashed
    res = ref.verify(manifest=m)
    assert res.status == "failed" and _codes(res)["manifest"] == "manifest_altered"

    # Re-hashed: the manifest is self-consistent, so only the cross-checks can catch it.
    m = _rehash(copy.deepcopy(ref.manifest))
    m["result"]["log10_likelihood_ratio"] = 3.0
    res = ref.verify(manifest=_rehash(m))
    assert res.status == "failed" and _codes(res) == {
        "audit": "audit_entry_mismatch",
        "report": "report_mismatch",
    }

    m = copy.deepcopy(ref.manifest)
    m["result"]["report_sha256"] = "1" * 64
    codes = _codes(ref.verify(manifest=_rehash(m)))
    assert codes["report"] == "report_changed" and codes["audit"] == "audit_entry_mismatch"
    assert codes["replay"] == "replay_mismatch"

    m = copy.deepcopy(ref.manifest)
    m["inputs"][2]["account_sha256"] = hashlib.sha256(b"Di Synth").hexdigest()
    codes = _codes(ref.verify(manifest=_rehash(m)))
    assert codes["inputs"] == "account_not_found" and codes["audit"] == "audit_entry_mismatch"

    m = copy.deepcopy(ref.manifest)
    m["options"]["declared_register"] = None
    codes = _codes(ref.verify(manifest=_rehash(m)))
    assert codes["audit"] == "audit_entry_mismatch" and codes["replay"] == "replay_mismatch"


def test_malformed_manifest_fails(ref: Ref) -> None:
    edits: list[tuple[str | None, dict[str, Any]]] = [
        (None, {"manifest_version": "replay-manifest-v0"}),
        (None, {"extra_field": 1}),
        ("inputs", {"account": "Ana Synth"}),
    ]
    for where, change in edits:
        m = copy.deepcopy(ref.manifest)
        (m if where is None else m[where][0]).update(change)
        res = ref.verify(manifest=m)
        assert res.status == "failed" and _codes(res) == {"manifest": "manifest_invalid"}


def test_malformed_nested_manifest_is_invalid_not_an_error(ref: Ref) -> None:
    """Schema-valid but unusable: roles missing or repeated, or a spec of the wrong shape. Each
    is a structured manifest_invalid (re-hashed or not), in both modes, never an exception."""
    known, pool, quest = ref.manifest["inputs"]
    cases: list[dict[str, Any]] = [
        {"spec": {"known": None}},
        {"spec": {"known": [], "questioned": {}}},
        {"spec": {"known": ["x"], "questioned": {}}},
        {"spec": {"known": [{}], "questioned": None}},
        {"inputs": []},
        {"inputs": [known, pool]},
        {"inputs": [pool, quest]},
        {"inputs": [known, known, quest]},
        {"inputs": [known, pool, pool, quest]},
    ]
    for change in cases:
        for rehash in (False, True):
            m = copy.deepcopy(ref.manifest) | copy.deepcopy(change)
            m = _rehash(m) if rehash else m
            for env in (ref.env(), None):
                res = ref.verify(manifest=m, env=env)
                assert res.status == "failed", change
                assert [(c.name, c.code) for c in res.checks] == [
                    ("manifest", "manifest_invalid")
                ], change
                assert res.manifest_sha256 is None


def test_malformed_spec_run_manifest_is_invalid(ref: Ref) -> None:
    job, _ = _spec_run(ref.client)
    m = ref.client.get(f"/v1/comparisons/{job}/manifest").json()
    for field, value in (("known", None), ("questioned", None), ("known", []), ("known", [1])):
        edited = copy.deepcopy(m)
        edited["spec"][field] = value
        res = ref.verify(manifest=_rehash(edited))
        assert res.status == "failed" and _codes(res) == {"manifest": "manifest_invalid"}
    r = _verify_form(ref, ref.inputs, manifest=_rehash(m | {"spec": {"known": None}}))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "failed"
    assert [c["code"] for c in r.json()["checks"]] == ["manifest_invalid"]


def test_changed_report_fails(ref: Ref) -> None:
    report = copy.deepcopy(ref.report)
    report["report"]["log10_likelihood_ratio"] += 0.5
    assert _codes(ref.verify(report=report)) == {"report": "report_changed"}
    report = copy.deepcopy(ref.report)
    report["evidence"]["file_b"]["speaker"] = "Di Synth"
    assert _codes(ref.verify(report=report)) == {"report": "report_mismatch"}
    # The report object alone is accepted too.
    assert ref.verify(report=ref.report["report"]).status == "verified"


def test_manifest_claims_must_match_the_report(ref: Ref) -> None:
    """The manifest's copies of the report's material facts (decision, reason, LR, calibration
    population, component versions) are cross-checked against the hash-matching report. With an
    audit snapshot taken before the export (so no manifest_exported entry binds the manifest
    hash) and a re-hashed manifest, the report check alone must catch each edit."""
    entries = ref.audit()
    created = next(
        i
        for i, e in enumerate(entries)
        if e["event"] == "comparison_created" and e.get("job_id") == ref.job_id
    )
    snapshot = entries[: created + 1]
    assert ref.verify(audit=snapshot).status == "verified"
    other = "INCONSISTENT" if ref.manifest["result"]["decision"] == "SUPPORTS" else "SUPPORTS"
    edits: list[tuple[str, str, Any]] = [
        ("result", "abstention_reason", "not_validated_register"),
        ("model", "calibration_population", "another synthetic population"),
        ("model", "component_versions", {"luar": "another-version"}),
        ("result", "decision", other),
        ("result", "log10_likelihood_ratio", 3.0),
    ]
    for section, field, value in edits:
        m = copy.deepcopy(ref.manifest)
        m[section][field] = value
        for env in (ref.env(), None):
            res = ref.verify(manifest=_rehash(m), audit=snapshot, env=env, profile_bytes=None)
            assert res.status == "failed", field
            assert _codes(res)["report"] == "report_mismatch", field
            report = next(c for c in res.checks if c.name == "report")
            assert f"{section}.{field}" in report.detail
        if section == "model" or field == "abstention_reason":
            # Not bound by the audit entry or the replay: only the report check catches it.
            codes = _codes(ref.verify(manifest=_rehash(m), audit=snapshot))
            assert codes == {"report": "report_mismatch"}, field


def test_malformed_report_evidence_is_a_structured_failure(ref: Ref) -> None:
    """Evidence sits outside the report hash, so a malformed evidence block must give
    report_mismatch, through the function and through POST /v1/manifests/verify, not a 500."""
    bad: list[Any] = [["x"], "abc", 1]
    for value in bad:
        for side in ("file_a", "file_b"):
            report = copy.deepcopy(ref.report)
            report["evidence"][side] = value
            res = ref.verify(report=report)
            assert res.status == "failed" and _codes(res) == {"report": "report_mismatch"}
            r = _verify_form(ref, ref.inputs, report=report)
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["status"] == "failed"
            assert {c["name"]: c["code"] for c in body["checks"] if c["status"] == "fail"} == {
                "report": "report_mismatch"
            }
        report = copy.deepcopy(ref.report)
        report["evidence"] = value
        assert _codes(ref.verify(report=report)) == {"report": "report_mismatch"}
        assert _verify_form(ref, ref.inputs, report=report).json()["status"] == "failed"


def test_changed_audit_trail_fails(ref: Ref) -> None:
    entries = ref.audit()
    entries[0]["decision"] = "INCONSISTENT"
    res = ref.verify(audit=entries)
    assert res.status == "failed" and _codes(res) == {"audit": "audit_chain_broken"}
    res = ref.verify(audit=ref.audit()[1:])  # first entry removed
    assert _codes(res) == {"audit": "audit_chain_broken"}


# -- incomplete: each missing piece has its own code -----------------------------------------


def test_missing_inputs_and_records_are_incomplete(ref: Ref) -> None:
    res = ref.verify(inputs={k: v for k, v in ref.inputs.items() if k != "known.pool1"})
    assert res.status == "incomplete"
    assert _codes(res) == {"inputs": "input_missing", "replay": "replay_not_run"}
    assert _codes(ref.verify(report=None)) == {"report": "report_missing"}
    assert _codes(ref.verify(audit=None)) == {"audit": "audit_missing"}
    other = AuditLog(FakeClock())
    other.append("comparison_created", job_id="another")
    res = ref.verify(audit=other.entries())
    assert res.status == "incomplete" and _codes(res) == {"audit": "audit_entry_not_found"}


def test_missing_or_different_dependencies_are_incomplete(ref: Ref) -> None:
    mock_only = {k: v for k, v in ref.profiles.items() if k != "real"}
    res = ref.verify(env=ref.env(profiles=mock_only))
    assert res.status == "incomplete"
    assert _codes(res) == {"profile": "profile_missing", "replay": "replay_not_run"}
    res = ref.verify(env=ref.env(profiles=mock_only, profile_load_failed=True))
    assert _codes(res) == {"profile": "dependency_missing", "replay": "replay_not_run"}
    res = ref.verify(env=ref.env(code_version="textstyle-api other-build"))
    assert _codes(res) == {"dependencies": "dependencies_differ", "replay": "replay_not_run"}
    res = ref.verify(env=ref.env(settings=Settings(quality=QualityConfig(min_messages=3))))
    assert _codes(res) == {"dependencies": "selection_rules_differ", "replay": "replay_not_run"}
    m = copy.deepcopy(ref.manifest)
    m["build"]["packages"]["numpy"] = "0.0.1"
    codes = _codes(ref.verify(manifest=_rehash(m)))
    assert codes["dependencies"] == "dependencies_differ"
    m = copy.deepcopy(ref.manifest)
    m["build"]["uv_lock_sha256"] = None
    codes = _codes(ref.verify(manifest=_rehash(m)))
    assert codes["dependencies"] == "dependencies_unpinned"


def test_profile_without_artifact_hash_is_incomplete(
    make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock
) -> None:
    unhashed = dataclasses.replace(_profile(), profile_sha256=None)
    c = make_client(
        settings=Settings(cases_dir=tmp_path / "s"),
        audit=AuditLog(clock),
        profiles={"real": unhashed},
    )
    r = c.post(
        "/v1/comparisons",
        files={
            "file_a": ("a.txt", KNOWN.encode(), "text/plain"),
            "file_b": ("b.txt", QUEST.encode(), "text/plain"),
        },
        data={"speaker_a": "Ana Synth", "speaker_b": "Cy Synth", "model_profile": "real"},
    )
    job = r.json()["job_id"]
    res = verify_manifest(
        c.get(f"/v1/comparisons/{job}/manifest").json(),
        inputs={"known": KNOWN.encode(), "questioned": QUEST.encode()},
        report=c.get(f"/v1/comparisons/{job}/report").json(),
        audit=c.app.state.services.audit.entries(),  # type: ignore[attr-defined]
        env=ReplayEnv({"real": unhashed}, Settings(), default_code_version()),
    )
    assert res.status == "incomplete" and _codes(res) == {
        "profile": "profile_unhashed",
        "replay": "replay_not_run",
    }


# -- a confirmed specification (T02) ---------------------------------------------------------


def _spec_run(c: TestClient) -> tuple[str, dict[str, Any]]:
    cid = c.post("/v1/cases", json={"name": "t05"}).json()["case_id"]
    for fid, text in (("E1", QUEST), ("E2", KNOWN)):
        r = c.post(
            f"/v1/cases/{cid}/files",
            files={"file": (f"{fid}.txt", text.encode(), "text/plain")},
            data={"file_id": fid},
        )
        assert r.status_code == 201, r.text
    r = c.post(
        f"/v1/cases/{cid}/specs",
        json={
            "questioned": {"file_id": "E1", "account": "Cy Synth"},
            "known": [{"file_id": "E2", "account": "Ana Synth"}],
            "declared_register": "forum",
            "model_profile": "real",
        },
    )
    assert r.status_code == 201, r.text
    spec = r.json()["spec"]
    r = c.post(
        f"/v1/cases/{cid}/specs/{spec['spec_id']}/comparisons",
        json={"confirmed_spec_sha256": spec["spec_sha256"]},
    )
    assert r.status_code == 201, r.text
    return r.json()["job_id"], spec


def test_spec_run_manifest_redacts_names_and_replays(ref: Ref) -> None:
    job, spec = _spec_run(ref.client)
    m = ref.client.get(f"/v1/comparisons/{job}/manifest").json()
    assert m["spec"]["spec_sha256"] == spec["spec_sha256"]
    assert m["spec"]["questioned"]["account_sha256"] == hashlib.sha256(b"Cy Synth").hexdigest()
    assert "account" not in m["spec"]["questioned"]
    assert [i["file_id"] for i in m["inputs"]] == ["E2", "E1"]
    assert "Ana Synth" not in json.dumps(m) and MARK not in json.dumps(m)
    assert m["options"]["evidence_review"]["via"] == "spec_confirmation"
    report = ref.client.get(f"/v1/comparisons/{job}/report").json()
    inputs = {"known": KNOWN.encode(), "questioned": QUEST.encode()}
    res = ref.verify(manifest=m, inputs=inputs, report=report)
    assert res.status == "verified", res.checks
    assert next(c for c in res.checks if c.name == "spec").status == "pass"

    edited = copy.deepcopy(m)
    edited["spec"]["selection"]["known_side"] = "pooled_union_dedup"
    codes = _codes(ref.verify(manifest=_rehash(edited), inputs=inputs, report=report))
    assert codes["spec"] == "spec_altered" and codes["replay"] == "replay_not_run"
    named = copy.deepcopy(m)
    named["spec"]["questioned"]["account"] = "Cy Synth"
    res = ref.verify(manifest=_rehash(named), inputs=inputs, report=report)
    assert _codes(res) == {"manifest": "manifest_invalid"}


# -- API route and CLI -----------------------------------------------------------------------


def _verify_form(
    ref: Ref,
    inputs: dict[str, bytes],
    manifest: dict[str, Any] | None = None,
    report: dict[str, Any] | None = None,
) -> Any:
    body = json.dumps(ref.manifest if manifest is None else manifest).encode()
    rep = json.dumps(ref.report if report is None else report).encode()
    files = [("manifest", ("m.json", body, "application/json"))]
    files.append(("report", ("r.json", rep, "application/json")))
    files.append(("audit_log", ("a.jsonl", ref.audit_path.read_bytes(), "text/plain")))
    files += [("inputs", (f"{i}.txt", b, "text/plain")) for i, b in enumerate(inputs.values())]
    data = {"input_roles": json.dumps(list(inputs))}
    return ref.client.post("/v1/manifests/verify", files=files, data=data)


def test_verify_route_replays_with_the_service_and_is_audited(ref: Ref) -> None:
    r = _verify_form(ref, ref.inputs)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "verified" and r.json()["replay"]["matches"] is True
    changed = ref.inputs | {"questioned": ref.inputs["questioned"] + b"\n"}
    body = _verify_form(ref, changed).json()
    assert body["status"] == "failed"
    assert MARK not in json.dumps(body) and "Cy Synth" not in json.dumps(body)
    events = [e for e in ref.audit() if e["event"] == "manifest_verified"]
    assert [e["status"] for e in events] == ["verified", "failed"]
    bad = ref.client.post(
        "/v1/manifests/verify",
        files=[("manifest", ("m.json", b"[1]", "application/json"))],
    )
    assert bad.status_code == 400


def test_verify_route_runs_off_the_event_loop(ref: Ref, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verification and the replay's scoring run in a worker thread, not on the event loop."""
    import asyncio

    import textstyle_api.replay as replay_mod

    seen: list[bool] = []
    real = replay_mod.verify_manifest

    def spy(*args: Any, **kwargs: Any) -> Any:
        try:
            asyncio.get_running_loop()
            seen.append(True)
        except RuntimeError:
            seen.append(False)
        return real(*args, **kwargs)

    monkeypatch.setattr(replay_mod, "verify_manifest", spy)
    r = _verify_form(ref, ref.inputs)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "verified" and r.json()["replay"]["matches"] is True
    assert seen == [False]


def test_unpinned_build_is_incomplete(
    make_client: Callable[..., TestClient],
    tmp_path: Path,
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without TEXTSTYLE_BUILD_COMMIT the build id is the API version, which any checkout
    reports: the replay is not attempted and the result is never `verified`, even for the
    code-defined mock whose identity rests on the build."""
    monkeypatch.delenv("TEXTSTYLE_BUILD_COMMIT")
    audit_path = tmp_path / "audit.jsonl"
    c = make_client(settings=Settings(cases_dir=tmp_path / "s"), audit=AuditLog(clock, audit_path))
    chat = make_chat({"Alpha Synth": 30, "Beta Synth": 30})
    r = c.post(
        "/v1/comparisons",
        files={
            "file_a": ("a.txt", chat.encode(), "text/plain"),
            "file_b": ("b.txt", chat.encode(), "text/plain"),
        },
        data={"speaker_a": "Alpha Synth", "speaker_b": "Beta Synth"},
    )
    assert r.status_code == 201, r.text
    job = r.json()["job_id"]
    m = c.get(f"/v1/comparisons/{job}/manifest").json()
    assert m["build"]["build_id"] == default_code_version()
    assert m["model"]["is_mock"] is True
    res = verify_manifest(
        m,
        inputs={"known": chat.encode(), "questioned": chat.encode()},
        report=c.get(f"/v1/comparisons/{job}/report").json(),
        audit=[json.loads(x) for x in audit_path.read_text().splitlines() if x],
        env=ReplayEnv(default_profiles(), Settings(), default_code_version()),
    )
    assert res.status == "incomplete" and res.replay is None
    assert _codes(res) == {"dependencies": "build_unpinned", "replay": "replay_not_run"}


def test_cli_forces_the_model_hub_offline(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A caller's HF_HUB_OFFLINE=0 / TRANSFORMERS_OFFLINE=0 must not survive into profile
    loading (where a missing model would otherwise be downloaded)."""
    import os

    spec = importlib.util.spec_from_file_location(
        "verify_manifest", ROOT / "scripts/verify_manifest.py"
    )
    assert spec is not None and spec.loader is not None
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    monkeypatch.setenv("HF_HUB_OFFLINE", "0")
    monkeypatch.setenv("TRANSFORMERS_OFFLINE", "0")
    seen: list[tuple[str | None, str | None]] = []

    def spy(bundle: Path | None = None) -> ReplayEnv:
        seen.append((os.environ.get("HF_HUB_OFFLINE"), os.environ.get("TRANSFORMERS_OFFLINE")))
        return ReplayEnv({}, Settings(), default_code_version())

    monkeypatch.setattr(cli, "local_env", spy)
    (tmp_path / "m.json").write_text("{}")
    assert cli.main([str(tmp_path / "m.json")]) == 1  # not a manifest: failed
    assert seen == [("1", "1")]


def test_cli_exit_codes(
    make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock
) -> None:
    """The script on local files, with the profiles this checkout loads (the mock here)."""
    spec = importlib.util.spec_from_file_location(
        "verify_manifest", ROOT / "scripts/verify_manifest.py"
    )
    assert spec is not None and spec.loader is not None
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    audit_path = tmp_path / "audit.jsonl"
    c = make_client(settings=Settings(cases_dir=tmp_path / "s"), audit=AuditLog(clock, audit_path))
    chat = make_chat({"Alpha Synth": 30, "Beta Synth": 30})
    (tmp_path / "chat.txt").write_text(chat)
    r = c.post(
        "/v1/comparisons",
        files={
            "file_a": ("a.txt", chat.encode(), "text/plain"),
            "file_b": ("b.txt", chat.encode(), "text/plain"),
        },
        data={"speaker_a": "Alpha Synth", "speaker_b": "Beta Synth"},
    )
    job = r.json()["job_id"]
    (tmp_path / "m.json").write_text(c.get(f"/v1/comparisons/{job}/manifest").text)
    (tmp_path / "r.json").write_text(c.get(f"/v1/comparisons/{job}/report").text)
    args = [
        str(tmp_path / "m.json"),
        "--report",
        str(tmp_path / "r.json"),
        "--audit",
        str(audit_path),
    ]
    both = [
        "--input",
        f"known={tmp_path / 'chat.txt'}",
        "--input",
        f"questioned={tmp_path / 'chat.txt'}",
    ]
    assert cli.main([*args, *both]) == 0
    assert cli.main([*args, *both, "--hashes-only"]) == 0
    assert cli.main([*args, both[0], both[1]]) == 2  # questioned not supplied
    (tmp_path / "chat.txt").write_text(chat + "\n")
    assert cli.main([*args, *both]) == 1


def test_corrupted_local_files_give_structured_results(
    ref: Ref, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """verify_paths and the script on corrupted local files: a non-UTF-8 audit trail, a
    truncated, non-UTF-8 or non-object report, and a corrupted manifest each give a failed
    result with a specific code, never an exception (and --json still prints the result)."""
    d = tmp_path / "local"
    d.mkdir()
    manifest, report, audit = d / "m.json", d / "r.json", d / "a.jsonl"
    manifest.write_text(json.dumps(ref.manifest))
    good_report = json.dumps(ref.report)
    report.write_text(good_report)
    audit.write_bytes(ref.audit_path.read_bytes())
    (d / "profile.bin").write_bytes(PROFILE_ARTIFACT)
    inputs = {}
    for role, data in ref.inputs.items():
        (d / f"{role}.txt").write_bytes(data)
        inputs[role] = d / f"{role}.txt"

    def run() -> Any:
        return verify_paths(
            manifest, inputs=inputs, report=report, audit=audit, profile_file=d / "profile.bin"
        )

    assert run().status == "verified"

    audit.write_bytes(b"\xff\xfe not utf-8\n")
    res = run()
    assert res.status == "failed" and _codes(res) == {"audit": "audit_chain_broken"}
    audit.write_bytes(ref.audit_path.read_bytes())

    for corrupt in (good_report[: len(good_report) // 2].encode(), b"[]", b"\xff\xfe{}"):
        report.write_bytes(corrupt)
        res = run()
        assert res.status == "failed" and _codes(res) == {"report": "report_changed"}, corrupt
    report.write_text(good_report)

    for corrupt in (b'{"manifest_version": ', b"[1]", b"\xff\xfe"):
        manifest.write_bytes(corrupt)
        res = run()
        assert res.status == "failed" and res.manifest_sha256 is None
        assert [(c.name, c.code) for c in res.checks] == [("manifest", "manifest_invalid")]
    manifest.write_text(json.dumps(ref.manifest))

    # The script prints the structured result (exit 1, JSON on stdout) for a corrupted report.
    spec = importlib.util.spec_from_file_location(
        "verify_manifest", ROOT / "scripts/verify_manifest.py"
    )
    assert spec is not None and spec.loader is not None
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    report.write_bytes(b"[]")
    args = [str(manifest), "--report", str(report), "--audit", str(audit), "--json"]
    args += [f"--input={role}={path}" for role, path in inputs.items()]
    args += ["--hashes-only", "--profile-file", str(d / "profile.bin")]
    capsys.readouterr()
    assert cli.main(args) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "failed"
    assert {c["name"]: c["code"] for c in out["checks"] if c["status"] == "fail"} == {
        "report": "report_changed"
    }
