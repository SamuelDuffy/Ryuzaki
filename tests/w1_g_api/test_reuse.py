"""Phase 03 text reuse (handoffs 1 and 2): the case route over synthetic cases.

Matches are refs plus token-aligned spans into the parsed view; no text leaves the route. The
spans are checked by reading the text back through the audited message-view route. Every
file and name here is synthetic.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog
from textstyle_api.settings import Settings
from textstyle_core.schemas import AnalysisResult
from textstyle_core.schemas.reuse import ReuseResult

from .conftest import FakeClock
from .test_evidence_foundation import EXP, HARBOUR, TEXTS, _case, _view

MAPPING = {"speaker": "who", "text": "body", "timestamp": "at", "conversation_id": "thread"}
DISPATCH = (
    "Pilot boat leaves berth three at dawn while tug Marlow waits near the outer channel buoy."
)
"""16 tokens."""


@pytest.fixture
def store_dir(tmp_path: Path) -> Path:
    return tmp_path / "store"


@pytest.fixture
def cc(make_client: Callable[..., TestClient], store_dir: Path, clock: FakeClock) -> TestClient:
    return make_client(settings=Settings(cases_dir=store_dir), audit=AuditLog(clock))


def _csv(rows: list[tuple[str, str, str]]) -> bytes:
    lines = ["who,at,thread,body"]
    for who, at, body in rows:
        quoted = '"' + body.replace('"', '""') + '"'
        lines.append(f"{who},{at},t1,{quoted}")
    return ("\n".join(lines) + "\n").encode()


def _csv_case(c: TestClient, exhibits: list[list[tuple[str, str, str]]]) -> str:
    r = c.post("/v1/cases", json={"name": "Reuse synthetic"})
    assert r.status_code == 201, r.text
    case_id: str = r.json()["case_id"]
    for n, rows in enumerate(exhibits, start=1):
        data = {"file_id": f"E{n}", "mapping": json.dumps(MAPPING), "mapping_source": "examiner"}
        files = {"file": (f"log{n}.csv", _csv(rows), "text/csv")}
        r = c.post(f"/v1/cases/{case_id}/files", files=files, data=data)
        assert r.status_code == 201, r.text
    return case_id


def _reuse(c: TestClient, case_id: str, **params: Any) -> dict[str, Any]:
    r = c.get(f"/v1/cases/{case_id}/reuse", params=params)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body: dict[str, Any] = r.json()
    result = body["result"]
    assert AnalysisResult.model_validate(result).result_id == result["result_id"]
    assert ReuseResult.model_validate(result).result_id == result["result_id"]
    return body


def _span_text(c: TestClient, case_id: str, occ: dict[str, Any]) -> str:
    r = _view(c, case_id, occ["ref"])
    assert r.status_code == 200, r.text
    text: str = r.json()["text"]
    s = occ["span"]
    return text[s["start"] : s["end"]]


def _pairs(body: dict[str, Any]) -> list[dict[str, Any]]:
    pairs: list[dict[str, Any]] = body["result"]["payload"]["pairs"]
    return pairs


def _ids(p: dict[str, Any]) -> tuple[tuple[str, int], tuple[str, int]]:
    left, right = p["left"]["ref"], p["right"]["ref"]
    return (left["file_id"], left["row_index"]), (right["file_id"], right["row_index"])


# -- Harbour Dispatch ---------------------------------------------------------------------------


def test_harbour_dispatch_exact_repeat_is_found(cc: TestClient, caplog: Any) -> None:
    caplog.set_level(logging.DEBUG)
    case_id = _case(cc, HARBOUR)
    body = _reuse(cc, case_id)
    result = body["result"]
    assert result["feature"] == "text_reuse"
    assert result["observation_class"] == "algorithmic_candidate"
    assert result["status"] == "ready"
    exact = [p for p in _pairs(body) if p["match_class"] == "exact"]
    (e1, e2) = EXP["exact_repeats"][0]
    assert [_ids(p) for p in exact] == [((e1[0], e1[1]), (e2[0], e2[1]))]
    pair = exact[0]
    assert pair["extent"] == "whole_message"
    # E1#4 has an explicit time; E2#0 a zoneless (assumed) one: E1#4 is the first reliable
    # observation and the assumed one is counted apart.
    fo = pair["first_observed"]
    assert fo["state"] == "single"
    assert fo["refs"] == [pair["left"]["ref"]]
    assert (fo["n_explicit"], fo["n_assumed"], fo["n_undated"]) == (1, 1, 0)
    # The highlights reproduce the entire display string on both sides.
    left, right = (_span_text(cc, case_id, pair[k]) for k in ("left", "right"))
    assert left == right
    whole = cc.post(
        f"/v1/cases/{case_id}/evidence/message-view", json={"ref": pair["left"]["ref"]}
    ).json()["text"]
    assert left == whole
    # No text in the reuse response or the logs.
    raw = json.dumps(body)
    assert not any(t in raw for t in TEXTS)
    assert not any(t in caplog.text for t in TEXTS)


# -- spans through the audited view ------------------------------------------------------------


def test_normalized_and_near_copy_spans_reproduce_the_displayed_text(cc: TestClient) -> None:
    pre = "👩🏽‍✈️ crew notes before the dispatch line:"
    a = DISPATCH.replace("buoy.", "🚢Straße buoy.")
    b = (
        pre + " PILOT  boat leaves berth three at dawn while tug MARLOW waits near the outer "
        "channel 🚢STRASSE buoy."
    )
    near = (
        "quay log entry: pilot boat leaves berth four at dawn while the tug Marlow waits now "
        "near the outer channel buoy. end of log"
    )
    case_id = _csv_case(
        cc,
        [
            [("desk", "2026-03-01T10:05:00+00:00", a)],
            [
                ("quay", "2026-03-01T11:00:00+00:00", b),
                ("quay", "2026-03-01T12:00:00+00:00", near),
            ],
        ],
    )
    body = _reuse(cc, case_id)
    norm = [p for p in _pairs(body) if p["match_class"] == "normalized"]
    assert [_ids(p) for p in norm] == [(("E1", 0), ("E2", 0))]
    left, right = (_span_text(cc, case_id, norm[0][k]) for k in ("left", "right"))
    assert left == a
    assert right.startswith("PILOT") and right.endswith("🚢STRASSE buoy.")
    # UTF-16 offsets account for the astral code points before the span.
    span = norm[0]["right"]["span"]
    assert span["start_utf16"] == len(b[: span["start"]].encode("utf-16-le")) // 2
    assert span["start_utf16"] > span["start"]
    nc = [p for p in _pairs(body) if p["match_class"] == "near_copy" and _ids(p)[0] == ("E1", 0)]
    assert len(nc) == 1 and nc[0]["n_token_edits"] >= 3
    text = _span_text(cc, case_id, nc[0]["right"])
    # The anchor side has an extra token before "buoy.", so the verified span ends earlier.
    assert text.startswith("pilot boat") and text.endswith("outer channel")
    assert nc[0]["first_observed"]["state"] == "single"
    assert nc[0]["first_observed"]["refs"] == [nc[0]["left"]["ref"]]


def test_undated_occurrences_stay_undated_and_equal_times_tie(cc: TestClient) -> None:
    t = "2026-03-01T10:05:00+00:00"
    other = "tide table for the north quay posted at the harbour office"
    case_id = _csv_case(
        cc, [[("a", t, DISPATCH), ("b", t, DISPATCH)], [("c", "", DISPATCH), ("d", t, other)]]
    )
    body = _reuse(cc, case_id)
    groups = body["result"]["payload"]["groups"]
    assert len(groups) == 1
    g = groups[0]
    assert (g["match_class"], g["extent"], g["n_occurrences"], g["n_sources"]) == (
        "exact",
        "whole_message",
        3,
        2,
    )
    fo = g["first_observed"]
    assert fo["state"] == "tied" and len(fo["refs"]) == 2
    assert (fo["n_explicit"], fo["n_undated"]) == (2, 1)
    undated_pairs = [p for p in _pairs(body) if _ids(p)[1] == ("E2", 0)]
    assert len(undated_pairs) == 2
    for p in undated_pairs:
        assert p["right"]["timestamp"]["status"] == "unknown"
        assert p["first_observed"]["state"] == "single"
        assert p["first_observed"]["n_undated"] == 1


# -- filters, anchor and templates --------------------------------------------------------------


def test_filters_and_anchor(cc: TestClient) -> None:
    case_id = _csv_case(
        cc,
        [
            [
                ("a", "2026-03-01T10:00:00+00:00", DISPATCH),
                ("b", "2026-03-01T10:01:00+00:00", DISPATCH),
                ("c", "2026-03-01T10:02:00+00:00", DISPATCH.replace("dawn", "dusk")),
                ("d", "2026-03-01T10:03:00+00:00", "Pilot boat leaves at dawn."),
            ]
        ],
    )
    all_pairs = _pairs(_reuse(cc, case_id))
    assert sorted(p["match_class"] for p in all_pairs) == ["exact", "near_copy", "near_copy"]
    only_near = _reuse(cc, case_id, match_class="near_copy")
    assert {p["match_class"] for p in _pairs(only_near)} == {"near_copy"}
    assert only_near["result"]["payload"]["groups"] == []
    anchored = _reuse(cc, case_id, anchor_file_id="E1", anchor_row_index=2)
    assert {_ids(p)[1] for p in _pairs(anchored)} == {("E1", 2)}
    assert anchored["result"]["payload"]["filters"]["anchor"]["row_index"] == 2
    assert anchored["result"]["status"] == "ready"
    # Anchored pairs are the full search's pairs that involve the anchor, unchanged.
    assert _pairs(anchored) == [p for p in all_pairs if ("E1", 2) in _ids(p)]
    # An anchor under the token floor is not searched: inconclusive, not "no matches".
    short = _reuse(cc, case_id, anchor_file_id="E1", anchor_row_index=3)["result"]
    assert (short["status"], short["reasons"]) == ("insufficient", ["anchor_below_index_floor"])
    assert short["payload"]["pairs"] == []
    r = cc.get(f"/v1/cases/{case_id}/reuse", params={"anchor_file_id": "E1"})
    assert (r.status_code, r.json()["code"]) == (400, "invalid_anchor")
    r = cc.get(f"/v1/cases/{case_id}/reuse", params={"anchor_file_id": "E1", "anchor_row_index": 9})
    assert (r.status_code, r.json()["code"]) == (422, "anchor_not_in_scope")


def test_recurring_disclaimer_is_a_capped_template_with_its_own_filter(cc: TestClient) -> None:
    disclaimer = "this message and any attachment is confidential and intended for the addressee"
    rows = [
        ("a", "2026-03-01T10:00:00+00:00", f"note {i} about shift {i * 7} {disclaimer}")
        for i in range(120)
    ]
    case_id = _csv_case(cc, [rows])
    body = _reuse(cc, case_id)
    result = body["result"]
    assert result["status"] == "partial"
    assert "high_frequency_postings_skipped" in result["reasons"]
    work = result["payload"]["work"]
    assert work["partial_recall"] and work["n_postings_skipped"] > 0
    templ = _reuse(cc, case_id, templates="only")["result"]["payload"]["groups"]
    hf = [g for g in templ if g["template_basis"] == "high_frequency_shingles"]
    assert len(hf) == 1 and hf[0]["n_occurrences"] == 120 and not hf[0]["pairs_enumerated"]
    assert all(g["template"] for g in templ)
    excluded = _reuse(cc, case_id, templates="exclude")["result"]["payload"]
    assert all(not g["template"] for g in excluded["groups"])
    assert all(not p["template"] for p in excluded["pairs"])


# -- scope, snapshot and isolation --------------------------------------------------------------


def test_scope_errors_and_snapshot_binding(cc: TestClient) -> None:
    case_id = _csv_case(cc, [[("a", "2026-03-01T10:00:00+00:00", DISPATCH)]])
    body = _reuse(cc, case_id)
    assert body["result"]["status"] == "insufficient"
    assert "fewer_than_two_indexed_messages" in body["result"]["reasons"]
    snap = body["snapshot"]["snapshot_id"]
    assert _reuse(cc, case_id, snapshot_id=snap)["snapshot"]["snapshot_id"] == snap
    r = cc.get(f"/v1/cases/{case_id}/reuse", params={"file_id": "E9"})
    assert (r.status_code, r.json()["code"]) == (422, "unknown_file")
    r = cc.get(f"/v1/cases/{case_id}/reuse", params={"start": "2026-03-01T10:00:00"})
    assert (r.status_code, r.json()["code"]) == (400, "invalid_scope")
    rows = [("b", "", DISPATCH), ("c", "2026-03-02T10:00:00+00:00", "a short dated note")]
    files = {"file": ("x.csv", _csv(rows), "text/csv")}
    data = {"file_id": "E2", "mapping": json.dumps(MAPPING), "mapping_source": "examiner"}
    assert cc.post(f"/v1/cases/{case_id}/files", files=files, data=data).status_code == 201
    r = cc.get(f"/v1/cases/{case_id}/reuse", params={"snapshot_id": snap})
    assert (r.status_code, r.json()["code"]) == (409, "snapshot_changed")
    fresh = _reuse(cc, case_id)
    assert fresh["result"]["status"] == "ready" and len(_pairs(fresh)) == 1
    # Scope: the undated E2 row is left out by undated=exclude.
    assert _pairs(_reuse(cc, case_id, undated="exclude")) == []
    assert cc.delete(f"/v1/cases/{case_id}").status_code == 204
    r = cc.get(f"/v1/cases/{case_id}/reuse")
    assert (r.status_code, r.json()["code"]) == (404, "not_found")


def test_reuse_reads_without_writing_and_keeps_cases_apart(cc: TestClient, store_dir: Path) -> None:
    harbour = _case(cc, HARBOUR)
    other = _case(cc, EXP["cases"]["other_port"])

    def snapshot_store() -> dict[str, bytes]:
        return {str(p): p.read_bytes() for p in sorted(store_dir.rglob("*")) if p.is_file()}

    before = snapshot_store()
    history_before = cc.get(f"/v1/cases/{harbour}/history").json()
    body = _reuse(cc, harbour)
    assert snapshot_store() == before  # nothing stored, cached on disk or rewritten
    assert cc.get(f"/v1/cases/{harbour}/history").json() == history_before
    refs = [p[k]["ref"] for p in _pairs(body) for k in ("left", "right")]
    assert refs and all(r["case_id"] == harbour for r in refs)
    other_body = _reuse(cc, other)
    assert all(
        p[k]["ref"]["case_id"] == other for p in _pairs(other_body) for k in ("left", "right")
    )


def test_a_changed_source_is_reported_not_matched(cc: TestClient, store_dir: Path) -> None:
    case_id = _csv_case(
        cc,
        [
            [("a", "2026-03-01T10:00:00+00:00", DISPATCH)],
            [("b", "2026-03-01T11:00:00+00:00", DISPATCH)],
        ],
    )
    path = store_dir / case_id / "files" / "E2.bin"
    path.write_bytes(path.read_bytes().replace(b"Marlow", b"Morlaw"))
    body = _reuse(cc, case_id)
    assert body["result"]["status"] == "insufficient"
    assert "source_unavailable" in body["result"]["reasons"]
    assert {s["file_id"]: (s["status"], s["reason"]) for s in body["sources"]} == {
        "E1": ("available", None),
        "E2": ("unavailable", "source_changed"),
    }
    assert _pairs(body) == []
