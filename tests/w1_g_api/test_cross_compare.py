"""Cross-comparison inside a case: one account (or all) against every account of another file.

Runs the mock profile (plumbing only); the real pipeline is the same `compare` call per pair.
All text is synthetic. Cases are kept under tmp_path (conftest `_isolated_cases_dir`).
"""

from __future__ import annotations

import json
import uuid
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient
from textstyle_api import cross, scoring
from textstyle_api.audit import AuditLog, sha256_hex
from textstyle_api.embed_cache import CachingEncoder
from textstyle_api.parsing import prepare_side
from textstyle_api.scoring import MOCK_PROFILE, ModelProfile, _mock_profiles, compare
from textstyle_api.settings import Settings
from textstyle_core.encoders.mock import MockEncoder
from textstyle_core.ingest import PARSER_VERSION, ParseResult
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
        "identity_basis": "display_name_only",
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


# --- T09: bounded planning --------------------------------------------------------------------

N_BIG, N_THIN = 60, 40


def _crowd() -> str:
    """N_BIG usable speakers and N_THIN below the message floor, lines interleaved."""
    rows: list[tuple[str, str]] = []
    for i in range(25):
        rows += [
            (f"Big{s:02d} Synth", f"lantern {s} river {i} stone path {s * i} moss {MARK}")
            for s in range(N_BIG)
        ]
        if i < 3:
            rows += [(f"Thin{s:02d} Synth", f"ok {s} {i}") for s in range(N_THIN)]
    lines = [
        f"[2026-01-01 {10 + k // 3600:02d}:{k // 60 % 60:02d}:{k % 60:02d}] {name}: {text}"
        for k, (name, text) in enumerate(rows)
    ]
    return "\n".join(lines) + "\n"


def _crowd_case(c: TestClient) -> str:
    cid = _case(c)
    r = c.post(
        f"/v1/cases/{cid}/files",
        files={"file": ("E3.txt", _crowd().encode(), "text/plain")},
        data={"file_id": "E3"},
    )
    assert r.status_code == 201, r.text
    return cid


