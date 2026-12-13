"""Verify a Ryuzaki replay manifest offline, and re-run its comparison (T05).

    uv run --frozen --offline python scripts/verify_manifest.py manifest.json \
        --input known=path/to/known_export --input questioned=path/to/questioned_export \
        [--input known.pool1=...] [--report report.json] [--audit audit.jsonl] \
        [--profile-bundle data/models/profile-luar-XXXX.pkl] [--hashes-only [--profile-file F]] \
        [--json]

The manifest comes from GET /v1/comparisons/{job_id}/manifest, the report from
GET /v1/comparisons/{job_id}/report and the audit trail from TEXTSTYLE_AUDIT_LOG. Inputs are
named by the manifest's roles (see its `inputs`); no account name is needed or accepted: each
account is found by its SHA-256 in the supplied file.

By default the comparison is re-run with this checkout's code and the profiles the service
would load (the mock, and `luar` from --profile-bundle or TEXTSTYLE_PROFILE_BUNDLE), and the new
report hash is compared with the recorded one. The Hugging Face hub is forced offline: missing
model weights give `dependency_missing`, never a download. --hashes-only checks hashes and runs
nothing (with --profile-file it also hashes the profile artifact).

Exit code: 0 verified, 1 failed (something differs), 2 incomplete (something needed was not
supplied or cannot run here; each check names its code). No message text or account name is
printed. What a pass does and does not attest to: docs/notes/T05.md.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from textstyle_api.replay import local_env, verify_paths

EXIT = {"verified": 0, "failed": 1, "incomplete": 2}


def _role_path(s: str) -> tuple[str, Path]:
    role, sep, path = s.partition("=")
    if not sep or not role or not path:
        raise argparse.ArgumentTypeError("expected ROLE=PATH, e.g. known=exports/known.json")
    return role, Path(path)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("manifest", type=Path)
    ap.add_argument("--input", type=_role_path, action="append", default=[], metavar="ROLE=PATH")
    ap.add_argument("--report", type=Path)
    ap.add_argument("--audit", type=Path)
    ap.add_argument("--profile-bundle", type=Path)
    ap.add_argument("--hashes-only", action="store_true")
    ap.add_argument("--profile-file", type=Path, help="with --hashes-only: the profile artifact")
    ap.add_argument("--json", action="store_true", help="print the full result as JSON")
    a = ap.parse_args(argv)
    # Forced, not defaulted: a caller's HF_HUB_OFFLINE=0 must not re-enable downloads.
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    env = None if a.hashes_only else local_env(a.profile_bundle)
    result = verify_paths(
        a.manifest,
        inputs=dict(a.input),
        report=a.report,
        audit=a.audit,
        env=env,
        profile_file=a.profile_file,
    )
    if a.json:
        print(json.dumps(result.model_dump(mode="json"), indent=1))
    else:
        print(f"{result.status.upper()} ({result.scope}) manifest {result.manifest_sha256 or '-'}")
        for c in result.checks:
            code = f" [{c.code}]" if c.code else ""
            print(f"  {c.status:<14} {c.name:<12}{code} {c.detail}")
        if result.replay is not None:
            r = result.replay
            print(
                f"  replay: decision {r.decision}, log10 LR {r.log10_likelihood_ratio}, "
                f"report_sha256 {r.report_sha256}"
            )
    return EXIT[result.status]


if __name__ == "__main__":
    sys.exit(main())
