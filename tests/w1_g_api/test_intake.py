"""RP02: the durable intake queue. Synthetic only.

The case is the Harbour Dispatch demo (E1-E6, `harbour_demo`); the batch is drawn from
`harbour_mixed` (E7 PNG, E8 door-controller CSV, E10 chat) and its `intake_cases/` (a copy of
E1 under another name, a truncated JSON, two different files both named handover-note.txt).
Every expected digest comes from the fixtures' expected.json files, never from the API.

A kill is simulated by raising a BaseException at a chosen point inside the runner and then
recreating the app over the same cases_dir and audit file: whatever the dead process left on
disk is all the new one sees.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import logging
import stat
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api import intake as intake_mod
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.intake import IntakeRunner
from ryuzaki_api.settings import Settings

from .conftest import FakeClock

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures" / "synthetic_only"
MIXED = FIX / "harbour_mixed"
MX: dict[str, Any] = json.loads((MIXED / "expected.json").read_text(encoding="utf-8"))
DEMO: dict[str, Any] = json.loads((FIX / "harbour_demo" / "expected.json").read_text("utf-8"))


def _intake(case: str, name: str | None = None) -> dict[str, Any]:
    c = next(
        x
        for x in MX["intake_cases"]
        if x["case"] == case and (name is None or name in x["filename"])
    )
    return {"path": MIXED / c["filename"], "name": c["display_name"], "sha256": c["sha256"], **c}


def _exhibit(label: str) -> dict[str, Any]:
    x = MX["exhibits"][label]
    return {"path": MIXED / x["filename"], "name": x["display_name"], "sha256": x["sha256"], **x}


PNG = _exhibit("E7")
CSV = _exhibit("E8")
CHAT = _exhibit("E10")
COPY_E1 = _intake("identical_bytes_different_name", "ops-room")
BAD_JSON = _intake("malformed")
NOTE_A = _intake("same_name_different_bytes", "same-name-a")
NOTE_B = _intake("same_name_different_bytes", "same-name-b")
BATCH = [PNG, CSV, COPY_E1, BAD_JSON, NOTE_A, NOTE_B, CHAT]


def _script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SEED = _script("seed_demo_case")


class Killed(BaseException):
    """The process dies here (not an Exception: nothing in the runner catches it)."""


@pytest.fixture
def store_dir(tmp_path: Path) -> Path:
    return tmp_path / "store"


@pytest.fixture
def audit_path(tmp_path: Path) -> Path:
    return tmp_path / "audit.jsonl"


@pytest.fixture
def app(
    make_client: Callable[..., TestClient], store_dir: Path, audit_path: Path, clock: FakeClock
) -> Callable[..., TestClient]:
    """A fresh app over the same case directory and audit file (a restart). The worker thread
    is off: tests drive `step()`."""

    def factory(**settings: Any) -> TestClient:
        s = Settings(cases_dir=store_dir, intake_worker=False, **settings)
        return make_client(settings=s, audit=AuditLog(clock, audit_path))

    return factory


@pytest.fixture
def cc(app: Callable[..., TestClient]) -> TestClient:
    return app()


@pytest.fixture
def case_id(cc: TestClient) -> str:
    cid: str = SEED.seed_case(cc)
    return cid


def runner(c: TestClient) -> IntakeRunner:
    r: IntakeRunner = c.app.state.intake  # type: ignore[attr-defined]
    return r


def _open(c: TestClient, case_id: str, files: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    items = [
        {"client_name": f["name"], "size": f["path"].stat().st_size, "sha256": f["sha256"], **extra}
        for f in files
    ]
    r = c.post(f"/v1/cases/{case_id}/intake/batches", json={"items": items})
    assert r.status_code == 201, r.text
    body: dict[str, Any] = r.json()
    return body


def _put(c: TestClient, case_id: str, batch_id: str, item_id: str, data: bytes) -> Any:
    return c.put(
        f"/v1/cases/{case_id}/intake/batches/{batch_id}/items/{item_id}/content",
        content=data,
        headers={"content-type": "application/octet-stream"},
    )


def _upload(
    c: TestClient, case_id: str, batch: dict[str, Any], files: list[dict[str, Any]]
) -> None:
    for item, f in zip(batch["items"], files, strict=True):
        r = _put(c, case_id, batch["batch_id"], item["item_id"], f["path"].read_bytes())
        assert r.status_code == 200, r.text


def _batch(c: TestClient, case_id: str, batch_id: str) -> dict[str, Any]:
    r = c.get(f"/v1/cases/{case_id}/intake/batches/{batch_id}")
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body: dict[str, Any] = r.json()
    return body


def _by_name(batch: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Items keyed by fixture: the two handover notes are told apart by digest."""
    out = {}
    for it, f in zip(batch["items"], BATCH, strict=False):
        out[f["filename"]] = it
    return out