class _Calls:
    """Counts calls to module-level functions of `cross` while delegating to them."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *names: str) -> None:
        self.n: Counter[str] = Counter()
        self.kwargs: dict[str, list[dict[str, Any]]] = {n: [] for n in names}
        for name in names:
            monkeypatch.setattr(cross, name, self._wrap(name, getattr(cross, name)))

    def _wrap(self, name: str, fn: Callable[..., Any]) -> Callable[..., Any]:
        def counted(*args: Any, **kwargs: Any) -> Any:
            self.n[name] += 1
            self.kwargs[name].append(kwargs)
            return fn(*args, **kwargs)

        return counted


PLANNING = ("group_by_speaker", "select_speaker", "prepare_selection", "compare", "_run")


def test_high_speaker_plan_is_bounded_and_exact(
    cc: TestClient, monkeypatch: pytest.MonkeyPatch, audit: AuditLog
) -> None:
    cid = _crowd_case(cc)
    calls = _Calls(monkeypatch, *PLANNING)
    n_audit = len(audit.entries())
    body = {"questioned_file_id": "E3", "candidates_file_id": "E3"}
    out = _run(cc, cid, **body, plan_only=True).json()
    # Exact: every ordered pair of distinct usable speakers, self-pairs suppressed.
    assert out["n_pairs"] == N_BIG * (N_BIG - 1) > out["max_pairs"]
    assert out["n_messages_to_read"] == N_BIG * 25
    assert len(out["accounts"]) == 2 * (N_BIG + N_THIN)
    for side in ("questioned", "candidate"):
        listed = [a for a in out["accounts"] if a["side"] == side]
        # Order of first appearance, unchanged.
        assert [a["account"] for a in listed[: N_BIG + 1]] == [
            *(f"Big{s:02d} Synth" for s in range(N_BIG)),
            "Thin00 Synth",
        ]
        assert sum(a["usable"] for a in listed) == N_BIG
        thin = [a for a in listed if a["account"].startswith("Thin")]
        assert len(thin) == N_THIN
        assert all(
            a["n_messages"] == 3 and a["reason"] == "insufficient_input" and not a["usable"]
            for a in thin
        )
    # Bounded: one grouping pass for the (shared) file, one selection per account, windows and
    # quality only for accounts above the message floor, each prepared once for both sides.
    assert calls.n["group_by_speaker"] == 1
    assert calls.n["select_speaker"] == N_BIG + N_THIN
    assert all(kw["groups"] is not None for kw in calls.kwargs["select_speaker"])
    assert calls.n["prepare_selection"] == N_BIG
    assert calls.n["compare"] == calls.n["_run"] == 0

    # The same request, run for real: over the cap, refused before any pair is built or scored.
    r = _run(cc, cid, **body)
    assert r.status_code == 422 and r.json()["code"] == "too_many_pairs"
    assert str(N_BIG * (N_BIG - 1)) in r.json()["message"]
    assert calls.n["compare"] == calls.n["_run"] == 0
    assert len(audit.entries()) == n_audit
    assert MARK not in r.text


def test_high_speaker_one_vs_all_runs_exact_count(
    cc: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    cid = _crowd_case(cc)
    calls = _Calls(monkeypatch, *PLANNING)
    r = _run(cc, cid, questioned_file_id="E1", account="Anon Synth", candidates_file_id="E3")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["n_pairs"] == len(out["pairs"]) == calls.n["compare"] == N_BIG
    assert {p["candidate"] for p in out["pairs"]} == {f"Big{s:02d} Synth" for s in range(N_BIG)}
    # One grouping pass per file; only the named questioned account is selected there.
    assert calls.n["group_by_speaker"] == 2
    assert calls.n["select_speaker"] == 1 + N_BIG + N_THIN
    assert calls.n["prepare_selection"] == 1 + N_BIG


def test_prepared_sides_match_single_comparison_preparation(
    cc: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every scored side is exactly what `prepare_side` (the single comparison) builds for that
    account and label, including questioned sides reused from the same file."""
    cid = _case(cc)
    parsed: dict[str, ParseResult] = {}
    read = cross._read_case_file

    def keep(svc: Any, store: Any, case: Any, file_id: str) -> tuple[ParseResult, Any, Any]:
        got = read(svc, store, case, file_id)
        parsed[file_id] = got[0]
        return got

    seen: list[tuple[Any, ...]] = []
    real_compare = scoring.compare

    def spy(profile: Any, kc: Any, kq: Any, qc: Any, qq: Any, **kw: Any) -> Any:
        seen.append((kc, kq, qc, qq))
        return real_compare(profile, kc, kq, qc, qq, **kw)

    monkeypatch.setattr(cross, "_read_case_file", keep)
    monkeypatch.setattr(cross, "compare", spy)
    cfg = Settings().quality
    for q_file, account in (("E2", None), ("E1", "Anon Synth")):
        seen.clear()
        body: dict[str, Any] = {"questioned_file_id": q_file, "candidates_file_id": "E2"}
        if account is not None:
            body["account"] = account
        assert _run(cc, cid, **body).status_code == 200
        speakers = list(dict.fromkeys(m.speaker for m in parsed[q_file].messages))
        q_names = [account] if account is not None else speakers
        k_names = list(dict.fromkeys(m.speaker for m in parsed["E2"].messages))
        assert len(seen) == 2
        for kc, kq, qc, qq in seen:
            k = k_names.index(kc.messages[0].author_id)
            q = q_names.index(qc.messages[0].author_id)
            ref_k = prepare_side(
                parsed["E2"],
                k_names[k],
                corpus_id=f"cross-k-{k}",
                author_slot="A",
                quality_config=cfg,
            )
            ref_q = prepare_side(
                parsed[q_file],
                q_names[q],
                corpus_id=f"cross-q-{q}",
                author_slot="B",
                quality_config=cfg,
            )
            assert (kc, kq) == ref_k and (qc, qq) == ref_q


# ---- T02: immutable comparison specifications, Cross-compare -> Bench ----------------------

