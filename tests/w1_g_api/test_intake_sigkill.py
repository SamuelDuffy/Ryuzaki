"""RP02: SIGKILL a real API process (uvicorn, worker thread on) halfway through an intake batch,
start a new one over the same cases_dir, and finish the batch. Synthetic only.

Slow (two process starts), so excluded from `make check`.
"""

from __future__ import annotations

import hashlib
import json
import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from .test_intake import BAD_JSON, CHAT, DEMO, NOTE_A, PNG, SEED

pytestmark = pytest.mark.slow

SERVE = """
import sys
from pathlib import Path
import uvicorn
from textstyle_api.app import create_app
from textstyle_api.audit import AuditLog
from textstyle_api.settings import Settings, utc_now
d = Path(sys.argv[2])
s = Settings(cases_dir=d / "cases")
app = create_app(settings=s, audit=AuditLog(utc_now, d / "audit.jsonl"))
uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="warning")
"""


def _port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


class Api:
    def __init__(self, d: Path) -> None:
        self.dir = d
        self.port = _port()
        self.proc: subprocess.Popen[bytes] | None = None

    def start(self) -> httpx.Client:
        self.proc = subprocess.Popen(
            [sys.executable, "-c", SERVE, str(self.port), str(self.dir)],
            env={**os.environ, "TEXTSTYLE_AUDIT_LOG": ""},
        )
        c = httpx.Client(base_url=f"http://127.0.0.1:{self.port}", timeout=30)
        for _ in range(200):
            try:
                if c.get("/v1/health/live").status_code == 200:
                    return c
            except httpx.TransportError:
                time.sleep(0.1)
        raise RuntimeError("API did not start")

    def kill(self) -> None:
        assert self.proc is not None
        self.proc.send_signal(signal.SIGKILL)
        self.proc.wait(timeout=10)


@pytest.fixture
def api(tmp_path: Path) -> Iterator[Api]:
    a = Api(tmp_path)
    yield a
    if a.proc is not None and a.proc.poll() is None:
        a.kill()


def _wait(c: httpx.Client, url: str, done: Any) -> dict[str, Any]:
    for _ in range(300):
        b: dict[str, Any] = c.get(url).json()
        if done(b):
            return b
        time.sleep(0.1)
    raise AssertionError("batch did not settle")


def test_sigkill_mid_upload_then_resume(api: Api) -> None:
    files = [CHAT, PNG, BAD_JSON, NOTE_A]
    c = api.start()
    case_id = SEED.seed_case(c)
    items = [
        {"client_name": f["name"], "size": f["path"].stat().st_size, "sha256": f["sha256"]}
        for f in files
    ]
    batch = c.post(f"/v1/cases/{case_id}/intake/batches", json={"items": items}).json()
    url = f"/v1/cases/{case_id}/intake/batches/{batch['batch_id']}"
    for item, f in zip(batch["items"][:3], files[:3], strict=True):
        r = c.put(f"{url}/items/{item['item_id']}/content", content=f["path"].read_bytes())
        assert r.status_code == 200, r.text
    _wait(
        c,
        url,
        lambda b: [i["state"] for i in b["items"][:3]] == ["committed", "committed", "failed"],
    )
    # The last file is half sent when the process dies.
    data = NOTE_A["path"].read_bytes()
    raw = socket.create_connection(("127.0.0.1", api.port))
    head = (
        f"PUT {url}/items/I4/content HTTP/1.1\r\nHost: x\r\n"
        f"Content-Type: application/octet-stream\r\nContent-Length: {len(data)}\r\n\r\n"
    )
    raw.sendall(head.encode() + data[: len(data) // 2])
    _wait(c, url, lambda b: b["items"][3]["state"] == "receiving")
    api.kill()
    raw.close()

    c = api.start()
    b = c.get(url).json()
    assert [i["state"] for i in b["items"]] == [
        "committed",
        "committed",
        "failed",
        "pending_upload",
    ]
    assert [i["item_id"] for i in b["items"] if i["upload_needed"]] == ["I4"]
    r = c.put(f"{url}/items/I4/content", content=data)
    assert r.status_code == 200, r.text
    b = _wait(c, url, lambda b: b["items"][3]["state"] == "committed")
    files_dir = api.dir / "cases" / case_id / "files"
    for item, f in zip(b["items"], files, strict=True):
        if item["state"] == "committed":
            got = hashlib.sha256((files_dir / f"{item['file_id']}.bin").read_bytes()).hexdigest()
            assert got == f["sha256"]
    for label, ex in DEMO["exhibits"].items():
        assert hashlib.sha256((files_dir / f"{label}.bin").read_bytes()).hexdigest() == ex["sha256"]
    trail = [json.loads(x) for x in (api.dir / "audit.jsonl").read_text().splitlines() if x]
    added = [e for e in trail if e["event"] == "case_file_added" and e.get("intake_batch_id")]
    assert sorted(e["intake_item_id"] for e in added) == ["I1", "I2", "I4"]
    api.kill()
