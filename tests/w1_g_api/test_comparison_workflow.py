"""T10: the comparison workflow end to end through the HTTP API, as CI gates it.

import -> evidence checks -> one pre-specified comparison (a confirmed spec) -> view (report and
printable document, which must carry the same facts) -> manifest export -> offline verification
and replay -> tamper detection. Also the exploratory Cross-compare -> Bench hand-off.

Two deterministic profiles, no network and no private data:
- a calibrated stub with synthetic coverage metadata (`test_i1_conditions._pipe`): validated
  conditions with both error rates (false SUPPORTS and false INCONSISTENT), and a coverage
  abstention (a long time gap, outside the validated scope);
- (slow) the T06 fixture smoke profile on the synthetic bench-demo exports, whose ground truth
  is known: the different-writer pair must not come out SUPPORTS (a false support), the
  same-writer pair must not come out INCONSISTENT (a false inconsistent), and too little
  questioned text abstains.

The unit-level rules stay in their own tests (test_manifest, test_audit_report,
test_i1_conditions, test_evidence_quality, test_cross_compare); this module only strings them
together."""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import importlib.util
import json
import sys
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.app import create_app
from textstyle_api.audit import AuditLog
from textstyle_api.manifest import manifest_sha256
from textstyle_api.replay import ReplayEnv, verify_manifest
from textstyle_api.report_format import material_facts
from textstyle_api.scoring import MockScorer, ModelProfile, default_profiles
from textstyle_api.settings import Settings, default_code_version, utc_now
from textstyle_api.transport import ReportResponse

from .conftest import FakeClock
from .test_audit_report import _FactParser
from .test_i1_conditions import _pipe
from .test_scoring_wiring import _forum

ROOT = Path(__file__).resolve().parents[2]
BENCH = ROOT / "tests" / "fixtures" / "synthetic_only" / "bench_demo"
TRUTH = json.loads((BENCH / "ground_truth.json").read_text())
STUB_ARTIFACT = b"t10 synthetic coverage profile v1"
BUILD_COMMIT = "0" * 39 + "2"  # a synthetic commit id: the build these runs are pinned to