MAPPED = "sender,body\n" + "".join(
    f"{name},{words} {i}\n"
    for name, words in (
        ("Near Synth", f"tide nets harbour gulls {MARK}"),
        ("Far Synth", "spreadsheet quarterly invoice ledger"),
    )
    for i in range(30)
)
MAPPING = {"speaker": "sender", "text": "body"}


@pytest.fixture
def calls() -> list[tuple[Any, ...]]:
    return []


@pytest.fixture
def sc(
    make_client: Callable[..., TestClient],
    tmp_path: Path,
    audit: AuditLog,
    calls: list[tuple[Any, ...]],
) -> TestClient:
    """A 'real' profile whose pipeline records exactly what it scores (then answers like the
    mock): the messages of each side and the declared genre."""
    mock = _mock_profiles()[MOCK_PROFILE]

    def pipe(
        ca: Any, qa: Any, cb: Any, qb: Any, *, declared_register: str | None = None, **kw: Any
    ) -> Any:
        calls.append(
            (
                tuple(m.text for m in ca.messages),
                tuple(m.text for m in cb.messages),
                declared_register,
            )
            + ((kw["genre_confirmed"],) if kw else ())  # T03: only sent when confirmed
        )
        return compare(mock, ca, qa, cb, qb)

    real = ModelProfile("real", "rec-1", False, "synthetic", mock.scorer, pipeline=pipe)
    return make_client(
        settings=Settings(cases_dir=tmp_path / "store"), audit=audit, profiles={"real": real}
    )


def _spec_case(c: TestClient) -> str:
    r = c.post("/v1/cases", json={"name": "spec"})
    cid: str = r.json()["case_id"]
    r = c.post(
        f"/v1/cases/{cid}/files",
        files={"file": ("E1.txt", QUESTIONED.encode(), "text/plain")},
        data={"file_id": "E1"},
    )
    assert r.status_code == 201, r.text
    r = c.post(
        f"/v1/cases/{cid}/files",
        files={"file": ("crew.csv", MAPPED.encode(), "text/csv")},
        data={"file_id": "E2", "mapping": json.dumps(MAPPING), "mapping_source": "examiner"},
    )
    assert r.status_code == 201, r.text
    return cid


def _screen(c: TestClient, cid: str) -> Any:
    r = _run(
        c,
        cid,
        questioned_file_id="E1",
        account="Anon Synth",
        candidates_file_id="E2",
        model_profile="real",
        writing_register="email_technical",
    )
    assert r.status_code == 200, r.text
    return r.json()


def _near(out: Any) -> Any:
    return next(p for p in out["pairs"] if p["candidate"] == "Near Synth")


def _specify(c: TestClient, cid: str, ref: str) -> Any:
    r = c.post(f"/v1/cases/{cid}/specs", json={"screening_pair": ref})
    assert r.status_code == 201, r.text
    return r.json()["spec"]


