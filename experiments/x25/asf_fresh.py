"""Audit fresh ASF direct 25+5 collections. This module has no scoring path."""

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from datetime import UTC, datetime
from email import policy
from email.parser import BytesHeaderParser
from email.utils import parseaddr
from pathlib import Path

import numpy as np
from textstyle_core.ingest.importers import _as_email, _import_email_messages
from textstyle_core.schemas import Message
from textstyle_eval.artifacts.io import sha256_file, write_json
from textstyle_eval.datasets.asf_lists import mostly_code
from textstyle_eval.datasets.audit import AuditConfig, audit_messages

from experiments.x25.asf_header_audit import (
    ROOT,
    alias_groups,
    assign_cross_project,
    exclusion_manifests,
    read_metadata,
)

PROTOCOL = Path(__file__).with_name("asf_fresh_protocol.json")
OLD_SCREEN = Path("docs/notes/X25-ASF-header-audit.json")
PRIVATE = Path("data/derived/x25/asf_fresh")
MEMBERSHIP = PRIVATE / "membership.json"
REPORT = Path("docs/notes/X25-ASF-fresh-audit.json")


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def archives() -> list[Path]:
    return sorted(ROOT.glob("*@*/*.mbox"))


def source_inventory() -> dict:
    return {str(path): [path.stat().st_size, path.stat().st_mtime_ns] for path in archives()}


def metadata() -> None:
    """Freeze selection at >=30 distinct header IDs before any message body decoding."""
    if MEMBERSHIP.exists():
        return
    excluded, trace = exclusion_manifests()
    names, projects, _, _, sources = read_metadata(excluded)
    units = alias_groups(names)
    excluded_units = {units.get(sender, sender) for sender in excluded}
    eligible = {
        sender: units.get(sender, sender)
        for sender, counts in projects.items()
        if counts.total() >= 30 and units.get(sender, sender) not in excluded_units
    }
    assert not set(eligible) & excluded
    assert not set(eligible.values()) & excluded_units
    for path, identity in trace["split_manifests"].items():
        assert sha256_file(Path(path)) == identity["sha256"]
    PRIVATE.mkdir(parents=True, exist_ok=True)
    scratch = MEMBERSHIP.with_suffix(".tmp")
    write_json(
        scratch,
        {
            "locked_at": datetime.now(UTC).isoformat(),
            "protocol_sha256": sha256_file(PROTOCOL),
            "older_header_audit_sha256": sha256_file(OLD_SCREEN),
            "raw_addresses": eligible,
            "prior_exclusions": len(excluded),
            "header_sources": sources,
            "source_inventory": source_inventory(),
            **trace,
        },
    )
    scratch.replace(MEMBERSHIP)
    print(
        "Headers frozen at 30 messages",
        len(eligible),
        "senders",
        len(set(eligible.values())),
        "units",
        flush=True,
    )


def retained_mbox_records(source: Path, allowed: set[str]):
    """Emit bodies only after the sender has passed the frozen membership check."""
    parser = BytesHeaderParser(policy=policy.default)
    with source.open("rb") as stream:
        header = None
        retained = None
        for raw in stream:
            if raw.startswith(b"From "):
                if retained is not None:
                    yield b"".join(retained)
                header, retained = [], None
            elif header is not None:
                header.append(raw)
                if raw in (b"\r\n", b"\n"):
                    try:
                        parsed = parser.parsebytes(b"".join(header))
                        sender = parseaddr(str(parsed.get("From") or ""))[1].lower()
                    except (ValueError, IndexError, KeyError):
                        sender = ""
                    if sender in allowed:
                        retained = header
                    header = None
            elif retained is not None:
                retained.append(raw)
        if retained is not None:
            yield b"".join(retained)


def clean_inputs(eligible: set[str]) -> tuple[list[Message], dict, Counter]:
    outputs = []
    timestamps = {}
    counts = Counter()
    seen_messages = set()
    for folder in sorted(ROOT.glob("*@*")):
        project = folder.name.split("@", 1)[1].split(".", 1)[0]
        raw = []
        for path in sorted(folder.glob("*.mbox")):
            raw.extend(_as_email(record) for record in retained_mbox_records(path, eligible))
        if not raw:
            continue
        counts["allowed_sender_raw_records"] += len(raw)
        parsed = _import_email_messages(raw, source_id=folder.name, config=None)
        counts["skipped_by_original_email_cleaning"] += parsed.n_unparsed_lines
        for msg in parsed.messages:
            assert msg.speaker in eligible
            if msg.timestamp_utc is None or not msg.source_message_id:
                counts["missing_timestamp_or_message_id"] += 1
                continue
            if mostly_code(msg.text):
                counts["mostly_code_or_logs"] += 1
                continue
            if msg.source_message_id in seen_messages:
                counts["repeated_source_message_id"] += 1
                continue
            seen_messages.add(msg.source_message_id)
            message_id = digest(msg.source_message_id)
            outputs.append(
                Message(
                    message_id=message_id,
                    author_id=msg.speaker,
                    conversation_id=digest(msg.conversation_id) if msg.conversation_id else None,
                    platform="email",
                    timestamp_utc=msg.timestamp_utc,
                    text=msg.text,
                    topic=project,
                )
            )
            timestamps[message_id] = msg.source_message_id
        print("Audited allowed senders from", folder.name, flush=True)
    return outputs, timestamps, counts


def summary_counts(values: list[int]) -> dict:
    if not values:
        return {}
    median, p95 = np.quantile(values, [0.5, 0.95])
    return {"min": min(values), "median": float(median), "p95": float(p95), "max": max(values)}


def classify(known: set[str], questioned: set[str]) -> str:
    if len(known | questioned) == 1:
        return "same_project"
    if not known & questioned:
        return "disjoint_projects"
    return "mixed_with_project_overlap"


