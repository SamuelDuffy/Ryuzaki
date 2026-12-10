"""Screen approved ASF archive metadata for authors absent from prior splits."""

import argparse
import json
from collections import Counter, defaultdict
from datetime import UTC
from email import policy
from email.parser import BytesHeaderParser
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path

from textstyle_core.ingest.importers import _thread_id
from textstyle_eval.artifacts.io import sha256_file, write_json
from textstyle_eval.datasets.asf_lists import is_automated, normalise_display_name

ROOT = Path("data/raw/asf_lists")
DERIVED = Path("data/derived")
RUNS = Path("artifacts/runs")


def headers(path: Path):
    """Yield exactly the RFC header blocks. Body lines are skipped as bytes."""
    with path.open("rb") as stream:
        block = None
        for raw in stream:
            if raw.startswith(b"From "):
                if block:
                    yield b"".join(block)
                block = []
            elif block is not None:
                if raw in (b"\n", b"\r\n"):
                    if block:
                        yield b"".join(block)
                    block = None
                else:
                    block.append(raw)
        if block:
            yield b"".join(block)


def exclusion_manifests() -> tuple[set[str], dict]:
    asf = sorted((DERIVED / "asf_mailing_lists").glob("*/split_manifest.json"))
    enron = sorted((DERIVED / "enron_email").glob("*/split_manifest.json"))
    assert asf and enron
    authors = set()
    known_hashes = set()
    trace = {}
    for path in [*asf, *enron]:
        split = json.loads(path.read_text())
        authors.update(address.lower() for ids in split["authors"].values() for address in ids)
        known_hashes.add(split["manifest_hash"])
        trace[str(path)] = {
            "manifest_hash": split["manifest_hash"],
            "sha256": sha256_file(path),
            "authors_per_split": {
                partition: len(ids) for partition, ids in split["authors"].items()
            },
            "addresses_with_split_units": len(split.get("split_units") or {}),
        }
    asf_runs = {}
    for path in sorted(RUNS.glob("*/manifest.json")):
        run = json.loads(path.read_text())
        if (
            "asf" not in path.parent.name.lower()
            and "asf_mailing_lists" not in json.dumps(run).lower()
        ):
            continue
        linked = {run.get(key) for key in ("split_manifest_hash", "fit_split_manifest_hash")}
        linked.discard(None)
        assert linked <= known_hashes, (
            f"ASF run has an uncovered split manifest: {path.parent.name}"
        )
        asf_runs[path.parent.name] = sorted(linked)
    return authors, {"split_manifests": trace, "matched_asf_runs": asf_runs}


def alias_groups(names: dict[str, set[str]]) -> dict[str, str]:
    """Conservatively link all addresses connected by an observed full display name."""
    by_name = defaultdict(set)
    for address, aliases in names.items():
        for name in aliases:
            by_name[name].add(address)
    units = {}
    for address in sorted(names):
        if address in units:
            continue
        unseen = {address}
        seen_names = set()
        while unseen:
            member = unseen.pop()
            units[member] = address
            for name in names[member] - seen_names:
                unseen.update(by_name[name] - units.keys())
                seen_names.add(name)
    return units


def read_metadata(excluded: set[str]) -> tuple[dict, dict, dict, dict, dict]:
    parser = BytesHeaderParser(policy=policy.default)
    names = defaultdict(set)
    projects = defaultdict(Counter)
    threads = defaultdict(Counter)
    years = defaultdict(Counter)
    seen_identity = set()
    metadata_by_list = {}
    for folder in sorted(ROOT.iterdir()):
        if not folder.is_dir() or "@" not in folder.name:
            continue
        project = folder.name.split("@", 1)[1].split(".", 1)[0]
        paths = sorted(folder.glob("*.mbox"))
        metadata_by_list[folder.name] = {
            "archive_months": len(paths),
            "first_month": paths[0].stem,
            "last_month": paths[-1].stem,
        }
        for source in paths:
            year = source.stem[:4]
            for raw in headers(source):
                try:
                    message = parser.parsebytes(raw)
                    name, sender = parseaddr(str(message.get("From") or ""))
                except (ValueError, IndexError, KeyError):
                    continue
                sender = sender.lower()
                if not sender or "@" not in sender or is_automated(sender):
                    continue
                name_key = normalise_display_name(name) if name else None
                if name_key:
                    names[sender].add(name_key)
                if sender in excluded:
                    continue
                try:
                    mid = str(message.get("Message-ID") or "").strip()
                    thread = _thread_id(message)
                except (ValueError, IndexError, KeyError):
                    continue
                if not mid or mid in seen_identity:
                    continue
                seen_identity.add(mid)
                projects[sender][project] += 1
                if thread:
                    threads[(folder.name, thread)][sender] += 1
                try:
                    date = parsedate_to_datetime(str(message.get("Date")))
                    calendar_year = date.astimezone(UTC).year if date.tzinfo else date.year
                except (AttributeError, TypeError, ValueError, IndexError, OverflowError):
                    calendar_year = int(year)
                years[sender][calendar_year if 2015 <= calendar_year <= 2019 else int(year)] += 1
        print("Completed header metadata", folder.name, len(paths), "archive months", flush=True)
    return names, projects, threads, years, metadata_by_list


