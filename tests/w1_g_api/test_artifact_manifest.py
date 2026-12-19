"""RP01: the mixed-source case manifest, typed artifact refs and the one resolve function.

The case is the Harbour Dispatch demo (E1-E6, `harbour_demo`) plus the mixed exhibits (E7 PNG,
E8 door-controller log, E9 unsupported, E10 Discord chat: `harbour_mixed`), seeded through the
API by `scripts/seed_demo_case.py --mixed`. Every expected value comes from the fixtures
(`expected.json` or the files themselves, never from the API). Synthetic only.
"""

from __future__ import annotations

import importlib.util
import json
import logging
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.evidence_events import case_snapshot
from ryuzaki_api.settings import Settings
from ryuzaki_core.schemas.artifacts import ArtifactRef

from .conftest import FakeClock

ROOT = Path(__file__).resolve().parents[2]
MIXED = ROOT / "tests" / "fixtures" / "synthetic_only" / "harbour_mixed"
MX: dict[str, Any] = json.loads((MIXED / "expected.json").read_text(encoding="utf-8"))
E7, E8, E9 = (MX["exhibits"][k] for k in ("E7", "E8", "E9"))
W, H = E7["image"]["width"], E7["image"]["height"]
REGION_INSIDE = [[100, 60], [W - 100, 60], [W - 100, H - 40], [100, H - 40]]
REGION_OUTSIDE = [[100, 60], [W + 1, 60], [W + 1, H - 40]]
N_RECORDS: int = E8["n_records"]


def _records() -> list[dict[str, Any]]:
    """E8's records as the fixture writes them: ordinal, the line each starts on (counted in
    the file), native id and native time as written ("" when the cell is empty)."""
    lines = (MIXED / E8["filename"]).read_text(encoding="utf-8").splitlines()
    starts = [n for n, ln in enumerate(lines, start=1) if ln and n > 1]
    return [
        {
            "record_index": i,
            "source_line": starts[i],
            "native_record_id": t["native_record_id"],
            "native_time": t["raw"] or "",
        }
        for i, t in enumerate(E8["timestamps"])
    ]


RECORDS = _records()

# The Phase 01 values of the message-only demo case before RP01 (origin/main 78c7148), with the
# case id fixed to 32 zeros: RP01 must leave every one unchanged. Re-pinned for the deliberate
# INGEST_REVISION/PROJECTION_REVISION 2 bump (docs/notes/native-account-keys.md).
PINNED_SNAPSHOT_ID = "90ed184ac3b1df9a91821998433669fc"
PINNED_REVISIONS = {
    "E1": ("discord", "69431a20fe34840c6f1d9bbd26b7223c"),
    "E2": ("telegram", "48c0a15284487d82a59700bb3ef258e9"),
    "E3": ("email", "3245d834001d168032ce66e660621a80"),
    "E4": ("whatsapp", "03381ec3986c7699a6fe836f45543eaf"),
    "E5": ("mapped", "0f08843a193872ec36f4829b83bdcac3"),
    "E6": ("discord", "69431a20fe34840c6f1d9bbd26b7223c"),
}


def _script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SEED = _script("seed_demo_case")


def _cells() -> list[str]:
    """Every door, event label and native value of E8, read from the fixture: none may reach a
    log, the audit trail or a manifest."""
    lines = (MIXED / E8["filename"]).read_text(encoding="utf-8").splitlines()[1:]
    return sorted({c for ln in lines if ln for c in ln.split(",")[2:]})


@pytest.fixture
def store_dir(tmp_path: Path) -> Path:
    return tmp_path / "store"


@pytest.fixture
def audit_path(tmp_path: Path) -> Path:
    return tmp_path / "audit.jsonl"


