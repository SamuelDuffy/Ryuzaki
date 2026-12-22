"""One-command offline demo (T06 baseline). FIXTURE / SMOKE-PROFILE OUTPUT ONLY.

    make bootstrap   # once, needs the network: uv sync --frozen
    make demo        # offline: uv run --frozen --offline python scripts/demo_offline.py

Runs the product's HTTP API in memory (FastAPI test client) on the synthetic bench-demo exports
(tests/fixtures/synthetic_only/bench_demo/, ground truth in ground_truth.json) for three known
cases: same writer, different writer, and an inconclusive one (too little questioned text).

No private corpus, API key, model download or network connection is used: the RYUZAKI_*
variables are cleared (so no profile bundle or local agent is loaded), the Hugging Face hub is
forced offline, and outgoing socket connections raise for the duration of the demo.

The deployed "luar" profile needs a private profile bundle and pinned LUAR weights, so it cannot
run here. The cases are scored by a FIXTURE SMOKE PROFILE built at demo time, entirely from
synthetic data, through core code: StyleDiffLR (ryuzaki_core.scoring.diff_lr) fit on the train
half of generated synthetic personas (ryuzaki_core.fixtures), Platt calibration
(ScoreCalibrator) and decision thresholds (choose_thresholds, conformal_authors) on the
author-disjoint validation half. The bench-demo writers come from a different generator
(scripts/make_bench_demo.py) and are never used to fit anything. Its likelihood ratios describe
a synthetic population: they say nothing about real-world accuracy.

Also: the synthetic benchmark smoke run (experiments/configs/smoke_synthetic.yaml, run or reused
and re-verified from its predictions), the published sealed-test results (committed artifacts,
checksum-checked; not reproducible offline because predictions and data stay local), versions,
the rights statement and the audit-chain check. Each case's T05 replay manifest is exported
from the API, verified offline against the committed inputs, the exported report and the audit
trail, and replayed through the service's scoring path with a freshly rebuilt smoke profile
(`manifest_replay_step`). A tamper self-check then changes one byte of a scratch copy of one
input and requires verification to fail with `input_changed`.

Writes artifacts/runs/demo_offline-<UTC time>/ (report.md, report.json, smoke_profile.json,
cases/ with reports, documents and manifests, audit.jsonl, checksums.sha256). No message text is
written. Exit code 1 if a fixture hash, a verification (including a published run's checksum
check), a manifest replay, the tamper check or a case outcome does not match.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata as md
import json
import os
import platform
import random
import shutil
import socket
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from fastapi.testclient import TestClient
from ryuzaki_api.app import API_VERSION, create_app
from ryuzaki_api.audit import AUDIT_VERSION, AuditLog
from ryuzaki_api.audit import verify as verify_audit
from ryuzaki_api.replay import ReplayEnv, verify_paths
from ryuzaki_api.scoring import ModelProfile, default_profiles
from ryuzaki_api.scoring_wiring import _even_sample
from ryuzaki_api.settings import Settings, default_code_version, utc_now
from ryuzaki_api.transport import ManifestVerification
from ryuzaki_core.calibration import ScoreCalibrator
from ryuzaki_core.decision import DecisionPolicy, choose_thresholds
from ryuzaki_core.fixtures.generator import (
    GENERATOR_VERSION,
    generate_messages,
    make_personas,
)
from ryuzaki_core.ingest import PARSER_VERSION
from ryuzaki_core.schemas import ComparisonReport, Corpus, Message, QualityReport
from ryuzaki_core.schemas.reports import REPORT_SCHEMA_VERSION
from ryuzaki_core.scoring.diff_lr import DIFF_LR_VERSION, StyleDiffLR
from ryuzaki_eval.artifacts import verify_run
from ryuzaki_eval.artifacts.verify import verify_without_predictions
from ryuzaki_eval.runner import load_run_config, run_benchmark
from ryuzaki_eval.splits.splitter import assign_authors

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "tests" / "fixtures" / "synthetic_only" / "bench_demo"
SMOKE_CONFIG = ROOT / "experiments" / "configs" / "smoke_synthetic.yaml"
PUBLISHED = "artifacts/analyses/w4a_apply-*-test-*/report.json"
PROFILE_NAME = "fixture-smoke"
LABEL = (
    "FIXTURE / SMOKE-PROFILE OUTPUT: synthetic data and a profile fitted on generated synthetic "
    "personas. Not a validated forensic result; it says nothing about real-world accuracy."
)


# ---------------------------------------------------------------- offline guard


def git_head() -> str | None:
    """This checkout's commit, or None outside a git checkout."""
    try:
        r = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return r.stdout.strip() or None


