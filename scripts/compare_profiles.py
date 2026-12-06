"""Regression check between a deployed profile and a candidate built next to it (W6).

    uv run python scripts/compare_profiles.py data/models/profile-luar-<deployed>.pkl \
        data/models/profile-luar-<candidate>.pkl

Every register of the deployed profile must be identical in the candidate: its pickled policy
entry (fusion, calibrator, thresholds, size ranges, bands, case-validation, style and topic
tables) byte for byte, and its metadata entry (artifacts/models/<stem>.json) as JSON. The
gates, their thresholds and the comparator must be identical too. Registers that exist only
in the candidate are listed. Exits non-zero on any difference.

Writes artifacts/analyses/profile_regression-<hash8>/report.json (ids, hashes, booleans; no
text). The bundles hold gate vocabularies, so nothing from them is printed beyond names.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pickle
from pathlib import Path
from typing import Any

from textstyle_eval.artifacts.io import sha256_file, write_json

SHARED_KEYS = ("profile", "comparator", "register_gate", "register_gate_threshold", "ai_gate")


def _digest(obj: Any) -> str:
    return hashlib.sha256(pickle.dumps(obj, protocol=pickle.HIGHEST_PROTOCOL)).hexdigest()


def compare(deployed: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    """Per deployed register: identical policy entry? Plus the shared parts of the bundle."""
    dp, cp = deployed["policies"], candidate["policies"]
    regs = {r: r in cp and _digest(dp[r]) == _digest(cp[r]) for r in sorted(dp)}
    shared = {k: _digest(deployed.get(k)) == _digest(candidate.get(k)) for k in SHARED_KEYS}
    dt, ct = deployed["ai_gate_thresholds"], candidate["ai_gate_thresholds"]
    shared["ai_gate_thresholds"] = dt == ct
    return {
        "registers_identical": regs,
        "shared_identical": shared,
        "candidate_only_registers": sorted(set(cp) - set(dp)),
        "identical": all(regs.values()) and all(shared.values()),
    }


def _meta(pkl: Path) -> dict[str, Any]:
    body: dict[str, Any] = json.loads((Path("artifacts/models") / f"{pkl.stem}.json").read_text())
    return body


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("deployed", type=Path)
    ap.add_argument("candidate", type=Path)
    ap.add_argument("--out", type=Path, default=Path("artifacts/analyses"))
    a = ap.parse_args()
    with a.deployed.open("rb") as f:
        dep = pickle.load(f)  # our own artifacts, paths set by the operator
    with a.candidate.open("rb") as f:
        cand = pickle.load(f)
    res = compare(dep, cand)
    dm, cm = _meta(a.deployed), _meta(a.candidate)
    meta_regs = {r: cm["registers"].get(r) == dm["registers"][r] for r in sorted(dm["registers"])}
    meta_other = {
        k: cm.get(k) == dm.get(k)
        for k in ("comparator", "unsupported_registers", "register_gate", "ai_gate", "sides")
    }
    report = {
        "deployed": {"profile": a.deployed.stem, "bundle_sha256": sha256_file(a.deployed)},
        "candidate": {"profile": a.candidate.stem, "bundle_sha256": sha256_file(a.candidate)},
        **res,
        "metadata_registers_identical": meta_regs,
        "metadata_other_identical": meta_other,
    }
    report["identical"] = res["identical"] and all(meta_regs.values()) and all(meta_other.values())
    h = hashlib.sha256(json.dumps(report, sort_keys=True).encode()).hexdigest()[:8]
    out = a.out / f"profile_regression-{h}" / "report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    write_json(out, report)
    print(out)
    print(json.dumps(report, indent=1))
    if not report["identical"]:
        raise SystemExit("candidate differs from the deployed profile on a deployed register")


if __name__ == "__main__":
    main()
