"""Verify the X25 development screens against their protocol and saved predictions."""

import argparse
import gzip
import json
from pathlib import Path

import pandas as pd
from textstyle_eval.artifacts.io import check_checksums, sha256_file

from experiments.x23.analyze import ROOT
from experiments.x25.expand import SOURCES, recombine
from experiments.x25.screen import PROTOCOL, author_fold, evaluate, routes_for


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--recompute-pairs", action="store_true")
    args = parser.parse_args()
    assert not check_checksums(args.run)
    report = json.loads((args.run / "report.json").read_text())
    protocol = report["protocol"]
    config = protocol["cv"]
    genres = list(protocol["primary_cells"])
    assert report["protocol_freeze"]["protocol_sha256"] == sha256_file(PROTOCOL)
    folds = report["fold_metrics"]
    for name, routing in report["routes"].items():
        assert routes_for(name, folds, genres, config) == routing
    if "expanded_protocol" in report:
        predictions = pd.read_parquet(args.run / "predictions.parquet")
        assert set(predictions.half) == {"development"}
        assert not predictions.duplicated(["genre", "pair_id"]).any()

        def fold_for(author):
            return author_fold(author, config["folds"])

        assert (predictions.author_a.map(fold_for) == predictions.fold).all()
        assert (predictions.author_b.map(fold_for) == predictions.fold).all()
        scores = ["luar", *report["routes"]]
        for fold, rows in predictions.groupby("fold"):
            assert evaluate(rows, scores, genres, protocol) == folds[fold]
        new = predictions[predictions.pair_id.str.startswith("x25b:")]
        assert new.groupby("genre").size().to_dict() == report["generated_negatives"]
        if args.recompute_pairs:
            for genre in SOURCES:
                with gzip.open(ROOT / f"{genre}.json.gz", "rt") as stream:
                    source = json.load(stream)
                regenerated = pd.DataFrame(recombine(genre, source, fold_for))
                saved = new.loc[new.genre == genre]
                comparison = ["pair_id", "author_a", "author_b", "label", "stratum"]
                for field in ("author_a", "author_b"):
                    regenerated[field] = genre + "/" + regenerated[field]
                pd.testing.assert_frame_equal(
                    saved[comparison].sort_values("pair_id").reset_index(drop=True),
                    regenerated[comparison].sort_values("pair_id").reset_index(drop=True),
                    check_exact=True,
                )
    print("OK checksums, protocol, development routing and available saved predictions")


if __name__ == "__main__":
    main()
