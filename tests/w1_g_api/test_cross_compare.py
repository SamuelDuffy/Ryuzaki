"""Cross-comparison inside a case: one account (or all) against every account of another file.

Runs the mock profile (plumbing only); the real pipeline is the same `compare` call per pair.
All text is synthetic. Cases are kept under tmp_path (conftest `_isolated_cases_dir`).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient
from textstyle_api import cross
from textstyle_api.audit import AuditLog, sha256_hex
from textstyle_api.embed_cache import CachingEncoder
from textstyle_api.settings import Settings
from textstyle_core.encoders.mock import MockEncoder
from textstyle_core.schemas import Message, Window

from .conftest import FakeClock

MARK = f"zqxcross{uuid.uuid4().hex}"


def _chat(speakers: dict[str, tuple[int, str]]) -> str:
    lines, k = [], 0
    for name, (n, words) in speakers.items():
        for i in range(n):
            lines.append(f"[2026-01-01 10:{k // 60:02d}:{k % 60:02d}] {name}: {words} {i}")
            k += 1
    return "\n".join(lines) + "\n"


QUESTIONED = _chat({"Anon Synth": (30, f"tide nets harbour gulls {MARK}")})
CANDIDATES = _chat(
    {
        "Near Synth": (30, f"tide nets harbour gulls {MARK}"),
        "Far Synth": (30, "spreadsheet quarterly invoice ledger"),
        "Tiny Synth": (2, "ok"),
    }
)


@pytest.fixture
def audit(clock: FakeClock) -> AuditLog:
    return AuditLog(clock)


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, audit: AuditLog) -> TestClient:
    return make_client(settings=Settings(cases_dir=tmp_path / "store"), audit=audit)


def _case(c: TestClient) -> str:
    r = c.post("/v1/cases", json={"name": "cross"})
    assert r.status_code == 201, r.text
    cid: str = r.json()["case_id"]
    for fid, text in (("E1", QUESTIONED), ("E2", CANDIDATES)):
        r = c.post(
            f"/v1/cases/{cid}/files",
            files={"file": (f"{fid}.txt", text.encode(), "text/plain")},
            data={"file_id": fid},
        )
        assert r.status_code == 201, r.text
    return cid


def _run(c: TestClient, cid: str, **body: Any) -> Any:
    return c.post(f"/v1/cases/{cid}/cross-compare", json=body)


def test_one_vs_all_ranks_candidates_and_skips_thin_accounts(cc: TestClient) -> None:
    cid = _case(cc)
    r = _run(cc, cid, questioned_file_id="E1", account="Anon Synth", candidates_file_id="E2")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["mode"] == "one_vs_all" and out["is_mock"] is True
    assert out["n_pairs"] == 2 and len(out["pairs"]) == 2
    assert [p["candidate"] for p in out["pairs"]] == ["Near Synth", "Far Synth"]
    assert out["pairs"][0]["similarity"] > out["pairs"][1]["similarity"]
    # Mock profile: never a decision, never an LR.
    assert all(p["decision"] == "INCONCLUSIVE" for p in out["pairs"])
    assert all(p["log10_likelihood_ratio"] is None for p in out["pairs"])
    tiny = next(a for a in out["accounts"] if a["account"] == "Tiny Synth")
    assert tiny == {
        "side": "candidate",
        "account": "Tiny Synth",
        "n_messages": 2,
        "usable": False,
        "reason": "insufficient_input",
    }
    assert out["n_messages_to_read"] == 90
    assert out["elapsed_ms"] is not None and out["planned_only"] is False


def test_all_vs_all_in_one_file_skips_self_pairs(cc: TestClient) -> None:
    cid = _case(cc)
    r = _run(cc, cid, questioned_file_id="E2", candidates_file_id="E2")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["mode"] == "all_vs_all"
    # Two usable accounts -> both ordered pairs, no self-pairs, Tiny never paired.
    pairs = {(p["questioned"], p["candidate"]) for p in out["pairs"]}
    assert pairs == {("Near Synth", "Far Synth"), ("Far Synth", "Near Synth")}
    assert out["n_messages_to_read"] == 60


def test_all_vs_all_across_files(cc: TestClient) -> None:
    cid = _case(cc)
    out = _run(cc, cid, questioned_file_id="E2", candidates_file_id="E1").json()
    assert out["n_pairs"] == 2
    assert {p["candidate"] for p in out["pairs"]} == {"Anon Synth"}


def test_plan_only_counts_without_running_or_auditing(cc: TestClient, audit: AuditLog) -> None:
    cid = _case(cc)
    n = len(audit.entries())
    r = _run(cc, cid, questioned_file_id="E1", candidates_file_id="E2", plan_only=True)
    out = r.json()
    assert r.status_code == 200 and out["planned_only"] is True
    assert out["pairs"] == [] and out["n_pairs"] == 2 and out["elapsed_ms"] is None
    assert len(audit.entries()) == n


def test_run_is_audited_with_hashes_only(cc: TestClient, audit: AuditLog) -> None:
    cid = _case(cc)
    _run(cc, cid, questioned_file_id="E1", account="Anon Synth", candidates_file_id="E2")
    entry = audit.entries()[-1]
    assert entry["event"] == "cross_compare_run"
    assert entry["account_sha256"] == sha256_hex("Anon Synth")
    assert entry["n_pairs"] == 2 and entry["n_accounts_skipped"] == 1
    assert entry["decisions"] == {"INCONCLUSIVE": 2}
    dumped = json.dumps(audit.entries())
    assert MARK not in dumped and "Synth" not in dumped


def test_unknown_account_is_not_echoed(cc: TestClient) -> None:
    cid = _case(cc)
    r = _run(cc, cid, questioned_file_id="E1", account=f"Nobody {MARK}", candidates_file_id="E2")
    assert r.status_code == 422 and r.json()["code"] == "speaker_not_found"
    assert MARK not in r.text


def test_unknown_file_and_profile(cc: TestClient) -> None:
    cid = _case(cc)
    r = _run(cc, cid, questioned_file_id="E9", candidates_file_id="E2")
    assert r.status_code == 404
    r = _run(cc, cid, questioned_file_id="E1", candidates_file_id="E2", model_profile="nope")
    assert r.status_code == 422 and r.json()["code"] == "unknown_model_profile"


def test_pair_cap(cc: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    cid = _case(cc)
    monkeypatch.setattr(cross, "CROSS_MAX_PAIRS", 1)
    r = _run(cc, cid, questioned_file_id="E1", candidates_file_id="E2")
    assert r.status_code == 422 and r.json()["code"] == "too_many_pairs"


def _windows(texts: list[list[str]]) -> tuple[list[Window], dict[str, Message]]:
    msgs: dict[str, Message] = {}
    wins = []
    for i, group in enumerate(texts):
        ids = []
        for j, t in enumerate(group):
            mid = f"w{i}m{j}"
            msgs[mid] = Message(message_id=mid, author_id="a", platform="p", text=t)
            ids.append(mid)
        wins.append(Window(window_id=f"w{i}", corpus_id="c", message_ids=tuple(ids), n_tokens=0))
    return wins, msgs


def test_caching_encoder_matches_inner_and_reuses() -> None:
    inner = MockEncoder(dim=16)
    enc = CachingEncoder(inner, max_entries=2)
    wins, msgs = _windows([["alpha beta"], ["gamma delta"], ["alpha beta"]])
    first = enc.encode(wins, msgs)
    np.testing.assert_allclose(first, inner.encode(wins, msgs))
    assert (enc.hits, enc.misses) == (0, 3)
    again = enc.encode(wins[:2], msgs)
    np.testing.assert_allclose(again, first[:2])
    assert (enc.hits, enc.misses) == (2, 3)
    # Bounded: a third distinct window evicts the oldest.
    w3, m3 = _windows([["eps zeta"]])
    enc.encode(w3, m3)
    assert len(enc._cache) == 2
    assert enc.encode([], {}).shape[0] == 0
