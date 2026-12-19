"""RP09: exhibit builder and offline review package (`/exhibit-packages`).

The case is the Harbour Dispatch demo (E1-E6) plus harbour_mixed (E7 PNG, E8 door log, E9
unsupported, E10 chat), seeded through the API. Planted terms and message text are read from
the fixtures, never written here. Synthetic only.
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import io
import json
import logging
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api import exhibit_verify
from textstyle_api.audit import AuditLog
from textstyle_api.settings import Settings

from .conftest import FakeClock

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests/fixtures/synthetic_only"
SX = json.loads((FIX / "harbour_mixed/search_expected.json").read_text(encoding="utf-8"))
QUERY: str = SX["queries"]["S1-literal"]["query"]
OCR_BYTES = (FIX / "harbour_mixed/E7-ocr.json").read_bytes()
NOTE = "Synthetic examiner note: the door record lines up with the dispatch."
TAG = "synthetic-gate"


def _script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SEED = _script("seed_demo_case")


def _strings(x: Any) -> Iterator[str]:
    if isinstance(x, dict):
        for k, v in x.items():
            if k in ("content", "text") and isinstance(v, str) and len(v) >= 12:
                yield v
            else:
                yield from _strings(v)
    elif isinstance(x, list):
        for v in x:
            yield from _strings(v)


def _fixture_texts() -> list[str]:
    """Message text of the JSON chat fixtures and the planted search words."""
    out: list[str] = []
    for d in ("harbour_demo", "harbour_mixed"):
        for p in sorted((FIX / d).glob("E*.json")):
            if p.name != "E7-ocr.json":
                out += list(_strings(json.loads(p.read_text(encoding="utf-8"))))
    out += SX["derivative_text"]["text"].split()
    return sorted(set(out))


TEXTS = _fixture_texts()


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


def _page(cc: TestClient, case_id: str, query: str = "limit=200") -> dict[str, Any]:
    r = cc.get(f"/v1/cases/{case_id}/artifacts?{query}")
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def _rows(cc: TestClient, case_id: str, query: str = "limit=200") -> list[dict[str, Any]]:
    return list(_page(cc, case_id, query)["rows"])


def _row(cc: TestClient, case_id: str, file_id: str, i: int = 0) -> dict[str, Any]:
    rows = [r for r in _rows(cc, case_id, f"file_id={file_id}&limit=200")]
    return rows[i]


def _snapshot(cc: TestClient, case_id: str) -> str:
    sid: str = _page(cc, case_id, "limit=1")["snapshot"]["snapshot_id"]
    return sid


def _pick(cc: TestClient, case_id: str) -> dict[str, dict[str, Any]]:
    """One row of each kind: a message (E10), the image (E7), a record (E8), unsupported (E9).
    The E10 and E8 rows are hits of the fixture's literal query (search_expected.json)."""
    hit = {a["file_id"]: a["locator"] for a in SX["queries"]["S1-literal"]["artifacts"]}

    def row(f: str) -> dict[str, Any]:
        rows = _rows(cc, case_id, f"file_id={f}&limit=200")
        want = hit.get(f) if f in ("E8", "E10") else None
        if want is None:
            return rows[0]
        key = "row_index" if f == "E10" else "record_index"
        return next(r for r in rows if r["ref"]["locator"].get(key) == want[key])

    return {f: row(f) for f in ("E10", "E7", "E8", "E9")}


def _create(cc: TestClient, case_id: str, **body: Any) -> dict[str, Any]:
    r = cc.post(f"/v1/cases/{case_id}/exhibit-packages", json=body)
    assert r.status_code == 200, r.text
    out: dict[str, Any] = r.json()
    return out


def _zip(out: dict[str, Any]) -> bytes:
    return base64.b64decode(out["package_base64"])


def _files(out: dict[str, Any]) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(_zip(out))) as zf:
        return {n: zf.read(n) for n in zf.namelist()}


def _manifest(out: dict[str, Any]) -> dict[str, Any]:
    m: dict[str, Any] = json.loads(_files(out)["manifest.json"])
    return m


