"""Sample only public raw subreddit files and print aggregate metadata."""

import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path


def summarize(path, n=128):
    years = Counter()
    missing = Counter()
    seen = set()
    with path.open("rb") as stream:
        size = path.stat().st_size
        for i in range(n):
            position = i * size // n
            stream.seek(position)
            if position:
                stream.readline()
            line = stream.readline()
            if not line:
                continue
            row = json.loads(line)
            stamp = row.get("timestamp")
            if isinstance(stamp, (int, float)):
                years[datetime.fromtimestamp(stamp, UTC).year] += 1
            else:
                missing["timestamp"] += 1
            post = row.get("id")
            root = row.get("conversation_id") or row.get("root")
            author = row.get("speaker") or row.get("user")
            missing["post_id"] += not bool(post)
            missing["root_id"] += not bool(root)
            missing["author_id"] += not bool(author)
            missing["repeat_sampled_post_id"] += bool(post and post in seen)
            if post:
                seen.add(post)
    return {"sample_years": dict(sorted(years.items())), "metadata_counts": dict(missing)}


def main():
    root = Path("data/raw/convokit")
    results = {
        path.parent.name: summarize(path)
        for path in sorted(root.glob("subreddit-*/utterances.jsonl"))
    }
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
