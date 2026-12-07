"""Freeze X25c inputs and reconstruct the authorized local temporal cohorts."""

import argparse
import gzip
import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import yaml
from textstyle_core.schemas import Message
from textstyle_eval.artifacts.io import check_checksums, sha256_file, write_json
from textstyle_eval.datasets.audit import AuditConfig, audit_messages
from textstyle_eval.datasets.convokit_subreddit import ConvoKitSubredditAdapter
from textstyle_eval.pairs import PairManifest, PairSamplerConfig, sample_pairs
from textstyle_eval.splits import SplitManifest, apply_split, assign_authors, messages_fingerprint

from experiments.x23.cohort_metadata import CONFIG, SPLIT
from experiments.x23.diagnose import BASE
from experiments.x25.prepare_calibration import (
    LOCAL,
    MEMBERSHIP,
    METADATA,
    development_messages,
    remove_reference_duplicates,
)

PROTOCOL = Path(__file__).with_name("temporal_protocol.json")
FREEZE = Path(__file__).with_name("temporal_freeze.json")
TEMPORAL = LOCAL / "temporal"


def thresholds_run() -> Path:
    return Path("artifacts/runs") / f"x25c_q2_thresholds-{sha256_file(PROTOCOL)[:8]}"


def freeze_inputs() -> None:
    protocol = json.loads(PROTOCOL.read_text())
    original = Path(protocol["calibration"]["source"])
    assert not check_checksums(original)
    x25_report = Path("artifacts/runs/x25b_expanded_screen-60a669b5/report.json")
    q2_provenance = json.loads((original / "preaudit_provenance.json").read_text())
    assert q2_provenance["membership_sha256"] == sha256_file(MEMBERSHIP)
    assert q2_provenance["metadata_sha256"] == sha256_file(METADATA)
    assert protocol["calibration"]["audit_summary_sha256"] == sha256_file(
        original / "audit_summary.json"
    )
    for candidate in ("x23", "x25"):
        config = protocol["comparators"][candidate]
        assert sha256_file(Path(config["checkpoint"])) == config["sha256"]
    primary = protocol["comparators"]["x23"]
    assert sha256_file(Path(primary["plda"])) == primary["plda_sha256"]
    metadata = json.loads(METADATA.read_text())
    for name, expected in metadata["source_sha256"].items():
        assert sha256_file(Path(name)) == expected
    paths = (
        PROTOCOL,
        CONFIG,
        SPLIT,
        MEMBERSHIP,
        METADATA,
        x25_report,
        original / "audit_summary.json",
        original / "preaudit_provenance.json",
        LOCAL / "forum_q2_clean_message_ids.json",
        LOCAL / "forum_q2_pair_manifest.json",
        LOCAL / "forum_q2_split_manifest.json",
        Path("docs/dataset_cards/convokit_subreddit.md"),
    )
    freeze = {
        "frozen_at": datetime.now(UTC).isoformat(),
        "inputs_sha256": {str(path): sha256_file(path) for path in paths},
        "feature_schema": {
            "x23": [*BASE, "plda"],
            "x25": json.loads(x25_report.read_text())["feature_sets"]["distribution"],
            "x25_genre_order": ["sms", "irc", "email", "forum"],
        },
    }
    with FREEZE.open("x", encoding="utf-8") as stream:
        json.dump(freeze, stream, indent=2)
        stream.write("\n")


def load_freeze() -> tuple[dict, dict]:
    freeze = json.loads(FREEZE.read_text())
    for filename, expected in freeze["inputs_sha256"].items():
        assert sha256_file(Path(filename)) == expected
    return json.loads(PROTOCOL.read_text()), freeze


def validate_threshold_lock(protocol: dict) -> None:
    run = thresholds_run()
    assert not check_checksums(run), "Q3 requires a complete frozen Q2 threshold artifact"
    lock = json.loads((run / "thresholds.json").read_text())
    assert lock["protocol_sha256"] == sha256_file(PROTOCOL)
    assert lock["freeze_sha256"] == sha256_file(FREEZE)
    cells = [protocol["pair_cells"]["primary"], *protocol["pair_cells"]["secondary"]]
    for known, questioned in cells:
        assert set(lock["thresholds"][f"{known}/{questioned}"]) == set(protocol["comparators"])


def adapter(dates: list[str], project: dict, audit: AuditConfig) -> ConvoKitSubredditAdapter:
    start, end = [datetime.fromisoformat(date).replace(tzinfo=UTC) for date in dates]
    return ConvoKitSubredditAdapter(
        Path(project["source"]),
        project["subreddits"],
        audit_config=audit,
        source_rights_decision_id=project["source_rights_decision_id"],
        date_from=start,
        date_to=end,
    )


def q2_clean(
    protocol: dict, project: dict, audit: AuditConfig
) -> tuple[list[Message], PairManifest]:
    ids = set(json.loads((LOCAL / "forum_q2_clean_message_ids.json").read_text()))
    split = SplitManifest.model_validate_json((LOCAL / "forum_q2_split_manifest.json").read_text())
    manifest = PairManifest.model_validate_json((LOCAL / "forum_q2_pair_manifest.json").read_text())
    source = Path(protocol["calibration"]["source"]) / "audit_summary.json"
    summary = json.loads(source.read_text())
    assert manifest.manifest_hash == summary["pair_manifest_hash"]
    assert split.manifest_hash == manifest.split_manifest_hash == summary["split_manifest_hash"]
    messages = []
    for message in adapter(protocol["calibration"]["dates"], project, audit).iter_messages():
        if message.message_id in ids:
            messages.append(message.model_copy(update={"author_id": message.author_id.casefold()}))
    assert len(messages) == len(ids)
    assert messages_fingerprint(messages) == split.input_fingerprint
    return messages, manifest