def _case(c: TestClient, case_id: str) -> dict[str, Any]:
    store = c.app.state.cases  # type: ignore[attr-defined]
    body: dict[str, Any] = json.loads((store._case_dir(case_id) / "case.json").read_text())
    return body


def _originals(store_dir: Path, case_id: str) -> dict[str, str]:
    return {
        p.stem: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted((store_dir / case_id / "files").glob("E*.bin"))
    }


def _events(audit_path: Path, case_id: str, prefix: str = "") -> list[dict[str, Any]]:
    entries = [json.loads(x) for x in audit_path.read_text().splitlines() if x]
    return [e for e in entries if e.get("case_id") == case_id and e["event"].startswith(prefix)]


# -- the whole batch ------------------------------------------------------------------------


def test_batch_reads_each_file_and_commits_what_it_can(
    cc: TestClient, case_id: str, store_dir: Path, audit_path: Path
) -> None:
    batch = _open(cc, case_id, BATCH)
    assert [i["state"] for i in batch["items"]] == ["pending_upload"] * len(BATCH)
    assert all(i["upload_needed"] for i in batch["items"])
    _upload(cc, case_id, batch, BATCH)
    runner(cc).run_until_idle()
    out = _batch(cc, case_id, batch["batch_id"])
    items = _by_name(out)

    png = items[PNG["filename"]]
    assert (png["state"], png["reader"], png["detected_type"]) == ("committed", "image_png", "png")
    assert png["sha256"] == PNG["sha256"] and png["file_id"] == "E7"
    csv = items[CSV["filename"]]
    assert csv["state"] == "needs_mapping" and csv["detected_type"] == "text"
    dup = items[COPY_E1["filename"]]
    assert (dup["state"], dup["duplicate_of"]) == ("duplicate", COPY_E1["duplicate_of"])
    assert COPY_E1["sha256"] == DEMO["exhibits"]["E1"]["sha256"]
    bad = items[BAD_JSON["filename"]]
    assert (bad["state"], bad["failure_code"]) == ("failed", "invalid_json")
    a, b = items[NOTE_A["filename"]], items[NOTE_B["filename"]]
    assert a["state"] == b["state"] == "committed"
    assert a["reader"] == b["reader"] == "unsupported"
    assert a["name_collision"] == [b["file_id"]] and b["name_collision"] == [a["file_id"]]
    chat = items[CHAT["filename"]]
    assert (chat["state"], chat["reader"]) == ("committed", CHAT["reader"])
    assert out["state"] == "open"  # the CSV waits for the examiner

    # Every committed original is byte-identical to its fixture, kept read-only in staging no
    # more, and listed once in the case.
    originals = _originals(store_dir, case_id)
    for it, f in ((png, PNG), (a, NOTE_A), (b, NOTE_B), (chat, CHAT)):
        assert originals[it["file_id"]] == f["sha256"]
    case = _case(cc, case_id)
    labels = [f["file_id"] for f in case["files"]] + [x["file_id"] for x in case["artifacts"]]
    assert sorted(labels) == sorted(set(labels))
    staged = sorted(p.name for p in (store_dir / case_id / "intake" / batch["batch_id"]).iterdir())
    kept = {
        f"{items[x]['item_id']}.bin"
        for x in (CSV["filename"], COPY_E1["filename"], BAD_JSON["filename"])
    }
    assert set(staged) == {"batch.json"} | kept
    for name in kept:
        mode = (store_dir / case_id / "intake" / batch["batch_id"] / name).stat().st_mode
        assert stat.S_IMODE(mode) == 0o400

    # Audit: each commit names its batch and item; intake events carry no name.
    added = _events(audit_path, case_id, "case_file_added")
    by_item = {e.get("intake_item_id"): e for e in added if e.get("intake_batch_id")}
    assert set(by_item) == {png["item_id"], a["item_id"], b["item_id"], chat["item_id"]}
    assert by_item[png["item_id"]]["reader"] == "image_png"
    stored = _events(audit_path, case_id, "intake_item_stored")
    assert {e["file_sha256"] for e in stored} == {f["sha256"] for f in BATCH}
    assert {e["failure_code"] for e in _events(audit_path, case_id, "intake_item_failed")} == {
        "invalid_json"
    }
    assert _events(audit_path, case_id, "intake_item_duplicate")[0]["duplicate_of"] == "E1"