@contextmanager
def offline(allow_loopback: bool = False) -> Iterator[None]:
    """No profile bundle, agent or model hub, and no outgoing connections, while the demo runs.
    The one RYUZAKI_* variable set is RYUZAKI_BUILD_COMMIT (this checkout's commit), so the
    manifests record a pinned build; without a commit the replay ends `build_unpinned`.

    `allow_loopback` lets connections to 127.0.0.1 / ::1 through (the e2e's fake local model
    runtime); every other address is still refused."""
    saved_env = dict(os.environ)
    for k in [k for k in os.environ if k.startswith("RYUZAKI_")]:
        del os.environ[k]
    commit = git_head()
    if commit is not None:
        os.environ["RYUZAKI_BUILD_COMMIT"] = commit
    os.environ.update({"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"})

    def refuse(*_: object, **__: object) -> Any:
        raise OSError("offline demo: network connections are disabled")

    saved = (socket.socket.connect, socket.socket.connect_ex, socket.create_connection)

    def loopback_only(sock: socket.socket, address: Any) -> Any:
        if isinstance(address, tuple) and address and address[0] in ("127.0.0.1", "::1"):
            return saved[0](sock, address)
        return refuse()

    def create_loopback(address: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(address, tuple) and address[0] in ("127.0.0.1", "::1", "localhost"):
            return saved[2](address, *args, **kwargs)
        return refuse()

    socket.socket.connect = loopback_only if allow_loopback else refuse  # type: ignore[method-assign,assignment]
    socket.socket.connect_ex = refuse  # type: ignore[method-assign]
    socket.create_connection = create_loopback if allow_loopback else refuse
    try:
        yield
    finally:
        socket.socket.connect, socket.socket.connect_ex, socket.create_connection = saved  # type: ignore[method-assign]
        os.environ.clear()
        os.environ.update(saved_env)


# ---------------------------------------------------------------- fixture smoke profile


@dataclass(frozen=True)
class SmokeConfig:
    n_personas: int = 160
    persona_seed: int = 1  # the committed fixture uses seed 0; these are other personas
    split_seed: int = 0
    messages_per_side: int = 20
    positive_resamples: int = 3
    negatives_per_author: int = 20
    max_fpr: float = 0.05
    max_fnr: float = 0.05


SMOKE_LIMITATIONS = [
    LABEL,
    "Calibration population: generated synthetic personas (ryuzaki_core.fixtures), not people.",
    "The deployed 'luar' profile was not used: it needs a private profile bundle and model "
    "weights, which an offline fresh clone does not have.",
    "Writing-style consistency is not identity: a result never establishes who wrote a text.",
]


def _corpus(msgs: tuple[Message, ...] | list[Message], cid: str) -> Corpus:
    return Corpus(
        corpus_id=cid,
        author_slot="A" if cid.endswith("known") else "B",
        messages=tuple(msgs),
        source_dataset="fixture_smoke_personas",
    )


class FixtureSmokeProfile:
    """A `ModelProfile.pipeline`: quality gate, size check, StyleDiffLR score, Platt log10 LR,
    DecisionPolicy. Both sides are evenly subsampled to the calibrated size (never extrapolated);
    fewer messages than that answer INCONCLUSIVE."""

    def __init__(self, cfg: SmokeConfig = SmokeConfig()) -> None:
        self.cfg = cfg
        msgs = generate_messages(make_personas(cfg.n_personas, cfg.persona_seed), cfg.persona_seed)
        authors = sorted({m.author_id for m in msgs})
        split = assign_authors(
            authors,
            dataset_id="fixture_smoke_personas",
            seed=cfg.split_seed,
            fractions={"train": 0.5, "val": 0.5, "test": 0.0},
        )
        train_ids, val_ids = set(split.authors["train"]), sorted(split.authors["val"])
        train = [m.model_copy(update={"split": "train"}) for m in msgs if m.author_id in train_ids]
        k = cfg.messages_per_side
        self.scorer = StyleDiffLR(sizes=(k,), seed=cfg.split_seed).fit(train)
        scores, labels, a_ids, b_ids = self._calibration_pairs(msgs, val_ids)
        population = (
            f"FIXTURE SMOKE: generated synthetic personas (generator v{GENERATOR_VERSION}, "
            f"seed {cfg.persona_seed}), validation half, {len(val_ids)} authors; not people"
        )
        self.calibrator = ScoreCalibrator("platt", population).fit(scores, labels)
        llr = self.calibrator.log10_lr(scores)
        support, inconsistent = choose_thresholds(
            llr,
            labels,
            max_fpr=cfg.max_fpr,
            max_fnr=cfg.max_fnr,
            rank="conformal_authors",
            authors=(a_ids, b_ids),
        )
        # Never SUPPORTS at an LR <= 1 or INCONSISTENT at an LR >= 1 (log10 LR floor 0).
        self.policy = DecisionPolicy(
            max(support, 0.0), min(inconsistent, 0.0), k, k, cfg.max_fpr, cfg.max_fnr, population
        )
        self.metadata = self._metadata(split.manifest_hash, train_ids, val_ids, llr, labels)
        digest = hashlib.sha256(json.dumps(self.metadata, sort_keys=True).encode()).hexdigest()
        self.profile_hash = digest
        self.model_version = f"{PROFILE_NAME}:{StyleDiffLR.name}:{DIFF_LR_VERSION}:{digest[:8]}"

    def _calibration_pairs(
        self, msgs: list[Message], val_ids: list[str]
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        cfg, k = self.cfg, self.cfg.messages_per_side
        rng = random.Random(f"fixture-smoke:{cfg.split_seed}")
        by: dict[str, list[Message]] = {a: [] for a in val_ids}
        for m in msgs:
            if m.author_id in by:
                by[m.author_id].append(m)
        halves: dict[str, list[tuple[list[Message], list[Message]]]] = {}
        for a in val_ids:
            halves[a] = []
            for _ in range(cfg.positive_resamples):
                ms = by[a][:]
                rng.shuffle(ms)
                halves[a].append((ms[:k], ms[k : 2 * k]))
        rows: list[tuple[float, int, str, str]] = []

        def score(known: list[Message], questioned: list[Message]) -> float:
            raw = self.scorer.score(_corpus(known, "known"), _corpus(questioned, "questioned"))
            assert raw.raw_score is not None
            return raw.raw_score

        for a in val_ids:
            rows += [(score(kn, qu), 1, a, a) for kn, qu in halves[a]]
            for b in rng.sample([x for x in val_ids if x != a], cfg.negatives_per_author):
                rows.append((score(halves[a][0][0], halves[b][0][1]), 0, a, b))
        s, y, aa, bb = zip(*rows, strict=True)
        return np.array(s), np.array(y), np.array(aa), np.array(bb)

    def _metadata(
        self,
        split_hash: str,
        train_ids: set[str],
        val_ids: list[str],
        llr: np.ndarray,
        labels: np.ndarray,
    ) -> dict[str, Any]:
        p = self.policy
        decided = [
            p.decide(float(v), p.min_questioned_messages, p.min_known_messages)[0] for v in llr
        ]
        d = np.array(decided)
        return {
            "label": LABEL,
            "config": self.cfg.__dict__,
            "scorer": {"name": StyleDiffLR.name, "version": DIFF_LR_VERSION},
            "split_manifest_hash": split_hash,
            "n_train_authors": len(train_ids),
            "n_val_authors": len(val_ids),
            "calibration": {
                "method": "platt",
                "population": p.population,
                "n_same_pairs": int((labels == 1).sum()),
                "n_different_pairs": int((labels == 0).sum()),
            },
            "thresholds": {
                "support_log10_lr": p.support_log10_lr,
                "inconsistent_log10_lr": p.inconsistent_log10_lr,
                "rank_rule": "conformal_authors, then floored at log10 LR 0",
                "selection_split": "val (the calibration half; never a demo case)",
            },
            "calibration_set_counts": {
                "note": "in-sample on the pairs the thresholds were chosen on: a check of the "
                "fit, not an error-rate estimate",
                "same_author": {k: int(((labels == 1) & (d == k)).sum()) for k in _DECISIONS},
                "different_author": {k: int(((labels == 0) & (d == k)).sum()) for k in _DECISIONS},
            },
        }

    def __call__(
        self,
        corpus_a: Corpus,
        quality_a: QualityReport,
        corpus_b: Corpus,
        quality_b: QualityReport,
        *,
        declared_register: str | None = None,
    ) -> ComparisonReport:
        del declared_register  # one synthetic population; no register routing
        base: dict[str, Any] = {
            "quality_a": quality_a,
            "quality_b": quality_b,
            "model_versions": {"scorer": self.model_version, "parser": PARSER_VERSION},
            "limitations": SMOKE_LIMITATIONS,
        }
        if not (quality_a.sufficient and quality_b.sufficient):
            return ComparisonReport(
                decision="INCONCLUSIVE",
                abstention_reason="insufficient_input",
                components=[],
                **base,
            )
        n_k, n_q = len(corpus_a.messages), len(corpus_b.messages)
        k = self.cfg.messages_per_side
        if n_k < k or n_q < k:
            decision, reason = self.policy.decide(None, n_q, n_k)
            return ComparisonReport(
                decision=decision, abstention_reason=reason, components=[], **base
            )
        ca = corpus_a.model_copy(update={"messages": _even_sample(corpus_a.messages, k)})
        cb = corpus_b.model_copy(update={"messages": _even_sample(corpus_b.messages, k)})
        comp = self.scorer.score(ca, cb)
        assert comp.raw_score is not None
        llr = float(self.calibrator.log10_lr([comp.raw_score])[0])
        decision, reason = self.policy.decide(llr, k, k)
        base["limitations"] = [
            *SMOKE_LIMITATIONS,
            f"Scored on {k} known and {k} questioned messages, evenly subsampled from {n_k} and "
            f"{n_q} (the calibrated size; larger samples are not extrapolated).",
        ]
        return ComparisonReport(
            decision=decision,
            abstention_reason=reason,
            components=[comp],
            log10_likelihood_ratio=llr,
            calibration_population=self.policy.population,
            **base,
        )


_DECISIONS = ("SUPPORTS", "INCONSISTENT", "INCONCLUSIVE")


# ---------------------------------------------------------------- steps


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rel(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(ROOT))
    except ValueError:
        return str(path)


def check_fixtures(truth: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "file": name,
            "sha256": sha256_file(BENCH / name),
            "expected_sha256": want,
            "ok": sha256_file(BENCH / name) == want,
        }
        for name, want in truth["files_sha256"].items()
    ]


def smoke_benchmark(artifacts_root: Path) -> dict[str, Any]:
    """Run the synthetic smoke benchmark (or reuse the immutable run with the same ID) and
    recompute every metric from its predictions."""
    cfg = load_run_config(SMOKE_CONFIG)
    try:
        run_dir = run_benchmark(
            cfg,
            base_dir=ROOT,
            artifacts_root=artifacts_root,
            cache_dir=ROOT / "data" / "cache" / "embeddings",
        ).run_dir
        reused = False
    except FileExistsError as e:  # runs are immutable: same config + data = same run ID
        run_id = str(e).split()[1]
        run_dir, reused = artifacts_root / "runs" / run_id, True
    problems = verify_run(run_dir)
    metrics = json.loads((run_dir / "metrics.json").read_text())
    pop = json.loads((run_dir / "eval_population.json").read_text())
    wanted = {
        ("roc_auc", "mps=all|neg=all"),
        ("tpr_at_fpr_0p05", "mps=all|neg=all"),
        ("tpr_at_fpr_0p05", "mps=all|neg=negative_same_topic"),
    }
    rows = [
        {
            "comparator": r["comparator"],
            "metric_id": r["record"]["metric_id"],
            "slice": r["record"]["slice"],
            "value": r["record"]["value"],
            "ci": [r["record"]["ci_lower"], r["record"]["ci_upper"]],
            "status": r["record"]["result_status"],
            "n_authors": r["record"]["n_authors"],
            "n_pairs": r["record"]["n_pairs"],
            "warnings": r["record"]["warnings"],
        }
        for r in metrics["records"]
        if (r["record"]["metric_id"], r["record"]["slice"]) in wanted
    ]
    return {
        "run_id": run_dir.name,
        "run_dir": rel(run_dir),
        "run_category": json.loads((run_dir / "manifest.json").read_text())["run_category"],
        "reused_existing_run": reused,
        "verification": "OK" if not problems else "FAIL",
        "verification_problems": problems,
        "n_distinct_authors": pop["n_distinct_authors"],
        "n_pairs": pop["n_pairs"],
        "split": pop["split"],
        "metrics_source": rel(run_dir / "metrics.json"),
        "metrics": rows,
    }


def published_results(root: Path = ROOT) -> list[dict[str, Any]]:
    """Sealed-test primary metrics as committed. Not recomputed: predictions and data stay
    local, so each referenced run is only checksum-checked (PARTIAL). A run that fails its check
    has its values withheld (null, status "unavailable")."""
    out = []
    for path in sorted(root.glob(PUBLISHED)):
        rep = json.loads(path.read_text())
        run_dir = root / "artifacts" / "runs" / rep["run"]
        if (run_dir / "predictions.parquet").exists():
            status = "OK" if not verify_run(run_dir) else "FAIL"
        elif run_dir.is_dir():
            status = "PARTIAL" if not verify_without_predictions(run_dir)[0] else "FAIL"
        else:
            status = "unavailable"
        prim = rep["primary"]["tpr_at_fpr_0p05"]
        if status == "FAIL":  # never display a number from a run that failed verification
            prim = {"status": "unavailable"}
        out.append(
            {
                "register": rep["register"],
                "run_category": rep["run_category"],
                "split": rep["split"],
                "profile": rep["profile"],
                "metric": rep["primary"]["metric"],
                "negatives": rep["primary"]["negatives"],
                "value": prim.get("value"),
                "ci": prim.get("ci"),
                "status": prim.get("status"),
                "n_authors": prim.get("n_authors"),
                "n_pairs": prim.get("n_pairs"),
                "source": rel(path),
                "source_sha256": sha256_file(path),
                "run": rep["run"],
                "run_verification": status,
            }
        )
    return out


BANNER = (
    '<div style="border:3px solid #000;padding:12px;margin:12px;font:bold 15px sans-serif">'
    "FIXTURE / SMOKE-PROFILE OUTPUT (offline demo). Synthetic writers; the profile was fitted "
    "on generated synthetic personas. Where this page says 'validated', read 'fixture-"
    "calibrated'. Not a forensic result.</div>"
)


def smoke_profiles(profile: FixtureSmokeProfile) -> dict[str, ModelProfile]:
    """The service's profiles (RYUZAKI_PROFILE_BUNDLE is cleared: mock only) plus the smoke
    profile, pinned by its metadata hash so a manifest replay can check it is the same one."""
    profiles = default_profiles()
    profiles[PROFILE_NAME] = ModelProfile(
        model_profile=PROFILE_NAME,
        model_version=profile.model_version,
        is_mock=True,  # not a real model: the API adds its mock warning to every job
        description=LABEL,
        scorer=profiles["mock"].scorer,
        pipeline=profile,
        profile_sha256=profile.profile_hash,
    )
    return profiles


def run_cases(
    profile: FixtureSmokeProfile, truth: dict[str, Any], out: Path
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    audit_path = out / "audit.jsonl"
    profiles = smoke_profiles(profile)
    app = create_app(
        settings=Settings(cases_dir=out / "saved_cases"),
        profiles=profiles,
        audit=AuditLog(utc_now, audit_path),
        artifacts_dir=ROOT / "artifacts",
    )
    client = TestClient(app)
    (out / "cases").mkdir(parents=True, exist_ok=True)
    rows = []
    for case in truth["demo_cases"]:
        kn, qu = case["known"], case["questioned"]
        res = client.post(
            "/v1/comparisons",
            files={
                "file_a": (kn["file"], (BENCH / kn["file"]).read_bytes()),
                "file_b": (qu["file"], (BENCH / qu["file"]).read_bytes()),
            },
            data={
                "speaker_a": kn["account"],
                "speaker_b": qu["account"],
                "model_profile": PROFILE_NAME,
                "case_reference": f"FIXTURE DEMO {case['case_id']}",
            },
        )
        if res.status_code != 201:
            rows.append({**case, "http_status": res.status_code, "matches_expected": False})
            continue
        job = res.json()["job_id"]
        body = client.get(f"/v1/comparisons/{job}/report").json()
        (out / "cases" / f"{case['case_id']}.report.json").write_text(
            json.dumps({"label": LABEL, **body}, indent=1, ensure_ascii=False)
        )
        doc = client.get(f"/v1/comparisons/{job}/report/document").text
        doc = doc.replace("<body>", "<body>" + BANNER, 1)
        (out / "cases" / f"{case['case_id']}.document.html").write_text(doc)
        manifest = client.get(f"/v1/comparisons/{job}/manifest")  # audited export (T05)
        if manifest.status_code == 200:
            (out / "cases" / f"{case['case_id']}.manifest.json").write_bytes(manifest.content)
        rep = body["report"]
        rows.append(
            {
                **case,
                "http_status": 201,
                "decision": rep["decision"],
                "abstention_reason": rep["abstention_reason"],
                "log10_likelihood_ratio": rep["log10_likelihood_ratio"],
                "calibration_population": rep["calibration_population"],
                "n_known_eligible": rep["quality_a"]["eligible_messages"],
                "n_questioned_eligible": rep["quality_b"]["eligible_messages"],
                "report_sha256": body["report_sha256"],
                "source": rel(out / "cases" / f"{case['case_id']}.report.json"),
                "matches_expected": rep["decision"] == case["expected_decision"]
                and rep["abstention_reason"] == case["expected_reason"],
            }
        )
    problems, last = verify_audit(audit_path)
    audit = {
        "path": rel(audit_path),
        "verification": "OK" if not problems else "FAIL",
        "problems": problems,
        "n_entries": 0 if last is None else last["seq"] + 1,
    }
    return rows, audit


def _verification(res: ManifestVerification) -> dict[str, Any]:
    """The verifier's own result, without its free-text details (roles and hashes only)."""
    rp = res.replay
    return {
        "status": res.status,
        "scope": res.scope,
        "manifest_sha256": res.manifest_sha256,
        "codes": [c.code for c in res.checks if c.code is not None],
        "checks": [{"name": c.name, "status": c.status, "code": c.code} for c in res.checks],
        "replay": None
        if rp is None
        else {
            "decision": rp.decision,
            "abstention_reason": rp.abstention_reason,
            "log10_likelihood_ratio": rp.log10_likelihood_ratio,
            "report_sha256": rp.report_sha256,
            "matches": rp.matches,
        },
    }


def _manifest_path(out: Path, case: dict[str, Any]) -> Path:
    return out / "cases" / f"{case['case_id']}.manifest.json"


def _case_inputs(case: dict[str, Any]) -> dict[str, Path]:
    return {
        "known": BENCH / case["known"]["file"],
        "questioned": BENCH / case["questioned"]["file"],
    }


TAMPER_ROLE = "questioned"
TAMPER_EXPECTED_CODE = "input_changed"


def tamper_check(out: Path, case: dict[str, Any], env: ReplayEnv) -> dict[str, Any]:
    """Copy one case's manifest and inputs to a scratch directory (deleted afterwards: the input
    copy holds message text), flip one bit of one byte of the questioned copy, and verify. The
    committed fixtures are only read."""
    with tempfile.TemporaryDirectory(prefix="demo_tamper-") as tmp:
        scratch = Path(tmp)
        manifest = scratch / "manifest.json"
        shutil.copyfile(_manifest_path(out, case), manifest)
        copies = {}
        for role, src in _case_inputs(case).items():
            copies[role] = scratch / f"{role}{src.suffix}"
            shutil.copyfile(src, copies[role])
        data = bytearray(copies[TAMPER_ROLE].read_bytes())
        offset = len(data) // 2
        data[offset] ^= 0x01
        copies[TAMPER_ROLE].write_bytes(bytes(data))
        v = _verification(
            verify_paths(
                manifest,
                inputs=copies,
                report=out / "cases" / f"{case['case_id']}.report.json",
                audit=out / "audit.jsonl",
                env=env,
            )
        )
    return {
        "case_id": case["case_id"],
        "changed": f"one bit of byte {offset} of a scratch copy of the {TAMPER_ROLE} input",
        "expected": f"failed ({TAMPER_EXPECTED_CODE})",
        "status": v["status"],
        "codes": v["codes"],
        "ok": v["status"] == "failed" and TAMPER_EXPECTED_CODE in v["codes"],
    }


def manifest_replay_step(out: Path, truth: dict[str, Any]) -> dict[str, Any]:
    """T05 on every case: verify the exported manifest offline against the committed inputs,
    the exported report and the audit trail, and replay it through the service's scoring path
    (`run_comparison`) with a smoke profile rebuilt from scratch. `verified` only if every case
    verifies and replays and the tamper self-check fails the way it should."""
    env = ReplayEnv(smoke_profiles(FixtureSmokeProfile()), Settings(), default_code_version())
    rows: list[dict[str, Any]] = []
    for case in truth["demo_cases"]:
        manifest = _manifest_path(out, case)
        if not manifest.is_file():  # the case failed before its manifest was exported
            rows.append({"case_id": case["case_id"], "status": "unavailable", "codes": []})
            continue
        res = verify_paths(
            manifest,
            inputs=_case_inputs(case),
            report=out / "cases" / f"{case['case_id']}.report.json",
            audit=out / "audit.jsonl",
            env=env,
        )
        rows.append({"case_id": case["case_id"], **_verification(res), "source": rel(manifest)})
    exported = [c for c in truth["demo_cases"] if _manifest_path(out, c).is_file()]
    tamper = tamper_check(out, exported[0], env) if exported else None
    ok = bool(rows) and all(r["status"] == "verified" for r in rows)
    return {
        "status": "verified" if ok and tamper is not None and tamper["ok"] else "failed",
        "verifier": "apps/api/ryuzaki_api/replay.py:verify_paths",
        "cases": rows,
        "tamper_check": tamper,
    }


def versions() -> dict[str, Any]:
    def git(*args: str) -> str | None:
        try:
            r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True)
        except (OSError, subprocess.CalledProcessError):
            return None
        return r.stdout.strip()

    status = git("status", "--porcelain", "--untracked-files=no")
    pkgs = ["numpy", "scikit-learn", "pandas", "fastapi", "pydantic", "starlette"]
    return {
        "git_sha": git("rev-parse", "HEAD"),
        "tracked_changes": None if status is None else bool(status),
        "python": platform.python_version(),
        "platform": f"{platform.system()} {platform.machine()}",
        "uv_lock_sha256": sha256_file(ROOT / "uv.lock"),
        "api": API_VERSION,
        "parser": PARSER_VERSION,
        "report_schema": REPORT_SCHEMA_VERSION,
        "audit": AUDIT_VERSION,
        "fixture_generator": GENERATOR_VERSION,
        "scorer": f"{StyleDiffLR.name} {DIFF_LR_VERSION}",
        "packages": {p: md.version(p) for p in pkgs},
    }


# ---------------------------------------------------------------- report


def _fmt(v: object, nd: int = 3, none: str = "unavailable") -> str:
    if v is None:
        return none
    if isinstance(v, float):
        return f"{v:.{nd}f}"
    return str(v)


def render_markdown(r: dict[str, Any]) -> str:
    sp, sm = r["smoke_profile"], r["smoke_benchmark"]
    th = sp["thresholds"]
    lines = [
        "# Ryuzaki offline demo",
        "",
        f"> **{LABEL}**",
        "",
        f"Generated {r['generated_at_utc']} · git {r['versions']['git_sha']} · overall "
        f"**{r['overall']}**",
        "",
        "## Known cases (bench-demo fixture, scored by the fixture smoke profile)",
        "",
        "| case | known | questioned | truth | expected | result | reason | log10 LR | ok |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for c in r["cases"]:
        lines.append(
            f"| {c['case_id']} | {c['known']['account']} ({c['known']['file']}) | "
            f"{c['questioned']['account']} ({c['questioned']['file']}) | {c['truth']} | "
            f"{c['expected_decision']} | {c.get('decision', 'error')} | "
            f"{_fmt(c.get('abstention_reason'), none='-')} | "
            f"{_fmt(c.get('log10_likelihood_ratio'), 2)} | "
            f"{'yes' if c['matches_expected'] else 'NO'} |"
        )
    lines += [
        "",
        "Per-case API reports and printable documents: `cases/`. The log10 LR is calibrated on "
        f"the population: {sp['calibration']['population']}.",
        "",
        "## Fixture smoke profile (`smoke_profile.json`)",
        "",
        f"- Scorer {sp['scorer']['name']} {sp['scorer']['version']}, fit on "
        f"{sp['n_train_authors']} synthetic train authors; Platt calibration and thresholds on "
        f"{sp['n_val_authors']} author-disjoint validation authors "
        f"({sp['calibration']['n_same_pairs']} same-author and "
        f"{sp['calibration']['n_different_pairs']} different-author pairs).",
        f"- SUPPORTS at log10 LR >= {_fmt(th['support_log10_lr'])}, INCONSISTENT at "
        f"<= {_fmt(th['inconsistent_log10_lr'])} ({th['rank_rule']}; targets FPR and FNR "
        f"<= {sp['config']['max_fpr']}); both sides need {sp['config']['messages_per_side']} "
        "messages and are evenly subsampled to that.",
        f"- Calibration-set counts ({sp['calibration_set_counts']['note']}): same-author "
        f"{sp['calibration_set_counts']['same_author']}, different-author "
        f"{sp['calibration_set_counts']['different_author']}.",
        "",
        f"## Synthetic benchmark smoke run ({sm['run_category']})",
        "",
        f"`{sm['run_dir']}` ({'reused' if sm['reused_existing_run'] else 'new'}): every metric "
        f"recomputed from its predictions: **{sm['verification']}**. {sm['split']} split, "
        f"{sm['n_distinct_authors']} distinct authors, {sm['n_pairs']} pairs. Source: "
        f"`{sm['metrics_source']}`.",
        "",
        "| comparator | metric | slice | value | 95% CI | status | authors |",
        "|---|---|---|---|---|---|---|",
    ]
    for m in sm["metrics"]:
        ci = "unavailable" if m["ci"][0] is None else f"[{m['ci'][0]:.3f}, {m['ci'][1]:.3f}]"
        lines.append(
            f"| {m['comparator']} | {m['metric_id']} | {m['slice'].replace('|', ' / ')} | "
            f"{_fmt(m['value'])} | {ci} "
            f"| {m['status']} | {m['n_authors']} |"
        )
    lines += [
        "",
        "## Published sealed-test results (committed artifacts; not reproduced here)",
        "",
        "Read from the files named below. Their predictions and datasets are not in a fresh "
        "clone, so the referenced runs are checksum-checked only (PARTIAL), never recomputed. "
        "A run whose check FAILs has its values withheld and fails the demo.",
        "",
        "| register | TPR at FPR <= 5% | 95% CI | negatives | authors | profile | source "
        "| run check |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for p in r["published_results"]:
        ci = "unavailable" if not p["ci"] else f"[{p['ci'][0]:.3f}, {p['ci'][1]:.3f}]"
        lines.append(
            f"| {p['register']} | {_fmt(p['value'])} | {ci} | {p['negatives']} | "
            f"{_fmt(p['n_authors'])} | "
            f"{p['profile']} | `{p['source']}` | {p['run_verification']} |"
        )
    mr = r["manifest_replay"]
    lines += [
        "",
        "## Manifest verification and replay (T05)",
        "",
        "Each case's manifest (`cases/<case>.manifest.json`, exported from the API) checked by "
        f"`{mr['verifier']}` against the committed inputs, the exported report and "
        "`audit.jsonl`, then replayed with a freshly rebuilt smoke profile.",
        "",
        "| case | status | scope | replay decision | replay log10 LR | replay matches | codes |",
        "|---|---|---|---|---|---|---|",
    ]
    for v in mr["cases"]:
        rp = v.get("replay") or {}
        matches = rp.get("matches")
        lines.append(
            f"| {v['case_id']} | {v['status']} | {v.get('scope', '-')} | "
            f"{rp.get('decision', '-')} | {_fmt(rp.get('log10_likelihood_ratio'), 2, '-')} | "
            f"{'-' if matches is None else ('yes' if matches else 'NO')} | "
            f"{', '.join(v['codes']) or '-'} |"
        )
    tc = mr["tamper_check"]
    if tc is not None:
        lines += [
            "",
            f"Tamper self-check on {tc['case_id']}: changed {tc['changed']}; expected "
            f"{tc['expected']}, got {tc['status']} ({', '.join(tc['codes']) or '-'}): "
            f"**{'OK' if tc['ok'] else 'FAIL'}**. The committed fixtures were only read.",
        ]
    fx = all(f["ok"] for f in r["fixtures"])
    lines += [
        "",
        "## Checks",
        "",
        f"- Fixture files match `ground_truth.json` hashes: **{'OK' if fx else 'FAIL'}**",
        f"- Smoke run recomputed from predictions: **{sm['verification']}**",
        f"- Audit chain (`{r['audit']['path']}`, {r['audit']['n_entries']} entries): "
        f"**{r['audit']['verification']}**",
        f"- Manifest verification and replay, all cases: **{mr['status'].upper()}**",
        f"- Tamper self-check: **{_tamper_line(mr['tamper_check'])}**",
        "- Committed fixtures unchanged after the demo: "
        f"**{'OK' if r['fixtures_unchanged_after_demo'] else 'FAIL'}**",
        f"- Network during the demo: {r['offline']}",
        "",
        "## Rights",
        "",
        r["rights"],
        "",
        "## Versions",
        "",
        "```json",
        json.dumps(r["versions"], indent=1),
        "```",
        "",
    ]
    return "\n".join(lines)


def _tamper_line(tc: dict[str, Any] | None) -> str:
    if tc is None:
        return "NOT RUN"
    return f"{'OK' if tc['ok'] else 'FAIL'} (got {tc['status']}: {', '.join(tc['codes']) or '-'})"


def write_outputs(out: Path, report: dict[str, Any], profile_meta: dict[str, Any]) -> None:
    (out / "smoke_profile.json").write_text(json.dumps(profile_meta, indent=1))
    (out / "report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False))
    (out / "report.md").write_text(render_markdown(report))
    files = sorted(p for p in out.rglob("*") if p.is_file() and p.name != "checksums.sha256")
    (out / "checksums.sha256").write_text(
        "".join(f"{sha256_file(p)}  {p.relative_to(out)}\n" for p in files)
    )


def run_demo(out: Path, artifacts_root: Path) -> dict[str, Any]:
    truth = json.loads((BENCH / "ground_truth.json").read_text())
    out.mkdir(parents=True, exist_ok=False)
    with offline():
        fixtures = check_fixtures(truth)
        smoke = smoke_benchmark(artifacts_root)
        profile = FixtureSmokeProfile()
        cases, audit = run_cases(profile, truth, out)
        replay = manifest_replay_step(out, truth)
        fixtures_after = check_fixtures(truth)  # the tamper check must not have touched them
    meta = {**profile.metadata, "profile_sha256": profile.profile_hash}
    report = {
        "label": LABEL,
        "generated_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "offline": "RYUZAKI_* cleared (RYUZAKI_BUILD_COMMIT set to the git commit), HF hub "
        "offline, outgoing socket connections refused",
        "cases": cases,
        "smoke_profile": {**meta, "source": rel(out / "smoke_profile.json")},
        "smoke_benchmark": smoke,
        "published_results": published_results(),
        "fixtures": fixtures,
        "fixtures_unchanged_after_demo": all(f["ok"] for f in fixtures_after),
        "audit": audit,
        "manifest_replay": replay,
        "rights": truth["rights"],
        "versions": versions(),
    }
    ok = (
        all(f["ok"] for f in fixtures)
        and smoke["verification"] == "OK"
        and audit["verification"] == "OK"
        and all(c["matches_expected"] for c in cases)
        and replay["status"] == "verified"
        and report["fixtures_unchanged_after_demo"]
        and all(p["run_verification"] != "FAIL" for p in report["published_results"])
    )
    report["overall"] = "PASS" if ok else "FAIL"
    write_outputs(out, report, meta)
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    ap.add_argument(
        "--out", type=Path, default=ROOT / "artifacts" / "runs" / f"demo_offline-{stamp}"
    )
    ap.add_argument("--artifacts", type=Path, default=ROOT / "artifacts")
    a = ap.parse_args()
    report = run_demo(a.out, a.artifacts)
    print(LABEL)
    for c in report["cases"]:
        llr = _fmt(c.get("log10_likelihood_ratio"), 2)
        print(
            f"  {c['case_id']:<30} truth={c['truth']:<17} expected={c['expected_decision']:<13} "
            f"got={c.get('decision', 'error'):<13} log10LR={llr:<11} "
            f"{'ok' if c['matches_expected'] else 'MISMATCH'}"
        )
    print(
        f"  smoke run {report['smoke_benchmark']['run_id']}: "
        f"{report['smoke_benchmark']['verification']}"
    )
    mr = report["manifest_replay"]
    for v in mr["cases"]:
        print(f"  manifest {v['case_id']:<30} {v['status']:<10} {', '.join(v['codes']) or '-'}")
    print(
        f"  audit chain: {report['audit']['verification']}; manifest replay: {mr['status']}; "
        f"tamper check: {_tamper_line(mr['tamper_check'])}"
    )
    print(f"report: {rel(a.out / 'report.md')}\noverall: {report['overall']}")
    return 0 if report["overall"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