@pytest.fixture
def app(
    make_client: Callable[..., TestClient], store_dir: Path, audit_path: Path, clock: FakeClock
) -> Callable[[], TestClient]:
    """A fresh app over the same case directory and audit file (a reopen)."""

    def factory() -> TestClient:
        return make_client(
            settings=Settings(cases_dir=store_dir), audit=AuditLog(clock, audit_path)
        )

    return factory


@pytest.fixture
def cc(app: Callable[[], TestClient]) -> TestClient:
    return app()


@pytest.fixture
def case_id(cc: TestClient) -> str:
    cid: str = SEED.seed_case(cc)
    SEED.seed_mixed(cc, cid)
    return cid


def _manifest(c: TestClient, case_id: str) -> dict[str, Any]:
    r = c.get(f"/v1/cases/{case_id}/manifest")
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body: dict[str, Any] = r.json()
    return body


def _exhibit(m: dict[str, Any], file_id: str) -> dict[str, Any]:
    x: dict[str, Any] = next(e for e in m["exhibits"] if e["source"]["file_id"] == file_id)
    return x


def _ref(m: dict[str, Any], file_id: str, locator: dict[str, Any]) -> dict[str, Any]:
    src = _exhibit(m, file_id)["source"]
    return {
        "case_id": m["case_id"],
        "file_id": file_id,
        "file_sha256": src["file_sha256"],
        "parse_revision": src["parse_revision"],
        "locator": locator,
    }


def _resolve(c: TestClient, case_id: str, ref: dict[str, Any]) -> Any:
    return c.post(f"/v1/cases/{case_id}/artifacts/resolve", json={"ref": ref})


def _code(r: Any) -> tuple[int, str]:
    return r.status_code, r.json()["code"]


def _region(points: list[list[int]]) -> dict[str, Any]:
    return {"kind": "image", "region": {"points": [{"x": x, "y": y} for x, y in points]}}


def _add(c: TestClient, case_id: str, file_id: str, raw: bytes, **data: str) -> Any:
    files = {"file": (f"{file_id}.bin", raw, "application/octet-stream")}
    return c.post(f"/v1/cases/{case_id}/exhibits", files=files, data={"file_id": file_id, **data})


# -- the manifest -----------------------------------------------------------------------------


def test_manifest_lists_every_exhibit_in_one_snapshot(cc: TestClient, case_id: str) -> None:
    m = _manifest(cc, case_id)
    assert m["schema_version"] == "manifest-v1"
    ids = [x["source"]["file_id"] for x in m["exhibits"]]
    assert ids == [f"E{i}" for i in range(1, 11)]
    assert [x["source"] for x in m["exhibits"]] == m["snapshot"]["sources"]
    kinds = {x["source"]["file_id"]: x["artifact_kind"] for x in m["exhibits"]}
    messages = {f"E{i}": "message" for i in (1, 2, 3, 4, 5, 6, 10)}
    assert kinds == messages | {"E7": "image", "E8": "record", "E9": "unsupported"}
    states = {x["source"]["file_id"]: x["state"] for x in m["exhibits"]}
    assert states == {f"E{i}": "readable" for i in range(1, 11)} | {"E9": "unsupported"}
    assert all(x["native_namespace"] == f"exhibit:{x['source']['file_id']}" for x in m["exhibits"])

    e7 = _exhibit(m, "E7")
    assert (e7["source"]["file_sha256"], e7["n_bytes"]) == (E7["sha256"], E7["size"])
    assert e7["source"]["importer"] == E7["reader"] == "image_png"
    assert e7["dimensions"] == {"width": W, "height": H}
    assert e7["n_artifacts"] == 1 and e7["media_type"] == "image/png"
    assert e7["capabilities"]["locator_kinds"] == ["whole", "image"]

    e8 = _exhibit(m, "E8")
    assert e8["source"]["file_sha256"] == E8["sha256"]
    assert e8["n_artifacts"] == N_RECORDS and e8["capabilities"]["reader"] == "device_log_csv"
    assert e8["source"]["mapping_sha256"] is not None  # the declaration's digest
    fields = {f["name"]: f["status"] for f in e8["capabilities"]["fields"]}
    assert fields["time"] == "provided" and fields["native_id"] == "provided"
    assert fields["text"] == "unsupported_by_reader"

    e1 = _exhibit(m, "E1")
    assert e1["capabilities"]["locator_kinds"] == ["whole", "message"]
    assert e1["capabilities"]["fields"][0] == {"name": "time", "status": "provided"}


