"""T06 offline demo: fixture ground truth, offline guard and (slow) the full run with the T05
manifest verification, replay and tamper check.

All inputs are synthetic (tests/fixtures/synthetic_only/bench_demo/). No model is downloaded.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import socket
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
BENCH = ROOT / "tests" / "fixtures" / "synthetic_only" / "bench_demo"


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


DEMO = _load("demo_offline")
MAKE = _load("make_bench_demo")
TRUTH = json.loads((BENCH / "ground_truth.json").read_text())


def test_committed_fixture_matches_generator() -> None:
    chat = MAKE.telegram()
    texts = {
        "harbour-crew-discord.json": json.dumps(MAKE.discord(), ensure_ascii=False, indent=1),
        "texts-bob25.txt": MAKE.whatsapp(),
        "harbour-tips-telegram.json": json.dumps(chat, ensure_ascii=False, indent=1),
        "harbour-tips-excerpt-telegram.json": json.dumps(
            MAKE.excerpt(chat), ensure_ascii=False, indent=1
        ),
    }
    data = {k: v.encode("utf-8") for k, v in texts.items()}
    for name, raw in data.items():
        assert (BENCH / name).read_bytes() == raw, (
            f"regenerate: scripts/make_bench_demo.py ({name})"
        )
    assert MAKE.ground_truth(data) == TRUTH


def test_ground_truth_hashes_and_cases() -> None:
    for name, digest in TRUTH["files_sha256"].items():
        assert hashlib.sha256((BENCH / name).read_bytes()).hexdigest() == digest
    assert all(row["ok"] for row in DEMO.check_fixtures(TRUTH))
    cases = {c["case_id"]: c for c in TRUTH["demo_cases"]}
    assert {c["expected_decision"] for c in cases.values()} == {
        "SUPPORTS",
        "INCONSISTENT",
        "INCONCLUSIVE",
    }
    # every case account belongs to the writer its truth claims
    owner = {(a["file"], a["account"]): w for w, accs in TRUTH["writers"].items() for a in accs}
    for c in cases.values():
        same = (
            owner[(c["known"]["file"], c["known"]["account"])]
            == owner[(c["questioned"]["file"], c["questioned"]["account"])]
        )
        assert c["truth"] == ("same_writer" if same else "different_writer")
    assert "third-party" in TRUTH["rights"]


def test_excerpt_is_too_short_for_the_profile() -> None:
    excerpt = json.loads((BENCH / "harbour-tips-excerpt-telegram.json").read_text())
    n = len(excerpt["messages"])
    assert {m["from"] for m in excerpt["messages"]} == {"bobby_tides"}
    assert 5 <= n < DEMO.SmokeConfig().messages_per_side  # passes the API gate, not the profile


def test_offline_guard_refuses_connections_and_restores(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEXTSTYLE_PROFILE_BUNDLE", "/nonexistent.pkl")
    monkeypatch.setenv("TEXTSTYLE_BUILD_COMMIT", "caller-value")
    original = socket.socket.connect
    with DEMO.offline():
        assert "TEXTSTYLE_PROFILE_BUNDLE" not in __import__("os").environ
        # the manifests record this checkout's commit, so the replay checks a pinned build
        head = DEMO.git_head()
        assert head is not None and len(head) == 40
        assert __import__("os").environ["TEXTSTYLE_BUILD_COMMIT"] == head
        with pytest.raises(OSError, match="offline demo"):
            socket.create_connection(("127.0.0.1", 9))
        s = socket.socket()
        try:
            with pytest.raises(OSError, match="offline demo"):
                s.connect(("127.0.0.1", 9))
        finally:
            s.close()
    assert socket.socket.connect is original
    assert __import__("os").environ["TEXTSTYLE_PROFILE_BUNDLE"] == "/nonexistent.pkl"
    assert __import__("os").environ["TEXTSTYLE_BUILD_COMMIT"] == "caller-value"


def _published_copy(root: Path) -> Path:
    """A scratch copy of one committed published result and its run, under `root` laid out
    like the repository. Returns the copied run directory. The committed files are only read."""
    report = sorted(ROOT.glob(DEMO.PUBLISHED))[0]
    run: str = json.loads(report.read_text())["run"]
    dst = root / report.relative_to(ROOT)
    dst.parent.mkdir(parents=True)
    shutil.copyfile(report, dst)
    run_dir = root / "artifacts" / "runs" / run
    shutil.copytree(ROOT / "artifacts" / "runs" / run, run_dir)
    return run_dir


def _committed_published_hashes() -> dict[str, str]:
    files = list(ROOT.glob(DEMO.PUBLISHED))
    for p in list(files):
        run = ROOT / "artifacts" / "runs" / json.loads(p.read_text())["run"]
        files += [f for f in run.rglob("*") if f.is_file()]
    return {str(f): hashlib.sha256(f.read_bytes()).hexdigest() for f in files}


def test_published_checksum_failure_withholds_values(tmp_path: Path) -> None:
    before = _committed_published_hashes()
    run_dir = _published_copy(tmp_path)
    (clean,) = DEMO.published_results(tmp_path)
    assert clean["run_verification"] == "PARTIAL" and clean["value"] is not None
    with (run_dir / "timings.json").open("ab") as f:  # breaks its checksums.sha256 line
        f.write(b"\n")
    (bad,) = DEMO.published_results(tmp_path)
    assert bad["run_verification"] == "FAIL"
    assert bad["value"] is None and bad["ci"] is None and bad["status"] == "unavailable"
    assert bad["n_authors"] is None and bad["n_pairs"] is None
    assert _committed_published_hashes() == before


def test_tamper_line_and_markdown_without_a_tamper_run() -> None:
    assert DEMO._tamper_line(None) == "NOT RUN"
    assert DEMO._tamper_line({"ok": True, "status": "failed", "codes": ["input_changed"]}) == (
        "OK (got failed: input_changed)"
    )


def test_markdown_never_prints_none() -> None:
    assert DEMO._fmt(None) == "unavailable"
    assert DEMO._fmt(0.12345) == "0.123"


@pytest.mark.slow
def test_full_demo_offline(tmp_path: Path) -> None:
    out = tmp_path / "demo"
    report = DEMO.run_demo(out, tmp_path / "artifacts")
    assert report["overall"] == "PASS", report
    by = {c["case_id"]: c for c in report["cases"]}
    assert by["same_writer"]["decision"] == "SUPPORTS"
    assert by["different_writer"]["decision"] == "INCONSISTENT"
    assert by["inconclusive_too_little_text"]["decision"] == "INCONCLUSIVE"
    assert by["inconclusive_too_little_text"]["log10_likelihood_ratio"] is None
    # T05: every case's exported manifest verifies and replays to the same report
    mr = report["manifest_replay"]
    assert mr["status"] == "verified"
    assert [v["case_id"] for v in mr["cases"]] == list(by)
    for v in mr["cases"]:
        assert v["status"] == "verified", v
        assert v["scope"] == "hashes_and_replay"
        assert v["codes"] == []
        assert v["replay"]["matches"] is True
        assert v["replay"]["decision"] == by[v["case_id"]]["decision"]
        assert v["replay"]["report_sha256"] == by[v["case_id"]]["report_sha256"]
        manifest = json.loads((out / "cases" / f"{v['case_id']}.manifest.json").read_text())
        assert manifest["manifest_sha256"] == v["manifest_sha256"]
        assert manifest["model"]["profile_sha256"] == report["smoke_profile"]["profile_sha256"]
    # the tamper self-check fails for the right reason and leaves the committed fixtures alone
    tc = mr["tamper_check"]
    assert tc["ok"] and tc["status"] == "failed" and "input_changed" in tc["codes"]
    assert report["fixtures_unchanged_after_demo"] is True
    assert all(row["ok"] for row in DEMO.check_fixtures(TRUTH))
    assert report["smoke_benchmark"]["run_category"] == "DEMO_FIXTURE"
    assert report["smoke_benchmark"]["verification"] == "OK"
    md = (out / "report.md").read_text()
    assert DEMO.LABEL in md
    assert "None" not in md
    for c in report["cases"]:
        doc = (out / "cases" / f"{c['case_id']}.document.html").read_text()
        assert "FIXTURE / SMOKE-PROFILE OUTPUT" in doc
    # no message text in any output: no synthetic message line appears in the files written
    texts = [
        m["text"]
        for m in json.loads((BENCH / "harbour-tips-telegram.json").read_text())["messages"]
    ]
    blob = "".join(p.read_text() for p in out.rglob("*") if p.is_file())
    assert not any(t in blob for t in texts if len(t) > 20)
    # every listed checksum matches
    for line in (out / "checksums.sha256").read_text().splitlines():
        digest, name = line.split("  ", 1)
        assert hashlib.sha256((out / name).read_bytes()).hexdigest() == digest


@pytest.mark.slow
def test_published_checksum_failure_fails_the_demo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A published run that fails its checksum check makes `make demo` exit non-zero, and its
    values are not shown. Runs on a scratch copy: committed artifacts are never changed."""
    before = _committed_published_hashes()
    root = tmp_path / "published"
    run_dir = _published_copy(root)
    with (run_dir / "timings.json").open("ab") as f:
        f.write(b"\n")
    real = DEMO.published_results
    monkeypatch.setattr(DEMO, "published_results", lambda: real(root))
    out = tmp_path / "demo"
    argv = ["demo_offline.py", "--out", str(out), "--artifacts", str(tmp_path / "artifacts")]
    monkeypatch.setattr(sys, "argv", argv)
    assert DEMO.main() == 1
    report = json.loads((out / "report.json").read_text())
    assert report["overall"] == "FAIL"
    (bad,) = report["published_results"]
    assert bad["run_verification"] == "FAIL" and bad["value"] is None and bad["ci"] is None
    # everything else passed: the published check alone failed the demo
    assert report["manifest_replay"]["status"] == "verified"
    assert all(c["matches_expected"] for c in report["cases"])
    assert _committed_published_hashes() == before
