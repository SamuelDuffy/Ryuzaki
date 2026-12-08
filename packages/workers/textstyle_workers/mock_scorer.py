"""A Scorer stand-in that only sleeps. It produces no score (raw_score=None) by design,
so nothing downstream can mistake its output for a real measurement."""

from __future__ import annotations

import time

from textstyle_core.schemas import ComponentScore, Corpus


class SleepingMockScorer:
    name = "mock_sleep"
    version = "0"

    def __init__(self, delay_s: float = 0.1) -> None:
        self.delay_s = delay_s

    def score(self, corpus_a: Corpus, corpus_b: Corpus) -> ComponentScore:  # noqa: ARG002 (mock)
        time.sleep(self.delay_s)
        return ComponentScore(
            name=self.name,
            version=self.version,
            raw_score=None,
            score_semantics="uncalibrated_similarity",
            n_windows=0,
        )