def choose_samples(
    messages: list[Message], source_ids: dict, units: dict
) -> tuple[list[dict], dict]:
    by_sender = defaultdict(list)
    for message in messages:
        by_sender[message.author_id].append(message)
    one_per_unit = {}
    for sender in sorted(by_sender, key=lambda email: digest(f"X25e-v1/{email}")):
        if len(by_sender[sender]) >= 30:
            one_per_unit.setdefault(units[sender], sender)
    output = []
    totals = {}
    for unit, sender in sorted(one_per_unit.items()):
        sorted_msgs = sorted(
            by_sender[sender], key=lambda m: (m.timestamp_utc, source_ids[m.message_id])
        )
        a, b = sorted_msgs[:25], sorted_msgs[25:30]
        assert a[-1].timestamp_utc <= b[0].timestamp_utc
        assert len({m.message_id for m in a + b}) == 30
        a_topics, b_topics = {m.topic for m in a}, {m.topic for m in b}
        assert None not in a_topics | b_topics
        project_counts = Counter(m.topic for m in sorted_msgs)
        totals[unit] = {
            "same_project_possible_under_free_reordering": max(project_counts.values()) >= 30,
            "cross_project_possible_under_free_reordering": assign_cross_project(
                project_counts, 25, 5
            ),
            "total_messages": len(sorted_msgs),
        }
        output.append(
            {
                "unit_hash": digest(unit),
                "address_hash": digest(sender),
                "known_message_ids": [m.message_id for m in a],
                "questioned_message_ids": [m.message_id for m in b],
                "known_projects": sorted(a_topics),
                "questioned_projects": sorted(b_topics),
                "known_timestamp_first": a[0].timestamp_utc.isoformat(),
                "questioned_timestamp_last": b[-1].timestamp_utc.isoformat(),
                "positive_class": classify(a_topics, b_topics),
            }
        )
    return output, totals


def audit() -> None:
    spec = json.loads(MEMBERSHIP.read_text())
    assert spec["protocol_sha256"] == sha256_file(PROTOCOL)
    assert spec["older_header_audit_sha256"] == sha256_file(OLD_SCREEN)
    assert source_inventory() == spec["source_inventory"]
    excluded, _ = exclusion_manifests()
    for path, provenance in spec["split_manifests"].items():
        assert sha256_file(Path(path)) == provenance["sha256"]
    units = spec["raw_addresses"]
    assert not set(units) & excluded
    inputs, source_ids, pre_audit = clean_inputs(set(units))
    cleaned = audit_messages(
        inputs,
        dataset_id="asf_mailing_lists_x25e",
        author_id_semantics="Sender address with display-name alias split unit",
        config=AuditConfig(min_messages=30, min_tokens=0),
    )
    samples, totals = choose_samples(cleaned.clean_messages, source_ids, units)
    clean_by_id = {message.message_id: message for message in cleaned.clean_messages}
    known_lengths = [
        sum(len(clean_by_id[mid].text.split()) for mid in row["known_message_ids"])
        for row in samples
    ]
    questioned_lengths = [
        sum(len(clean_by_id[mid].text.split()) for mid in row["questioned_message_ids"])
        for row in samples
    ]
    per_project = {}
    for project in sorted({message.topic for message in cleaned.clean_messages}):
        known = {r["unit_hash"] for r in samples if r["known_projects"] == [project]}
        questioned = {r["unit_hash"] for r in samples if r["questioned_projects"] == [project]}
        per_project[project] = {
            "clean_messages": sum(m.topic == project for m in cleaned.clean_messages),
            "clean_senders": len(
                {m.author_id for m in cleaned.clean_messages if m.topic == project}
            ),
            "single_project_known_sides": len(known),
            "single_project_questioned_sides": len(questioned),
            "same_project_ordered_negative_candidates": len(known) * len(questioned)
            - len(known & questioned),
        }
    local = PRIVATE / "collections.json"
    write_json(local, samples)
    result = {
        "status": "Preparation and collection audit only.",
        "protocol_sha256": sha256_file(PROTOCOL),
        "membership_sha256": sha256_file(MEMBERSHIP),
        "collections_sha256": sha256_file(local),
        "header_min_messages": 30,
        "metadata_eligible_addresses": len(units),
        "metadata_eligible_alias_units": len(set(units.values())),
        "addresses_before_cleaning_but_after_header_filter": len({m.author_id for m in inputs}),
        "addresses_after_cleaning": len(cleaned.eligible_authors),
        "alias_units_after_cleaning": len(totals),
        "clean_messages_in_eligible_addresses": len(cleaned.clean_messages),
        "pre_audit_filters": dict(pre_audit),
        "audit": cleaned.audit.model_dump(mode="json"),
        "possible_positive_topics_under_free_reordering": {
            kind: sum(values[kind] for values in totals.values())
            for kind in (
                "same_project_possible_under_free_reordering",
                "cross_project_possible_under_free_reordering",
            )
        },
        "fixed_positive_topics": dict(Counter(row["positive_class"] for row in samples)),
        "per_project": per_project,
        "lengths_in_whitespace_words": {
            "individual_clean_messages": summary_counts(
                [len(m.text.split()) for m in cleaned.clean_messages]
            ),
            "known_collections": summary_counts(known_lengths),
            "questioned_collections": summary_counts(questioned_lengths),
        },
        "collection_date_min": min((row["known_timestamp_first"] for row in samples), default=None),
        "collection_date_max": max(
            (row["questioned_timestamp_last"] for row in samples), default=None
        ),
    }
    write_json(REPORT, result)
    print(REPORT, len(samples), "distinct chronological alias units", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["metadata", "audit"])
    if parser.parse_args().stage == "metadata":
        metadata()
    else:
        audit()
