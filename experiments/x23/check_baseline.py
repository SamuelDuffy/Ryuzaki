"""Verify reconstructed collections against the original cached LUAR predictions."""

import argparse
import gzip
import hashlib
import json
from pathlib import Path

import numpy as np
from textstyle_core.encoders import LuarEncoder
from textstyle_eval.runner.cache import CachingEncoder

ROOT = Path("data/derived/x23")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--genres", nargs="+", default=["sms", "irc", "email", "forum"])
    parser.add_argument("--output", type=Path, default=ROOT / "baseline_check.json")
    args = parser.parse_args()
    enc = CachingEncoder(LuarEncoder(), Path("data/cache/embeddings"))
    report = {}
    for genre in args.genres:
        with gzip.open(ROOT / f"{genre}.json.gz", "rt") as f:
            data = json.load(f)
        errors = []
        misses = 0
        for pair in data["pairs"]:
            vectors = []
            for side in ("a", "b"):
                digest = hashlib.sha256(f"{enc.name}@{enc.revision}".encode())
                for message_id in pair[f"ids_{side}"]:
                    digest.update(b"\x1e")
                    digest.update(data["messages"][message_id].encode())
                vector = enc._store.get(digest.hexdigest())
                if vector is None:
                    misses += 1
                    break
                vectors.append(vector)
            if len(vectors) == 2:
                a, b = vectors
                score = float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b)))
                errors.append(abs(score - pair["raw_score"]))
        max_error = max(errors, default=float("inf"))
        report[genre] = {
            "pairs_checked": len(errors),
            "cache_misses": misses,
            "max_abs_error": max_error,
        }
        print(genre, report[genre], flush=True)
        assert misses == 0 and max_error < 1e-5, "baseline/input mismatch"
    args.output.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
