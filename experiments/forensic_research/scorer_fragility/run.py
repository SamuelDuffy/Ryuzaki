"""Controlled synthetic removals through the production LUAR pipeline."""

import hashlib
import json
from pathlib import Path

from textstyle_api.scoring_wiring import LuarPipeline
from textstyle_core.encoders.luar import REVISION, WEIGHTS_SHA256
from textstyle_core.ingest.importers import import_discord, import_telegram
from textstyle_core.ingest.prepare import prepare_corpus
from textstyle_core.quality.report import assess_quality
from textstyle_core.windows import build_windows

FIXTURES = Path("tests/fixtures/synthetic_only/bench_demo")
BUNDLE = Path("data/models/profile-luar-1668bbdc.pkl")


def removal_indices(size, count, method):
    if method == "prefix":
        return tuple(range(count))
    if method == "suffix":
        return tuple(range(size - count, size))
    return tuple(i * (size - 1) // (count - 1) for i in range(count))


def score(pipeline, known, questioned):
    windows = build_windows(questioned.messages, corpus_id=questioned.corpus_id).windows
    quality = assess_quality(questioned.messages, n_windows=len(windows))
    result = pipeline(known.corpus, known.quality, questioned, quality, declared_register="forum")
    return {
        "decision": result.decision,
        "reason": result.abstention_reason,
        "log10_lr": result.log10_likelihood_ratio,
        "components": [{"name": x.name, "score": x.raw_score} for x in result.components],
        "population": result.calibration_population,
    }


def main():
    fixture_meta = json.loads((FIXTURES / "ground_truth.json").read_text())
    fixture_hashes = {
        name: hashlib.sha256((FIXTURES / name).read_bytes()).hexdigest()
        for name in ("harbour-crew-discord.json", "harbour-tips-telegram.json")
    }
    assert all(value == fixture_meta["files_sha256"][key] for key, value in fixture_hashes.items())
    discord, telegram = fixture_hashes
    known = prepare_corpus(
        import_discord((FIXTURES / discord).read_text(), source_id="A"),
        "Bob",
        corpus_id="A",
        author_slot="A",
        author_id="A",
        platform="discord",
    )
    questioned = import_telegram((FIXTURES / telegram).read_text(), source_id="B")
    pipeline = LuarPipeline.from_bundle(BUNDLE)
    columns = []
    for case, account in (("same_writer", "bobby_tides"), ("different_writer", "nightjar")):
        prepared = prepare_corpus(
            questioned,
            account,
            corpus_id="B",
            author_slot="B",
            author_id=account,
            platform="telegram",
        )
        corpus = prepared.corpus
        columns.append(
            {
                "truth": case,
                "selection": "full",
                "messages": len(corpus.messages),
                **score(pipeline, known, corpus),
            }
        )
        for count in (25, 20, 10, 5, 4):
            assert len(corpus.messages) > count
            for method in ("prefix", "suffix", "even"):
                retained = removal_indices(len(corpus.messages), count, method)
                cut = corpus.model_copy(
                    update={"messages": tuple(corpus.messages[i] for i in retained)}
                )
                columns.append(
                    {
                        "truth": case,
                        "selection": method,
                        "messages": count,
                        **score(pipeline, known, cut),
                    }
                )
    print(
        json.dumps(
            {
                "synthetic_only": True,
                "profile_bundle": str(BUNDLE),
                "profile_sha256": hashlib.sha256(BUNDLE.read_bytes()).hexdigest(),
                "encoder_revision": REVISION,
                "expected_weights_sha256": WEIGHTS_SHA256,
                "fixture_sha256": fixture_hashes,
                "known_messages": len(known.corpus.messages),
                "assumed_register": "forum",
                "runs": columns,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