def assign_cross_project(counts: Counter, known: int, questioned: int) -> bool:
    total = counts.total()
    counts = list(counts.values())
    possible = {0}
    for n in counts:
        possible.update({n + so_far for so_far in possible})
    return any(known <= n <= total - questioned for n in possible)


def negative_pool(pools: dict, allowed: set[str], units: dict, known: int, questioned: int) -> dict:
    areas = 0
    ordered = 0
    anchors = set()
    for counts in pools.values():
        known_senders = {sender for sender, n in counts.items() if n >= known and sender in allowed}
        questioned_units = {
            units.get(sender, sender)
            for sender, n in counts.items()
            if n >= questioned and sender in allowed
        }
        candidates = [
            sender for sender in known_senders if questioned_units - {units.get(sender, sender)}
        ]
        if candidates:
            areas += 1
            ordered += len(candidates) * (len(questioned_units) - 1)
            anchors.update(candidates)
    return {
        "areas_with_candidates": areas,
        "known_sender_count": len(anchors),
        "ordered_known_sender_to_questioned_unit_combinations": ordered,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    excluded, trace = exclusion_manifests()
    names, projects, threads, years, source_lists = read_metadata(excluded)
    units = alias_groups(names)
    excluded_units = {units.get(sender, sender) for sender in excluded}
    allowed = {sender for sender in projects if units.get(sender, sender) not in excluded_units}
    eligibility = {sender for sender in allowed if projects[sender].total() >= 40}
    project_pool = defaultdict(Counter)
    for sender in eligibility:
        for project, count in projects[sender].items():
            project_pool[project][sender] = count
    geometry = {}
    for policy_name, questioned in (("original25x25_then5", 25), ("direct25x5", 5)):
        same_pos = {
            sender for sender in eligibility if max(projects[sender].values()) >= 25 + questioned
        }
        cross_pos = {
            sender
            for sender in eligibility
            if assign_cross_project(projects[sender], 25, questioned)
        }
        positive = same_pos | cross_pos
        geometry[policy_name] = {
            "positive_candidate_senders": len(positive),
            "positive_candidate_alias_units": len(
                {units.get(sender, sender) for sender in positive}
            ),
            "same_project_positive_senders": len(same_pos),
            "cross_project_positive_senders": len(cross_pos),
            "same_project_negative_pool": negative_pool(
                project_pool, eligibility, units, 25, questioned
            ),
            "same_list_thread_negative_pool": negative_pool(
                threads, eligibility, units, 25, questioned
            ),
        }
    result = {
        "scope": "Header-only counts after excluding prior addresses and display-name links.",
        "program_sha256": sha256_file(Path(__file__)),
        "prior_address_exclusions": len(excluded),
        "additional_senders_excluded_by_display_name_links": len(projects) - len(allowed),
        "retained_addresses_with_at_least_40_message_ids": len(eligibility),
        "retained_observed_alias_units_with_at_least_40_message_ids": len(
            {units.get(sender, sender) for sender in eligibility}
        ),
        "eligible_sender_counts_by_year": {
            year: sum(year in years[sender] for sender in eligibility) for year in range(2015, 2020)
        },
        "message_id_counts_by_project_for_eligible_senders": {
            project: counts.total() for project, counts in sorted(project_pool.items())
        },
        "geometries": geometry,
        "source_lists": source_lists,
        **trace,
    }
    write_json(args.output, result)
    print(args.output, flush=True)


if __name__ == "__main__":
    main()