def test_spec_scores_the_screened_pair_with_the_same_inputs(
    sc: TestClient, calls: list[tuple[Any, ...]]
) -> None:
    """Declared non-default genre and a mapped file: the Bench run from the spec scores exactly
    what Cross-compare scored for that pair, with the same model."""
    cid = _spec_case(sc)
    n0 = len(calls)
    out = _screen(sc, cid)
    near = _near(out)
    ref = near["pair_ref"]
    assert out["screening_id"] and ref.startswith(out["screening_id"] + ".")
    assert "Synth" not in ref
    by_candidate = {c[0][0].split()[0]: c for c in calls[n0:]}
    screened = by_candidate["tide"]
    assert screened[2] == "email_technical"

    r = sc.post(f"/v1/cases/{cid}/specs", json={"screening_pair": ref})
    assert r.status_code == 201, r.text
    body = r.json()
    spec = body["spec"]
    assert body["check"] == {"status": "ready", "problems": []}
    assert spec["questioned"]["file_id"] == "E1"
    assert spec["questioned"]["account"] == "Anon Synth"
    assert [k["account"] for k in spec["known"]] == ["Near Synth"]
    assert spec["known"][0]["format"] == "mapped"
    assert spec["known"][0]["mapping"]["speaker"] == "sender"
    assert spec["known"][0]["sha256"] == sha256_hex(MAPPED)
    assert spec["declared_register"] == "email_technical"
    assert (spec["model_profile"], spec["model_version"]) == ("real", "rec-1")
    assert spec["screening"]["screening_id"] == out["screening_id"]
    assert spec["screening"]["n_pairs"] == 2
    assert spec["selection"]["known_side"] == "single_account"
    assert spec["spec_id"] == spec["spec_sha256"][:32]

    # Specifying the same pair again gives the same (immutable) spec.
    assert _specify(sc, cid, ref) == spec

    n = len(calls)
    r = sc.post(
        f"/v1/cases/{cid}/specs/{spec['spec_id']}/comparisons",
        json={"confirmed_spec_sha256": spec["spec_sha256"]},
    )
    assert r.status_code == 201, r.text
    assert calls[n:] == [screened]
    rep = sc.get(f"/v1/comparisons/{r.json()['job_id']}/report").json()
    ev = rep["evidence"]
    assert ev["spec_id"] == spec["spec_id"] and ev["spec_sha256"] == spec["spec_sha256"]
    assert ev["screening_id"] == out["screening_id"]
    assert ev["declared_register"] == "email_technical"
    assert ev["file_a"]["mapping"]["text"] == "body" and ev["file_a"]["speaker"] == "Near Synth"
    assert ev["file_b"]["speaker"] == "Anon Synth"
    case = sc.get(f"/v1/cases/{cid}").json()
    assert case["comparisons"][-1]["spec_id"] == spec["spec_id"]


def test_spec_needs_confirmation_of_its_hash(sc: TestClient, calls: list[tuple[Any, ...]]) -> None:
    cid = _spec_case(sc)
    spec = _specify(sc, cid, _near(_screen(sc, cid))["pair_ref"])
    n = len(calls)
    r = sc.post(
        f"/v1/cases/{cid}/specs/{spec['spec_id']}/comparisons",
        json={"confirmed_spec_sha256": "0" * 64},
    )
    assert r.status_code == 409 and r.json()["code"] == "spec_not_confirmed"
    assert len(calls) == n


def test_edit_makes_a_new_spec_that_keeps_the_screening_origin(sc: TestClient) -> None:
    cid = _spec_case(sc)
    out = _screen(sc, cid)
    old = _specify(sc, cid, _near(out)["pair_ref"])
    r = sc.post(
        f"/v1/cases/{cid}/specs",
        json={
            "questioned": {"file_id": "E1", "account": "Anon Synth"},
            "known": [
                {"file_id": "E2", "account": "Near Synth"},
                {"file_id": "E2", "account": "Far Synth"},
            ],
            "declared_register": old["declared_register"],
            "model_profile": old["model_profile"],
            "supersedes": old["spec_id"],
        },
    )
    assert r.status_code == 201, r.text
    new = r.json()["spec"]
    assert new["spec_id"] != old["spec_id"] and new["supersedes"] == old["spec_id"]
    assert new["screening"] == old["screening"]
    assert new["selection"]["known_side"] == "pooled_union_dedup"
    # The old spec is unchanged.
    assert sc.get(f"/v1/cases/{cid}/specs/{old['spec_id']}").json()["spec"] == old
    # An account cannot be on both sides.
    r = sc.post(
        f"/v1/cases/{cid}/specs",
        json={
            "questioned": {"file_id": "E1", "account": "Anon Synth"},
            "known": [{"file_id": "E1", "account": "Anon Synth"}],
            "model_profile": "real",
        },
    )
    assert r.status_code == 422 and r.json()["code"] == "same_account"
    # screening_pair takes no other fields: they come from the screen.
    r = sc.post(
        f"/v1/cases/{cid}/specs",
        json={"screening_pair": _near(out)["pair_ref"], "model_profile": "mock"},
    )
    assert r.status_code == 400