def q3_clean(
    protocol: dict, project: dict, audit: AuditConfig, q2: list[Message]
) -> tuple[list[Message], PairManifest, dict]:
    for filename, expected in json.loads(METADATA.read_text())["source_sha256"].items():
        assert sha256_file(Path(filename)) == expected
    cohorts = json.loads(MEMBERSHIP.read_text())
    eligible = set(cohorts["2018Q3"])
    q1 = json.loads(SPLIT.read_text())["authors"]
    original = {name.casefold() for accounts in q1.values() for name in accounts}
    assert not eligible & (original | set(cohorts["2018Q2"]) | {m.author_id for m in q2})
    source = adapter(protocol["confirmation"]["dates"], project, audit)
    candidates = [
        message.model_copy(update={"author_id": message.author_id.casefold()})
        for message in source.iter_messages()
        if message.author_id.casefold() in eligible
    ]
    assert not {m.message_id for m in candidates} & {m.message_id for m in q2}
    reference = [*development_messages(["sms", "irc", "email", "forum"]), *q2]
    remaining, n_removed = remove_reference_duplicates(reference, candidates, audit)
    dataset_id = "convokit_subreddit_x25c_q3"
    audited = audit_messages(
        remaining,
        dataset_id=dataset_id,
        author_id_semantics=source.author_id_semantics,
        config=audit,
    )
    split = assign_authors(
        audited.eligible_authors,
        dataset_id=dataset_id,
        seed=project["seed"],
        fractions={"train": 0.0, "val": 1.0, "test": 0.0},
        input_fingerprint=messages_fingerprint(audited.clean_messages),
    )
    messages = apply_split(audited.clean_messages, split)
    q2_config = PairManifest.model_validate_json(
        (LOCAL / "forum_q2_pair_manifest.json").read_text()
    ).config
    pair_config = PairSamplerConfig(
        messages_per_side=(10, 25),
        questioned_sizes=(5,),
        strata=tuple(protocol["pair_strata"]),
    )
    assert pair_config == q2_config
    manifest = sample_pairs(messages, split, pair_config, project["seed"])
    summary = {
        "metadata_eligible_accounts": len(eligible),
        "eligible_accounts": len(audited.eligible_authors),
        "eligible_messages": len(messages),
        "removed_duplicates_against_q2_or_development": n_removed,
        "audit": audited.audit.model_dump(mode="json"),
        "shortfalls": manifest.shortfalls,
    }
    write_json(TEMPORAL / "q3_split_manifest.json", split.model_dump(mode="json"))
    write_json(TEMPORAL / "q3_pair_manifest.json", manifest.model_dump(mode="json"))
    return messages, manifest, summary


def prepare(cohort: str) -> None:
    protocol, _ = load_freeze()
    if cohort == "q3":
        validate_threshold_lock(protocol)
    destination = TEMPORAL / f"{cohort}.json.gz"
    if destination.is_file():
        return
    TEMPORAL.mkdir(parents=True, exist_ok=True)
    project = yaml.safe_load(CONFIG.read_text())
    audit = AuditConfig(**project["audit"])
    q2, manifest = q2_clean(protocol, project, audit)
    if cohort == "q2":
        messages = q2
        summary = json.loads(
            (Path(protocol["calibration"]["source"]) / "audit_summary.json").read_text()
        )
    else:
        messages, manifest, summary = q3_clean(protocol, project, audit, q2)
    by_id = {message.message_id: message for message in messages}
    cells = [protocol["pair_cells"]["primary"], *protocol["pair_cells"]["secondary"]]
    records = [
        pair
        for pair in manifest.pairs
        if [pair.messages_per_side, pair.questioned_size or pair.messages_per_side] in cells
    ]
    assert set(pair.stratum for pair in records) <= set(protocol["pair_strata"])
    for pair in records:
        left, right = (
            {by_id[mid].topic for mid in ids} for ids in (pair.message_ids_a, pair.message_ids_b)
        )
        if pair.stratum == "positive_cross_topic":
            assert not left & right
        else:
            assert len(left) == 1 and left == right
    required = {mid for pair in records for mid in (*pair.message_ids_a, *pair.message_ids_b)}
    temporary = destination.with_suffix(".tmp")
    with gzip.open(temporary, "wt") as stream:
        json.dump(
            {
                "messages": {mid: by_id[mid].text for mid in sorted(required)},
                "pairs": [pair.model_dump(mode="json") for pair in records],
                "summary": summary,
                "manifest_hash": manifest.manifest_hash,
                "protocol_sha256": sha256_file(PROTOCOL),
            },
            stream,
        )
    temporary.replace(destination)
    collections = {ids for p in records for ids in (p.message_ids_a, p.message_ids_b)}
    print(cohort, "pairs", len(records), "collections", len(collections), "messages", len(required))
    for counts, total in sorted(
        Counter(
            (p.messages_per_side, p.questioned_size or p.messages_per_side, p.stratum)
            for p in records
        ).items()
    ):
        print(cohort, counts, total)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["freeze", "q2", "q3"])
    stage = parser.parse_args().stage
    if stage == "freeze":
        freeze_inputs()
    else:
        prepare(stage)