@pytest.fixture(scope="module", autouse=True)
def _pinned_build() -> Iterator[None]:
    """Runs record a pinned build, as a deployment with TEXTSTYLE_BUILD_COMMIT does; without it
    every replay ends `build_unpinned` (tests/w1_g_api/test_manifest.py). Module scope, so the
    module-scoped smoke flow is built under it too."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("TEXTSTYLE_BUILD_COMMIT", BUILD_COMMIT)
        yield


# -- the steps ------------------------------------------------------------------------------


@dataclasses.dataclass
class Flow:
    client: TestClient
    audit_path: Path
    profiles: dict[str, ModelProfile]
    case_id: str = ""

    def audit(self) -> list[dict[str, Any]]:
        return [json.loads(x) for x in self.audit_path.read_text().splitlines() if x]

    def import_files(self, files: dict[str, tuple[str, bytes]]) -> dict[str, Any]:
        self.case_id = self.client.post("/v1/cases", json={"name": "t10"}).json()["case_id"]
        for fid, (name, data) in files.items():
            r = self.client.post(
                f"/v1/cases/{self.case_id}/files",
                files={"file": (name, data, "application/octet-stream")},
                data={"file_id": fid},
            )
            assert r.status_code == 201, r.text
        case: dict[str, Any] = self.client.get(f"/v1/cases/{self.case_id}").json()
        return case

    def evidence_checks(
        self, known: tuple[str, bytes, str], questioned: tuple[str, bytes, str]
    ) -> dict[str, Any]:
        r = self.client.post(
            "/v1/evidence-checks",
            files={"file_a": known[:2], "file_b": questioned[:2]},
            data={"speaker_a": known[2], "speaker_b": questioned[2]},
        )
        assert r.status_code == 200, r.text
        out: dict[str, Any] = r.json()
        return out

    def pin(self, body: dict[str, Any]) -> dict[str, Any]:
        r = self.client.post(f"/v1/cases/{self.case_id}/specs", json=body)
        assert r.status_code == 201, r.text
        out: dict[str, Any] = r.json()
        return out

    def run(self, spec: dict[str, Any]) -> str:
        r = self.client.post(
            f"/v1/cases/{self.case_id}/specs/{spec['spec_id']}/comparisons",
            json={"confirmed_spec_sha256": spec["spec_sha256"]},
        )
        assert r.status_code == 201, r.text
        job: str = r.json()["job_id"]
        return job

    def view(self, job: str) -> tuple[dict[str, Any], str]:
        report = self.client.get(f"/v1/comparisons/{job}/report")
        doc = self.client.get(f"/v1/comparisons/{job}/report/document")
        assert report.status_code == 200 and doc.status_code == 200
        return report.json(), doc.text

    def export(self, job: str) -> dict[str, Any]:
        r = self.client.get(f"/v1/comparisons/{job}/manifest")
        assert r.status_code == 200, r.text
        out: dict[str, Any] = r.json()
        return out

    def env(self) -> ReplayEnv:
        return ReplayEnv(self.profiles, Settings(), default_code_version())


def _client(tmp: Path, profiles: dict[str, ModelProfile], clock: Callable[[], datetime]) -> Flow:
    audit_path = tmp / "audit.jsonl"
    app = create_app(
        clock=clock,
        settings=Settings(cases_dir=tmp / "store"),
        audit=AuditLog(clock, audit_path),
        profiles=profiles,
    )
    return Flow(TestClient(app, raise_server_exceptions=False), audit_path, profiles)


def _assert_print_parity(body: dict[str, Any], document: str) -> None:
    """Every material fact of the report is printed once, with the same wording (T04)."""
    parsed = ReportResponse.model_validate(body)
    facts = sorted(list(f) for f in material_facts(parsed.report, parsed.evidence))
    p = _FactParser()
    p.feed(document)
    assert facts and sorted(list(f) for f in p.facts) == facts
    assert body["report_sha256"] in document


def _failed(res: Any) -> set[str]:
    return {c.name for c in res.checks if c.status == "fail"}


def _assert_verifies_and_tampers_fail(
    flow: Flow, manifest: dict[str, Any], body: dict[str, Any], inputs: dict[str, bytes]
) -> None:
    """Hash checks and a replay pass; a changed input, report, manifest or audit line fails."""
    audit = flow.audit()
    res = verify_manifest(manifest, inputs=inputs, report=body, audit=audit, env=flow.env())
    assert res.status == "verified", res.checks
    assert res.replay is not None and res.replay.matches
    assert res.replay.decision == body["report"]["decision"]

    changed = inputs | {"questioned": inputs["questioned"] + b"\n"}
    res = verify_manifest(manifest, inputs=changed, report=body, audit=audit, env=flow.env())
    assert res.status == "failed" and "inputs" in _failed(res)

    edited = copy.deepcopy(body)
    edited["report"]["log10_likelihood_ratio"] = 9.0
    res = verify_manifest(manifest, inputs=inputs, report=edited, audit=audit)
    assert res.status == "failed" and "report" in _failed(res)

    forged = copy.deepcopy(manifest)
    forged["result"]["decision"] = (
        "SUPPORTS" if body["report"]["decision"] != "SUPPORTS" else ("INCONSISTENT")
    )
    res = verify_manifest(forged, inputs=inputs, report=body, audit=audit)
    assert res.status == "failed" and "manifest" in _failed(res)
    forged["manifest_sha256"] = manifest_sha256(
        forged
    )  # re-hashed: the audit/report still catch it
    assert verify_manifest(forged, inputs=inputs, report=body, audit=audit).status == "failed"

    entry = next(
        i
        for i, e in enumerate(audit)
        if e["entry_sha256"] == manifest["result"]["audit_entry_sha256"]
    )
    bad = copy.deepcopy(audit)
    bad[entry]["decision"] = (
        "SUPPORTS" if bad[entry].get("decision") != "SUPPORTS" else "INCONCLUSIVE"
    )
    res = verify_manifest(manifest, inputs=inputs, report=body, audit=bad)
    assert res.status == "failed" and "audit" in _failed(res)


# -- calibrated stub with coverage: error rates, coverage abstention, print parity ------------


def _chat(speaker: str, texts: list[str], start: datetime) -> bytes:
    lines = [
        f"[{(start + timedelta(hours=i)).strftime('%Y-%m-%d %H:%M:%S')}] {speaker}: {t}"
        for i, t in enumerate(texts)
    ]
    return ("\n".join(lines) + "\n").encode()


T0 = datetime(2020, 1, 1, tzinfo=UTC)
KNOWN = _chat("Ana Synth", [_forum(i) for i in range(20)], T0)


def _stub_flow(tmp: Path, clock: FakeClock, value: float) -> Flow:
    digest = hashlib.sha256(STUB_ARTIFACT).hexdigest()
    real = ModelProfile(
        "real", "test-profile", False, "synthetic", MockScorer(), pipeline=_pipe(value=value),
        profile_sha256=digest,
    )  # fmt: skip
    return _client(tmp, default_profiles() | {"real": real}, clock)


@pytest.mark.parametrize(
    ("label", "value", "gap_days", "decision", "reason"),
    [
        ("validated, both error rates shown", 0.95, 3, "SUPPORTS", None),
        ("long gap: coverage abstention", 0.05, 600, "INCONCLUSIVE", "time_gap_not_validated"),
    ],
)
def test_prespecified_comparison_view_export_replay(
    tmp_path: Path,
    clock: FakeClock,
    label: str,
    value: float,
    gap_days: int,
    decision: str,
    reason: str | None,
) -> None:
    flow = _stub_flow(tmp_path, clock, value)
    quest = _chat("Cy Synth", [_forum(i + 100) for i in range(12)], T0 + timedelta(days=gap_days))

    # Import, then the evidence checks the examiner reviews before specifying the pair.
    case = flow.import_files({"E1": ("q.txt", quest), "E2": ("k.txt", KNOWN)})
    assert [f["file_id"] for f in case["files"]] == ["E1", "E2"]
    checks = flow.evidence_checks(("k.txt", KNOWN, "Ana Synth"), ("q.txt", quest, "Cy Synth"))
    assert all(i["effect"] != "not_comparable" for i in checks["issues"])

    # One pre-specified comparison: pinned, confirmed as it is, scored from the case's files.
    pinned = flow.pin(
        {
            "questioned": {"file_id": "E1", "account": "Cy Synth"},
            "known": [{"file_id": "E2", "account": "Ana Synth"}],
            "model_profile": "real",
        }
    )
    assert pinned["check"]["status"] == "ready"
    spec = pinned["spec"]
    assert spec["evidence_quality"]["checks_sha256"] == checks["checks_sha256"]
    job = flow.run(spec)

    body, document = flow.view(job)
    rep = body["report"]
    assert (rep["decision"], rep["abstention_reason"]) == (decision, reason), label
    assert body["evidence"]["spec_sha256"] == spec["spec_sha256"]
    gap = next(c for c in rep["eligibility"]["conditions"] if c["condition"] == "time_gap")
    reg = next(c for c in rep["eligibility"]["conditions"] if c["condition"] == "writing_register")
    # Both directions of error are reported where measured, with their author counts.
    assert reg["false_supports"]["n_authors"] > 0
    assert reg["false_inconsistent"]["n_authors"] > 0
    if reason == "time_gap_not_validated":
        assert gap["state"] == "outside_validated_scope" and gap["withholds"] == ["INCONSISTENT"]
        assert gap["false_inconsistent"] is not None
    else:
        assert gap["state"] == "validated" and gap["withholds"] == []
    _assert_print_parity(body, document)

    manifest = flow.export(job)
    assert manifest["spec"]["spec_sha256"] == spec["spec_sha256"]
    assert manifest["manifest_sha256"] in document  # the signed copy names its manifest
    text = json.dumps(manifest)
    assert "Ana Synth" not in text and _forum(0) not in text
    _assert_verifies_and_tampers_fail(flow, manifest, body, {"known": KNOWN, "questioned": quest})


def test_identical_evidence_is_flagged_and_cannot_decide(tmp_path: Path, clock: FakeClock) -> None:
    flow = _stub_flow(tmp_path, clock, 0.95)
    copy_ = KNOWN.replace(b"Ana Synth", b"Cy Synth")
    flow.import_files({"E1": ("q.txt", copy_), "E2": ("k.txt", KNOWN)})
    checks = flow.evidence_checks(("k.txt", KNOWN, "Ana Synth"), ("q.txt", copy_, "Cy Synth"))
    assert "identical_evidence" in {i["code"] for i in checks["issues"]}
    pinned = flow.pin(
        {
            "questioned": {"file_id": "E1", "account": "Cy Synth"},
            "known": [{"file_id": "E2", "account": "Ana Synth"}],
            "model_profile": "real",
        }
    )
    body, document = flow.view(flow.run(pinned["spec"]))
    assert body["report"]["abstention_reason"] == "evidence_not_comparable"
    assert body["report"]["log10_likelihood_ratio"] is None
    _assert_print_parity(body, document)


# -- (slow) the T06 smoke profile on the bench-demo exports, with ground truth ---------------


def _load_demo() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "demo_offline", ROOT / "scripts" / "demo_offline.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["demo_offline"] = mod
    spec.loader.exec_module(mod)
    return mod


def _bench(name: str) -> bytes:
    data = (BENCH / name).read_bytes()
    assert hashlib.sha256(data).hexdigest() == TRUTH["files_sha256"][name]
    return data


@pytest.fixture(scope="module")
def smoke(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Flow]:
    demo = _load_demo()
    profile = demo.FixtureSmokeProfile()  # deterministic, synthetic, about 15 s
    profiles = default_profiles()
    profiles[demo.PROFILE_NAME] = ModelProfile(
        model_profile=demo.PROFILE_NAME,
        model_version=profile.model_version,
        is_mock=True,
        description=demo.LABEL,
        scorer=profiles["mock"].scorer,
        pipeline=profile,
        profile_sha256=profile.profile_hash,
    )
    flow = _client(tmp_path_factory.mktemp("t10"), profiles, utc_now)
    flow.import_files(
        {
            "E1": ("harbour-tips-telegram.json", _bench("harbour-tips-telegram.json")),
            "E2": ("harbour-crew-discord.json", _bench("harbour-crew-discord.json")),
            "E3": (
                "harbour-tips-excerpt-telegram.json",
                _bench("harbour-tips-excerpt-telegram.json"),
            ),
        }
    )
    yield flow


FILE_IDS = {
    "harbour-tips-telegram.json": "E1",
    "harbour-crew-discord.json": "E2",
    "harbour-tips-excerpt-telegram.json": "E3",
}
CASES = {c["case_id"]: c for c in TRUTH["demo_cases"]}


@pytest.mark.slow
@pytest.mark.parametrize(
    ("case_id", "must_not_be"),
    [
        ("same_writer", "INCONSISTENT"),  # would be a false INCONSISTENT
        ("different_writer", "SUPPORTS"),  # would be a false SUPPORTS
        ("inconclusive_too_little_text", "SUPPORTS"),  # too little text: abstain, not guess
    ],
)
def test_smoke_profile_ground_truth_cases(smoke: Flow, case_id: str, must_not_be: str) -> None:
    case = CASES[case_id]
    kn, qu = case["known"], case["questioned"]
    pinned = smoke.pin(
        {
            "questioned": {"file_id": FILE_IDS[qu["file"]], "account": qu["account"]},
            "known": [{"file_id": FILE_IDS[kn["file"]], "account": kn["account"]}],
            "model_profile": "fixture-smoke",
        }
    )
    assert pinned["check"]["status"] == "ready"
    job = smoke.run(pinned["spec"])
    body, document = smoke.view(job)
    rep = body["report"]
    assert rep["decision"] != must_not_be
    assert (rep["decision"], rep["abstention_reason"]) == (
        case["expected_decision"],
        case["expected_reason"],
    )
    assert rep["limitations"][0].startswith("FIXTURE / SMOKE-PROFILE OUTPUT")
    if rep["log10_likelihood_ratio"] is not None:
        assert rep["calibration_population"].startswith("FIXTURE SMOKE")
    _assert_print_parity(body, document)
    manifest = smoke.export(job)
    inputs = {"known": _bench(kn["file"]), "questioned": _bench(qu["file"])}
    _assert_verifies_and_tampers_fail(smoke, manifest, body, inputs)


@pytest.mark.slow
def test_cross_compare_handoff_scores_the_screened_pair(smoke: Flow) -> None:
    """Exploratory screen -> opaque pair reference -> spec pinned from the screen -> the same
    evidence, model and LR on the Bench; the pair reference names no account."""
    r = smoke.client.post(
        f"/v1/cases/{smoke.case_id}/cross-compare",
        json={
            "questioned_file_id": "E1",
            "account": "bobby_tides",
            "candidates_file_id": "E2",
            "model_profile": "fixture-smoke",
            "plan_only": False,
        },
    )
    assert r.status_code == 200, r.text
    screen = r.json()
    pair = next(p for p in screen["pairs"] if p["candidate"] == "Bob")
    assert "Bob" not in pair["pair_ref"] and "bobby" not in pair["pair_ref"]

    pinned = smoke.pin({"screening_pair": pair["pair_ref"]})
    spec = pinned["spec"]
    assert spec["screening"]["screening_id"] == screen["screening_id"]
    assert (spec["questioned"]["account"], spec["known"][0]["account"]) == ("bobby_tides", "Bob")
    assert spec["model_profile"] == screen["model_profile"]
    job = smoke.run(spec)
    body, _ = smoke.view(job)
    assert body["evidence"]["screening_id"] == screen["screening_id"]
    assert body["report"]["decision"] == pair["decision"] == "SUPPORTS"
    assert body["report"]["log10_likelihood_ratio"] == pytest.approx(pair["log10_likelihood_ratio"])
    manifest = smoke.export(job)
    inputs = {
        "known": _bench("harbour-crew-discord.json"),
        "questioned": _bench("harbour-tips-telegram.json"),
    }
    res = verify_manifest(
        manifest, inputs=inputs, report=body, audit=smoke.audit(), env=smoke.env()
    )
    assert res.status == "verified", res.checks
