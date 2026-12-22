"""The shared citation resolver and originals-first gate (foundation "Citations and release
gate"; synthetic Harbour demo plus the mixed exhibits only).

Covered: supported citations resolve to their exact position and opening view; stale,
fabricated, cross-case, deleted and revoked refs are unavailable with their reason; the gate
counts only audited views of the original after the start (a preview is not the original);
supported citations replay offline from an RP09 package, and the rest say why not.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from ryuzaki_api import exhibit_verify

from .test_exhibit_package import (
    OCR_BYTES,
    _create,
    _files,
    _row,
    _snapshot,
    app,
    audit_path,
    case_id,
    cc,
    store_dir,
)

__all__ = ["app", "audit_path", "case_id", "cc", "store_dir"]  # fixtures re-used


def _resolve(c: TestClient, case_id: str, refs: list[Any], since: int | None = None) -> Any:
    body: dict[str, Any] = {"citations": refs}
    if since is not None:
        body["opened_since_seq"] = since
    r = c.post(f"/v1/cases/{case_id}/citations/resolve", json=body)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    return r.json()


def _seq(c: TestClient, case_id: str) -> int:
    events = c.get(f"/v1/cases/{case_id}/history").json()["events"]
    return int(events[-1]["seq"])


def _refs(c: TestClient, case_id: str) -> dict[str, dict[str, Any]]:
    return {f: _row(c, case_id, f)["ref"] for f in ("E1", "E7", "E8", "E9")}


def test_supported_citations_resolve_to_their_position_and_view(
    cc: TestClient, case_id: str
) -> None:
    refs = _refs(cc, case_id)
    g = _resolve(cc, case_id, [refs["E1"], refs["E8"], refs["E7"]])
    assert [c["status"] for c in g["citations"]] == ["available"] * 3
    assert [c["opens_with"] for c in g["citations"]] == [
        "evidence_message",
        "artifact_record",
        "artifact_image",
    ]
    assert [c["artifact_kind"] for c in g["citations"]] == ["message", "record", "image"]
    for c, ref in zip(g["citations"], [refs["E1"], refs["E8"], refs["E7"]], strict=True):
        assert (
            c["ref"]["locator"] == ref["locator"] and c["ref"]["file_sha256"] == ref["file_sha256"]
        )
        assert c["opened"] is None
    assert (g["satisfied"], g["n_cited"], g["n_available"]) == (False, 3, 3)
    # A whole unsupported file resolves but has no audited view: the gate can never pass.
    w = _resolve(cc, case_id, [refs["E9"]], since=_seq(cc, case_id))
    assert w["citations"][0]["status"] == "available"
    assert w["citations"][0]["opens_with"] is None and w["blocked_by"] == "not_openable"


def test_stale_fabricated_cross_case_and_deleted_refs_are_unavailable(
    cc: TestClient, case_id: str
) -> None:
    refs = _refs(cc, case_id)
    e1 = refs["E1"]
    stale = {**e1, "parse_revision": "f" * 32}
    fabricated_row = {**e1, "locator": {"kind": "message", "row_index": 999_999}}
    malformed = {"case_id": case_id, "file_id": "E1", "locator": {"kind": "message"}}
    other_case = {**e1, "case_id": "0" * 32}
    gone = {**e1, "file_id": "E99"}
    g = _resolve(cc, case_id, [stale, fabricated_row, malformed, other_case, gone, e1])
    got = [(c["status"], c["reason"]) for c in g["citations"]]
    assert got == [
        ("unavailable", "revision_incompatible"),
        ("unavailable", "locator_out_of_range"),
        ("unavailable", "ref_malformed"),
        ("unavailable", "ref_other_case"),
        ("unavailable", "source_deleted"),
        ("available", None),
    ]
    assert all(c["detail"] for c in g["citations"][:5])
    assert g["citations"][2]["artifact_id"] is None and g["citations"][2]["ref"] is None
    assert (g["satisfied"], g["blocked_by"], g["n_available"]) == (
        False,
        "citation_unavailable",
        1,
    )
    # Nothing is recorded by resolving.
    events = cc.get(f"/v1/cases/{case_id}/history").json()["events"]
    assert not any("citation" in e["event"] for e in events)


def test_derivative_citations_follow_the_store_and_revocation(cc: TestClient, case_id: str) -> None:
    e7 = _row(cc, case_id, "E7")["ref"]
    r = cc.post(
        f"/v1/cases/{case_id}/artifacts/derivatives",
        files={"file": ("sidecar.json", OCR_BYTES, "application/json")},
        data={"ref": json.dumps(e7)},
    )
    assert r.status_code == 201, r.text
    rec = r.json()
    ocr = {
        **e7,
        "derivative": {
            "derivative_id": rec["derivative_id"],
            "kind": "text_ocr",
            "derivative_sha256": rec["derivative_sha256"],
        },
    }
    changed = {**ocr, "derivative": {**ocr["derivative"], "derivative_sha256": "0" * 64}}
    unknown = {**ocr, "derivative": {**ocr["derivative"], "derivative_id": "1" * 32}}

    def reasons() -> list[str | None]:
        return [c["reason"] for c in _resolve(cc, case_id, [ocr, changed, unknown])["citations"]]

    assert reasons() == ["derivative_not_approved", "derivative_changed", "derivative_not_found"]
    did = rec["derivative_id"]
    assert cc.post(f"/v1/cases/{case_id}/artifacts/derivatives/{did}/approve").status_code == 200
    assert reasons()[0] is None
    # The original is what is opened, not the derivative.
    assert _resolve(cc, case_id, [ocr])["citations"][0]["opens_with"] == "artifact_image"
    assert cc.post(f"/v1/cases/{case_id}/artifacts/derivatives/{did}/revoke").status_code == 200
    assert reasons()[0] == "derivative_revoked"


def test_the_gate_counts_only_views_of_the_original_after_the_start(
    cc: TestClient, case_id: str
) -> None:
    refs = _refs(cc, case_id)
    cited = [refs["E1"], refs["E7"]]
    # A view before the start does not count.
    assert (
        cc.post(f"/v1/cases/{case_id}/artifacts/view", json={"ref": refs["E1"]}).status_code == 200
    )
    start = _seq(cc, case_id)
    g = _resolve(cc, case_id, cited, since=start)
    assert (g["n_opened"], g["blocked_by"]) == (0, "originals_not_opened")
    # The image's preview is a derivative, not the original: it does not open E7.
    p = cc.post(f"/v1/cases/{case_id}/artifacts/previews", json={"refs": [refs["E7"]]})
    assert p.status_code == 200, p.text
    prev = p.json()["previews"][0]["derivative"]
    assert prev is not None
    pv = cc.post(
        f"/v1/cases/{case_id}/artifacts/preview",
        json={"ref": {**refs["E7"], "derivative": prev}},
    )
    assert pv.status_code == 200, pv.text
    assert _resolve(cc, case_id, cited, since=start)["n_opened"] == 0
    # The preview itself resolves as a citation (a kept derivative).
    pref = {**refs["E7"], "derivative": prev}
    assert _resolve(cc, case_id, [pref])["citations"][0]["status"] == "available"
    assert (
        cc.post(f"/v1/cases/{case_id}/artifacts/view", json={"ref": refs["E1"]}).status_code == 200
    )
    assert (
        cc.post(f"/v1/cases/{case_id}/artifacts/content", json={"ref": refs["E7"]}).status_code
        == 200
    )
    g = _resolve(cc, case_id, cited, since=start)
    assert [c["opened"] for c in g["citations"]] == [True, True]
    assert (g["satisfied"], g["blocked_by"], g["n_opened"]) == (True, None, 2)


def test_supported_citations_replay_offline_from_an_exhibit_package(
    cc: TestClient, case_id: str, tmp_path: Path
) -> None:
    refs = _refs(cc, case_id)
    e7, e8 = _row(cc, case_id, "E7"), _row(cc, case_id, "E8")
    out = _create(
        cc,
        case_id,
        snapshot_id=_snapshot(cc, case_id),
        items=[e7["ref"], e8["ref"]],
        include_originals=[e7["artifact_id"]],
    )
    pkg = tmp_path / out["file_name"]
    pkg.write_bytes(__import__("base64").b64decode(out["package_base64"]))
    cited = [
        e7["ref"],
        e8["ref"],
        refs["E1"],
        {**e7["ref"], "parse_revision": "f" * 32},
        {"file_id": "E7"},
    ]
    path = tmp_path / "citations.json"
    path.write_text(json.dumps(cited), encoding="utf-8")
    result = exhibit_verify.verify(pkg, out["manifest_sha256"], cited)
    rows = result["citations"]
    assert [(r["status"], r.get("reason")) for r in rows] == [
        ("replayed", None),
        ("unavailable", "original_not_included"),
        ("unavailable", "not_in_package"),
        ("unavailable", "not_in_package"),
        ("unavailable", "ref_malformed"),
    ]
    r0 = rows[0]
    assert r0["locator"] == e7["ref"]["locator"] and r0["file_sha256"] == e7["ref"]["file_sha256"]
    assert r0["original_path"] in _files(out)
    check = next(c for c in result["checks"] if c["name"] == "citations")
    assert not check["ok"] and check["detail"] == "1 of 5 replayed"
    # The CLI: one fully replayable list passes; the mixed list exits 1.
    path.write_text(json.dumps([e7["ref"]]), encoding="utf-8")
    assert exhibit_verify.main([str(pkg), "--citations", str(path)]) == 0
    path.write_text(json.dumps(cited), encoding="utf-8")
    assert exhibit_verify.main([str(pkg), "--citations", str(path)]) == 1
