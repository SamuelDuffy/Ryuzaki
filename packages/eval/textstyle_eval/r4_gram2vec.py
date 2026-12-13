"""R4: Gram2vec and registry feature vectors for message collections, z-scored against a
train-only background. Research code (docs/notes/R4.md); not on the product path.

Gram2vec (github eric-sclafani/gram2vec) and spaCy are NOT project dependencies. Run with e.g.
    uv run --with spacy==3.8.7 --with <en_core_web_lg-3.8.0 wheel> --with <gram2vec checkout> \
        --with demoji python scripts/r4_gram2vec_eval.py
Only `extract_messages` needs them; pooling, z-scoring and explanations are plain numpy so a
cached feature matrix (no text) can be reused without spaCy (e.g. by R5).

Per message we keep RAW counts (one column per Gram2vec vocabulary item, plus the token count)
and the registry's (numerator, denominator) per feature. A side (a collection of messages) is
pooled from those counts and normalised the way Gram2vec normalises one document, except that
`num_tokens` becomes mean tokens per message so a 5-message side is comparable to a 25-message
one. Messages are parsed one at a time, so sentence boundaries never cross messages.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray
from textstyle_core.features import FEATURES
from textstyle_core.features.registry import extract_message

# Gram2vec's default config (letters off). Families normalised per token, as in Gram2vec.
G2V_FAMILIES = (
    "pos_unigrams",
    "pos_bigrams",
    "func_words",
    "punctuation",
    "emojis",
    "dep_labels",
    "morph_tags",
    "sentences",
)
PER_TOKEN = {"emojis", "punctuation", "func_words", "sentences"}
SENTENCE_PATTERNS = (
    "it-cleft",
    "pseudo-cleft",
    "all-cleft",
    "there-cleft",
    "if-because-cleft",
    "passive",
    "subj-relcl",
    "obj-relcl",
    "tag-question",
    "coordinate-clause",
)
REG_NAMES = tuple(f.name for f in FEATURES)
REG_POOLED = np.array(["pooled" in f.aggregations for f in FEATURES])
REG_GROUP = {f.name: f.group for f in FEATURES}


def hash_id(dataset: str, message_id: str, salt: str = "r4") -> str:
    return hashlib.sha256(f"{salt}\x1f{dataset}\x1f{message_id}".encode()).hexdigest()[:20]


def _vocab(family: str) -> list[str]:
    if family == "sentences":
        return list(SENTENCE_PATTERNS)
    from gram2vec._load_vocab import vocab  # type: ignore[import-not-found, unused-ignore]

    return list(vocab.get(family))


def g2v_columns() -> tuple[list[str], list[str]]:
    """(column names 'family:item', family of each column); num_tokens is the last column."""
    names, fams = [], []
    for fam in G2V_FAMILIES:
        for item in _vocab(fam):
            names.append(f"{fam}:{item}")
            fams.append(fam)
    return [*names, "num_tokens:num_tokens"], [*fams, "num_tokens"]


def extract_messages(texts: Sequence[str], batch_size: int = 256) -> dict[str, Any]:
    """Raw per-message counts. Returns {'g2v': (n, d+1) float32 counts, 'reg_num', 'reg_den':
    (n, 41) float64}. Requires gram2vec + spaCy. Text is never stored or returned."""
    os.environ["LANGUAGE"] = "en"  # gram2vec picks its sentence matcher from $LANGUAGE
    from gram2vec import vectorizer as v  # type: ignore[import-not-found, unused-ignore]

    names, _ = g2v_columns()
    col = {n: i for i, n in enumerate(names)}
    feats = [v.REGISTERD_FEATURES[f] for f in G2V_FAMILIES]
    cleaned = [v._remove_emojis(t) for t in texts]
    g = np.zeros((len(texts), len(names)), dtype=np.float32)
    for i, (raw, doc) in enumerate(
        zip(texts, v.nlp.pipe(cleaned, batch_size=batch_size, n_process=1), strict=True)
    ):
        gdoc = v.Gram2VecDocument(raw, doc, len(doc), len(list(doc.sents)))
        for f in feats:
            for item, c in f.func(gdoc).items():
                j = col.get(f"{f.name}:{item}")
                if j is not None:
                    g[i, j] = c
        g[i, -1] = len(doc)
    num = np.zeros((len(texts), len(REG_NAMES)))
    den = np.zeros_like(num)
    for i, t in enumerate(texts):
        m = extract_message(t)
        for j, n in enumerate(REG_NAMES):
            num[i, j], den[i, j] = m[n]
    return {"g2v": g, "reg_num": num, "reg_den": den}


@dataclass(frozen=True)
class FeatureCache:
    """Per-message raw features keyed by hashed message id. Contains no text."""

    ids: NDArray[np.str_]
    g2v: NDArray[np.float32]
    reg_num: NDArray[np.float64]
    reg_den: NDArray[np.float64]
    g2v_names: list[str]
    g2v_fams: list[str]

    def index(self) -> dict[str, int]:
        return {k: i for i, k in enumerate(self.ids.tolist())}

    def save(self, path: os.PathLike[str] | str) -> None:
        np.savez_compressed(
            path,
            ids=self.ids,
            g2v=self.g2v,
            reg_num=self.reg_num,
            reg_den=self.reg_den,
            g2v_names=np.array(self.g2v_names),
            g2v_fams=np.array(self.g2v_fams),
        )

    @classmethod
    def load(cls, path: os.PathLike[str] | str) -> FeatureCache:
        z = np.load(path, allow_pickle=False)
        return cls(
            z["ids"],
            z["g2v"],
            z["reg_num"],
            z["reg_den"],
            z["g2v_names"].tolist(),
            z["g2v_fams"].tolist(),
        )


def pool_g2v(counts: NDArray[Any], fams: Sequence[str]) -> NDArray[np.float64]:
    """Side vector from the raw counts of its messages (rows)."""
    tot: NDArray[np.float64] = counts.sum(axis=0).astype(np.float64)
    out = np.empty_like(tot)
    fam = np.asarray(fams)
    ntok = tot[-1]
    for f in G2V_FAMILIES:
        m = fam == f
        if f in PER_TOKEN:
            out[m] = tot[m] / max(ntok, 1.0)
        else:
            out[m] = tot[m] / max(tot[m].sum(), 1.0)
    out[-1] = ntok / max(len(counts), 1)
    return out


def pool_registry(num: NDArray[np.float64], den: NDArray[np.float64]) -> NDArray[np.float64]:
    """One statistic per registry feature: pooled where defined, else median (as X16). NaN where
    no message is applicable."""
    out = np.full(num.shape[1], np.nan)
    ok = den > 0
    for j in range(num.shape[1]):
        a = ok[:, j]
        if not a.any():
            continue
        if REG_POOLED[j]:
            out[j] = num[a, j].sum() / den[a, j].sum()
        else:
            out[j] = float(np.median(num[a, j] / den[a, j]))
    return out


@dataclass(frozen=True)
class Background:
    """Per-feature mean / sd of side vectors of k-message windows (TRAIN authors only)."""

    mean: NDArray[np.float64]
    sd: NDArray[np.float64]
    n_windows: int
    n_authors: int

    def z(self, x: NDArray[np.float64]) -> NDArray[np.float64]:
        z = (x - self.mean) / np.where(self.sd > 0, self.sd, 1.0)
        z[~(self.sd > 0)] = 0.0
        return np.nan_to_num(z, nan=0.0)  # not applicable -> at the background mean

    @property
    def usable(self) -> NDArray[np.bool_]:
        return self.sd > 0


def fit_background(vectors: NDArray[np.float64], n_authors: int) -> Background:
    mean = np.nanmean(vectors, axis=0)
    sd = np.nanstd(vectors, axis=0)
    sd = np.where(np.isfinite(sd) & (sd > 1e-12), sd, 0.0)
    return Background(np.nan_to_num(mean), sd, int(vectors.shape[0]), n_authors)


def cosine(a: NDArray[np.float64], b: NDArray[np.float64]) -> float:
    na, nb = float(np.linalg.norm(a)), float(np.linalg.norm(b))
    return float(a @ b / (na * nb)) if na > 0 and nb > 0 else 0.0


def top_shared(za: NDArray[np.float64], zb: NDArray[np.float64], k: int = 5) -> list[int]:
    """Indices of the k features where BOTH sides deviate from the background in the same
    direction, ranked by z_a * z_b (only positive products qualify)."""
    s = za * zb
    idx = np.argsort(-s, kind="stable")[:k]
    return [int(i) for i in idx if s[i] > 0]
