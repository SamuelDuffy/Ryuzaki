"""The API for the live Playwright workflow test (T10). FIXTURE / SMOKE-PROFILE OUTPUT ONLY.

    uv run --frozen --offline python scripts/e2e_live_api.py --port 3511 \
        --origin http://127.0.0.1:3501 --dir /tmp/ryuzaki-e2e-api-3511

Serves the product API (ryuzaki_api.create_app, the real routes) with the T06 fixture smoke
profile (scripts/demo_offline.py: fitted at start-up, about 15 s, from generated synthetic
personas only), and nothing else. Cases and the audit trail live in `--dir`, emptied at start
(the test reads the audit trail there to verify a manifest offline). It runs inside the demo's
offline guard: RYUZAKI_* variables are cleared (no profile bundle, no local agent) except
RYUZAKI_BUILD_COMMIT, set to this checkout's commit so the manifest replay checks a pinned
build, the model hub is offline, and outgoing connections raise. No private data, model
download or network is used. Not for real casework.
"""

from __future__ import annotations

import argparse
import importlib.util
import shutil
import sys
from pathlib import Path
from types import ModuleType

import uvicorn
from ryuzaki_api.app import create_app
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.scoring import ModelProfile, default_profiles
from ryuzaki_api.settings import Settings, utc_now

ROOT = Path(__file__).resolve().parents[1]
MARKER = ".t10-live-api"


def _fresh(d: Path, keep: bool = False) -> Path:
    """Empty `d` for a run; refuse to clear a non-empty directory this script did not make.
    `keep`: a restart over the same cases and audit trail (RP02's kill-and-resume test)."""
    if keep and (d / MARKER).exists():
        return d
    if d.exists() and any(d.iterdir()):
        if not (d / MARKER).exists():
            raise SystemExit(f"e2e_live_api: {d} is not empty and was not made by this script")
        shutil.rmtree(d)
    d.mkdir(parents=True, exist_ok=True)
    (d / MARKER).touch()
    return d


def _demo() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "demo_offline", ROOT / "scripts" / "demo_offline.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["demo_offline"] = mod
    spec.loader.exec_module(mod)
    return mod


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, default=3511)
    ap.add_argument("--origin", action="append", required=True, help="allowed browser origin")
    ap.add_argument("--dir", type=Path, required=True, help="cases and audit trail (emptied)")
    ap.add_argument("--keep", action="store_true", help="restart over the same --dir")
    # FF05: scaled-down intake limits, so a "large" file is a few MB in the browser test.
    ap.add_argument("--max-artifact-bytes", type=int, default=None)
    ap.add_argument("--intake-chunk-bytes", type=int, default=None)
    ap.add_argument("--intake-max-case-bytes", type=int, default=None)
    args = ap.parse_args()
    demo = _demo()
    tmp = _fresh(args.dir, args.keep)
    with demo.offline():
        smoke = demo.FixtureSmokeProfile()
        # Only the smoke profile is served, so the pages (which take the first profile listed when
        # none is a real model) score with it rather than the word-overlap mock.
        profile = ModelProfile(
            model_profile=demo.PROFILE_NAME,
            model_version=smoke.model_version,
            is_mock=True,  # not a real model: the API warns on every job
            description=demo.LABEL,
            scorer=default_profiles()["mock"].scorer,
            pipeline=smoke,
            profile_sha256=smoke.profile_hash,
        )
        profiles = {demo.PROFILE_NAME: profile}
        app = create_app(
            settings=Settings(
                cases_dir=tmp / "cases",
                cors_origins=tuple(args.origin),
                **{
                    k: v
                    for k, v in {
                        "max_artifact_bytes": args.max_artifact_bytes,
                        "intake_chunk_bytes": args.intake_chunk_bytes,
                        "intake_max_case_bytes": args.intake_max_case_bytes,
                    }.items()
                    if v is not None
                },
            ),
            profiles=profiles,
            audit=AuditLog(utc_now, tmp / "audit.jsonl"),
            # ER01: the invented decisions (one excluded) for the Precedents page.
            precedents_dir=ROOT / "tests" / "fixtures" / "synthetic_only" / "precedents_fictional",
        )
        # ER05: the synthetic method-failure corpus (research/failures page).
        app.state.failure_corpus_dir = (
            ROOT / "tests" / "fixtures" / "synthetic_only" / "failure_corpus"
        )
        # P06: fictional Phase 06 research results (Methods and validation > Multiple authors).
        app.state.forensic_research_dir = (
            ROOT / "tests" / "fixtures" / "synthetic_only" / "forensic_research_fictional"
        )
        # P07: the synthetic fusion benchmark (research/fusion page).
        app.state.fusion_results_path = (
            ROOT / "tests" / "fixtures" / "synthetic_only" / "fusion_benchmark" / "results.json"
        )
        uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