def test_unsupported_file_keeps_its_hash_and_only_the_whole_resolves(
    cc: TestClient, case_id: str
) -> None:
    m = _manifest(cc, case_id)
    e9 = _exhibit(m, "E9")
    assert (e9["source"]["file_sha256"], e9["n_bytes"]) == (E9["sha256"], E9["size"])
    assert (e9["state"], e9["n_artifacts"], e9["source"]["importer"]) == (
        "unsupported",
        None,
        "unsupported",
    )
    assert e9["capabilities"]["locator_kinds"] == ["whole"]
    ok = _resolve(cc, case_id, _ref(m, "E9", {"kind": "whole"}))
    assert ok.status_code == 200 and ok.json()["exhibit"]["state"] == "unsupported"
    assert _code(_resolve(cc, case_id, _ref(m, "E9", {"kind": "image"}))) == (
        422,
        "locator_unsupported",
    )
    # The kept bytes are exactly the original.
    raw = cc.get(f"/v1/cases/{case_id}/files/E1/content")
    assert raw.status_code == 200


def test_reopening_gives_identical_refs_and_manifest(
    app: Callable[[], TestClient], cc: TestClient, case_id: str
) -> None:
    first = _manifest(cc, case_id)
    events = cc.get(f"/v1/cases/{case_id}/evidence/events", params={"limit": 5}).json()["events"]
    refs = [
        _ref(first, "E7", _region(REGION_INSIDE)),
        _ref(first, "E8", {"kind": "record", "record_index": 3}),
        _ref(first, "E9", {"kind": "whole"}),
        ArtifactRef.from_message_ref(_msg(events[0]["ref"])).model_dump(mode="json"),
    ]
    ids = [_resolve(cc, case_id, r).json()["artifact_id"] for r in refs]

    reopened = app()
    assert _manifest(reopened, case_id) == first
    again = [_resolve(reopened, case_id, r) for r in refs]
    assert [r.status_code for r in again] == [200] * 4
    assert [r.json()["artifact_id"] for r in again] == ids
    assert ids == [ArtifactRef.model_validate(r).artifact_id() for r in refs]
    assert len(set(ids)) == 4


def _msg(raw: dict[str, Any]) -> Any:
    from ryuzaki_core.schemas import MessageRef

    return MessageRef.model_validate(raw)


# -- the resolve order ------------------------------------------------------------------------


