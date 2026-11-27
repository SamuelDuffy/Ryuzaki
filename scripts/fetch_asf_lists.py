"""Fetch the approved ASF mailing-list months (docs/dataset_cards/asf_mailing_lists.md).

    uv run python scripts/fetch_asf_lists.py [--out data/raw/asf_lists]

One monthly mbox per (list, month) from the Pony Mail API, one request every 3 s, skipping
files already present (resumable). Writes SHA256SUMS. Prints counts only, never text.
"""

from __future__ import annotations

import argparse
import hashlib
import time
import urllib.request
from pathlib import Path

LISTS = [
    ("user", "spark.apache.org"),
    ("user", "hadoop.apache.org"),
    ("user", "flink.apache.org"),
    ("user", "hive.apache.org"),
    ("user", "cassandra.apache.org"),
    ("user", "ignite.apache.org"),
    ("users", "tomcat.apache.org"),
    ("users", "kafka.apache.org"),
]
MONTHS = [f"{y}-{m:02d}" for y in (2017, 2018) for m in range(1, 13)]
API = "https://lists.apache.org/api/mbox.lua?list={l}&domain={d}&d={m}"
UA = "research-client/1.0"
DELAY_S = 3.0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("data/raw/asf_lists"))
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    fetched = skipped = empty = 0
    for lst, dom in LISTS:
        for month in MONTHS:
            dest = a.out / f"{lst}@{dom}" / f"{month}.mbox"
            if dest.exists():
                skipped += 1
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            req = urllib.request.Request(
                API.format(l=lst, d=dom, m=month), headers={"User-Agent": UA}
            )
            with urllib.request.urlopen(req, timeout=300) as r:
                body = r.read()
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
    print(f"fetched {fetched}, skipped {skipped}, empty {empty}, files {len(sums)}")


if __name__ == "__main__":
    main()