def test_missing_or_changed_evidence_blocks_rerun_with_a_reason(
    sc: TestClient, calls: list[tuple[Any, ...]]
) -> None:
    cid = _spec_case(sc)
    out = _screen(sc, cid)
    spec = _specify(sc, cid, _near(out)["pair_ref"])
    url = f"/v1/cases/{cid}/specs/{spec['spec_id']}"
    confirm = {"confirmed_spec_sha256": spec["spec_sha256"]}

    assert sc.delete(f"/v1/cases/{cid}/files/E2").status_code == 204
    check = sc.get(url).json()["check"]
    assert check["status"] == "blocked"
    assert [(p["code"], p["file_id"]) for p in check["problems"]] == [("evidence_missing", "E2")]
    n = len(calls)
    r = sc.post(f"{url}/comparisons", json=confirm)
    assert r.status_code == 409 and r.json()["code"] == "spec_blocked"
    assert "evidence_missing (E2)" in r.json()["message"]
    assert len(calls) == n

    # Re-added under the same exhibit label with other content: changed, never silently used.
    r = sc.post(
        f"/v1/cases/{cid}/files",
        files={"file": ("crew.csv", MAPPED.replace("ledger", "ledgers").encode(), "text/csv")},
        data={"file_id": "E2", "mapping": json.dumps(MAPPING)},
    )
    assert r.status_code == 201, r.text
    check = sc.get(url).json()["check"]
    assert [p["code"] for p in check["problems"]] == ["evidence_changed"]
    assert sc.post(f"{url}/comparisons", json=confirm).status_code == 409
    assert len(calls) == n
    # A pair from the old screen can no longer be specified either.
    far = next(p for p in out["pairs"] if p["candidate"] == "Far Synth")
    r = sc.post(f"/v1/cases/{cid}/specs", json={"screening_pair": far["pair_ref"]})
    assert r.status_code == 409 and r.json()["code"] == "screening_stale"
    assert MARK not in r.text and "Synth" not in r.text


def test_inaccessible_evidence_and_unloaded_profile_block_rerun(sc: TestClient) -> None:
    cid = _spec_case(sc)
    spec = _specify(sc, cid, _near(_screen(sc, cid))["pair_ref"])
    url = f"/v1/cases/{cid}/specs/{spec['spec_id']}"
    svc = sc.app.state.services  # type: ignore[attr-defined]
    (svc.settings.cases_dir / cid / "files" / "E1.bin").unlink()
    svc.profiles.pop("real")
    problems = sc.get(url).json()["check"]["problems"]
    assert [(p["code"], p["file_id"]) for p in problems] == [
        ("evidence_inaccessible", "E1"),
        ("profile_unavailable", None),
    ]


def test_unknown_spec_and_pair(sc: TestClient) -> None:
    cid = _spec_case(sc)
    assert sc.get(f"/v1/cases/{cid}/specs/{'a' * 32}").status_code == 404
    r = sc.post(f"/v1/cases/{cid}/specs", json={"screening_pair": f"{'b' * 32}.0.0"})
    assert r.status_code == 404 and r.json()["code"] == "screening_not_found"
    out = _screen(sc, cid)
    r = sc.post(f"/v1/cases/{cid}/specs", json={"screening_pair": f"{out['screening_id']}.0.9"})
    assert r.status_code == 422 and r.json()["code"] == "unknown_pair"


def test_spec_audit_has_ids_and_hashes_only(sc: TestClient, audit: AuditLog) -> None:
    cid = _spec_case(sc)
    spec = _specify(sc, cid, _near(_screen(sc, cid))["pair_ref"])
    sc.post(
        f"/v1/cases/{cid}/specs/{spec['spec_id']}/comparisons",
        json={"confirmed_spec_sha256": spec["spec_sha256"]},
    )
    [made] = [e for e in audit.entries() if e["event"] == "comparison_specified"]
    assert made["spec_id"] == spec["spec_id"] and made["screening_id"]
    created = [e for e in audit.entries() if e["event"] == "comparison_created"][-1]
    assert created["spec_sha256"] == spec["spec_sha256"]
    dumped = json.dumps(audit.entries())
    assert MARK not in dumped and "Synth" not in dumped
    history = sc.get(f"/v1/cases/{cid}/history").json()["events"]
    assert any(e["event"] == "comparison_specified" and e["spec_id"] for e in history)


