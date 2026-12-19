"""Verify and read the frozen forum-recheck aggregate artifacts from local Git."""

import hashlib
import json
import subprocess

COMMIT = "d9e735c1850d6b4a65b9c9837c068a6dc7b6eafe"
ANALYSES = "artifacts/analyses/"
RUN = "artifacts/runs/forum_recheck_fresh2016-4d8ed4fa-9a7b367b"


def git_read(path: str) -> bytes:
    return subprocess.check_output(["git", "show", f"{COMMIT}:{path}"])


def verified_json(directory, filename, read=git_read):
    checksums = read(f"{directory}/checksums.sha256").decode().splitlines()
    matching = [
        line.split()[0] for line in checksums if line.split() and line.split()[-1] == filename
    ]
    raw = read(f"{directory}/{filename}")
    if matching != [hashlib.sha256(raw).hexdigest()]:
        raise ValueError(f"Checksum mismatch or absent checksum for {directory}/{filename}")
    return json.loads(raw)


def summarize_rates(report):
    return {
        row["condition"]: {
            group: {
                "n_authors": values["n_authors"],
                "supports": values["supports"],
            }
            for group, values in row["different_author"].items()
        }
        for row in report["conditions"]
    }


def main():
    split = verified_json(ANALYSES + "forum_recheck_splits-6807534e", "report.json")
    pool = verified_json(ANALYSES + "forum_recheck_fresh_pool-e6525a57", "report.json")
    manifest = verified_json(RUN, "manifest.json")
    deployed = verified_json(ANALYSES + "forum_recheck-deployed-fresh2016-c46d83ed", "report.json")
    candidate = verified_json(
        ANALYSES + "forum_recheck-candidate-fresh2016-e9d17ce1", "report.json"
    )
    fresh = pool["fresh"]
    if (
        fresh["pair_manifest_hash"] != manifest["pair_manifest_hash"]
        or fresh["split_manifest_hash"] != manifest["split_manifest_hash"]
        or fresh["authors_per_split"]["test"] != manifest["test_author_count"]
    ):
        raise ValueError("Fresh-pool and scoring manifests disagree")
    print(
        json.dumps(
            {
                "status": "artifact_audit",
                "commit": COMMIT,
                "reported_author_sets_unchanged": split["author_sets_identical_per_split"],
                "pool": pool["fresh"]["authors_per_split"],
                "messages": pool["fresh"]["messages"],
                "messages_with_thread_id": pool["fresh"]["messages_with_thread_id"],
                "manifest": manifest,
                "deployed": summarize_rates(deployed),
                "candidate": summarize_rates(candidate),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
