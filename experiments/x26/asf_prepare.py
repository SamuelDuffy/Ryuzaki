"""Freeze metadata-only ASF alias partitions and their strict negatives."""

import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from textstyle_eval.artifacts.io import sha256_file, write_json

from experiments.x25.asf_fresh import MEMBERSHIP, PRIVATE, REPORT, classify, digest

PROTOCOL = Path(__file__).with_name("asf_prepare_protocol.json")
SUMMARY = Path("docs/notes/X26-ASF-pairs.json")
OUTPUT = Path("data/derived/x26/asf_pair_manifest.json")


def partition(unit_id: str) -> str:
    return "calibration" if int(digest(f"X26-ASF-v1/{unit_id}"), 16) % 3 == 0 else "confirmation"


def construct(samples: list[dict], unit_ids: dict) -> tuple[dict, dict]:
    ordered = sorted(samples, key=lambda row: row["unit_hash"])
    assert len({row["unit_hash"] for row in ordered}) == len(ordered)
    all_ids = [
        mid
        for row in ordered
        for side in ("known", "questioned")
        for mid in row[f"{side}_message_ids"]
    ]
    assert len(all_ids) == len(set(all_ids))
    for row in ordered:
        assert len(row["known_message_ids"]) == 25 and len(row["questioned_message_ids"]) == 5
        assert row["positive_class"] == classify(
            set(row["known_projects"]), set(row["questioned_projects"])
        )
    rng = np.random.default_rng(2601)
    private, summary = {}, {}
    for split in ("calibration", "confirmation"):
        cohort = [r for r in ordered if partition(unit_ids[r["unit_hash"]]) == split]
        positives = {r["unit_hash"]: r["positive_class"] for r in cohort}
        negatives = []
        anchors = set()
        for a in cohort:
            if len(a["known_projects"]) != 1:
                continue
            feasible = [
                b
                for b in cohort
                if b["unit_hash"] != a["unit_hash"]
                and b["questioned_projects"] == a["known_projects"]
            ]
            if not feasible:
                continue
            anchors.add(a["unit_hash"])
            for index in rng.permutation(len(feasible))[:10]:
                b = feasible[index]
                assert not set(a["known_message_ids"]) & set(b["questioned_message_ids"])
                negatives.append([a["unit_hash"], b["unit_hash"], a["known_projects"][0]])
        assert len({tuple(row[:2]) for row in negatives}) == len(negatives)
        private[split] = {"positive_units": positives, "negative_units_and_projects": negatives}
        counts = Counter(positives.values())
        summary[split] = {
            "alias_units": len(cohort),
            "primary_same_project_positives": counts["same_project"],
            "descriptive_mixed_overlap_positives": counts["mixed_with_project_overlap"],
            "descriptive_disjoint_cross_project_positives": counts["disjoint_projects"],
            "strict_negative_pairs": len(negatives),
            "negative_known_anchor_units": len(anchors),
            "distinct_negative_alias_units": len({u for row in negatives for u in row[:2]}),
            "strict_negatives_by_project": dict(Counter(project for _, _, project in negatives)),
        }
    assert (
        not private["calibration"]["positive_units"].keys()
        & private["confirmation"]["positive_units"].keys()
    )
    return private, summary


def main() -> None:
    audit = json.loads(REPORT.read_text())
    membership = json.loads(MEMBERSHIP.read_text())
    source = PRIVATE / "collections.json"
    assert audit["collections_sha256"] == sha256_file(source)
    assert audit["membership_sha256"] == sha256_file(MEMBERSHIP)
    samples = json.loads(source.read_text())
    assert len(samples) == audit["alias_units_after_cleaning"] == 293
    unit_ids = {digest(unit): unit for unit in membership["raw_addresses"].values()}
    addresses = {
        digest(address): digest(unit) for address, unit in membership["raw_addresses"].items()
    }
    assert all(addresses[r["address_hash"]] == r["unit_hash"] for r in samples)
    private, summary = construct(samples, unit_ids)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    document = {
        "protocol_sha256": sha256_file(PROTOCOL),
        "source_collections_sha256": sha256_file(source),
        "pairs": private,
    }
    if OUTPUT.exists():
        assert json.loads(OUTPUT.read_text()) == document
    else:
        temp = OUTPUT.with_suffix(".tmp")
        write_json(temp, document)
        temp.replace(OUTPUT)
    report = {
        "status": "Locked pair preparation. No ASF scores.",
        "protocol_sha256": sha256_file(PROTOCOL),
        "original_collections_sha256": sha256_file(source),
        "manifest_sha256": sha256_file(OUTPUT),
        "counts": summary,
    }
    if SUMMARY.exists():
        old = json.loads(SUMMARY.read_text())
        old.pop("frozen_at")
        assert old == report
    else:
        write_json(SUMMARY, {"frozen_at": datetime.now(UTC).isoformat(), **report})
    print(SUMMARY)


if __name__ == "__main__":
    main()
