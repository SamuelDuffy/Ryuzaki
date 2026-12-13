"""T06 offline demo: fixture ground truth, offline guard, the T05 hook and (slow) the full run.

All inputs are synthetic (tests/fixtures/synthetic_only/bench_demo/). No model is downloaded.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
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
    original = socket.socket.connect
    with DEMO.offline():
        assert "TEXTSTYLE_PROFILE_BUNDLE" not in __import__("os").environ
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


def test_manifest_replay_hook_claims_nothing(tmp_path: Path) -> None:
    res = DEMO.manifest_replay_step(tmp_path)
    assert res["status"] == "unavailable"
    assert "T05" in res["reason"]
    assert list(tmp_path.iterdir()) == []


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
    assert report["manifest_replay"]["status"] == "unavailable"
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
