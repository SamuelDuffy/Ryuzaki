"""Fetch the approved ASF mailing-list months (docs/dataset_cards/asf_mailing_lists.md).

    uv run python scripts/fetch_asf_lists.py [--out data/raw/asf_lists]

One monthly mbox per (list, month) from the Pony Mail API, one request every 3 s, skipping
files already present (resumable). Writes SHA256SUMS. Prints counts only, never text.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import time
import urllib.error
import urllib.request
from pathlib import Path

PROJECTS = [
    ("spark.apache.org", "user"),
    ("hadoop.apache.org", "user"),
    ("flink.apache.org", "user"),
    ("hive.apache.org", "user"),
    ("cassandra.apache.org", "user"),
    ("ignite.apache.org", "user"),
    ("tomcat.apache.org", "users"),
    ("kafka.apache.org", "users"),
]
# Owner-approved scope (2026-11-26): dev@ lists first (regular contributors write most), then
# the user lists; 2015-2019.
LISTS = [("dev", d) for d, _ in PROJECTS] + [(u, d) for d, u in PROJECTS]
MONTHS = [f"{y}-{m:02d}" for y in range(2015, 2020) for m in range(1, 13)]
API = "https://lists.apache.org/api/mbox.lua?list={l}&domain={d}&d={m}"
UA = "research-client/1.0"
DELAY_S = 3.0


def _fetch(url: str, tries: int = 3) -> bytes:
    """GET with retries: the archive server sometimes drops long transfers mid-stream."""
    for attempt in range(1, tries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=180) as r:
                return bytes(r.read())
        except (http.client.IncompleteRead, urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt == tries:
                raise
            time.sleep(30 * attempt)
    raise AssertionError("unreachable")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("data/raw/asf_lists"))
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    fetched = skipped = empty = 0
    failed: list[str] = []
    for lst, dom in LISTS:
        for month in MONTHS:
            dest = a.out / f"{lst}@{dom}" / f"{month}.mbox"
            if dest.exists():
                skipped += 1
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                body = _fetch(API.format(l=lst, d=dom, m=month))
            except (
                http.client.IncompleteRead,
                urllib.error.URLError,
                TimeoutError,
                ConnectionError,
            ):
                failed.append(f"{lst}@{dom}/{month}")  # retried later by rerunning the script
                continue
            tmp = dest.with_suffix(".part")
            tmp.write_bytes(body)
            tmp.rename(dest)
            fetched += 1
            empty += body.count(b"\nFrom ") == 0 and not body.startswith(b"From ")
            time.sleep(DELAY_S)
        print(f"{lst}@{dom}: done", flush=True)
    sums = []
    for p in sorted(a.out.rglob("*.mbox")):
        sums.append(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(a.out)}")
    (a.out / "SHA256SUMS").write_text("\n".join(sums) + "\n")
    (a.out / "FAILED_MONTHS.txt").write_text("\n".join(failed) + ("\n" if failed else ""))
    print(
        f"fetched {fetched}, skipped {skipped}, empty {empty}, failed {len(failed)}, "
        f"files {len(sums)}"
    )


if __name__ == "__main__":
    main()
