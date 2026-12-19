"""ER10 ground-truth simulator: determinism, scenario invariants, label-free export, API import.

Everything is synthetic. The manifest is only read here and by evaluation code, never imported.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.settings import Settings
from textstyle_eval.simulator import (
    MANIFEST_PATH,
    SimulatorSettings,
    build_case,
    forbidden_label_tokens,
    write_case,
)

SEEDS = (1, 2, 20260314)


def _manifest(built: dict[str, dict[str, bytes]]) -> dict[str, Any]:
    out: dict[str, Any] = json.loads(built["evaluation"][MANIFEST_PATH])
    return out


def _export_json(built: dict[str, dict[str, bytes]], name: str) -> dict[str, Any]:
    out: dict[str, Any] = json.loads(built["export"][f"examiner_export/{name}"])
    return out


def test_same_seed_is_byte_identical(tmp_path: Path) -> None:
    s = SimulatorSettings(seed=5)
    assert build_case(s) == build_case(SimulatorSettings(seed=5))
    write_case(tmp_path / "a", s)
    write_case(tmp_path / "b", s)
    files_a = sorted(
        p.relative_to(tmp_path / "a") for p in (tmp_path / "a").rglob("*") if p.is_file()
    )
    files_b = sorted(
        p.relative_to(tmp_path / "b") for p in (tmp_path / "b").rglob("*") if p.is_file()
    )
    assert files_a == files_b
    assert len(files_a) == 7  # 5 exhibits, case_export.json, manifest
    for rel in files_a:
        assert (tmp_path / "a" / rel).read_bytes() == (tmp_path / "b" / rel).read_bytes()


def test_new_seed_changes_content_but_keeps_invariants() -> None:
    a, b = build_case(SimulatorSettings(seed=1)), build_case(SimulatorSettings(seed=2))
    assert a["export"] != b["export"]
    for name in ("E1-ops-review-discord.json", "E2-desk-line-telegram.json", "E4-gate-camera.png"):
        key = f"examiner_export/{name}"
        assert a["export"][key] != b["export"][key]
    for seed in SEEDS:
        built = build_case(SimulatorSettings(seed=seed))
        m = _manifest(built)
        x1 = json.loads(built["export"]["examiner_export/E1-ops-review-discord.json"])
        x2 = json.loads(built["export"]["examiner_export/E2-desk-line-telegram.json"])
        x3 = json.loads(built["export"]["examiner_export/E3-ops-review-copy.json"])
        n = m["settings"]["messages_per_account"]
        assert Counter(g["author"]["name"] for g in x1["messages"]) == {
            "harbour-desk": n,
            "quay-watch": n,
        }
        assert Counter(g["from"] for g in x2["messages"]) == {"desk-alt": n, "pilot-line": n}
        # one same-author pair, the rest different; the hard negative shares the topic
        same = [p for p in m["account_pairs"] if p["same_author"]]
        assert same == [{"a": "E1:harbour-desk", "b": "E2:desk-alt", "same_author": True}]
        topics = m["confounds"][0]["topics"]
        assert topics["E1:harbour-desk"] != topics["E2:desk-alt"]
        assert topics["E2:desk-alt"] == topics["E2:pilot-line"]
        # shared source: E3 texts are verbatim E1 harbour-desk texts with different native ids
        desk = {
            g["id"]: g["content"] for g in x1["messages"] if g["author"]["name"] == "harbour-desk"
        }
        group = m["shared_source_groups"][0]
        assert len(x3["messages"]) == group["n_messages"] == 10
        for link, msg in zip(group["native_id_map"], x3["messages"], strict=True):
            assert desk[link["E1"]] == msg["text"]
            assert link["E3"] == str(msg["id"]) and link["E1"] != link["E3"]
        # style and topic are consistent: 16 tokens per message, topics differ across the pair
        assert all(len(g["content"].split()) >= 10 for g in x1["messages"])
        assert built["export"]["examiner_export/E4-gate-camera.png"][:8] == b"\x89PNG\r\n\x1a\n"
        assert "E5" in m["exhibits"] and m["context_release"]["optional"] is True


def test_context_release_is_optional() -> None:
    built = build_case(SimulatorSettings(seed=3, include_context=False))
    assert not [k for k in built["export"] if "E5" in k]
    assert _manifest(built)["context_release"] is None
    ids = [e["file_id"] for e in _export_json(built, "case_export.json")["exhibits"]]
    assert ids == ["E1", "E2", "E3", "E4"]


def test_export_contains_no_ground_truth_labels() -> None:
    tokens = forbidden_label_tokens()
    for seed in SEEDS:
        built = build_case(SimulatorSettings(seed=seed))
        m = _manifest(built)
        for rel, data in built["export"].items():
            text = data.decode("latin-1")
            for token in tokens:
                assert token not in text, f"{token!r} in {rel}"
        # every manifest key and person id is also absent from the export
        export_text = "\n".join(d.decode("latin-1") for d in built["export"].values())
        # ("exhibits" is a legitimate key of both files: the examiner export lists them too)
        for key in (*(k for k in m if k != "exhibits"), *m["persons"], *m["expected_flags"]):
            assert f'"{key}"' not in export_text
        assert "evaluation" not in export_text
        assert not [k for k in built["export"] if MANIFEST_PATH in k]


@pytest.mark.parametrize("seed", [1, 9])
def test_fixture_imports_through_the_api(
    make_client: Callable[..., TestClient], tmp_path: Path, seed: int
) -> None:
    built = build_case(SimulatorSettings(seed=seed))
    export = _export_json(built, "case_export.json")
    c = make_client(settings=Settings(cases_dir=tmp_path / "store"))
    r = c.post("/v1/cases", json={"name": export["scenario_name"]})
    assert r.status_code in (200, 201), r.text
    case_id = r.json()["case_id"]
    for e in export["exhibits"]:
        raw = built["export"][f"examiner_export/{e['filename']}"]
        files = {"file": (e["filename"], raw, e["media_type"])}
        data = {"file_id": e["file_id"]}
        if e["intended_type"] == "message":
            r = c.post(f"/v1/cases/{case_id}/files", files=files, data=data)
        else:
            r = c.post(
                f"/v1/cases/{case_id}/exhibits", files=files, data=data | {"reader": e["reader"]}
            )
        assert r.status_code in (200, 201), (e["file_id"], r.text)
    events: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        q: dict[str, Any] = {"limit": 200} | ({"cursor": cursor} if cursor else {})
        r = c.get(f"/v1/cases/{case_id}/evidence/events", params=q)
        assert r.status_code == 200, r.text
        page = r.json()
        events += page["events"]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    n = _manifest(built)["settings"]["messages_per_account"]
    by_file = Counter(ev["ref"]["file_id"] for ev in events)
    assert by_file == {"E1": 2 * n, "E2": 2 * n, "E3": 10}
