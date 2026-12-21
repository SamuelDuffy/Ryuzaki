"""FF05: large and resumable intake. Synthetic bytes only (a SHA-256 counter stream).

Limits are scaled down so a "large" file is a few hundred KiB: `max_artifact_bytes` (the most
one request may carry, and the most a reader is given) is 64 KiB and chunks are 16 KiB. A kill
is a BaseException raised inside the runner, then a new app over the same directory.
"""

from __future__ import annotations

import errno
import hashlib
import io
import json
import tracemalloc
import zipfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api import intake as intake_mod
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.intake import IntakeRunner
from ryuzaki_api.settings import Settings

from .conftest import FakeClock

KIB = 1024
LIMITS: dict[str, Any] = {
    "max_artifact_bytes": 64 * KIB,
    "intake_chunk_bytes": 16 * KIB,
    "intake_max_file_bytes": 4 * 1024 * KIB,
    "intake_max_batch_bytes": 8 * 1024 * KIB,
    "intake_max_case_bytes": 8 * 1024 * KIB,
    "intake_min_free_bytes": 0,
}


class Killed(BaseException):
    """The process dies here."""


def blob(n: int, seed: bytes = b"ff05") -> bytes:
    """Deterministic synthetic bytes (no magic number, no text)."""
    out = bytearray()
    k = 0
    while len(out) < n:
        out += hashlib.sha256(seed + k.to_bytes(8, "big")).digest()
        k += 1
    return b"\x00SYN" + bytes(out[: n - 4])


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


@pytest.fixture
def app(
    make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock
) -> Callable[..., TestClient]:
    def factory(**extra: Any) -> TestClient:
        s = Settings(cases_dir=tmp_path / "store", intake_worker=False, **{**LIMITS, **extra})
        return make_client(settings=s, audit=AuditLog(clock, tmp_path / "audit.jsonl"))

    return factory


@pytest.fixture
def cc(app: Callable[..., TestClient]) -> TestClient:
    return app()


@pytest.fixture
def case_id(cc: TestClient) -> str:
    r = cc.post("/v1/cases", json={"name": "FF05 (synthetic)"})
    assert r.status_code == 201, r.text
    cid: str = r.json()["case_id"]
    return cid


def runner(c: TestClient) -> IntakeRunner:
    r: IntakeRunner = c.app.state.intake  # type: ignore[attr-defined]
    return r


def base(case_id: str) -> str:
    return f"/v1/cases/{case_id}/intake/batches"


def open_batch(c: TestClient, case_id: str, files: list[tuple[str, bytes]], **kw: Any) -> Any:
    items = [{"client_name": n, "size": len(b), **kw} for n, b in files]
    return c.post(base(case_id), json={"items": items})


def put(
    c: TestClient,
    case_id: str,
    bid: str,
    iid: str,
    data: bytes,
    offset: int | None = None,
    chunk_sha: str | None = None,
) -> Any:
    headers = {"content-type": "application/octet-stream"}
    if offset is not None:
        headers["Upload-Offset"] = str(offset)
    if chunk_sha is not None:
        headers["Upload-Chunk-SHA256"] = chunk_sha
    return c.put(f"{base(case_id)}/{bid}/items/{iid}/content", content=data, headers=headers)


def send_chunks(
    c: TestClient, case_id: str, bid: str, iid: str, data: bytes, start: int = 0
) -> Any:
    step = 16 * KIB
    r = None
    for at in range(start, len(data), step):
        piece = data[at : at + step]
        r = put(c, case_id, bid, iid, piece, offset=at, chunk_sha=sha(piece))
        assert r.status_code == 200, r.text
    return r


def item(c: TestClient, case_id: str, bid: str, n: int = 0) -> dict[str, Any]:
    r = c.get(f"{base(case_id)}/{bid}")
    assert r.status_code == 200, r.text
    it: dict[str, Any] = r.json()["items"][n]
    return it


def case_json(store: Path, case_id: str) -> dict[str, Any]:
    out: dict[str, Any] = json.loads((store / case_id / "case.json").read_text())
    return out


def originals(store: Path, case_id: str) -> dict[str, str]:
    return {p.stem: sha(p.read_bytes()) for p in (store / case_id / "files").glob("E*.bin")}


def events(audit: Path, case_id: str, name: str) -> list[dict[str, Any]]:
    rows = [json.loads(x) for x in audit.read_text().splitlines() if x]
    return [e for e in rows if e.get("case_id") == case_id and e["event"] == name]


