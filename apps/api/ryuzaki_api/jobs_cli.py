"""Local runner for approved job specs (competitor gap 9, LE04).

    uv run python -m ryuzaki_api.jobs_cli submit  --case C --request R1 DIR
    uv run python -m ryuzaki_api.jobs_cli approve --case C --spec J1 --digest SCOPE_DIGEST
    uv run python -m ryuzaki_api.jobs_cli check   --case C --spec J1 DIR
    uv run python -m ryuzaki_api.jobs_cli run     --case C --spec J1 [--key K] DIR
    uv run python -m ryuzaki_api.jobs_cli status  --case C --spec J1

It talks to the Ryuzaki API on this computer (`--api`, default $RYUZAKI_API_URL or
http://127.0.0.1:8000). `submit` declares every regular file at the top of DIR (name, size,
SHA-256; symbolic links are not followed). `run` hashes the declared files again, asks the API to
execute the spec (refused unless a lab manager approved this exact scope and the files still
match), sends each file the execution still waits for, optionally retries failed items, and waits
for the result. Without `--key` the key is derived from the spec and its scope digest, so running
the same command again resumes the same execution: no second batch, run or exhibit.

Output is one JSON object of ids, states, counts and digests (never a file name). Exit codes:
0 done, 1 refused by the API, 2 finished but not cleanly (failed, cancelled, invalidated),
3 still waiting (examiner input in Intake, or `--wait` ran out).

Role labels (`--role`) are recorded, not authenticated.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Protocol


class Api(Protocol):
    def __call__(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        content: bytes | None = None,
    ) -> tuple[int, dict[str, Any]]: ...


class Refused(Exception):
    def __init__(self, status: int, data: dict[str, Any]) -> None:
        super().__init__(data.get("code"))
        self.status, self.data = status, data


def http_api(base: str) -> Api:
    def call(
        method: str, path: str, body: dict[str, Any] | None = None, content: bytes | None = None
    ) -> tuple[int, dict[str, Any]]:
        headers = {"Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        elif content is not None:
            data = content
            headers["Content-Type"] = "application/octet-stream"
        req = urllib.request.Request(base.rstrip("/") + path, data, headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read() or b"{}")
            except ValueError:
                return e.code, {"code": "http_error"}

    return call


def _ok(api: Api, method: str, path: str, **kw: Any) -> dict[str, Any]:
    status, data = api(method, path, **kw)
    if status >= 400:
        raise Refused(status, data)
    return data


def _hash(path: Path) -> dict[str, Any]:
    h = hashlib.sha256()
    n = 0
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
            n += len(chunk)
    return {"name": path.name, "size": n, "sha256": h.hexdigest()}


def _regular(path: Path) -> bool:
    return path.is_file() and not path.is_symlink()


def scan(folder: Path) -> list[dict[str, Any]]:
    """Every regular file at the top of the folder, by name."""
    return [_hash(p) for p in sorted(folder.iterdir(), key=lambda p: p.name) if _regular(p)]


def observe(folder: Path, names: Sequence[str]) -> list[dict[str, Any]]:
    """The declared files as they are now (a missing one is left out)."""
    return [_hash(folder / n) for n in names if _regular(folder / n)]


def default_key(spec: dict[str, Any]) -> str:
    return f"{spec['spec_id']}-{spec['scope_digest'][:32]}"


def _spec_path(case: str, spec_id: str) -> str:
    return f"/v1/cases/{case}/lab/job-specs/{spec_id}"


def summary(out: dict[str, Any]) -> dict[str, Any]:
    spec = out["spec"]
    ex = spec.get("execution") or {}
    return {
        "spec_id": spec["spec_id"],
        "scope_digest": spec["scope_digest"],
        "approval_state": out["approval_state"],
        "status": out["status"],
        "replayed": out.get("replayed", False),
        "intake_batch_id": ex.get("intake_batch_id"),
        "run_id": ex.get("run_id"),
        "items": [
            {k: i.get(k) for k in ("item_id", "state", "failure_code", "file_id", "duplicate_of")}
            for i in out.get("items", [])
        ],
        "output": out.get("output"),
    }


def _upload(api: Api, case: str, out: dict[str, Any], folder: Path) -> bool:
    """Send each file the execution waits for. False when the bytes no longer match."""
    spec = out["spec"]
    sources = spec["scope"]["sources"]
    batch = spec["execution"]["intake_batch_id"]
    for item in out["items"]:
        if item["state"] != "pending_upload":
            continue
        src = sources[item["source_index"]]
        path = folder / src["name"]
        if not _regular(path):
            return False
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != src["sha256"] or len(data) != src["size"]:
            return False
        status, sent = api(
            "PUT",
            f"/v1/cases/{case}/intake/batches/{batch}/items/{item['item_id']}/content",
            content=data,
        )
        if status == 409:  # another runner is sending it, or the batch closed
            continue
        if status >= 400:
            raise Refused(status, sent)
        mine = next(i for i in sent["items"] if i["item_id"] == item["item_id"])
        if mine.get("failure_code") == "digest_mismatch":
            return False
    return True


def _retry(api: Api, case: str, out: dict[str, Any], role: str) -> None:
    ex = out["spec"]["execution"]
    retryable = [
        i for i in out["items"] if i["state"] == "failed" and i["failure_code"] != "digest_mismatch"
    ]
    if retryable and ex.get("run_id"):
        req = out["spec"]["scope"]["request_id"]
        _ok(
            api,
            "POST",
            f"/v1/cases/{case}/lab/requests/{req}/runs/{ex['run_id']}/retry",
            body={"actor_role": role},
        )


def run(
    api: Api,
    case: str,
    spec_id: str,
    folder: Path,
    key: str | None,
    role: str,
    retry_failed: bool,
    wait: float,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    path = _spec_path(case, spec_id)
    spec = _ok(api, "GET", path)["spec"]
    names = [s["name"] for s in spec["scope"]["sources"]]
    body = {
        "idempotency_key": key or default_key(spec),
        "actor_role": role,
        "observed": observe(folder, names),
    }
    out = _ok(api, "POST", path + "/execute", body=body)
    if out["status"] not in ("cancelled", "abandoned") and not _upload(api, case, out, folder):
        # The bytes changed after approval: the check records it and ends the approval.
        _ok(api, "POST", path + "/check", body={"observed": observe(folder, names)})
    replayed = out.get("replayed", False)
    out = _ok(api, "GET", path)
    if retry_failed and out["status"] == "completed_with_errors":
        _retry(api, case, out, role)
        out = _ok(api, "GET", path)
    deadline = time.monotonic() + wait
    while out["status"] == "running" and time.monotonic() < deadline:
        sleep(0.25)
        out = _ok(api, "GET", path)
    return {**out, "replayed": replayed}


def _exit(out: dict[str, Any]) -> int:
    s = out["status"]
    if s in ("succeeded", "approved", "awaiting_approval"):
        return 0
    if s in ("running", "awaiting_input"):
        return 3
    return 2


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ryuzaki_api.jobs_cli", description=__doc__.split("\n")[0])
    p.add_argument("--api", default=os.environ.get("RYUZAKI_API_URL", "http://127.0.0.1:8000"))
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("submit", "approve", "check", "run", "status"):
        c = sub.add_parser(name)
        c.add_argument("--case", required=True)
        if name == "submit":
            c.add_argument("--request", required=True)
        else:
            c.add_argument("--spec", required=True)
        if name in ("submit", "check", "run"):
            c.add_argument("folder", type=Path)
        if name == "approve":
            c.add_argument("--digest", required=True)
        c.add_argument("--role", default="lab_manager" if name == "approve" else "examiner")
        if name == "run":
            c.add_argument("--key", default=None)
            c.add_argument("--retry-failed", action="store_true")
            c.add_argument("--wait", type=float, default=600.0, help="seconds (0: do not wait)")
    return p


def _dispatch(api: Api, a: argparse.Namespace) -> dict[str, Any]:
    if a.cmd == "submit":
        body = {"request_id": a.request, "sources": scan(a.folder), "actor_role": a.role}
        return _ok(api, "POST", f"/v1/cases/{a.case}/lab/job-specs", body=body)
    path = _spec_path(a.case, a.spec)
    if a.cmd == "approve":
        return _ok(
            api, "POST", path + "/approve", body={"scope_digest": a.digest, "actor_role": a.role}
        )
    if a.cmd == "check":
        spec = _ok(api, "GET", path)["spec"]
        names = [s["name"] for s in spec["scope"]["sources"]]
        return _ok(api, "POST", path + "/check", body={"observed": observe(a.folder, names)})
    if a.cmd == "run":
        return run(api, a.case, a.spec, a.folder, a.key, a.role, a.retry_failed, a.wait)
    return _ok(api, "GET", path)


def main(argv: Sequence[str] | None = None, api: Api | None = None) -> int:
    a = _parser().parse_args(argv)
    try:
        out = _dispatch(api or http_api(a.api), a)
    except Refused as e:
        refusal = {"refused": e.status, **{k: e.data.get(k) for k in ("code", "message")}}
        print(json.dumps(refusal))
        return 1
    except OSError as e:
        print(json.dumps({"error": type(e).__name__}))
        return 1
    print(json.dumps(summary(out)))
    return _exit(out)


if __name__ == "__main__":
    sys.exit(main())
