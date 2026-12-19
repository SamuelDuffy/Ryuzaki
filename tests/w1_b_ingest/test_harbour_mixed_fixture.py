"""The synthetic mixed-evidence fixture is reproducible and its truth files are honest.

Planted search terms are read from the fixture, never written in this file.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import struct
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests" / "fixtures" / "synthetic_only" / "harbour_mixed"
DEMO = ROOT / "tests" / "fixtures" / "synthetic_only" / "harbour_demo"
MAX_BYTES = 200 * 1024
TRUTH = {"expected.json", "search_expected.json"}


def _generator() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "make_harbour_mixed", ROOT / "scripts" / "make_harbour_mixed.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclasses looks the module up by name
    spec.loader.exec_module(mod)
    return mod


def _committed() -> dict[str, bytes]:
    return {
        p.relative_to(FIXTURE).as_posix(): p.read_bytes()
        for p in sorted(FIXTURE.rglob("*"))
        if p.is_file()
    }


def _load(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURE / name).read_bytes())
    return data


def test_generator_reproduces_committed_bytes() -> None:
    built = _generator().build()
    assert built == _committed()
    assert _generator().build() == built


def test_manifest_digests_and_sizes_match() -> None:
    m = _load("expected.json")
    entries = [*m["exhibits"].values(), *m["sidecars"].values(), *m["intake_cases"]]
    assert {e["filename"] for e in entries} == set(_committed()) - TRUTH
    for e in entries:
        raw = (FIXTURE / e["filename"]).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == e["sha256"], e["filename"]
        assert len(raw) == e["size"], e["filename"]
    assert (
        hashlib.sha256((DEMO / "E1-ops-room-discord.json").read_bytes()).hexdigest()
        == (m["harbour_demo_e1_sha256"])
    )


def test_no_file_over_200_kb() -> None:
    for rel, raw in _committed().items():
        assert len(raw) <= MAX_BYTES, rel


def test_exhibit_labels_and_outcomes() -> None:
    ex = _load("expected.json")["exhibits"]
    assert list(ex) == ["E7", "E8", "E9", "E10"]
    assert ex["E9"]["parse_outcome"] == "unsupported"
    assert ex["E8"]["duplicate_native_ids"]
    ids = ex["E8"]["native_ids"]
    assert [i for i in set(ids) if ids.count(i) > 1] == [
        d["native_record_id"] for d in ex["E8"]["duplicate_native_ids"]
    ]
    reasons = {t["reason"] for t in ex["E8"]["timestamps"] if t["status"] == "unknown"}
    assert reasons == {"absent", "unreadable"}
    image = (FIXTURE / ex["E7"]["filename"]).read_bytes()
    assert image[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack(">II", image[16:24]) == (320, 240)
    assert b"eXIf" in image and b"IDAT" in image


def test_intake_cases() -> None:
    m = _load("expected.json")
    cases = m["intake_cases"]
    by = {c["case"]: [x for x in cases if x["case"] == c["case"]] for c in cases}
    (bad,) = by["malformed"]
    assert bad["parse_outcome"] == "malformed"
    raw = (FIXTURE / bad["filename"]).read_bytes()
    try:
        json.loads(raw)
    except json.JSONDecodeError:
        pass
    else:
        raise AssertionError("the malformed case parses")
    a, b = by["same_name_different_bytes"]
    assert a["display_name"] == b["display_name"] and a["sha256"] != b["sha256"]
    dups = {c["duplicate_of"]: c for c in by["identical_bytes_different_name"]}
    assert dups["E7"]["sha256"] == m["exhibits"]["E7"]["sha256"]
    assert dups["E7"]["display_name"] != m["exhibits"]["E7"]["display_name"]
    assert dups["E1"]["sha256"] == m["harbour_demo_e1_sha256"]


def test_ocr_sidecar_matches_its_image() -> None:
    m = _load("expected.json")
    ocr = _load("E7-ocr.json")
    src = ocr["source"]
    assert src["file_sha256"] == m["exhibits"]["E7"]["sha256"]
    assert {"method", "engine", "engine_version", "words"} <= set(ocr)
    for w in ocr["words"]:
        assert len(w["polygon"]) >= 3
        assert all(0 <= p["x"] < src["width"] and 0 <= p["y"] < src["height"] for p in w["polygon"])


def test_search_oracle_spans_point_at_the_matched_text() -> None:
    oracle = _load("search_expected.json")
    m = _load("expected.json")
    queries = oracle["queries"]
    assert {q["kind"] for q in queries.values()} == {"literal", "phrase", "boolean", "glob"}
    sources = {"original:text", "original:field:note", "derivative:text_ocr"}
    ocr_text = oracle["derivative_text"]["text"]
    assert ocr_text == " ".join(w["text"] for w in _load("E7-ocr.json")["words"])
    for q in queries.values():
        assert q["n_hits"] == len(q["hits"]) > 0
        assert {h["match_source"] for h in q["hits"]} == sources
        for h in q["hits"]:
            assert h["file_id"] in {"E7", "E8", "E10"}
            if h["match_source"] == "derivative:text_ocr":
                assert ocr_text[h["char_start"] : h["char_end"]] == h["matched"]
                assert len(h["regions"]) == len(h["word_indexes"]) > 0
            else:
                raw = (FIXTURE / m["exhibits"][h["file_id"]]["filename"]).read_bytes()
                assert raw[h["byte_start"] : h["byte_end"]].decode() == h["matched"]
    boolean = next(q for q in queries.values() if q["kind"] == "boolean")
    assert boolean["excluded_by_not"]
    hit_keys = {(h["file_id"], json.dumps(h["locator"], sort_keys=True)) for h in boolean["hits"]}
    for x in boolean["excluded_by_not"]:
        assert (x["file_id"], json.dumps(x["locator"], sort_keys=True)) not in hit_keys