def test_resolve_checks_in_order(cc: TestClient, case_id: str) -> None:
    m = _manifest(cc, case_id)
    rec = _ref(m, "E8", {"kind": "record", "record_index": 0})
    # 1. another case (checked before anything else, even a missing exhibit)
    other = {**rec, "case_id": "f" * 32, "file_id": "E99"}
    assert _code(_resolve(cc, case_id, other)) == (422, "ref_other_case")
    # 2. no such exhibit
    assert _code(_resolve(cc, case_id, {**rec, "file_id": "E99"})) == (409, "source_deleted")
    # 3. another revision
    stale = {**rec, "parse_revision": "0" * 32}
    assert _code(_resolve(cc, case_id, stale)) == (409, "revision_incompatible")
    # 5. a locator kind the reader has no notion of
    assert _code(_resolve(cc, case_id, _ref(m, "E7", {"kind": "page", "page_index": 0}))) == (
        422,
        "locator_unsupported",
    )
    assert _code(_resolve(cc, case_id, _ref(m, "E1", {"kind": "record", "record_index": 0}))) == (
        422,
        "locator_unsupported",
    )
    # 6. out of range
    n = N_RECORDS
    for bad in (
        _ref(m, "E8", {"kind": "record", "record_index": n}),
        _ref(m, "E8", {"kind": "record", "record_index": 0, "source_line": 3}),
        _ref(m, "E1", {"kind": "message", "row_index": 9_999_999}),
        _ref(m, "E7", _region(REGION_OUTSIDE)),
    ):
        assert _code(_resolve(cc, case_id, bad)) == (404, "ref_not_found"), bad["locator"]
    deriv = {
        **_ref(m, "E7", {"kind": "image"}),
        "derivative": {
            "derivative_id": "1" * 32,
            "kind": "text_ocr",
            "derivative_sha256": "2" * 64,
        },
    }
    assert _code(_resolve(cc, case_id, deriv)) == (404, "ref_not_found")
    # In range: the whole image, a region inside it, every record as the fixture lists it.
    assert _resolve(cc, case_id, _ref(m, "E7", {"kind": "image"})).status_code == 200
    assert _resolve(cc, case_id, _ref(m, "E7", _region(REGION_INSIDE))).status_code == 200
    edge = [[0, 0], [W, 0], [W, H]]
    assert _resolve(cc, case_id, _ref(m, "E7", _region(edge))).status_code == 200
    for r in RECORDS:
        loc = {"kind": "record", **{k: r[k] for k in ("record_index", "native_record_id")}}
        loc |= {"source_line": r["source_line"], "native_time": r["native_time"]}
        assert _resolve(cc, case_id, _ref(m, "E8", loc)).status_code == 200


def test_malformed_refs_are_refused_by_the_contract(cc: TestClient, case_id: str) -> None:
    m = _manifest(cc, case_id)
    two_points = _region([[0, 0], [1, 1]])
    for locator in (two_points, {"kind": "frame"}, {"kind": "record", "record_index": -1}):
        r = _resolve(cc, case_id, _ref(m, "E7", locator))
        assert r.status_code == 400, locator
    r = _resolve(cc, case_id, {**_ref(m, "E7", {"kind": "image"}), "file_id": "../E7"})
    assert r.status_code == 400


def test_unreadable_bytes_give_source_unavailable(
    cc: TestClient, case_id: str, store_dir: Path
) -> None:
    m = _manifest(cc, case_id)
    (store_dir / case_id / "files" / "E7.bin").write_bytes(b"\x89PNG tampered")
    assert _exhibit(_manifest(cc, case_id), "E7")["state"] == "source_changed"
    r = _resolve(cc, case_id, _ref(m, "E7", {"kind": "image"}))
    assert _code(r) == (409, "source_unavailable")
    (store_dir / case_id / "files" / "E8.bin").unlink()
    after = _manifest(cc, case_id)
    assert _exhibit(after, "E8")["state"] == "source_missing"
    assert _exhibit(after, "E8")["n_artifacts"] is None
    assert _code(_resolve(cc, case_id, _ref(m, "E8", {"kind": "whole"}))) == (
        409,
        "source_unavailable",
    )