def test_spec_run_records_a_genre_confirmation(
    sc: TestClient, audit: AuditLog, calls: list[tuple[Any, ...]]
) -> None:
    """T03: a confirmation of the spec's declared genre is passed to the pipeline and recorded
    with the comparison (evidence, audit entry, case history); a confirmation naming another
    genre is refused and nothing is scored."""
    cid = _spec_case(sc)
    spec = _specify(sc, cid, _near(_screen(sc, cid))["pair_ref"])
    url = f"/v1/cases/{cid}/specs/{spec['spec_id']}/comparisons"
    n = len(calls)
    r = sc.post(
        url,
        json={"confirmed_spec_sha256": spec["spec_sha256"], "confirm_declared_register": "email"},
    )
    assert r.status_code == 422 and r.json()["code"] == "genre_not_declared"
    assert len(calls) == n
    r = sc.post(url, json={"confirmed_spec_sha256": spec["spec_sha256"]})
    assert r.status_code == 201 and len(calls[-1]) == 3  # unconfirmed: nothing extra sent
    plain = sc.get(f"/v1/comparisons/{r.json()['job_id']}/report").json()["evidence"]
    assert plain["genre_confirmed"] is None
    r = sc.post(
        url,
        json={
            "confirmed_spec_sha256": spec["spec_sha256"],
            "confirm_declared_register": "email_technical",
        },
    )
    assert r.status_code == 201, r.text
    assert list(calls[-1][2:]) == ["email_technical", True]
    ev = sc.get(f"/v1/comparisons/{r.json()['job_id']}/report").json()["evidence"]
    assert ev["genre_confirmed"] == "email_technical" and ev["spec_id"] == spec["spec_id"]
    created = [e for e in audit.entries() if e["event"] == "comparison_created"][-1]
    assert created["genre_confirmed"] == "email_technical"
    assert created["spec_id"] == spec["spec_id"]
    history = sc.get(f"/v1/cases/{cid}/history").json()["events"]
    started = [e for e in history if e["event"] == "comparison_started"][-1]
    assert started["genre_confirmed"] == "email_technical"


