"""Install a licensed tower and BSSID reference for offline lookup (gap 10).

The source must already be a CSV in the `radio-reference-v1` columns (see
docs/notes/w7-tower-lookup.md, "Import format"): converting a vendor export into those columns is
the importer's job and is not done here. This script copies the bytes unchanged, writes the
manifest with their SHA-256, and loads the result with the same reader the API uses; any
malformed row refuses the whole import (line numbers only, never values).

    uv run python scripts/import_radio_reference.py --source licensed.csv \\
        --reference-id vendor-x --revision 2026-06 --snapshot-date 2026-06-30 \\
        --licence "Vendor X licence 123, case use only" [--datum WGS84] [--stale-after-days 365] \\
        [--out data/reference/radio]

The default output folder (data/, gitignored) is what the API reads when
RYUZAKI_RADIO_REFERENCE_DIR is not set. Nothing is fetched online.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
from datetime import date
from pathlib import Path

from ryuzaki_core.radio_reference import MANIFEST_NAME, ReferenceError, load_reference
from ryuzaki_core.schemas.radio_reference import ReferenceManifest

ROOT = Path(__file__).resolve().parents[1]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--reference-id", required=True)
    ap.add_argument("--revision", required=True)
    ap.add_argument("--snapshot-date", type=date.fromisoformat, required=True)
    ap.add_argument("--licence", required=True)
    ap.add_argument("--datum", default="WGS84")
    ap.add_argument("--stale-after-days", type=int, default=365)
    ap.add_argument("--out", type=Path, default=ROOT / "data" / "reference" / "radio")
    a = ap.parse_args(argv)
    data = a.source.read_bytes()
    manifest = ReferenceManifest(
        format="radio-reference-v1",
        reference_id=a.reference_id,
        revision=a.revision,
        snapshot_date=a.snapshot_date,
        datum=a.datum,
        cell_key_form="site/sector",
        stale_after_days=a.stale_after_days,
        licence=a.licence,
        synthetic=False,
        data_file="reference.csv",
        data_sha256=hashlib.sha256(data).hexdigest(),
    )
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        (stage / "reference.csv").write_bytes(data)
        (stage / MANIFEST_NAME).write_text(manifest.model_dump_json(indent=2) + "\n")
        try:
            ref = load_reference(stage)
        except ReferenceError as e:
            print(f"refused: {e.code}" + (f" (lines {list(e.lines)})" if e.lines else ""))
            return 1
        a.out.mkdir(parents=True, exist_ok=True)
        for name in ("reference.csv", MANIFEST_NAME):
            shutil.copyfile(stage / name, a.out / name)
    print(json.dumps(ref.provenance.model_dump(mode="json"), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