def _seed_review(cc: TestClient, case_id: str, picks: dict[str, dict[str, Any]]) -> str:
    """Review state, a tag, a note on E8 and bookmarks made from a search run."""
    sid: str = cc.post(f"/v1/cases/{case_id}/search", json={"query": QUERY}).json()["search_id"]
    items = [{"ref": picks[f]["ref"], "expected_rev": 0} for f in ("E10", "E8")]
    r = cc.post(
        f"/v1/cases/{case_id}/review/bulk",
        json={"action": "bookmark", "search_id": sid, "items": items},
    )
    assert r.status_code == 200 and r.json()["n_applied"] == 2, r.text
    e8 = {"ref": picks["E8"]["ref"], "expected_rev": 1}
    r = cc.post(
        f"/v1/cases/{case_id}/review/bulk", json={"action": "tag", "tag": TAG, "items": [e8]}
    )
    assert r.status_code == 200, r.text
    r = cc.post(
        f"/v1/cases/{case_id}/review/notes",
        json={"anchor": {"ref": picks["E8"]["ref"]}, "body": NOTE},
    )
    assert r.status_code in (200, 201), r.text
    return sid


def test_plan_lists_each_item_with_its_kind_and_review_record(cc: TestClient, case_id: str) -> None:
    picks = _pick(cc, case_id)
    _seed_review(cc, case_id, picks)
    body = {"snapshot_id": _snapshot(cc, case_id), "items": [p["ref"] for p in picks.values()]}
    r = cc.post(f"/v1/cases/{case_id}/exhibit-packages/plan", json=body)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    plan = r.json()
    by = {x["ref"]["file_id"]: x for x in plan["items"]}
    assert [x["kind"] for x in plan["items"]] == ["message", "image", "record", "unsupported"]
    assert plan["n_available"] == 4 and plan["n_unavailable"] == 0
    assert by["E10"]["original_has_message_text"] and not by["E7"]["original_has_message_text"]
    assert by["E7"]["preview_possible"] and not by["E8"]["preview_possible"]
    assert by["E8"]["bookmarked"] and by["E8"]["has_breadcrumb"]
    assert by["E8"]["n_notes"] == 1 and by["E8"]["n_tags"] == 1
    # Metadata only: no note text, no query, no message text, nothing recorded.
    raw = r.text
    assert NOTE not in raw and TAG not in raw and all(t not in raw for t in TEXTS)
    events = cc.get(f"/v1/cases/{case_id}/history").json()["events"]
    assert not [e for e in events if e["event"] == "exhibit_package_created"]


def test_package_is_deterministic_verified_and_recorded(
    cc: TestClient, case_id: str, tmp_path: Path, app: Callable[[], TestClient]
) -> None:
    picks = _pick(cc, case_id)
    body = {
        "snapshot_id": _snapshot(cc, case_id),
        "items": [p["ref"] for p in picks.values()],
        "include_originals": [picks["E7"]["artifact_id"]],
        "include_previews": [picks["E7"]["artifact_id"]],
        "results": [{"kind": "coverage"}],
    }
    a = _create(cc, case_id, **body)
    b = _create(app(), case_id, **body)  # a fresh app over the same case
    assert a["manifest_sha256"] == b["manifest_sha256"]
    assert a["package_base64"] == b["package_base64"] and a["package_sha256"] == b["package_sha256"]
    assert all(c["ok"] for c in a["checks"])
    files = _files(a)
    assert set(files) == {
        "manifest.json",
        "viewer.html",
        "SHA256SUMS",
        f"originals/E7-{picks['E7']['ref']['file_sha256'][:12]}.png",
        *[f for f in files if f.startswith("derivatives/E7-preview-")],
    }
    assert hashlib.sha256(files["manifest.json"]).hexdigest() == a["manifest_sha256"]
    # Offline check on the ZIP and on an extracted folder, with the recorded hash.
    pkg = tmp_path / a["file_name"]
    pkg.write_bytes(_zip(a))
    assert exhibit_verify.verify(pkg, a["manifest_sha256"])["ok"]
    out = tmp_path / "out"
    assert exhibit_verify.main([str(pkg), "--extract", str(out)]) == 0
    assert exhibit_verify.verify(out, a["manifest_sha256"])["ok"]
    # Reopened offline: the same content, byte for byte.
    for name, data in files.items():
        assert (out / name).read_bytes() == data
    # Recorded (hash and counts, no text) before the response; each build is its own entry.
    events = [
        e
        for e in cc.get(f"/v1/cases/{case_id}/history").json()["events"]
        if e["event"] == "exhibit_package_created"
    ]
    assert len(events) == 2 and events[0]["export_sha256"] == a["manifest_sha256"]
    assert (events[0]["n_items"], events[0]["n_originals"], events[0]["n_previews"]) == (4, 1, 1)
    assert events[0]["contains_message_text"] is False and events[0]["package_includes"] == []
    assert a["audit"]["seq"] == events[0]["seq"]


