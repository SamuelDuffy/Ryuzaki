"""Audit and pair Q2 calibration authors from the pre-scanned local forum source."""

import gzip
import hashlib
import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import yaml
from textstyle_core.schemas import Message
from textstyle_eval.artifacts.io import sha256_file, write_checksums, write_json
from textstyle_eval.datasets.audit import (
    AuditConfig,
    NearDuplicateIndex,
    audit_messages,
    exact_dup_eligible,
    text_fingerprint,
)
from textstyle_eval.datasets.convokit_subreddit import ConvoKitSubredditAdapter
from textstyle_eval.pairs import PairSamplerConfig, sample_pairs
from textstyle_eval.splits import apply_split, assign_authors, messages_fingerprint

from experiments.x23.analyze import ROOT, half
from experiments.x23.cohort_metadata import CONFIG, SPLIT
from experiments.x25.screen import PROTOCOL

METADATA = Path("docs/notes/X23-cohort-metadata.json")
LOCAL = ROOT.parent / "x25"
MEMBERSHIP = LOCAL / "forum_metadata_membership.json"


def development_messages(genres: list[str]) -> list[Message]:
    """Read only message IDs attached to X23 development authors."""
    messages = []
    for genre in genres:
        with gzip.open(ROOT / f"{genre}.json.gz", "rt") as stream:
            source = json.load(stream)
        key_to_author = {
            key: pair[f"author_{side}"]
            for pair in source["pairs"]
            for side in ("a", "b")
            if half(genre, pair[f"author_{side}"]) == 0
            for key in pair[f"ids_{side}"]
        }
        messages.extend(
            Message(
                message_id=f"{genre}/{key}",
                author_id=author,
                platform=genre,
                text=source["messages"][key],
            )
            for key, author in key_to_author.items()
        )
    return messages


def remove_reference_duplicates(
    reference: list[Message], candidates: list[Message], config: AuditConfig
) -> tuple[list[Message], int]:
    index = NearDuplicateIndex(config)
    reference_exact = set()
    for message in reference:
        if exact_dup_eligible(message.text, config):
            fingerprint = text_fingerprint(message.text)
            if fingerprint in reference_exact:
                continue
            reference_exact.add(fingerprint)
        vector = index.minhash(message.text)
        if vector is not None:
            index.query_then_insert(f"reference/{message.message_id}", vector)

    kept = []
    for message in candidates:
        if (
            exact_dup_eligible(message.text, config)
            and text_fingerprint(message.text) in reference_exact
        ):
            continue
        vector = index.minhash(message.text)
        if vector is not None:
            hits = index.query_then_insert(f"candidate/{message.message_id}", vector)
            if any(hit.startswith("reference/") for hit in hits):
                continue
        kept.append(message)
    return kept, len(candidates) - len(kept)


