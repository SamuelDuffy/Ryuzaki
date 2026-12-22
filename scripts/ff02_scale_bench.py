"""FF02 scale check: a 2,000-photo synthetic batch through the real API routes, in process.

    uv run python scripts/ff02_scale_bench.py [--n 2000] [--repeats 20]

Builds N synthetic photos (scripts/ff02_image_fixtures.py `batch_photo`: JPEG, WebP and TIFF by
index, 64x48, EXIF capture times and every orientation), adds them to one case through
`POST /v1/cases/{id}/exhibits` (the case-file cap raised to N + 10 for this run only: the default
cap is 100), then times, on this machine:

- the metadata-only gallery page (`GET /artifacts?kind=image&limit=60`): first page cold, then
  warm, and a page deep in the scope by cursor;
- the preview status of one page (60 refs): cold (previews made) and warm (kept);
- the manifest.

It also checks that every kept original is byte-identical to the bytes sent. Results go to
artifacts/runs/ff02_scale-<input hash>-<code hash>/ (config, metrics, environment). Synthetic
data only; no number here is a release threshold (FF15 freezes tolerances on reference hardware).
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import platform
import resource
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from ryuzaki_api.app import create_app
from ryuzaki_api.settings import Settings

ROOT = Path(__file__).resolve().parents[1]
PAGE = 60


def _fixtures() -> Any:
    spec = importlib.util.spec_from_file_location(
        "ff02_fx", ROOT / "scripts" / "ff02_image_fixtures.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _ms(f: Any) -> tuple[float, Any]:
    t = time.perf_counter()
    out = f()
    return (time.perf_counter() - t) * 1000, out


def _stats(xs: list[float]) -> dict[str, float]:
    s = sorted(xs)
    return {
        "n": len(s),
        "p50_ms": round(statistics.median(s), 2),
        "p95_ms": round(s[min(len(s) - 1, int(0.95 * len(s)))], 2),
        "max_ms": round(s[-1], 2),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--n", type=int, default=2000)
    ap.add_argument("--repeats", type=int, default=20)
    args = ap.parse_args()
    fx = _fixtures()
    photos = [fx.batch_photo(i) for i in range(args.n)]
    input_hash = hashlib.sha256(b"".join(hashlib.sha256(d).digest() for _, d in photos)).hexdigest()
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=False
    ).stdout.strip()

    with tempfile.TemporaryDirectory() as tmp:
        app = create_app(
            settings=Settings(cases_dir=Path(tmp) / "cases", max_case_files=args.n + 10)
        )
        c = TestClient(app)
        cid = c.post("/v1/cases", json={"name": "FF02 scale (synthetic)"}).json()["case_id"]
        add_ms: list[float] = []
        sent: dict[str, str] = {}
        for name, data in photos:
            ms, r = _ms(
                lambda n=name, d=data: c.post(f"/v1/cases/{cid}/exhibits", files={"file": (n, d)})
            )
            assert r.status_code == 201, r.text
            add_ms.append(ms)
            sent[r.json()["source"]["file_id"]] = hashlib.sha256(data).hexdigest()

        def page(cursor: str | None = None) -> Any:
            params: dict[str, Any] = {"kind": "image", "limit": PAGE}
            if cursor:
                params["cursor"] = cursor
            r = c.get(f"/v1/cases/{cid}/artifacts", params=params)
            assert r.status_code == 200, r.text
            return r.json()

        cold_page_ms, first = _ms(page)
        warm_pages = [_ms(page)[0] for _ in range(args.repeats)]
        cursor, deep_ms = first["next_cursor"], []
        for _ in range(min(10, args.n // PAGE - 1)):
            ms, p = _ms(lambda cur=cursor: page(cur))
            deep_ms.append(ms)
            cursor = p["next_cursor"]
        refs = [row["ref"] for row in first["rows"]]

        def status() -> Any:
            r = c.post(f"/v1/cases/{cid}/artifacts/previews", json={"refs": refs})
            assert r.status_code == 200, r.text
            return r.json()

        cold_status_ms, st = _ms(status)
        warm_status = [_ms(status)[0] for _ in range(args.repeats)]
        ready = sum(1 for p in st["previews"] if p["status"] == "ready")
        manifest_ms = [_ms(lambda: c.get(f"/v1/cases/{cid}/manifest"))[0] for _ in range(5)]

        kept = c.get(f"/v1/cases/{cid}/manifest").json()["exhibits"]
        identical = sum(
            1 for x in kept if sent.get(x["source"]["file_id"]) == x["source"]["file_sha256"]
        )
        on_disk = {
            hashlib.sha256(p.read_bytes()).hexdigest()
            for p in (Path(tmp) / "cases").rglob("*")
            if p.is_file() and "derivatives" not in p.parts
        }
        byte_identical = sum(1 for h in sent.values() if h in on_disk)

    metrics = {
        "n_photos": args.n,
        "n_in_scope": first["n_in_scope"],
        "page_size": PAGE,
        "add_exhibit": _stats(add_ms),
        "add_total_s": round(sum(add_ms) / 1000, 2),
        "gallery_page_cold_ms": round(cold_page_ms, 2),
        "gallery_page_warm": _stats(warm_pages),
        "gallery_page_by_cursor": _stats(deep_ms),
        "preview_status_cold_ms": round(cold_status_ms, 2),
        "preview_status_warm": _stats(warm_status),
        "previews_ready_on_page": ready,
        "manifest": _stats(manifest_ms),
        "manifest_hash_matches": identical,
        "originals_byte_identical_on_disk": byte_identical,
        "peak_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1 << 20), 1),
    }
    env = {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "machine": platform.machine(),
        "commit": commit,
        "pillow": __import__("PIL").__version__,
        "note": "shared developer machine, other jobs running; in-process TestClient",
    }
    run = ROOT / "artifacts" / "runs" / f"ff02_scale-{input_hash[:8]}-{commit[:8]}"
    run.mkdir(parents=True, exist_ok=True)
    for name, doc in (
        (
            "config.json",
            {"n": args.n, "repeats": args.repeats, "page": PAGE, "input_sha256": input_hash},
        ),
        ("metrics.json", metrics),
        ("environment.json", env),
    ):
        (run / name).write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(run.relative_to(ROOT))
    print(json.dumps(metrics, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