def test_items_carry_provenance_revisions_hashes_and_audit_refs(
    cc: TestClient, case_id: str
) -> None:
    picks = _pick(cc, case_id)
    sid = _seed_review(cc, case_id, picks)
    # A viewing of E10's message text is in the item's audit refs.
    msg = picks["E10"]["ref"]
    view = cc.post(
        f"/v1/cases/{case_id}/evidence/message-view",
        json={
            "ref": {k: msg[k] for k in ("case_id", "file_id", "file_sha256", "parse_revision")}
            | {"row_index": msg["locator"]["row_index"]}
        },
    )
    assert view.status_code == 200, view.text
    m = _manifest(
        _create(
            cc,
            case_id,
            snapshot_id=_snapshot(cc, case_id),
            items=[p["ref"] for p in picks.values()],
            results=[{"kind": "coverage"}],
        )
    )
    trail = {e["seq"]: e for e in cc.get(f"/v1/cases/{case_id}/history").json()["events"]}
    items = {x["ref"]["file_id"]: x for x in m["items"]}
    for f, it in items.items():
        assert it["status"] == "available" and it["artifact_id"] == picks[f]["artifact_id"]
        src = it["exhibit"]["in_snapshot"]
        assert (src["file_sha256"], src["parse_revision"]) == (
            it["ref"]["file_sha256"],
            it["ref"]["parse_revision"],
        )
        [added] = it["exhibit"]["added"]
        assert trail[added["seq"]]["event"] == "case_file_added"
        assert trail[added["seq"]]["entry_sha256"] == added["entry_sha256"]
        assert it["original"]["status"] == "not_requested"
        assert it["original"]["file_sha256"] == it["ref"]["file_sha256"]
    # The message is in the embedded Phase 01 export (metadata only) and its viewing is listed.
    e10 = items["E10"]
    assert m["export"]["items"][e10["export_index"]]["kind"] == "message"
    assert m["export"]["contains_message_text"] is False
    assert m["export"]["items"][-1]["kind"] == "coverage"
    assert any(trail[r["seq"]]["event"] == "content_viewed" for r in e10["audit"])
    # Review operations and note events are listed with their trail positions.
    e8 = items["E8"]
    assert {trail[r["seq"]]["event"] for r in e8["audit"]} >= {
        "review_bulk_applied",
        "review_note_saved",
    }
    assert e8["review"]["bookmarked"] and e8["review"]["breadcrumb"]["search_id"] == sid
    assert e8["review"]["breadcrumb"]["audit"][0]["event"] == "search_run"
    [note] = e8["review"]["notes"]
    assert note["body"] is None and note["body_length"] == len(NOTE)
    assert note["body_sha256"] == hashlib.sha256(NOTE.encode()).hexdigest()
    assert e8["review"]["tags"][0]["tag"] is None
    assert m["selection"]["mode"] == "items" and len(m["selection"]["artifact_ids"]) == 4