# -- a stream larger than the request cap, with a disconnect, a bad chunk and a restart --------


def test_large_stream_resumes_after_disconnect_bad_chunk_and_restart(
    app: Callable[..., TestClient], cc: TestClient, case_id: str, tmp_path: Path
) -> None:
    store = tmp_path / "store"
    data = blob(300 * KIB)  # 4.7x the 64 KiB request cap
    r = open_batch(cc, case_id, [("large-stream.bin", data)], sha256=sha(data))
    assert r.status_code == 201, r.text
    batch = r.json()
    bid = batch["batch_id"]
    assert (batch["chunk_bytes"], batch["max_file_bytes"]) == (16 * KIB, 4 * 1024 * KIB)
    # One request may not carry the whole file.
    assert put(cc, case_id, bid, "I1", data).status_code == 413
    assert item(cc, case_id, bid)["state"] == "pending_upload"

    # Two chunks arrive.
    send_chunks(cc, case_id, bid, "I1", data[: 32 * KIB])
    it = item(cc, case_id, bid)
    assert (it["state"], it["received_bytes"], it["upload_needed"]) == ("partial", 32 * KIB, True)

    # A chunk whose bytes differ from its digest is cut back off and refused.
    good = data[32 * KIB : 48 * KIB]
    bad = good[:-1] + bytes([good[-1] ^ 1])
    r = put(cc, case_id, bid, "I1", bad, offset=32 * KIB, chunk_sha=sha(good))
    assert (r.status_code, r.json()["code"]) == (422, "chunk_digest_mismatch")
    assert item(cc, case_id, bid)["received_bytes"] == 32 * KIB

    # A chunk from the wrong offset is refused with where to resume.
    r = put(cc, case_id, bid, "I1", good, offset=40 * KIB)
    assert (r.status_code, r.json()["code"]) == (409, "upload_offset_mismatch")

    # A disconnect mid-chunk: whatever of it arrived is not durable and is cut back.
    run = runner(cc)
    part = run.begin_upload(case_id, bid, "I1", 32 * KIB)
    assert part is not None
    with part.open("ab") as f:
        f.write(good[:5000])
    run.abort_upload(case_id, bid, "I1")
    assert part.stat().st_size == 32 * KIB
    assert item(cc, case_id, bid)["state"] == "partial"

    # The process dies during the next chunk (after some bytes reached .part).
    part = run.begin_upload(case_id, bid, "I1", 32 * KIB)
    assert part is not None
    with part.open("ab") as f:
        f.write(good[:7000])
    c2 = app()  # restart: the durable offset is kept, the rest of .part is cut back
    it = item(c2, case_id, bid)
    assert (it["state"], it["received_bytes"]) == ("partial", 32 * KIB)
    assert part.stat().st_size == 32 * KIB

    # Resume from the durable offset; the running digest is rebuilt from disk.
    send_chunks(c2, case_id, bid, "I1", data, start=32 * KIB)
    it = item(c2, case_id, bid)
    assert (it["state"], it["sha256"], it["n_bytes"]) == ("stored", sha(data), len(data))
    runner(c2).run_until_idle()
    it = item(c2, case_id, bid)
    assert (it["state"], it["file_id"], it["reader"]) == ("committed", "E1", "unsupported")
    assert it["unread_reason"] == "over_reader_limit"
    # One complete exhibit, byte-identical; staging is gone.
    assert originals(store, case_id) == {"E1": sha(data)}
    assert [a["file_id"] for a in case_json(store, case_id)["artifacts"]] == ["E1"]
    assert not list((store / case_id / "intake" / bid).glob("I1.*"))
    assert len(events(tmp_path / "audit.jsonl", case_id, "case_file_added")) == 1


def test_whole_file_mismatch_after_chunks_fails_the_item(cc: TestClient, case_id: str) -> None:
    data = blob(100 * KIB)
    batch = open_batch(cc, case_id, [("x.bin", data)], sha256=sha(blob(100 * KIB, b"other"))).json()
    bid = batch["batch_id"]
    r = send_chunks(cc, case_id, bid, "I1", data)
    it = r.json()["items"][0]
    assert (it["state"], it["failure_code"]) == ("failed", "digest_mismatch")


def test_chunk_past_the_declared_size_is_refused(cc: TestClient, case_id: str) -> None:
    data = blob(20 * KIB)
    bid = open_batch(cc, case_id, [("x.bin", data)]).json()["batch_id"]
    send_chunks(cc, case_id, bid, "I1", data[: 16 * KIB])
    r = put(cc, case_id, bid, "I1", blob(8 * KIB), offset=16 * KIB)
    assert (r.status_code, r.json()["code"]) == (413, "chunk_too_large")
    assert item(cc, case_id, bid)["received_bytes"] == 16 * KIB