def test_one_bad_item_leaves_the_committed_exhibits_usable(cc: TestClient, case_id: str) -> None:
    batch = _open(cc, case_id, [CHAT, BAD_JSON, PNG])
    _upload(cc, case_id, batch, [CHAT, BAD_JSON, PNG])
    runner(cc).run_until_idle()
    out = _batch(cc, case_id, batch["batch_id"])
    assert [i["state"] for i in out["items"]] == ["committed", "failed", "committed"]
    assert out["state"] == "complete_with_errors"
    chat_id, png_id = out["items"][0]["file_id"], out["items"][2]["file_id"]
    m = cc.get(f"/v1/cases/{case_id}/manifest").json()
    states = {x["source"]["file_id"]: x["state"] for x in m["exhibits"]}
    assert states[png_id] == "readable" and states[chat_id] == "readable"
    ev = cc.get(f"/v1/cases/{case_id}/evidence/events?limit=200").json()
    assert ev["coverage"]["status"] != "partial"
    src = next(x for x in ev["sources"] if x["file_id"] == chat_id)
    assert (src["status"], src["n_events"]) == ("available", CHAT["n_messages"])
    r = cc.get(f"/v1/cases/{case_id}/files/{chat_id}/content")
    assert hashlib.sha256(r.content).hexdigest() == CHAT["sha256"]


# -- kill and resume ------------------------------------------------------------------------


