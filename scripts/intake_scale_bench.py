"""FF05: measure large and resumable intake end to end. SYNTHETIC BYTES ONLY.

    uv run python scripts/intake_scale_bench.py --mib 512

Starts the real API (create_app, uvicorn, intake worker on) in a child process over an empty
temporary directory, then drives one case through the HTTP routes the browser uses:

1. a synthetic stream of `--mib` MiB, many times the 25 MiB request cap, sent in chunks of
   `intake_chunk_bytes`, each with Upload-Offset and Upload-Chunk-SHA256;
2. a disconnect partway through one chunk (the connection is dropped), then a resume from the
   server's durable offset;
3. one corrupted chunk (refused as chunk_digest_mismatch), then sent again;
4. a concurrent duplicate of one chunk (refused as upload_in_progress or upload_offset_mismatch);
5. commit by the worker, and a check that the exhibit's bytes hash to the generated stream.

The manifest read that confirms the exhibit afterwards reads the whole file (a downstream route,
not intake), so the peak through commit is recorded separately from the overall peak.

While it runs it samples the server's resident memory (`ps`) and the bytes under the cases
directory every 50 ms; after the child exits it also reads the child's peak RSS from
getrusage. Everything is written to artifacts/runs/ff05_intake_scale-<UTC time>/results.json
with the environment and the stream's SHA-256. Nothing is estimated: a measurement that could
not be taken is null with a reason.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import platform
import resource
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
MIB = 1024 * 1024
BLOCK = MIB


def stream_block(k: int, seed: bytes) -> bytes:
    """The k-th MiB of the synthetic stream: a seeded 1 MiB pattern with k mixed in."""
    base = hashlib.sha256(seed).digest() * (BLOCK // 32)
    head = hashlib.sha256(seed + k.to_bytes(8, "big")).digest()
    return head + base[32:]


def stream_range(start: int, end: int, seed: bytes) -> Iterator[bytes]:
    at = start
    while at < end:
        k, off = divmod(at, BLOCK)
        piece = stream_block(k, seed)[off : off + (end - at)]
        yield piece
        at += len(piece)


def serve(port: int, cases_dir: Path, audit: Path) -> None:
    import uvicorn
    from ryuzaki_api.app import create_app
    from ryuzaki_api.audit import AuditLog
    from ryuzaki_api.settings import Settings, utc_now

    app = create_app(
        settings=Settings(cases_dir=cases_dir, intake_min_free_bytes=0),
        audit=AuditLog(utc_now, audit),
    )
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def dir_bytes(d: Path) -> int:
    total = 0
    for root, _, files in os.walk(d):
        for f in files:
            with contextlib.suppress(OSError):
                total += os.stat(os.path.join(root, f)).st_blocks * 512
    return total


class Sampler(threading.Thread):
    def __init__(self, pid: int, d: Path) -> None:
        super().__init__(daemon=True)
        self.pid, self.d = pid, d
        self.peak_rss = 0
        self.peak_disk = 0
        self.stop = threading.Event()

    def run(self) -> None:
        while not self.stop.is_set():
            out = subprocess.run(
                ["ps", "-o", "rss=", "-p", str(self.pid)], capture_output=True, text=True
            ).stdout.strip()
            if out.isdigit():
                self.peak_rss = max(self.peak_rss, int(out) * 1024)
            self.peak_disk = max(self.peak_disk, dir_bytes(self.d))
            time.sleep(0.05)


def put(c: httpx.Client, url: str, offset: int, body: Any, chunk_sha: str | None) -> httpx.Response:
    headers = {"content-type": "application/octet-stream", "Upload-Offset": str(offset)}
    if chunk_sha:
        headers["Upload-Chunk-SHA256"] = chunk_sha
    return c.put(url, content=body, headers=headers)


def item_of(c: httpx.Client, batch_url: str) -> dict[str, Any]:
    out: dict[str, Any] = c.get(batch_url).json()["items"][0]
    return out


def drive(base: str, size: int, chunk: int, seed: bytes, sampler: Sampler) -> dict[str, Any]:
    events: list[dict[str, Any]] = []
    with httpx.Client(base_url=base, timeout=600) as c:
        case_id = c.post("/v1/cases", json={"name": "FF05 scale (synthetic)"}).json()["case_id"]
        r = c.post(
            f"/v1/cases/{case_id}/intake/batches",
            json={"items": [{"client_name": "scale-synthetic.bin", "size": size}]},
        )
        r.raise_for_status()
        batch = r.json()
        batch_url = f"/v1/cases/{case_id}/intake/batches/{batch['batch_id']}"
        url = f"{batch_url}/items/I1/content"
        whole = hashlib.sha256()
        t0 = time.monotonic()
        offset = 0
        n_chunks = size // chunk + (1 if size % chunk else 0)
        cut_at, bad_at, dup_at = n_chunks // 3, n_chunks // 2, (2 * n_chunks) // 3
        k = 0
        while offset < size:
            end = min(size, offset + chunk)
            data = b"".join(stream_range(offset, end, seed))
            digest = hashlib.sha256(data).hexdigest()
            if k == cut_at:
                # Disconnect: half the chunk is sent, then the connection is dropped.
                host, port = base.removeprefix("http://").split(":")
                with socket.create_connection((host, int(port))) as s:
                    head = (
                        f"PUT {url} HTTP/1.1\r\nHost: x\r\nContent-Type: application/octet-stream"
                        f"\r\nUpload-Offset: {offset}\r\nContent-Length: {len(data)}\r\n\r\n"
                    ).encode()
                    s.sendall(head + data[: len(data) // 2])
                time.sleep(0.5)
                it = item_of(c, batch_url)
                events.append(
                    {"step": "disconnect", "state": it["state"], "received": it["received_bytes"]}
                )
                cut_at = -1
                continue
            if k == bad_at:
                bad = data[:-1] + bytes([data[-1] ^ 1])
                r = put(c, url, offset, bad, digest)
                events.append(
                    {"step": "corrupt_chunk", "status": r.status_code, "code": r.json().get("code")}
                )
                bad_at = -1
                continue
            if k == dup_at:
                results: list[int] = []

                def send(
                    results: list[int] = results,
                    data: bytes = data,
                    offset: int = offset,
                    digest: str = digest,
                ) -> None:
                    with httpx.Client(base_url=base, timeout=600) as c2:
                        results.append(put(c2, url, offset, data, digest).status_code)

                threads = [threading.Thread(target=send) for _ in range(2)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
                events.append({"step": "concurrent_duplicate_chunk", "statuses": sorted(results)})
                dup_at = -1
                it = item_of(c, batch_url)
                offset = int(it["received_bytes"]) if it["state"] == "partial" else end
                whole = hashlib.sha256()
                for piece in stream_range(0, offset, seed):
                    whole.update(piece)
                k += 1
                continue
            r = put(c, url, offset, data, digest)
            if r.status_code != 200:
                raise SystemExit(f"chunk at {offset} refused: {r.status_code} {r.text[:200]}")
            whole.update(data)
            offset = end
            k += 1
        upload_s = time.monotonic() - t0
        while True:
            it = item_of(c, batch_url)
            if it["state"] in ("committed", "failed", "duplicate", "cancelled"):
                break
            time.sleep(0.1)
        total_s = time.monotonic() - t0
        time.sleep(0.2)
        intake_peak = sampler.peak_rss  # intake only: before any other route reads the exhibit
        manifest = c.get(f"/v1/cases/{case_id}/manifest").json()
        listed = [x["source"]["file_sha256"] for x in manifest.get("exhibits", [])]
        expected = hashlib.sha256()
        for piece in stream_range(0, size, seed):
            expected.update(piece)
        return {
            "case_id": case_id,
            "intake_peak_rss": intake_peak or None,
            "final_state": it["state"],
            "failure_code": it.get("failure_code"),
            "file_id": it.get("file_id"),
            "unread_reason": it.get("unread_reason"),
            "stream_sha256": expected.hexdigest(),
            "server_sha256": it.get("sha256"),
            "exhibit_listed_once": listed.count(expected.hexdigest()) == 1,
            "n_chunks": n_chunks,
            "upload_seconds": round(upload_s, 3),
            "upload_to_commit_seconds": round(total_s, 3),
            "throughput_mib_s": round(size / MIB / upload_s, 2) if upload_s > 0 else None,
            "events": events,
        }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mib", type=int, default=512)
    ap.add_argument("--serve", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--port", type=int, default=0, help=argparse.SUPPRESS)
    ap.add_argument("--dir", type=Path, default=None, help=argparse.SUPPRESS)
    ap.add_argument("--out", type=Path, default=ROOT / "artifacts" / "runs")
    args = ap.parse_args()
    if args.serve:
        serve(args.port, args.dir / "cases", args.dir / "audit.jsonl")
        return 0
    from ryuzaki_api.intake import chunk_bytes
    from ryuzaki_api.settings import Settings

    size = args.mib * MIB
    chunk = chunk_bytes(Settings())
    seed = b"ff05-scale-synthetic"
    tmp = Path(tempfile.mkdtemp(prefix="ff05-bench-"))
    port = free_port()
    child = subprocess.Popen(
        [sys.executable, __file__, "--serve", "--port", str(port), "--dir", str(tmp)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(600):
            try:
                if httpx.get(f"{base}/v1/health/live").status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.1)
        idle_rss = subprocess.run(
            ["ps", "-o", "rss=", "-p", str(child.pid)], capture_output=True, text=True
        ).stdout.strip()
        sampler = Sampler(child.pid, tmp / "cases")
        sampler.start()
        result = drive(base, size, chunk, seed, sampler)
        sampler.stop.set()
        sampler.join()
        final_disk = dir_bytes(tmp / "cases")
    finally:
        child.terminate()
        child.wait(timeout=30)
        shutil.rmtree(tmp, ignore_errors=True)
    peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    peak_bytes = peak if platform.system() == "Darwin" else peak * 1024
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    run_dir = args.out / f"ff05_intake_scale-{stamp}"
    run_dir.mkdir(parents=True)
    out = {
        "run_id": run_dir.name,
        "kind": "ff05_intake_scale",
        "synthetic_only": True,
        "config": {
            "stream_bytes": size,
            "chunk_bytes": chunk,
            "seed": seed.decode(),
            "request_cap_bytes": Settings().max_artifact_bytes,
        },
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "machine": platform.machine(),
            "cpu_count": os.cpu_count(),
            "commit": subprocess.run(
                ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True
            ).stdout.strip()
            or None,
        },
        "measurements": {
            "server_idle_rss_bytes": int(idle_rss) * 1024 if idle_rss.isdigit() else None,
            "server_peak_rss_bytes_through_commit": result.pop("intake_peak_rss"),
            "server_peak_rss_bytes_sampled": sampler.peak_rss or None,
            "server_peak_rss_bytes_getrusage": int(peak_bytes),
            "peak_case_dir_bytes": sampler.peak_disk,
            "final_case_dir_bytes": final_disk,
            "peak_disk_over_stream": round(sampler.peak_disk / size, 3),
        },
        "result": result,
    }
    (run_dir / "results.json").write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out, indent=2))
    ok = result["final_state"] == "committed" and result["exhibit_listed_once"]
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