def test_changed_bytes_or_declaration_invalidate_old_refs(cc: TestClient, case_id: str) -> None:
    m = _manifest(cc, case_id)
    old_image = _ref(m, "E7", {"kind": "image"})
    old_record = _ref(m, "E8", {"kind": "record", "record_index": 0})

    # E7 re-added with other bytes: a new revision; the old ref no longer resolves.
    assert cc.delete(f"/v1/cases/{case_id}/files/E7").status_code == 204
    assert _code(_resolve(cc, case_id, old_image)) == (409, "source_deleted")
    png = (MIXED / E7["filename"]).read_bytes()
    assert _add(cc, case_id, "E7", png + b"\x00").status_code == 201
    assert _code(_resolve(cc, case_id, old_image)) == (409, "revision_incompatible")

    # E8 re-added from the same bytes with another declaration: same hash, new revision.
    decl = {**E8["declaration"], "resolution_s": 2.0}
    assert cc.delete(f"/v1/cases/{case_id}/files/E8").status_code == 204
    raw = (MIXED / E8["filename"]).read_bytes()
    r = _add(cc, case_id, "E8", raw, reader="device_log_csv", declaration=json.dumps(decl))
    assert r.status_code == 201, r.text
    assert r.json()["source"]["file_sha256"] == old_record["file_sha256"]
    assert r.json()["source"]["parse_revision"] != old_record["parse_revision"]
    assert _code(_resolve(cc, case_id, old_record)) == (409, "revision_incompatible")
    # Its own new ref resolves.
    new = {**old_record, "parse_revision": r.json()["source"]["parse_revision"]}
    assert _resolve(cc, case_id, new).status_code == 200


def test_a_ref_from_another_case_fails_even_with_the_same_labels(
    cc: TestClient, case_id: str
) -> None:
    other: str = SEED.seed_case(cc, "Other case (synthetic)")
    SEED.seed_mixed(cc, other)
    mine, theirs = _manifest(cc, case_id), _manifest(cc, other)
    # Same labels and same bytes in both cases.
    assert _exhibit(mine, "E7")["source"] == _exhibit(theirs, "E7")["source"]
    for fid, loc in (("E7", {"kind": "image"}), ("E8", {"kind": "record", "record_index": 1})):
        foreign = _ref(theirs, fid, loc)
        assert _resolve(cc, other, foreign).status_code == 200
        assert _code(_resolve(cc, case_id, foreign)) == (422, "ref_other_case")
    unknown_case = _resolve(cc, "e" * 32, _ref(mine, "E7", {"kind": "image"}))
    assert unknown_case.status_code == 404


# -- message modules and the one snapshot ------------------------------------------------------


def test_message_only_snapshot_and_refs_are_unchanged(cc: TestClient, store_dir: Path) -> None:
    cid: str = SEED.seed_case(cc)
    case = json.loads((store_dir / cid / "case.json").read_text(encoding="utf-8"))
    pinned = case_snapshot({**case, "case_id": "0" * 32})
    assert pinned.snapshot_id == PINNED_SNAPSHOT_ID
    assert {s.file_id: (s.importer, s.parse_revision) for s in pinned.sources} == PINNED_REVISIONS
    # The manifest's snapshot is the events route's snapshot.
    events = cc.get(f"/v1/cases/{cid}/evidence/events", params={"limit": 1}).json()
    assert _manifest(cc, cid)["snapshot"] == events["snapshot"]
    ref = events["events"][0]["ref"]
    assert ref["parse_revision"] == PINNED_REVISIONS[ref["file_id"]][1]
    back = ArtifactRef.from_message_ref(_msg(ref)).as_message_ref()
    assert back is not None and back.model_dump(mode="json") == ref


def test_message_modules_ignore_non_message_exhibits(cc: TestClient, case_id: str) -> None:
    before = cc.get(f"/v1/cases/{case_id}/evidence/events", params={"limit": 200}).json()
    assert before["coverage"]["status"] == "ready"
    assert [s["file_id"] for s in before["sources"]] == [f"E{i}" for i in (1, 2, 3, 4, 5, 6, 10)]
    assert all(s["status"] == "available" for s in before["sources"])
    assert [s["file_id"] for s in before["snapshot"]["sources"]] == [f"E{i}" for i in range(1, 11)]
    assert not any(e["ref"]["file_id"] in ("E7", "E8", "E9") for e in before["events"])
    t = cc.get(f"/v1/cases/{case_id}/timeline", params={"granularity": "day"})
    assert t.status_code == 200, t.text
    assert t.json()["result"]["status"] != "partial"
    # A scope that names a non-message exhibit is valid and contributes nothing.
    only = cc.get(f"/v1/cases/{case_id}/evidence/events", params={"file_id": "E7"})
    assert only.status_code == 200 and only.json()["n_events_in_scope"] == 0
    both = cc.get(f"/v1/cases/{case_id}/evidence/events", params={"file_id": ["E1", "E8"]})
    assert both.status_code == 200 and both.json()["coverage"]["status"] == "ready"


