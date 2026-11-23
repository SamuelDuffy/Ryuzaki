"""Character n-gram TF-IDF baseline (outline MODEL 0).

Each corpus becomes one document (its messages joined with "\\n"); the score is the
cosine of the two TF-IDF vectors. The vectorizer is fit on TRAIN messages only
(CLAUDE.md rule 2): `fit` rejects any message whose split is not "train".
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from typing import Literal

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer  # type: ignore[import-untyped]

from ..schemas import ComponentScore, Corpus, Message

Analyzer = Literal["char", "char_wb"]


class NotFittedError(RuntimeError):
    """Raised when scoring with a vectorizer that has not been fit on train data."""


def _corpus_doc(messages: Iterable[Message]) -> str:
    return "\n".join(m.text for m in messages)


class CharNgramTfidf:
    def __init__(
        self,
        analyzer: Analyzer = "char",
        ngram_range: tuple[int, int] = (2, 5),
        min_df: int = 1,
        max_features: int | None = None,
        sublinear_tf: bool = True,
        lowercase: bool = False,
    ) -> None:
        if analyzer not in ("char", "char_wb"):
            raise ValueError(f"analyzer must be 'char' or 'char_wb', got {analyzer!r}")
        lo, hi = ngram_range
        if not 1 <= lo <= hi:
            raise ValueError(f"invalid ngram_range {ngram_range}")
        self.analyzer: Analyzer = analyzer
        self.ngram_range = (lo, hi)
        # lowercase=False by default: capitalisation habits are a style signal.
        self._vec = TfidfVectorizer(
            analyzer=analyzer,
            ngram_range=(lo, hi),
            min_df=min_df,
            max_features=max_features,
            sublinear_tf=sublinear_tf,
            lowercase=lowercase,
            norm="l2",
            dtype=np.float64,
        )
        self._vocab_hash: str | None = None
        self.n_train_documents = 0

    @property
    def is_fitted(self) -> bool:
        return self._vocab_hash is not None

    @property
    def vocab_hash(self) -> str:
        if self._vocab_hash is None:
            raise NotFittedError("CharNgramTfidf has not been fit on training data")
        return self._vocab_hash

    @property
    def name(self) -> str:
        return f"char_ngram_tfidf_{self.analyzer}"

    @property
    def version(self) -> str:
        lo, hi = self.ngram_range
        return f"{self.analyzer}-{lo}-{hi}-vocab-{self.vocab_hash[:16]}"

    def fit(
        self, train_messages: Iterable[Message], group_by: Literal["author", "message"] = "author"
    ) -> CharNgramTfidf:
        """Fit vocabulary + IDF on TRAIN messages only.

        group_by="author" (default) makes one document per author, matching how corpora
        are scored; "message" uses each message as its own document.
        """
        msgs = list(train_messages)
        if not msgs:
            raise ValueError("cannot fit on zero messages")
        bad = sum(1 for m in msgs if m.split != "train")
        if bad:
            raise ValueError(f"fit received {bad} message(s) whose split is not 'train'")
        if group_by == "author":
            by_author: dict[str, list[Message]] = {}
            for m in msgs:
                by_author.setdefault(m.author_id, []).append(m)
            docs = [_corpus_doc(by_author[a]) for a in sorted(by_author)]
        else:
            docs = [m.text for m in msgs]
        self._vec.fit(docs)
        self.n_train_documents = len(docs)
        vocab = sorted(self._vec.vocabulary_.items(), key=lambda kv: kv[1])
        payload = {
            "analyzer": self.analyzer,
            "ngram_range": list(self.ngram_range),
            "vocab": [term for term, _ in vocab],
            "idf": [round(float(x), 10) for x in self._vec.idf_],
        }
        blob = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._vocab_hash = hashlib.sha256(blob).hexdigest()
        return self

    def score(self, corpus_a: Corpus, corpus_b: Corpus) -> ComponentScore:
        if not self.is_fitted:
            raise NotFittedError("CharNgramTfidf has not been fit on training data")
        mat = self._vec.transform([_corpus_doc(corpus_a.messages), _corpus_doc(corpus_b.messages)])
        a = np.asarray(mat[0].toarray()).ravel()
        b = np.asarray(mat[1].toarray()).ravel()
        # No in-vocabulary n-grams on one side: similarity is undefined (None), not 0.
        # Rows are L2-normalised, so the dot product is the cosine.
        defined = a.any() and b.any()
        raw = float(np.clip(np.dot(a, b), -1.0, 1.0)) if defined else None
        return ComponentScore(
            name=self.name,
            version=self.version,
            raw_score=raw,
            score_semantics="uncalibrated_similarity",
            n_windows=0,  # corpus-level document: no windows are used
            n_messages=len(corpus_a.messages) + len(corpus_b.messages),
        )
