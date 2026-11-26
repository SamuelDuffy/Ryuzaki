"""Verify a TextStyle audit trail (apps/api/textstyle_api/audit.py).

    uv run python scripts/verify_audit_log.py path/to/audit.jsonl [--job JOB_ID]

Checks that every entry follows the previous one (hash chain), that no entry was edited, and
that sequence numbers have no gaps. With --job, prints that job's entries (hashes, versions,
decision; no text). Exit code 0 = intact, 1 = tampering or damage detected.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from textstyle_api.audit import verify


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("path", type=Path)
    ap.add_argument("--job")
    a = ap.parse_args()
    problems, last = verify(a.path)
    n = 0 if last is None else last["seq"] + 1
    if problems:
        print(f"FAILED: {len(problems)} problem(s) in {n} entries")
        for p in problems:
            print(" -", p)
        return 1
    print(f"OK: {n} entries, chain intact; last entry {last['entry_sha256'] if last else '-'}")
    if a.job:
        for line in a.path.read_text(encoding="utf-8").splitlines():
            e = json.loads(line)
            if e.get("job_id") == a.job:
                print(json.dumps(e, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