def test_screening_records_the_bytes_it_scored_not_a_later_read(
    sc: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The candidates file is replaced under the same exhibit while the pairs are scored: the
    screen keeps the hash of the bytes it parsed, so a pair can't be specified from the
    replacement."""
    cid = _spec_case(sc)
    svc = sc.app.state.services  # type: ignore[attr-defined]
    path = svc.settings.cases_dir / cid / "files" / "E2.bin"
    real_run = cross._run

    def swap_then_run(*a: Any, **kw: Any) -> Any:
        path.write_bytes(MAPPED.replace("ledger", "ledgers").encode())
        return real_run(*a, **kw)

    monkeypatch.setattr(cross, "_run", swap_then_run)
    out = _screen(sc, cid)
    case = sc.app.state.cases.get(cid)  # type: ignore[attr-defined]
    [screen] = case["screenings"]
    assert screen["candidates"]["sha256"] == sha256_hex(MAPPED.encode())
    e2 = next(f for f in case["files"] if f["file_id"] == "E2")
    assert screen["candidates"]["mapping"] == e2["mapping"]
    r = sc.post(f"/v1/cases/{cid}/specs", json={"screening_pair": _near(out)["pair_ref"]})
    assert r.status_code == 409 and r.json()["code"] == "screening_stale"


@pytest.mark.parametrize("rule", ["parser_version", "quality_config_sha256", "legacy"])
def test_screening_with_other_selection_rules_is_stale(
    sc: TestClient, monkeypatch: pytest.MonkeyPatch, rule: str
) -> None:
    """A screen records the parser and selection rules it applied; a pair from it is refused
    when they changed since (or when an older screen did not record them)."""
    from textstyle_api import specs

    cid = _spec_case(sc)
    out = _screen(sc, cid)
    svc = sc.app.state.services  # type: ignore[attr-defined]
    [screen] = sc.app.state.cases.get(cid)["screenings"]  # type: ignore[attr-defined]
    assert screen["parser_version"] == PARSER_VERSION
    assert screen["quality_config_sha256"] == specs.quality_sha256(svc)
    assert "profile_rules_sha256" in screen
    if rule == "parser_version":
        monkeypatch.setattr(specs, "PARSER_VERSION", "parser-changed")
    elif rule == "quality_config_sha256":
        monkeypatch.setattr(specs, "quality_sha256", lambda svc: "f" * 64)
    else:
        case_json = svc.settings.cases_dir / cid / "case.json"
        case = json.loads(case_json.read_text())
        for k in ("parser_version", "quality_config_sha256", "profile_rules_sha256"):
            del case["screenings"][0][k]
        case_json.write_text(json.dumps(case))
    r = sc.post(f"/v1/cases/{cid}/specs", json={"screening_pair": _near(out)["pair_ref"]})
    assert r.status_code == 409 and r.json()["code"] == "screening_stale"
    assert "Synth" not in r.text


@pytest.mark.parametrize("error", [PermissionError, OSError])
def test_unreadable_evidence_blocks_rerun_instead_of_failing(
    sc: TestClient,
    calls: list[tuple[Any, ...]],
    monkeypatch: pytest.MonkeyPatch,
    error: type[OSError],
) -> None:
    """A file whose bytes can't be read (permissions, an I/O error) blocks the spec with
    evidence_inaccessible and 409 spec_blocked, never a server error."""
    from textstyle_api.cases import CaseStore

    cid = _spec_case(sc)
    spec = _specify(sc, cid, _near(_screen(sc, cid))["pair_ref"])
    url = f"/v1/cases/{cid}/specs/{spec['spec_id']}"
    real = CaseStore.file_bytes

    def failing(self: CaseStore, case_id: str, file_id: str) -> bytes | None:
        if file_id == "E1":
            raise error(5, "unreadable")
        return real(self, case_id, file_id)

    monkeypatch.setattr(CaseStore, "file_bytes", failing)
    r = sc.get(url)
    assert r.status_code == 200, r.text
    problems = r.json()["check"]["problems"]
    assert [(p["code"], p["file_id"]) for p in problems] == [("evidence_inaccessible", "E1")]
    n = len(calls)
    r = sc.post(f"{url}/comparisons", json={"confirmed_spec_sha256": spec["spec_sha256"]})
    assert r.status_code == 409 and r.json()["code"] == "spec_blocked"
    assert "evidence_inaccessible (E1)" in r.json()["message"]
    assert len(calls) == n


def test_failed_spec_audit_at_the_retention_limit_keeps_the_evicted_spec(
    sc: TestClient, audit: AuditLog, monkeypatch: pytest.MonkeyPatch
) -> None:
    """At SPECS_KEPT, a new spec evicts the oldest; if its audit entry can't be written the
    request fails and the case is exactly as before: the oldest spec still resolves and the
    new one was never kept."""
    from textstyle_api import cases

    monkeypatch.setattr(cases, "SPECS_KEPT", 1)
    cid = _spec_case(sc)
    out = _screen(sc, cid)
    old = _specify(sc, cid, _near(out)["pair_ref"])
    before = sc.get(f"/v1/cases/{cid}").json()

    def failing(self: AuditLog, event: str, **fields: Any) -> Any:
        raise OSError("audit unavailable")

    far = next(p for p in out["pairs"] if p["candidate"] == "Far Synth")
    with monkeypatch.context() as m:
        m.setattr(AuditLog, "append", failing)
        r = sc.post(f"/v1/cases/{cid}/specs", json={"screening_pair": far["pair_ref"]})
    assert r.status_code == 500 and r.json()["code"] == "internal_error"

    r = sc.get(f"/v1/cases/{cid}/specs/{old['spec_id']}")
    assert r.status_code == 200 and r.json()["spec"] == old
    assert sc.get(f"/v1/cases/{cid}").json() == before
    assert [e["spec_id"] for e in audit.entries() if e["event"] == "comparison_specified"] == [
        old["spec_id"]
    ]