def test_concurrent_upload_of_one_item_is_refused(cc: TestClient, case_id: str) -> None:
    data = blob(40 * KIB)
    bid = open_batch(cc, case_id, [("x.bin", data)]).json()["batch_id"]
    assert runner(cc).begin_upload(case_id, bid, "I1", 0) is not None  # in progress
    r = put(cc, case_id, bid, "I1", data[: 16 * KIB], offset=0)
    assert (r.status_code, r.json()["code"]) == (409, "upload_in_progress")


# -- limits -----------------------------------------------------------------------------------


def test_per_file_per_case_and_free_space_limits(
    app: Callable[..., TestClient], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    c = app(intake_max_file_bytes=100 * KIB, intake_max_case_bytes=150 * KIB)
    cid = c.post("/v1/cases", json={"name": "limits (synthetic)"}).json()["case_id"]
    r = open_batch(c, cid, [("big.bin", blob(101 * KIB)), ("ok.bin", blob(90 * KIB))])
    assert r.status_code == 201, r.text
    big, ok = r.json()["items"]
    assert (big["state"], big["failure_code"]) == ("failed", "too_large")
    assert ok["state"] == "pending_upload"
    # The open batch's 90 KiB counts against the case: another 90 KiB is over 150 KiB.
    r = open_batch(c, cid, [("more.bin", blob(90 * KIB, b"m"))])
    assert (r.status_code, r.json()["code"]) == (413, "case_bytes_exceeded")
    # Not enough free disk for a batch: refused before anything is staged.
    monkeypatch.setattr(runner(c), "free_bytes", lambda: 10 * KIB)
    r = open_batch(c, cid, [("s.bin", blob(20 * KIB))])
    assert (r.status_code, r.json()["code"]) == (507, "insufficient_storage")
    # Not enough for the rest of a file when its upload starts: disk_full, itemized.
    bid = c.get(base(cid)).json()["batches"][0]["batch_id"]
    out = put(c, cid, bid, "I2", blob(16 * KIB), offset=0).json()["items"][1]
    assert (out["state"], out["failure_code"]) == ("failed", "disk_full")


def test_disk_full_while_receiving_fails_the_item_and_frees_it(
    cc: TestClient, case_id: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data = blob(40 * KIB)
    bid = open_batch(cc, case_id, [("x.bin", data)]).json()["batch_id"]
    send_chunks(cc, case_id, bid, "I1", data[: 16 * KIB])

    def full(f: Any, block: bytes) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(intake_mod, "_append", full)
    r = put(cc, case_id, bid, "I1", data[16 * KIB : 32 * KIB], offset=16 * KIB)
    it = r.json()["items"][0]
    assert (r.status_code, it["state"], it["failure_code"]) == (200, "failed", "disk_full")
    assert not list((tmp_path / "store" / case_id / "intake" / bid).glob("I1.*"))
    monkeypatch.undo()
    # Retry asks for the file again, which then commits once.
    r = cc.post(f"{base(case_id)}/{bid}/items/I1/retry", json={})
    assert r.json()["items"][0]["state"] == "pending_upload"
    send_chunks(cc, case_id, bid, "I1", data)
    runner(cc).run_until_idle()
    assert item(cc, case_id, bid)["state"] == "committed"
    assert originals(tmp_path / "store", case_id) == {"E1": sha(data)}


@pytest.mark.parametrize("where", ["placing_bytes", "writing_case"])
def test_disk_full_during_commit_leaves_no_exhibit_then_retry_commits_once(
    cc: TestClient,
    case_id: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    where: str,
) -> None:
    store = tmp_path / "store"
    data = blob(100 * KIB)
    bid = open_batch(cc, case_id, [("x.bin", data)]).json()["batch_id"]
    send_chunks(cc, case_id, bid, "I1", data)
    run = runner(cc)
    run.step()  # probe

    def enospc(*a: Any, **k: Any) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    if where == "placing_bytes":
        monkeypatch.setattr(intake_mod, "place_original", enospc)
    else:
        monkeypatch.setattr(run._store, "_write", enospc)
    run.run_until_idle()
    monkeypatch.undo()
    it = item(cc, case_id, bid)
    assert (it["state"], it["failure_code"], it["file_id"]) == ("failed", "disk_full", None)
    assert originals(store, case_id) == {}
    assert case_json(store, case_id).get("artifacts", []) == []
    # The staged bytes are kept: Retry reads and commits them without a new upload.
    r = cc.post(f"{base(case_id)}/{bid}/items/I1/retry", json={})
    assert r.json()["items"][0]["state"] == "stored"
    run.run_until_idle()
    assert item(cc, case_id, bid)["state"] == "committed"
    assert originals(store, case_id) == {"E1": sha(data)}
    assert len(events(tmp_path / "audit.jsonl", case_id, "case_file_added")) == 1


@pytest.mark.parametrize("link", [True, False])
def test_interruption_during_commit_recovers_one_complete_exhibit(
    app: Callable[..., TestClient],
    cc: TestClient,
    case_id: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    link: bool,
) -> None:
    """Killed after the bytes are placed (link) or halfway through the fallback copy."""
    store = tmp_path / "store"
    data = blob(200 * KIB)
    bid = open_batch(cc, case_id, [("x.bin", data)]).json()["batch_id"]
    send_chunks(cc, case_id, bid, "I1", data)
    run = runner(cc)
    run.step()  # probe
    if link:
        monkeypatch.setattr(run._store, "_write", lambda case: (_ for _ in ()).throw(Killed()))
    else:

        def half_copy(target: Path, staged: Path) -> None:
            target.write_bytes(staged.read_bytes()[: 50 * KIB])
            raise Killed()

        monkeypatch.setattr(intake_mod, "place_original", half_copy)
    with pytest.raises(Killed):
        run.run_until_idle()
    monkeypatch.undo()
    c2 = app()
    runner(c2).run_until_idle()
    it = item(c2, case_id, bid)
    assert (it["state"], it["file_id"]) == ("committed", "E1")
    assert originals(store, case_id) == {"E1": sha(data)}
    assert [a["file_id"] for a in case_json(store, case_id)["artifacts"]] == ["E1"]
    assert len(events(tmp_path / "audit.jsonl", case_id, "case_file_added")) == 1


def test_copy_fallback_when_links_are_unsupported(
    cc: TestClient, case_id: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = blob(100 * KIB)
    bid = open_batch(cc, case_id, [("x.bin", data)]).json()["batch_id"]
    send_chunks(cc, case_id, bid, "I1", data)

    def no_link(a: Any, b: Any) -> None:
        raise OSError(errno.EPERM, "links not supported")

    monkeypatch.setattr(intake_mod.os, "link", no_link)
    runner(cc).run_until_idle()
    assert originals(tmp_path / "store", case_id) == {"E1": sha(data)}


# -- bounded memory ---------------------------------------------------------------------------


def test_probe_and_commit_of_a_large_file_use_bounded_memory(
    app: Callable[..., TestClient], tmp_path: Path
) -> None:
    mib64 = 64 * 1024 * KIB
    cc = app(intake_max_file_bytes=mib64, intake_max_batch_bytes=mib64, intake_max_case_bytes=mib64)
    case_id = cc.post("/v1/cases", json={"name": "memory (synthetic)"}).json()["case_id"]
    data = blob(24 * 1024 * KIB)  # 24 MiB staged; reads are 1 MiB blocks
    bid = open_batch(cc, case_id, [("x.bin", data)]).json()["batch_id"]
    run = runner(cc)
    part = run.begin_upload(case_id, bid, "I1")
    assert part is not None
    part.write_bytes(data)
    run.finish_upload(case_id, bid, "I1", len(data), sha(data), False)
    del data
    tracemalloc.start()
    try:
        run.run_until_idle()
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert item(cc, case_id, bid)["state"] == "committed"
    assert peak < 4 * 1024 * KIB, peak


# -- idempotent retry -------------------------------------------------------------------------


def test_retry_with_the_same_key_is_applied_once(
    cc: TestClient, case_id: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = blob(100 * KIB)
    bid = open_batch(cc, case_id, [("x.bin", data)]).json()["batch_id"]
    send_chunks(cc, case_id, bid, "I1", data)
    run = runner(cc)
    run.step()
    monkeypatch.setattr(
        intake_mod,
        "place_original",
        lambda *a: (_ for _ in ()).throw(OSError(errno.ENOSPC, "full")),
    )
    run.run_until_idle()
    monkeypatch.undo()
    assert item(cc, case_id, bid)["failure_code"] == "disk_full"
    url = f"{base(case_id)}/{bid}/items/I1/retry"
    body = {"idempotency_key": "retry-0001-abcdef"}
    with ThreadPoolExecutor(4) as pool:
        codes = list(pool.map(lambda _: cc.post(url, json=body).status_code, range(4)))
    assert codes == [200, 200, 200, 200]
    # Without the key, a second retry of an item no longer failed is refused.
    assert cc.post(url, json={}).status_code == 409
    run.run_until_idle()
    assert item(cc, case_id, bid)["state"] == "committed"
    assert originals(tmp_path / "store", case_id) == {"E1": sha(data)}
    assert len(events(tmp_path / "audit.jsonl", case_id, "case_file_added")) == 1
    jobs = cc.get("/v1/lab/jobs").json()["rows"]
    assert jobs[0]["attempts"] == 2  # one retry recorded, however often it was sent
    assert (jobs[0]["n_bytes_declared"], jobs[0]["n_bytes_received"]) == (len(data), len(data))


# -- archives: explicit confirmation before any nested extraction ------------------------------


def make_zip(members: dict[str, bytes], encrypted: tuple[str, ...] = ()) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in members.items():
            info = zipfile.ZipInfo(name)
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, data)
    out = bytearray(buf.getvalue())
    # Mark members encrypted in the central directory (flag bit 0); their bytes stay plain.
    at = out.find(b"PK\x01\x02")
    while at >= 0:
        n = int.from_bytes(out[at + 28 : at + 30], "little")
        if out[at + 46 : at + 46 + n].decode() in encrypted:
            out[at + 8] |= 0x1
        at = out.find(b"PK\x01\x02", at + 46)
    return bytes(out)


def test_archive_waits_for_confirmation_and_is_kept_whole(
    cc: TestClient, case_id: str, tmp_path: Path
) -> None:
    members = {
        "a.txt": b"0" * 50_000,
        "inner.zip": make_zip({"b.txt": b"1" * 1000}),
        "locked.bin": b"2" * 100,
    }
    data = make_zip(members, encrypted=("locked.bin",))
    bid = open_batch(cc, case_id, [("bundle.zip", data)]).json()["batch_id"]
    assert put(cc, case_id, bid, "I1", data).status_code == 200
    runner(cc).run_until_idle()
    it = item(cc, case_id, bid)
    assert (it["state"], it["container"]) == ("needs_confirmation", "zip")
    nested = it["nested"]
    assert nested["estimated"] is True
    assert (nested["n_members"], nested["n_encrypted"], nested["n_nested_archives"]) == (3, 1, 1)
    assert nested["expanded_bytes"] == sum(len(v) for v in members.values())
    assert originals(tmp_path / "store", case_id) == {}  # nothing committed or extracted
    url = f"{base(case_id)}/{bid}/items/I1/retry"
    r = cc.post(url, json={"nested_extraction": "extract"})
    assert (r.status_code, r.json()["code"]) == (422, "extraction_unsupported")
    assert cc.post(url, json={}).status_code == 409  # a choice is required
    r = cc.post(url, json={"nested_extraction": "keep_whole"})
    assert r.status_code == 200, r.text
    runner(cc).run_until_idle()
    it = item(cc, case_id, bid)
    assert (it["state"], it["reader"], it["unread_reason"]) == (
        "committed",
        "unsupported",
        "nested_not_extracted",
    )
    assert it["nested_extraction"] == "keep_whole"
    assert originals(tmp_path / "store", case_id) == {"E1": sha(data)}
    confirmed = events(tmp_path / "audit.jsonl", case_id, "intake_item_confirmed")
    assert [(e["nested_extraction"], e["file_sha256"]) for e in confirmed] == [
        ("keep_whole", sha(data))
    ]
    assert "bundle" not in (tmp_path / "audit.jsonl").read_text()


def test_office_package_and_unreadable_archive(cc: TestClient, case_id: str) -> None:
    ooxml = make_zip({"[Content_Types].xml": b"<Types/>", "word/document.xml": b"<w/>"})
    broken = b"PK\x03\x04" + blob(2000)[4:]
    bid = open_batch(cc, case_id, [("d.docx", ooxml), ("broken.zip", broken)]).json()["batch_id"]
    put(cc, case_id, bid, "I1", ooxml)
    put(cc, case_id, bid, "I2", broken)
    runner(cc).run_until_idle()
    office, bad = (item(cc, case_id, bid, n) for n in (0, 1))
    assert (office["state"], office["container"]) == ("committed", "ooxml")
    assert (bad["state"], bad["nested"]["estimated"]) == ("needs_confirmation", False)