def test_adding_an_exhibit_makes_a_pinned_read_stale(app: Callable[[], TestClient]) -> None:
    cc = app()
    cid: str = SEED.seed_case(cc)
    snap = _manifest(cc, cid)["snapshot"]["snapshot_id"]
    q = {"limit": 5, "snapshot_id": snap}
    assert cc.get(f"/v1/cases/{cid}/evidence/events", params=q).status_code == 200
    png = (MIXED / E7["filename"]).read_bytes()
    assert _add(cc, cid, "E7", png).status_code == 201
    r = cc.get(f"/v1/cases/{cid}/evidence/events", params=q)
    assert _code(r) == (409, "snapshot_changed")


# -- adding exhibits --------------------------------------------------------------------------


def test_exhibit_add_checks_and_labels(cc: TestClient, case_id: str) -> None:
    png = (MIXED / E7["filename"]).read_bytes()
    door = (MIXED / E8["filename"]).read_bytes()
    assert _code(_add(cc, case_id, "E7", png)) == (409, "conflict")
    # A message file can't take a non-message exhibit's label either.
    chat = b'{"messages": []}'
    r = cc.post(
        f"/v1/cases/{case_id}/files",
        files={"file": ("x.json", chat, "application/json")},
        data={"file_id": "E8"},
    )
    assert _code(r) == (409, "conflict")
    assert _code(_add(cc, case_id, "E11", door, reader="device_log_csv")) == (
        422,
        "declaration_required",
    )
    bad = json.dumps({**E8["declaration"], "time_column": "nope"})
    r = _add(cc, case_id, "E11", door, reader="device_log_csv", declaration=bad)
    assert _code(r) == (422, "declaration_mismatch")
    assert _code(_add(cc, case_id, "E11", door, reader="device_log_csv", declaration="{")) == (
        400,
        "invalid_declaration",
    )
    assert _code(_add(cc, case_id, "E11", b"not a png", reader="image_png")) == (
        422,
        "unusable_content",
    )
    assert _code(_add(cc, case_id, "E11", png, declaration=json.dumps(E8["declaration"]))) == (
        422,
        "declaration_not_applicable",
    )
    assert _code(_add(cc, case_id, "E11", b"x" * (2 * 1024 * 1024 + 1))) == (
        413,
        "payload_too_large",
    )
    # No label: the next free one after every exhibit, message or not.
    files = {"file": ("x.bin", b"synthetic", "application/octet-stream")}
    r = cc.post(f"/v1/cases/{case_id}/exhibits", files=files)
    assert r.status_code == 201 and r.json()["source"]["file_id"] == "E11"
    assert r.json()["state"] == "unsupported"


def test_history_records_reader_and_kind_without_names(
    cc: TestClient, case_id: str, audit_path: Path
) -> None:
    h = cc.get(f"/v1/cases/{case_id}/history").json()["events"]
    added = {e["file_id"]: e for e in h if e["event"] == "case_file_added"}
    assert (added["E7"]["reader"], added["E7"]["artifact_kind"]) == ("image_png", "image")
    assert (added["E8"]["reader"], added["E8"]["artifact_kind"]) == ("device_log_csv", "record")
    assert added["E9"]["artifact_kind"] == "unsupported"
    assert added["E8"]["file_sha256"] == E8["sha256"]
    assert added["E1"]["reader"] is None
    trail = audit_path.read_text(encoding="utf-8")
    for name in (E7["filename"], E8["filename"], E9["filename"], "device_time"):
        assert name not in trail


