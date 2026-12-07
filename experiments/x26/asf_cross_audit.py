"""Check the frozen fresh ASF cohort against only development texts."""

import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from textstyle_eval.artifacts.io import sha256_file, write_json
from textstyle_eval.datasets.audit import AuditConfig, audit_messages, text_fingerprint

from experiments.x25.asf_fresh import (
    MEMBERSHIP,
    PRIVATE,
    REPORT,
    choose_samples,
    clean_inputs,
    digest,
    source_inventory,
)
from experiments.x25.prepare_calibration import development_messages, remove_reference_duplicates
from experiments.x26.asf_prepare import OUTPUT as PRIOR_PAIRS
from experiments.x26.asf_prepare import PROTOCOL as PAIR_PROTOCOL
from experiments.x26.asf_prepare import construct
from experiments.x26.train import FREEZE as TRAIN_FREEZE
from experiments.x26.train import PROTOCOL as TRAIN_PROTOCOL
from experiments.x26.train import reference_rows

PROTOCOL = Path(__file__).with_name("asf_cross_protocol.json")
OUTPUT = Path("docs/notes/X26-ASF-cross-audit.json")
LOCAL = Path("data/derived/x26")


def main() -> None:
    original = PRIVATE / "collections.json"
    audit = json.loads(REPORT.read_text())
    assert audit["collections_sha256"] == sha256_file(original)
    assert audit["membership_sha256"] == sha256_file(MEMBERSHIP)
    metadata = json.loads(MEMBERSHIP.read_text())
    assert source_inventory() == metadata["source_inventory"]
    training = json.loads(TRAIN_FREEZE.read_text())
    for filename, checksum in training["input_sha256"].items():
        if filename.endswith(".json.gz"):
            assert sha256_file(Path(filename)) == checksum
    lock = {
        "protocol_sha256": sha256_file(PROTOCOL),
        "code_sha256": sha256_file(Path(__file__)),
        "pair_protocol_sha256": sha256_file(PAIR_PROTOCOL),
        "previous_pairs_sha256": sha256_file(PRIOR_PAIRS),
        "original_audit_sha256": sha256_file(REPORT),
        "original_collections_sha256": sha256_file(original),
        "development_freeze_sha256": sha256_file(TRAIN_FREEZE),
    }
    provenance = LOCAL / "asf_cross_audit_input_lock.json"
    if provenance.exists():
        assert json.loads(provenance.read_text()) == lock
    else:
        write_json(provenance, lock)
    if OUTPUT.exists():
        state = json.loads(OUTPUT.read_text())
        assert state["input_lock_sha256"] == sha256_file(provenance)
        assert state["revised_collections_sha256"] == sha256_file(
            LOCAL / "asf_cross_collections.json"
        )
        assert state["revised_pairs_sha256"] == sha256_file(LOCAL / "asf_cross_pair_manifest.json")
        print("verified", OUTPUT)
        return
    units = metadata["raw_addresses"]
    messages, source_ids, _ = clean_inputs(set(units))
    config = AuditConfig(min_messages=30, min_tokens=0)
    cleaned = audit_messages(
        messages,
        dataset_id=audit["audit"]["dataset_id"],
        author_id_semantics=audit["audit"]["author_id_semantics"],
        config=config,
    )
    assert cleaned.audit.model_dump(mode="json") == audit["audit"]
    original_samples, _ = choose_samples(cleaned.clean_messages, source_ids, units)
    assert original_samples == json.loads(original.read_text())
    training_protocol = json.loads(TRAIN_PROTOCOL.read_text())
    provenance_rows = reference_rows(training_protocol)
    expected_authors = set(provenance_rows.author_a) | set(provenance_rows.author_b)
    reference = [
        row
        for row in development_messages(training_protocol["training"]["genres"])
        if f"{row.platform}/{row.author_id}" in expected_authors
    ]
    ref_authors = {(row.platform, row.author_id) for row in reference}
    assert len(ref_authors) == 348
    remaining, n_matches = remove_reference_duplicates(reference, cleaned.clean_messages, config)
    reference_fingerprints = {text_fingerprint(row.text) for row in reference}
    n_exact = sum(
        text_fingerprint(row.text) in reference_fingerprints for row in cleaned.clean_messages
    )
    remaining_ids = {row.message_id for row in remaining}
    affected = {
        units[row.author_id]
        for row in cleaned.clean_messages
        if row.message_id not in remaining_ids
    }
    counts = Counter(row.author_id for row in remaining)
    eligible = [row for row in remaining if counts[row.author_id] >= 30]
    revised, _ = choose_samples(eligible, source_ids, units)
    unit_ids = {digest(unit): unit for unit in units.values()}
    private, summary = construct(revised, unit_ids)
    prior_by_unit = {row["unit_hash"]: row for row in original_samples}
    assert all(row["unit_hash"] in prior_by_unit for row in revised)
    collection_file = LOCAL / "asf_cross_collections.json"
    pair_file = LOCAL / "asf_cross_pair_manifest.json"
    write_json(collection_file, revised)
    write_json(pair_file, {"input_lock_sha256": sha256_file(provenance), "pairs": private})
    revised_summary = {
        "status": "Frozen revised preparation. No ASF scores.",
        "frozen_at": datetime.now(UTC).isoformat(),
        "input_lock_sha256": sha256_file(provenance),
        "revised_collections_sha256": sha256_file(collection_file),
        "revised_pairs_sha256": sha256_file(pair_file),
        "reference_development_authors": len(ref_authors),
        "reference_development_messages": len(reference),
        "original_clean_messages": len(cleaned.clean_messages),
        "matches_removed": n_matches,
        "exact_matches_removed": n_exact,
        "additional_minhash_matches_removed": n_matches - n_exact,
        "affected_alias_units": len(affected),
        "original_chronological_alias_units": len(original_samples),
        "revised_chronological_alias_units": len(revised),
        "surviving_clean_messages_at_minimum_30": len(eligible),
        "retained_alias_units_with_changed_collection": sum(
            row != prior_by_unit[row["unit_hash"]] for row in revised
        ),
        "revised_positive_topics": dict(Counter(row["positive_class"] for row in revised)),
        "revised_counts": summary,
    }
    assert n_matches >= n_exact
    write_json(OUTPUT, revised_summary)
    print(OUTPUT, n_matches, "cross-development duplicates removed", flush=True)


if __name__ == "__main__":
    main()
