"""Count later ConvoKit candidate authors from dates, account IDs and utterance IDs."""

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path

import yaml
from textstyle_eval.artifacts.io import write_json
from textstyle_eval.datasets.audit import AuditConfig, is_bot_or_deleted

CONFIG = Path("packages/eval/textstyle_eval/datasets/configs/convokit_subreddit_q.yaml")
SPLIT = Path("data/derived/convokit_subreddit/seed-13/split_manifest.json")
ORIGINAL_RUN = Path("artifacts/runs/w3a_reddit_train-833970de-728df6a3/manifest.json")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--membership", type=Path)
    args = parser.parse_args()
    config = yaml.safe_load(CONFIG.read_text())
    split = json.loads(SPLIT.read_text())
    original = json.loads(ORIGINAL_RUN.read_text())
    assert split["manifest_hash"] == original["split_manifest_hash"]
    excluded = {author.casefold() for authors in split["authors"].values() for author in authors}
    q1_start = datetime.fromisoformat(str(config["date_range"]["from"])).replace(tzinfo=UTC)
    q2_start = datetime.fromisoformat(str(config["date_range"]["to"])).replace(tzinfo=UTC)
    q3_start = datetime(2018, 7, 1, tzinfo=UTC)
    q4_start = datetime(2018, 10, 1, tzinfo=UTC)
    start, middle, boundary, end = (
        date.timestamp() for date in (q1_start, q2_start, q3_start, q4_start)
    )
    audit = AuditConfig()
    q1_accounts = set()
    q2_accounts = set()
    seen_ids = set()
    counts: dict[str, dict[str, Counter[str]]] = {
        quarter: defaultdict(Counter) for quarter in ("2018Q2", "2018Q3")
    }
    source_hashes = {}
    for subreddit in config["subreddits"]:
        source = Path(config["source"]) / f"subreddit-{subreddit}" / "utterances.jsonl"
        digest = hashlib.sha256()
        with source.open("rb") as stream:
            for line in stream:
                digest.update(line)
                if not line.strip():
                    continue
                record = json.loads(line)
                timestamp = record.get("timestamp")
                if timestamp is None or timestamp == "":
                    continue
                try:
                    time = float(timestamp)
                except (TypeError, ValueError):
                    continue
                if not start <= time < end:
                    continue
                author = record.get("speaker", record.get("user"))
                uid = record.get("id")
                if not author or not uid:
                    continue
                author = str(author)
                account = author.casefold()
                if time < middle:
                    q1_accounts.add(account)
                    continue
                if time < boundary:
                    q2_accounts.add(account)
                if account in excluded or is_bot_or_deleted(author, audit):
                    continue
                if uid in seen_ids:
                    continue
                seen_ids.add(uid)
                quarter = "2018Q2" if time < boundary else "2018Q3"
                counts[quarter][subreddit][account] += 1
        source_hashes[str(source)] = digest.hexdigest()

    minimum = config["audit"]["min_messages"]
    results = {}
    membership = {}
    for quarter, communities in counts.items():
        all_counts: Counter[str] = Counter()
        for community in communities.values():
            all_counts.update(community)
        selectors = {
            "absent_from_original_split_manifest": set(all_counts),
            "also_unobserved_in_original_q1_raw_metadata": set(all_counts) - q1_accounts,
        }
        if quarter == "2018Q3":
            selectors["unobserved_in_original_q1_or_calibration_q2_raw_metadata"] = (
                set(all_counts) - q1_accounts - q2_accounts
            )
        population = (
            set(all_counts) - q1_accounts - q2_accounts
            if quarter == "2018Q3"
            else set(all_counts) - q1_accounts
        )
        membership[quarter] = sorted(
            author for author in population if all_counts[author] >= minimum
        )
        results[quarter] = {}
        for name, accounts in selectors.items():
            results[quarter][name] = {
                "accounts": len(accounts),
                "accounts_meeting_minimum_message_count": sum(
                    all_counts[account] >= minimum for account in accounts
                ),
                "accounts_meeting_minimum_in_one_subreddit": {
                    sub: sum(n >= minimum and account in accounts for account, n in counter.items())
                    for sub, counter in communities.items()
                },
            }
    write_json(
        args.output,
        {
            "split_manifest_sha256": split["manifest_hash"],
            "source_sha256": source_hashes,
            "original_split_counts": {name: len(data) for name, data in split["authors"].items()},
            "min_messages_for_metadata_count": minimum,
            "minimum_counts_are_pre_audit_upper_bounds": True,
            "coverage": {
                "2018Q2": ["2018-04-01", "2018-07-01"],
                "2018Q3": ["2018-07-01", "2018-10-01"],
            },
            "counts": results,
        },
    )
    if args.membership is not None:
        write_json(args.membership, membership)


if __name__ == "__main__":
    main()