def test_legacy_device_logs_are_read_as_record_exhibits(cc: TestClient, store_dir: Path) -> None:
    """A BT01-prototype case (`device_logs`) is read without rewriting it."""
    cid: str = cc.post("/v1/cases", json={"name": "legacy (synthetic)"}).json()["case_id"]
    door = (MIXED / E8["filename"]).read_bytes()
    path = store_dir / cid / "case.json"
    case = json.loads(path.read_text(encoding="utf-8"))
    case["device_logs"] = [
        {
            "file_id": "E1",
            "filename": "d.csv",
            "added_at": case["created_at"],
            "sha256": E8["sha256"],
            "n_bytes": len(door),
            "declaration": E8["declaration"],
        }
    ]
    path.write_text(json.dumps(case), encoding="utf-8")
    (store_dir / cid / "files").mkdir()
    (store_dir / cid / "files" / "E1.bin").write_bytes(door)
    e1 = _exhibit(_manifest(cc, cid), "E1")
    assert (e1["artifact_kind"], e1["state"], e1["n_artifacts"]) == (
        "record",
        "readable",
        N_RECORDS,
    )
    assert json.loads(path.read_text(encoding="utf-8")) == case
    # Its label is taken.
    r = _add(cc, cid, "E1", b"synthetic")
    assert _code(r) == (409, "conflict")


def test_no_record_value_or_filename_in_logs_or_metadata(
    cc: TestClient, case_id: str, caplog: pytest.LogCaptureFixture, audit_path: Path
) -> None:
    caplog.set_level(logging.DEBUG)
    m = _manifest(cc, case_id)
    # The file names are listed on purpose (`exhibit_files`); a name may contain a short cell
    # value ("E7-gate-camera.png"), so the cells are looked for everywhere else.
    seen = [json.dumps({k: v for k, v in m.items() if k != "exhibit_files"})]
    for r in RECORDS[:5]:
        seen.append(
            _resolve(
                cc,
                case_id,
                _ref(m, "E8", {"kind": "record", "record_index": r["record_index"]}),
            ).text
        )
    seen.append(_resolve(cc, case_id, _ref(m, "E8", {"kind": "record", "record_index": 999})).text)
    blob = "\n".join([*seen, caplog.text, audit_path.read_text(encoding="utf-8")])
    cells = _cells()
    assert len(cells) >= 8
    assert not [c for c in cells if c in blob]
    assert E8["filename"] not in caplog.text


def test_bt01_device_records_resolve_as_record_artifacts(cc: TestClient) -> None:
    """A device log added through BT01's route pins the one case snapshot, and each of its
    `DeviceRecordRef`s resolves as an `ArtifactRef` with a record locator."""
    from ryuzaki_core.schemas.clocks import DeviceRecordRef

    cid: str = SEED.seed_case(cc)
    raw = (MIXED / E8["filename"]).read_bytes()
    r = cc.post(
        f"/v1/cases/{cid}/device-logs",
        files={"file": (E8["filename"], raw, "text/csv")},
        data={"declaration": json.dumps(E8["declaration"]), "file_id": "E8"},
    )
    assert r.status_code == 201, r.text
    page = cc.get(f"/v1/cases/{cid}/device-records").json()
    m = _manifest(cc, cid)
    assert page["snapshot"] == m["snapshot"]
    assert _exhibit(m, "E8")["n_artifacts"] == N_RECORDS
    refs = [DeviceRecordRef.model_validate(x["ref"]) for x in page["records"]]
    got = [
        {
            "record_index": d.record_index,
            "source_line": d.source_row,
            "native_record_id": d.native_record_id,
            "native_time": d.native_time,
        }
        for d in refs
    ]
    assert got == RECORDS
    for d in refs:
        a = ArtifactRef.from_device_record_ref(d)
        assert _resolve(cc, cid, a.model_dump(mode="json")).status_code == 200
        assert DeviceRecordRef.model_validate(a.device_record_fields()) == d