def test_kill_halfway_and_resume_over_the_same_cases_dir(
    app: Callable[..., TestClient],
    case_id: str,
    cc: TestClient,
    store_dir: Path,
    audit_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    files = [CHAT, PNG, NOTE_A, NOTE_B, BAD_JSON, COPY_E1]
    batch = _open(cc, case_id, files)
    bid = batch["batch_id"]
    ids = [i["item_id"] for i in batch["items"]]
    # Half the files arrive: CHAT, PNG, NOTE_A. NOTE_B's upload is cut off mid-stream.
    for item_id, f in zip(ids[:3], files[:3], strict=True):
        assert _put(cc, case_id, bid, item_id, f["path"].read_bytes()).status_code == 200
    run = runner(cc)
    part = run.begin_upload(case_id, bid, ids[3])
    assert part is not None
    part.write_bytes(NOTE_B["path"].read_bytes()[:10])
    # The three are probed, CHAT commits; the kill hits PNG's commit after its bytes are
    # written to files/, before case.json.
    for _ in range(4):
        assert run.step()
    real_write = run._store._write
    monkeypatch.setattr(run._store, "_write", lambda case: (_ for _ in ()).throw(Killed()))
    with pytest.raises(Killed):
        run.step()
    monkeypatch.setattr(run._store, "_write", real_write)
    before = _originals(store_dir, case_id)
    on_disk = json.loads((store_dir / case_id / "intake" / bid / "batch.json").read_text())
    assert [i["state"] for i in on_disk["items"]] == [
        "committed",
        "committing",
        "ready",
        "receiving",
        "pending_upload",
        "pending_upload",
    ]

    # Restart: a new app over the same directory recovers at start.
    c2 = app()
    out = _batch(c2, case_id, bid)
    states = [i["state"] for i in out["items"]]
    assert states == [
        "committed",
        "committed",
        "ready",
        "pending_upload",
        "pending_upload",
        "pending_upload",
    ]
    assert not (store_dir / case_id / "intake" / bid / f"{ids[3]}.part").exists()
    # The missing uploads are exactly the ones asked for again.
    assert [i["item_id"] for i in out["items"] if i["upload_needed"]] == ids[3:]
    # Every original is unchanged and the half-finished one is complete and listed once.
    after = _originals(store_dir, case_id)
    assert all(after[k] == v for k, v in before.items())
    assert after[out["items"][0]["file_id"]] == CHAT["sha256"]
    assert after[out["items"][1]["file_id"]] == PNG["sha256"]
    png_added = [
        e
        for e in _events(audit_path, case_id, "case_file_added")
        if e.get("intake_item_id") == ids[1]
    ]
    assert len(png_added) == 1

    # Resume: send the rest, the batch finishes; the bad item does not hold the others back.
    for item_id, f in zip(ids[3:], files[3:], strict=True):
        assert _put(c2, case_id, bid, item_id, f["path"].read_bytes()).status_code == 200
    runner(c2).run_until_idle()
    final = _batch(c2, case_id, bid)
    assert [i["state"] for i in final["items"]] == [
        "committed",
        "committed",
        "committed",
        "committed",
        "failed",
        "duplicate",
    ]
    originals = _originals(store_dir, case_id)
    for it, f in zip(final["items"][:4], files[:4], strict=True):
        assert it["sha256"] == f["sha256"] and originals[it["file_id"]] == f["sha256"]
    for label, ex in DEMO["exhibits"].items():
        assert originals[label] == ex["sha256"]
    case = _case(c2, case_id)
    assert len(case["files"]) + len(case["artifacts"]) == len(DEMO["exhibits"]) + 4


@pytest.mark.parametrize("point", ["probe", "place_original", "audit"])
def test_kill_at_each_commit_phase_recovers_once(
    app: Callable[..., TestClient],
    case_id: str,
    cc: TestClient,
    store_dir: Path,
    audit_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    point: str,
) -> None:
    batch = _open(cc, case_id, [PNG])
    bid, iid = batch["batch_id"], batch["items"][0]["item_id"]
    _put(cc, case_id, bid, iid, PNG["path"].read_bytes())
    run = runner(cc)
    if point == "probe":
        monkeypatch.setattr(run, "_probe", lambda *a: (_ for _ in ()).throw(Killed()))
    elif point == "place_original":
        monkeypatch.setattr(
            intake_mod, "place_original", lambda *a: (_ for _ in ()).throw(Killed())
        )
    else:
        run.step()  # probe
        monkeypatch.setattr(run, "_commit_audit", lambda *a: (_ for _ in ()).throw(Killed()))
    with pytest.raises(Killed):
        run.run_until_idle()
    monkeypatch.undo()
    c2 = app()
    runner(c2).run_until_idle()
    out = _batch(c2, case_id, bid)["items"][0]
    assert (out["state"], out["file_id"]) == ("committed", "E7")
    assert _originals(store_dir, case_id)["E7"] == PNG["sha256"]
    added = [
        e for e in _events(audit_path, case_id, "case_file_added") if e.get("intake_item_id") == iid
    ]
    assert len(added) == 1
    assert [x["file_id"] for x in _case(c2, case_id)["artifacts"]] == ["E7"]


def test_partial_copy_from_a_killed_commit_is_rewritten_not_an_original(
    app: Callable[..., TestClient], case_id: str, cc: TestClient, store_dir: Path
) -> None:
    batch = _open(cc, case_id, [PNG])
    bid, iid = batch["batch_id"], batch["items"][0]["item_id"]
    _put(cc, case_id, bid, iid, PNG["path"].read_bytes())
    run = runner(cc)
    run.step()
    # The dead process wrote the intent and half the bytes.
    path = store_dir / case_id / "intake" / bid / "batch.json"
    b = json.loads(path.read_text())
    b["items"][0].update(state="committing", file_id="E7")
    path.write_text(json.dumps(b))
    (store_dir / case_id / "files" / "E7.bin").write_bytes(PNG["path"].read_bytes()[:100])
    c2 = app()
    assert _batch(c2, case_id, bid)["items"][0]["state"] == "committed"
    assert _originals(store_dir, case_id)["E7"] == PNG["sha256"]


def test_existing_target_is_never_overwritten(
    cc: TestClient, case_id: str, store_dir: Path
) -> None:
    """A file already at the next label (not listed in the case) is left alone: the item waits
    for another label instead."""
    stray = store_dir / case_id / "files" / "E7.bin"
    stray.write_bytes(b"not ours")
    batch = _open(cc, case_id, [PNG])
    _upload(cc, case_id, batch, [PNG])
    runner(cc).run_until_idle()
    item = _batch(cc, case_id, batch["batch_id"])["items"][0]
    assert item["state"] == "needs_label"
    assert stray.read_bytes() == b"not ours"
    r = cc.post(
        f"/v1/cases/{case_id}/intake/batches/{batch['batch_id']}/items/{item['item_id']}/retry",
        json={"file_id": "E20"},
    )
    assert r.status_code == 200, r.text
    runner(cc).run_until_idle()
    item = _batch(cc, case_id, batch["batch_id"])["items"][0]
    assert (item["state"], item["file_id"]) == ("committed", "E20")
    assert stray.read_bytes() == b"not ours"


def test_stored_bytes_changed_while_down_fail_as_digest_mismatch(
    app: Callable[..., TestClient], case_id: str, cc: TestClient, store_dir: Path
) -> None:
    batch = _open(cc, case_id, [PNG])
    bid, iid = batch["batch_id"], batch["items"][0]["item_id"]
    _put(cc, case_id, bid, iid, PNG["path"].read_bytes())
    staged = store_dir / case_id / "intake" / bid / f"{iid}.bin"
    staged.chmod(0o600)
    staged.write_bytes(b"tampered")
    c2 = app()
    item = _batch(c2, case_id, bid)["items"][0]
    assert (item["state"], item["failure_code"]) == ("failed", "digest_mismatch")
    # Retry asks for the file again (its bytes are gone).
    r = c2.post(f"/v1/cases/{case_id}/intake/batches/{bid}/items/{iid}/retry", json={})
    assert r.json()["items"][0]["state"] == "pending_upload"
    _put(c2, case_id, bid, iid, PNG["path"].read_bytes())
    runner(c2).run_until_idle()
    assert _batch(c2, case_id, bid)["items"][0]["state"] == "committed"


# -- digests, sizes and types ---------------------------------------------------------------


def test_digest_or_size_mismatch_is_refused(cc: TestClient, case_id: str) -> None:
    batch = _open(cc, case_id, [CHAT, PNG])
    bid = batch["batch_id"]
    a, b = (i["item_id"] for i in batch["items"])
    r = _put(cc, case_id, bid, a, CHAT["path"].read_bytes()[:-1] + b" ")  # same size, other bytes
    assert r.json()["items"][0]["failure_code"] == "digest_mismatch"
    r = _put(cc, case_id, bid, b, PNG["path"].read_bytes()[:-1])  # short
    assert r.json()["items"][1]["failure_code"] == "digest_mismatch"
    assert _put(cc, case_id, bid, b, PNG["path"].read_bytes()).status_code == 409


def test_size_limits(app: Callable[..., TestClient], tmp_path: Path) -> None:
    c = app(intake_max_file_bytes=50_000, max_file_bytes=1_000)  # FF05: the per-file limit
    case_id = c.post("/v1/cases", json={"name": "limits (synthetic)"}).json()["case_id"]
    batch = _open(c, case_id, [PNG, CHAT])
    png, chat = batch["items"]
    assert (png["state"], png["failure_code"]) == ("failed", "too_large")  # declared too big
    _put(c, case_id, batch["batch_id"], chat["item_id"], CHAT["path"].read_bytes())
    runner(c).run_until_idle()
    chat = _batch(c, case_id, batch["batch_id"])["items"][1]
    assert (chat["state"], chat["failure_code"]) == ("failed", "too_large")  # chat over 1000
    # The upload route's own body limit is max_artifact_bytes, above the request limit.
    big = app(max_file_bytes=1_000)
    cid = big.post("/v1/cases", json={"name": "big (synthetic)"}).json()["case_id"]
    b2 = _open(big, cid, [PNG])
    assert _put(big, cid, b2["batch_id"], "I1", PNG["path"].read_bytes()).status_code == 200


def test_magic_bytes_win_over_the_name(cc: TestClient, case_id: str, tmp_path: Path) -> None:
    renamed = tmp_path / "looks-like.json"
    renamed.write_bytes(PNG["path"].read_bytes())
    f = {"path": renamed, "name": "looks-like.json", "sha256": PNG["sha256"]}
    batch = _open(cc, case_id, [f])
    _upload(cc, case_id, batch, [f])
    runner(cc).run_until_idle()
    item = _batch(cc, case_id, batch["batch_id"])["items"][0]
    assert item["type_mismatch"] is True and item["detected_type"] == "png"
    assert (item["state"], item["reader"]) == ("committed", "image_png")
    # A hint the bytes contradict is refused, not guessed.
    hinted = _open(cc, case_id, [CHAT], reader_hint="image_png")
    _upload(cc, case_id, hinted, [CHAT])
    runner(cc).run_until_idle()
    item = _batch(cc, case_id, hinted["batch_id"])["items"][0]
    assert (item["state"], item["failure_code"]) == ("failed", "type_mismatch_refused")


def test_not_utf8_and_unsupported(cc: TestClient, case_id: str, tmp_path: Path) -> None:
    latin = tmp_path / "notes.txt"
    latin.write_bytes("caf\xe9 synthetic\n".encode("latin-1"))
    unknown = MIXED / MX["exhibits"]["E9"]["filename"]
    files = [
        {
            "path": latin,
            "name": "notes.txt",
            "sha256": hashlib.sha256(latin.read_bytes()).hexdigest(),
        },
        {"path": unknown, "name": "E9-unknown.bin", "sha256": MX["exhibits"]["E9"]["sha256"]},
    ]
    batch = _open(cc, case_id, files)
    _upload(cc, case_id, batch, files)
    runner(cc).run_until_idle()
    a, b = _batch(cc, case_id, batch["batch_id"])["items"]
    assert (a["state"], a["failure_code"]) == ("failed", "not_utf8")
    assert (b["state"], b["reader"]) == ("committed", "unsupported")


# -- examiner actions -----------------------------------------------------------------------


def _retry(c: TestClient, case_id: str, bid: str, iid: str, **body: Any) -> Any:
    return c.post(f"/v1/cases/{case_id}/intake/batches/{bid}/items/{iid}/retry", json=body)


def test_retry_with_a_declaration_or_unread(cc: TestClient, case_id: str, audit_path: Path) -> None:
    batch = _open(cc, case_id, [CSV, BAD_JSON])
    bid = batch["batch_id"]
    csv, bad = (i["item_id"] for i in batch["items"])
    _upload(cc, case_id, batch, [CSV, BAD_JSON])
    runner(cc).run_until_idle()
    assert (
        _retry(cc, case_id, bid, csv, reader="device_log_csv", declaration={"x": 1}).status_code
        == 422
    )
    r = _retry(cc, case_id, bid, csv, reader="device_log_csv", declaration=CSV["declaration"])
    assert r.status_code == 200, r.text
    assert _retry(cc, case_id, bid, bad, reader="unsupported").status_code == 200
    runner(cc).run_until_idle()
    a, b = _batch(cc, case_id, bid)["items"]
    assert (a["state"], a["reader"]) == ("committed", "device_log_csv")
    assert (b["state"], b["reader"]) == ("committed", "unsupported")
    m = cc.get(f"/v1/cases/{case_id}/manifest").json()
    e8 = next(x for x in m["exhibits"] if x["source"]["file_id"] == a["file_id"])
    assert e8["n_artifacts"] == CSV["n_records"]


def test_duplicate_added_as_separate_is_audited(
    cc: TestClient, case_id: str, audit_path: Path
) -> None:
    batch = _open(cc, case_id, [COPY_E1])
    bid, iid = batch["batch_id"], batch["items"][0]["item_id"]
    _upload(cc, case_id, batch, [COPY_E1])
    runner(cc).run_until_idle()
    assert _retry(cc, case_id, bid, iid).status_code == 409
    assert _retry(cc, case_id, bid, iid, add_separate=True).status_code == 200
    runner(cc).run_until_idle()
    item = _batch(cc, case_id, bid)["items"][0]
    assert item["state"] == "committed"
    added = [
        e for e in _events(audit_path, case_id, "case_file_added") if e.get("intake_item_id") == iid
    ]
    assert added[0]["duplicate_of"] == "E1"


def test_requested_label_taken_needs_label(cc: TestClient, case_id: str) -> None:
    batch = _open(cc, case_id, [PNG], file_id="E3")
    bid, iid = batch["batch_id"], batch["items"][0]["item_id"]
    _upload(cc, case_id, batch, [PNG])
    runner(cc).run_until_idle()
    assert _batch(cc, case_id, bid)["items"][0]["state"] == "needs_label"
    _retry(cc, case_id, bid, iid, file_id=None)
    runner(cc).run_until_idle()
    assert _batch(cc, case_id, bid)["items"][0]["file_id"] == "E7"


def test_duplicate_of_an_earlier_item(cc: TestClient, case_id: str, tmp_path: Path) -> None:
    copy = tmp_path / "copy.png"
    copy.write_bytes(PNG["path"].read_bytes())
    files = [PNG, {"path": copy, "name": "copy.png", "sha256": PNG["sha256"]}]
    batch = _open(cc, case_id, files)
    _put(cc, case_id, batch["batch_id"], "I1", PNG["path"].read_bytes())
    _put(cc, case_id, batch["batch_id"], "I2", copy.read_bytes())
    run = runner(cc)
    run.step()  # probe I1 (ready), then I2 is probed before I1 commits
    run.step()
    items = _batch(cc, case_id, batch["batch_id"])["items"]
    assert (items[1]["state"], items[1]["duplicate_of"]) == ("duplicate", "I1")


def test_cancel_batch_removes_staging_and_keeps_committed(
    cc: TestClient, case_id: str, store_dir: Path, audit_path: Path
) -> None:
    files = [CHAT, CSV, PNG]
    batch = _open(cc, case_id, files)
    bid = batch["batch_id"]
    _put(cc, case_id, bid, "I1", CHAT["path"].read_bytes())
    _put(cc, case_id, bid, "I2", CSV["path"].read_bytes())
    runner(cc).run_until_idle()
    r = cc.post(f"/v1/cases/{case_id}/intake/batches/{bid}/cancel")
    assert r.status_code == 200
    out = r.json()
    assert out["state"] == "cancelled"
    assert [i["state"] for i in out["items"]] == ["committed", "cancelled", "cancelled"]
    assert sorted(p.name for p in (store_dir / case_id / "intake" / bid).iterdir()) == [
        "batch.json"
    ]
    assert _originals(store_dir, case_id)[out["items"][0]["file_id"]] == CHAT["sha256"]
    assert _put(cc, case_id, bid, "I3", PNG["path"].read_bytes()).status_code == 409
    ev = _events(audit_path, case_id, "intake_batch_cancelled")
    assert ev[0]["n_items"] == 2
    # Item cancel.
    b2 = _open(cc, case_id, [PNG, NOTE_A])
    r = cc.post(f"/v1/cases/{case_id}/intake/batches/{b2['batch_id']}/items/I1/cancel")
    assert [i["state"] for i in r.json()["items"]] == ["cancelled", "pending_upload"]


def test_idle_batch_is_abandoned(
    cc: TestClient, case_id: str, clock: FakeClock, store_dir: Path, audit_path: Path
) -> None:
    batch = _open(cc, case_id, [PNG, CSV])
    _put(cc, case_id, batch["batch_id"], "I2", CSV["path"].read_bytes())
    runner(cc).run_until_idle()
    clock.advance(timedelta(hours=25))
    out = _batch(cc, case_id, batch["batch_id"])
    assert out["state"] == "abandoned"
    assert [i["state"] for i in out["items"]] == ["cancelled", "cancelled"]
    assert sorted(
        p.name for p in (store_dir / case_id / "intake" / batch["batch_id"]).iterdir()
    ) == ["batch.json"]
    assert _events(audit_path, case_id, "intake_batch_abandoned")[0]["n_items"] == 2


def test_batch_limits(app: Callable[..., TestClient]) -> None:
    c = app(
        intake_max_items=2,
        intake_max_open_batches=1,
        intake_max_batch_bytes=100_000,
        max_case_files=8,
    )
    cid = SEED.seed_case(c)
    url = f"/v1/cases/{cid}/intake/batches"
    item = {"client_name": "a.txt", "size": 10}
    assert c.post(url, json={"items": [item] * 3}).json()["code"] == "too_many_items"
    assert c.post(url, json={"items": [{**item, "size": 100_001}]}).status_code == 413
    assert c.post(url, json={"items": [item] * 2}).status_code == 201
    r = c.post(url, json={"items": [item]})
    assert (r.status_code, r.json()["code"]) == (409, "too_many_batches")
    c3 = app(max_case_files=6)
    assert c3.post(url, json={"items": [item]}).json()["code"] == "case_full"


def test_staging_goes_with_the_case(cc: TestClient, case_id: str, store_dir: Path) -> None:
    batch = _open(cc, case_id, [CSV])
    _upload(cc, case_id, batch, [CSV])
    assert (store_dir / case_id / "intake" / batch["batch_id"]).is_dir()
    assert cc.delete(f"/v1/cases/{case_id}").status_code == 204
    assert not (store_dir / case_id).exists()


def test_history_and_logs_carry_no_names(
    cc: TestClient, case_id: str, audit_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    batch = _open(cc, case_id, BATCH)
    _upload(cc, case_id, batch, BATCH)
    runner(cc).run_until_idle()
    cc.post(f"/v1/cases/{case_id}/intake/batches/{batch['batch_id']}/cancel")
    names = {f["name"] for f in BATCH} | {Path(f["name"]).stem for f in BATCH}
    trail = audit_path.read_text()
    logs = caplog.text
    hist = json.dumps(cc.get(f"/v1/cases/{case_id}/history").json())
    for n in names:
        assert n not in trail and n not in logs and n not in hist
    events = {e["event"] for e in cc.get(f"/v1/cases/{case_id}/history").json()["events"]}
    assert {"intake_batch_opened", "intake_item_stored", "intake_item_failed"} <= events
    assert {"intake_item_duplicate", "intake_batch_cancelled"} <= events


def test_unknown_ids_are_404(cc: TestClient, case_id: str) -> None:
    assert cc.get(f"/v1/cases/{case_id}/intake/batches/0123456789abcdef").status_code == 404
    batch = _open(cc, case_id, [PNG])
    r = _put(cc, case_id, batch["batch_id"], "I9", b"x")
    assert r.status_code == 404
    assert cc.get(f"/v1/cases/{case_id}/intake/batches/../x").status_code in (400, 404)