def main() -> None:
    protocol = json.loads(PROTOCOL.read_text())
    freeze = json.loads(PROTOCOL.with_name("protocol-freeze.json").read_text())
    assert freeze["protocol_sha256"] == sha256_file(PROTOCOL)
    metadata = json.loads(METADATA.read_text())
    accounts = json.loads(MEMBERSHIP.read_text())
    project = yaml.safe_load(CONFIG.read_text())
    original_split = json.loads(SPLIT.read_text())
    excluded = {name.casefold() for group in original_split["authors"].values() for name in group}
    calibration_accounts = set(accounts["2018Q2"])
    confirmation_accounts = set(accounts["2018Q3"])
    assert not calibration_accounts & confirmation_accounts
    assert not excluded & (calibration_accounts | confirmation_accounts)
    assert metadata["split_manifest_sha256"] == original_split["manifest_hash"]
    assert protocol["source_rights_decision_id"] == project["source_rights_decision_id"]
    assert (
        len(calibration_accounts)
        == metadata["counts"]["2018Q2"]["also_unobserved_in_original_q1_raw_metadata"][
            "accounts_meeting_minimum_message_count"
        ]
    )
    assert (
        len(confirmation_accounts)
        == metadata["counts"]["2018Q3"]["unobserved_in_original_q1_or_calibration_q2_raw_metadata"][
            "accounts_meeting_minimum_message_count"
        ]
    )
    for filename, digest in metadata["source_sha256"].items():
        assert sha256_file(Path(filename)) == digest
    provenance = {
        "protocol_sha256": freeze["protocol_sha256"],
        "metadata_sha256": sha256_file(METADATA),
        "membership_sha256": sha256_file(MEMBERSHIP),
        "program_sha256": sha256_file(Path(__file__)),
        "original_split_manifest_hash": original_split["manifest_hash"],
        "source_rights_decision_id": project["source_rights_decision_id"],
        "calibration_metadata_accounts": len(calibration_accounts),
        "prospective_confirmation_metadata_accounts": len(confirmation_accounts),
    }
    digest = hashlib.sha256(json.dumps(provenance, sort_keys=True).encode()).hexdigest()[:8]
    output = Path("artifacts/runs") / f"x25_forum_calibration-{digest}"
    output.mkdir()
    write_json(output / "preaudit_provenance.json", provenance)

    period = protocol["local_forum_calibration"]
    config = AuditConfig(**project["audit"])
    dataset = ConvoKitSubredditAdapter(
        Path(project["source"]),
        project["subreddits"],
        audit_config=config,
        source_rights_decision_id=project["source_rights_decision_id"],
        date_from=datetime.fromisoformat(period["from"]).replace(tzinfo=UTC),
        date_to=datetime.fromisoformat(period["to"]).replace(tzinfo=UTC),
    )
    candidates = [
        message.model_copy(update={"author_id": message.author_id.casefold()})
        for message in dataset.iter_messages()
        if message.author_id.casefold() in calibration_accounts
    ]
    print("Q2 metadata-bound messages loaded", len(candidates), flush=True)
    reference = development_messages(list(protocol["primary_cells"]))
    clean, overlap = remove_reference_duplicates(reference, candidates, config)
    dataset_id = "convokit_subreddit_x25_q2"
    audited = audit_messages(
        clean,
        dataset_id=dataset_id,
        author_id_semantics=dataset.author_id_semantics,
        config=config,
    )
    split = assign_authors(
        audited.eligible_authors,
        dataset_id=dataset_id,
        seed=project["seed"],
        fractions={"train": 0.0, "val": 1.0, "test": 0.0},
        input_fingerprint=messages_fingerprint(audited.clean_messages),
    )
    messages = apply_split(audited.clean_messages, split)
    pair_config = PairSamplerConfig(
        messages_per_side=(10, 25),
        questioned_sizes=(5,),
        strata=tuple(protocol["local_forum_strata"]),
    )
    pairs = sample_pairs(messages, split, pair_config, project["seed"])
    pair_counts = Counter(
        (
            pair.messages_per_side,
            pair.questioned_size or pair.messages_per_side,
            pair.stratum,
        )
        for pair in pairs.pairs
    )
    summary = {
        "eligible_accounts": len(audited.eligible_authors),
        "eligible_messages": len(messages),
        "messages_removed_for_cross_development_duplicates": overlap,
        "audit": audited.audit.model_dump(mode="json"),
        "pairs": {
            f"{known}/{questioned}/{stratum}": n
            for (known, questioned, stratum), n in pair_counts.items()
        },
        "within_stratum_shortfalls": pairs.shortfalls,
        "split_manifest_hash": split.manifest_hash,
        "pair_manifest_hash": pairs.manifest_hash,
    }
    write_json(LOCAL / "forum_q2_split_manifest.json", split.model_dump(mode="json"))
    write_json(LOCAL / "forum_q2_pair_manifest.json", pairs.model_dump(mode="json"))
    write_json(
        LOCAL / "forum_q2_clean_message_ids.json",
        sorted(message.message_id for message in messages),
    )
    write_json(output / "audit_summary.json", summary)
    write_checksums(output)
    print(
        output,
        "eligible accounts",
        summary["eligible_accounts"],
        "pairs",
        len(pairs.pairs),
        flush=True,
    )


if __name__ == "__main__":
    main()
