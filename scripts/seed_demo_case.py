"""Create the Harbour Dispatch demonstration case through the API (SYNTHETIC ONLY).

    # terminal 1: a local API with a scratch case directory (no model needed for case routes)
    TEXTSTYLE_CASES_DIR=/tmp/harbour-demo-cases uv run uvicorn textstyle_api.main:app
    # terminal 2:
    uv run python scripts/seed_demo_case.py                    # http://127.0.0.1:8000
    uv run python scripts/seed_demo_case.py --api http://127.0.0.1:8000 --name "Harbour demo"
    uv run python scripts/seed_demo_case.py --mixed   # also E7-E10 (harbour_mixed)

Prints the case id. The files come from tests/fixtures/synthetic_only/harbour_demo (regenerate
with scripts/make_harbour_demo.py); `--mixed` adds the non-message exhibits from
tests/fixtures/synthetic_only/harbour_mixed (scripts/make_harbour_mixed.py). `seed_case` takes
an httpx client (the FastAPI test client is one), so the API walkthrough test uses the same
path.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import httpx

FIXTURE = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "synthetic_only"
DEMO = FIXTURE / "harbour_demo"
MIXED = FIXTURE / "harbour_mixed"


def seed_case(client: httpx.Client, name: str = "Harbour Dispatch demo (synthetic)") -> str:
    """POST the case, then each exhibit (with the approved mapping for mapped files)."""
    expected = json.loads((DEMO / "expected.json").read_text(encoding="utf-8"))
    r = client.post("/v1/cases", json={"name": name})
    r.raise_for_status()
    case_id: str = r.json()["case_id"]
    for file_id, ex in expected["exhibits"].items():
        data = {"file_id": file_id}
        if ex["mapping"] is not None:
            data |= {"mapping": json.dumps(ex["mapping"]), "mapping_source": "examiner"}
        raw = (DEMO / ex["filename"]).read_bytes()
        files = {"file": (ex["filename"], raw, ex["media_type"])}
        r = client.post(f"/v1/cases/{case_id}/files", files=files, data=data)
        r.raise_for_status()
    return case_id


def seed_mixed(client: httpx.Client, case_id: str) -> None:
    """Add the harbour_mixed exhibits in label order: E7 (PNG), E8 (device log with its
    declaration) and E9 (unsupported) through the single-file exhibit route (RP01), E10 (a
    Discord-format chat) as a message file."""
    expected = json.loads((MIXED / "expected.json").read_text(encoding="utf-8"))
    for file_id, ex in expected["exhibits"].items():
        raw = (MIXED / ex["filename"]).read_bytes()
        files = {"file": (ex["filename"], raw, ex["media_type"])}
        data = {"file_id": file_id}
        if ex["intended_type"] == "message":
            r = client.post(f"/v1/cases/{case_id}/files", files=files, data=data)
        else:
            data["reader"] = ex["reader"]
            if ex.get("declaration") is not None:
                data["declaration"] = json.dumps(ex["declaration"])
            r = client.post(f"/v1/cases/{case_id}/exhibits", files=files, data=data)
        r.raise_for_status()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--api", default="http://127.0.0.1:8000", help="base URL of the local API")
    ap.add_argument("--name", default="Harbour Dispatch demo (synthetic)")
    ap.add_argument("--mixed", action="store_true", help="also add E7-E10 (harbour_mixed)")
    args = ap.parse_args()
    try:
        with httpx.Client(base_url=args.api, timeout=30) as client:
            case_id = seed_case(client, args.name)
            if args.mixed:
                seed_mixed(client, case_id)
    except httpx.HTTPError as exc:
        print(f"seed failed: {type(exc).__name__} (is the API running at {args.api}?)")
        return 1
    print(f"case_id: {case_id}")
    print("next: docs/demo/harbour-dispatch.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