def test_no_text_leaves_without_an_opt_in(
    cc: TestClient, case_id: str, audit_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    picks = _pick(cc, case_id)
    _seed_review(cc, case_id, picks)
    snap = _snapshot(cc, case_id)
    refs = [p["ref"] for p in picks.values()]
    plain = _create(cc, case_id, snapshot_id=snap, items=refs)
    blob = b"".join(_files(plain).values()).decode("utf-8", "replace")
    for secret in (*TEXTS, NOTE, TAG, QUERY):
        assert secret not in blob
    m = _manifest(plain)
    assert m["policy"]["contains_message_text"] is False
    excluded = {x["what"]: x["n_items"] for x in m["policy"]["excluded"]}
    assert excluded["message_text"] == 1 and excluded["original_bytes"] == 4
    assert excluded["note_text"] == 1 and excluded["query_text"] == 2
    assert excluded["tag_labels"] == 1 and excluded["display_labels"] == 4
    viewer = _files(plain)["viewer.html"].decode()
    assert "<script" not in viewer.lower() and "default-src 'none'" in viewer
    assert "http://" not in viewer and "https://" not in viewer
    # Examiner text with its opt-ins; message text only inside a ticked original message exhibit.
    opted = _create(
        cc,
        case_id,
        snapshot_id=snap,
        items=refs,
        include=["note_text", "tag_labels", "query_text"],
        include_originals=[picks["E10"]["artifact_id"]],
    )
    files = _files(opted)
    m2 = json.loads(files["manifest.json"])
    e8 = next(x for x in m2["items"] if x["ref"]["file_id"] == "E8")
    assert e8["review"]["notes"][0]["body"] == NOTE and e8["review"]["tags"][0]["tag"] == TAG
    assert e8["review"]["breadcrumb"]["query"] == QUERY
    assert m2["policy"]["contains_message_text"] and opted["contains_message_text"]
    original = next(f for f in m2["files"] if f["file_id"] == "E10")
    assert original["contains_message_text"] and original["role"] == "original"
    assert files[original["path"]] == (FIX / "harbour_mixed/E10-dispatch-notes.json").read_bytes()
    # The manifest and the viewer still never hold message text.
    for name in ("manifest.json", "viewer.html"):
        assert all(t not in files[name].decode() for t in TEXTS if t not in (QUERY,))
    # Nothing of it in the logs or the trail.
    trail = audit_path.read_text(encoding="utf-8")
    for secret in (*TEXTS, NOTE, TAG):
        assert secret not in caplog.text and secret not in trail
    [last] = [
        e
        for e in cc.get(f"/v1/cases/{case_id}/history").json()["events"]
        if e["event"] == "exhibit_package_created"
    ][-1:]
    assert last["package_includes"] == ["note_text", "query_text", "tag_labels"]
    assert last["contains_message_text"] is True


def test_a_tampered_file_fails_verification(cc: TestClient, case_id: str, tmp_path: Path) -> None:
    picks = _pick(cc, case_id)
    out = _create(
        cc,
        case_id,
        snapshot_id=_snapshot(cc, case_id),
        items=[p["ref"] for p in picks.values()],
        include_originals=[picks["E7"]["artifact_id"]],
        include_previews=[picks["E7"]["artifact_id"]],
    )
    good = tmp_path / "good"
    pkg = tmp_path / "p.zip"
    pkg.write_bytes(_zip(out))
    assert exhibit_verify.main([str(pkg), "--extract", str(good)]) == 0
    m = json.loads((good / "manifest.json").read_bytes())
    derivative = next(f["path"] for f in m["files"] if f["role"] == "derivative")

    def tampered(change: Callable[[Path], object]) -> dict[str, Any]:
        d = tmp_path / f"t{len(list(tmp_path.iterdir()))}"
        d.mkdir()
        for p in good.rglob("*"):
            if p.is_file():
                (d / p.relative_to(good)).parent.mkdir(parents=True, exist_ok=True)
                (d / p.relative_to(good)).write_bytes(p.read_bytes())
        change(d)
        return exhibit_verify.verify(d, out["manifest_sha256"])

    def flip(name: str) -> Callable[[Path], None]:
        def f(d: Path) -> None:
            b = bytearray((d / name).read_bytes())
            b[len(b) // 2] ^= 1
            (d / name).write_bytes(bytes(b))

        return f

    # A changed derivative is named.
    r = tampered(flip(derivative))
    assert not r["ok"]
    assert derivative in next(c for c in r["checks"] if c["name"] == "checksums")["detail"]
    # A changed viewer, or an extra file.
    assert not tampered(flip("viewer.html"))["ok"]
    assert not tampered(lambda d: (d / "extra.txt").write_text("x"))["ok"]

    # Rewritten consistently (the file and SHA256SUMS): the manifest's hash catches it.
    def resum(d: Path) -> None:
        names = sorted(p.relative_to(d).as_posix() for p in d.rglob("*") if p.is_file())
        lines = [
            f"{hashlib.sha256((d / n).read_bytes()).hexdigest()}  {n}"
            for n in names
            if n != "SHA256SUMS"
        ]
        (d / "SHA256SUMS").write_text("\n".join(lines) + "\n")

    def rewrite_sums(d: Path) -> None:
        flip(derivative)(d)
        resum(d)

    r = tampered(rewrite_sums)
    assert not r["ok"] and not next(c for c in r["checks"] if c["name"] == "payload")["ok"]

    # Manifest edited too: only the recorded hash (case history) tells.
    def rewrite_all(d: Path) -> None:
        flip(derivative)(d)
        mm = json.loads((d / "manifest.json").read_bytes())
        for f in mm["files"]:
            f["sha256"] = hashlib.sha256((d / f["path"]).read_bytes()).hexdigest()
        (d / "manifest.json").write_text(
            json.dumps(mm, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        )
        resum(d)

    r = tampered(rewrite_all)
    assert [c["name"] for c in r["checks"] if not c["ok"]] == ["recorded"]
    # A non-canonical manifest, and a ZIP entry that escapes the folder.
    assert not tampered(lambda d: (d / "manifest.json").write_text(json.dumps(m, indent=1)))["ok"]
    evil = io.BytesIO()
    with zipfile.ZipFile(evil, "w") as zf:
        zf.writestr("../escape.txt", "x")
    bad = tmp_path / "evil.zip"
    bad.write_bytes(evil.getvalue())
    r = exhibit_verify.verify(bad)
    assert not r["ok"] and "unsafe entry" in r["checks"][0]["detail"]
    assert exhibit_verify.main([str(bad)]) == 1


def test_breadcrumbs_and_ranges_reproduce_the_selection(cc: TestClient, case_id: str) -> None:
    picks = _pick(cc, case_id)
    sid = _seed_review(cc, case_id, picks)
    snap = _snapshot(cc, case_id)
    m = _manifest(
        _create(
            cc,
            case_id,
            snapshot_id=snap,
            items=[picks["E10"]["ref"], picks["E8"]["ref"]],
            include=["query_text"],
        )
    )
    for it in m["items"]:
        c = it["review"]["breadcrumb"]
        assert c["search_id"] == sid and c["rank"] >= 1
        # Running the breadcrumb's query, scope and filters gives the same run and rank.
        again = cc.post(
            f"/v1/cases/{case_id}/search",
            json={"query": c["query"], "scope": c["scope"], "filters": c["filters"]},
        ).json()
        assert again["search_id"] == c["search_id"]
        hits = list(dict.fromkeys(h["artifact_id"] for h in again["hits"]))
        assert hits[c["rank"] - 1] == it["artifact_id"]
        # Without the query text, the run reproduces in the case by its id.
        run = cc.get(f"/v1/cases/{case_id}/search/runs/{c['search_id']}").json()
        assert hashlib.sha256(run["breadcrumb"]["query"].encode()).hexdigest() == c["query_sha256"]
    # A Shift-range selection is kept and resolves again to the same items.
    rows = _rows(cc, case_id)
    rng = {
        "anchor_id": rows[2]["artifact_id"],
        "focus_id": rows[9]["artifact_id"],
        "scope": {},
        "snapshot_id": snap,
    }
    out = _create(cc, case_id, snapshot_id=snap, range=rng)
    mr = _manifest(out)
    assert mr["selection"]["mode"] == "range" and len(mr["items"]) == 8
    assert mr["selection"]["artifact_ids"] == [r["artifact_id"] for r in rows[2:10]]
    plan = cc.post(
        f"/v1/cases/{case_id}/exhibit-packages/plan",
        json={"snapshot_id": snap, "range": mr["selection"]["range"]},
    ).json()
    assert plan["selection_sha256"] == mr["selection"]["selection_sha256"]


def test_unavailable_originals_stay_explicit_references(cc: TestClient, case_id: str) -> None:
    picks = _pick(cc, case_id)
    snap = _snapshot(cc, case_id)
    e9 = picks["E9"]
    assert cc.delete(f"/v1/cases/{case_id}/files/E9").status_code in (200, 204)
    m = _manifest(
        _create(
            cc,
            case_id,
            snapshot_id=snap,
            items=[e9["ref"], picks["E7"]["ref"]],
            include_originals=[e9["artifact_id"]],
        )
    )
    it = m["items"][0]
    assert (it["status"], it["reason"]) == ("unavailable", "source_deleted")
    assert it["original"] == {
        "status": "unavailable",
        "reason": "source_deleted",
        "file_id": "E9",
        "file_sha256": e9["ref"]["file_sha256"],
        "n_bytes": None,
        "media_type": None,
        "path": None,
        "label": "original",
    }
    assert it["exhibit"]["in_snapshot"] is None and it["exhibit"]["deleted"]
    assert m["files"] == [] and m["items"][1]["status"] == "available"


def test_derivatives_are_labelled_and_ocr_text_is_never_copied(
    cc: TestClient, case_id: str
) -> None:
    e7 = _row(cc, case_id, "E7")
    r = cc.post(
        f"/v1/cases/{case_id}/artifacts/derivatives",
        files={"file": ("sidecar.json", OCR_BYTES, "application/json")},
        data={"ref": json.dumps(e7["ref"])},
    )
    assert r.status_code == 201, r.text
    did = r.json()["derivative_id"]
    assert cc.post(f"/v1/cases/{case_id}/artifacts/derivatives/{did}/approve").status_code == 200
    out = _create(
        cc,
        case_id,
        snapshot_id=_snapshot(cc, case_id),
        items=[e7["ref"]],
        include_previews=[e7["artifact_id"]],
    )
    files = _files(out)
    [it] = json.loads(files["manifest.json"])["items"]
    by = {d["kind"]: d for d in it["derivatives"]}
    assert by["preview"]["included"] and "not the original" in by["preview"]["label"]
    assert by["preview"]["audit"][0]["event"] == "derivative_added"
    ocr = by["text_ocr"]
    assert not ocr["included"] and ocr["path"] is None and ocr["status"] == "approved"
    assert [a["event"] for a in ocr["audit"]] == ["derivative_added", "derivative_approved"]
    assert "not the original" in ocr["label"]
    blob = b"".join(files.values()).decode("utf-8", "replace")
    assert all(w not in blob for w in SX["derivative_text"]["text"].split())
    viewer = files["viewer.html"].decode()
    assert "data:image/png;base64," in viewer and "preview (not the original)" in viewer


def test_refusals(cc: TestClient, case_id: str, app: Callable[[], TestClient]) -> None:
    picks = _pick(cc, case_id)
    snap = _snapshot(cc, case_id)
    url = f"/v1/cases/{case_id}/exhibit-packages"
    e10 = picks["E10"]
    other = {**e10["ref"], "case_id": "0" * 32}
    # Not part of the selection; a preview of a non-image; neither or both selections.
    r = cc.post(
        url,
        json={
            "snapshot_id": snap,
            "items": [e10["ref"]],
            "include_originals": [picks["E7"]["artifact_id"]],
        },
    )
    assert r.status_code == 422 and r.json()["code"] == "include_not_selected"
    r = cc.post(
        url,
        json={"snapshot_id": snap, "items": [e10["ref"]], "include_previews": [e10["artifact_id"]]},
    )
    assert r.status_code == 422 and r.json()["code"] == "preview_not_image"
    assert cc.post(url, json={"snapshot_id": snap}).status_code == 400
    # Another case's ref is an unavailable item, never looked up.
    m = _manifest(_create(cc, case_id, snapshot_id=snap, items=[other]))
    assert m["items"][0]["reason"] == "ref_other_case"
    # A range of more than 200 rows (across pages: the server resolves it).
    first = _page(cc, case_id)
    assert first["n_in_scope"] > 201 and first["next_cursor"]
    later = _page(cc, case_id, f"limit=200&cursor={first['next_cursor']}")["rows"]
    big = {
        "anchor_id": first["rows"][0]["artifact_id"],
        "focus_id": later[0]["artifact_id"],
        "scope": {},
        "snapshot_id": snap,
    }
    r = cc.post(url, json={"snapshot_id": snap, "range": big})
    assert r.status_code == 422 and r.json()["code"] == "selection_too_large"
    # Deleted case: 404.
    assert (
        cc.post(
            "/v1/cases/" + "f" * 32 + "/exhibit-packages",
            json={"snapshot_id": snap, "items": [e10["ref"]]},
        ).status_code
        == 404
    )


def test_audit_failure_returns_no_package(
    cc: TestClient, case_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from textstyle_api.cases import CaseStore

    real = CaseStore.record

    def broken(self: CaseStore, cid: str, event: str, **fields: Any) -> dict[str, Any]:
        if event == "exhibit_package_created":
            raise OSError("disk full")
        return real(self, cid, event, **fields)

    monkeypatch.setattr(CaseStore, "record", broken)
    picks = _pick(cc, case_id)
    r = cc.post(
        f"/v1/cases/{case_id}/exhibit-packages",
        json={"snapshot_id": _snapshot(cc, case_id), "items": [picks["E7"]["ref"]]},
    )
    assert r.status_code == 500 and "package_base64" not in r.text
