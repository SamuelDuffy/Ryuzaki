"""Text chunks and the exact-vector baseline (semantic retrieval SR02), pure parts.

- `windows`: a unit's token windows, on the tokenizer exact search uses (`tokenize`), as
  code-point and UTF-16 ranges.
- `SyntheticHashEmbedder`: a deterministic text vector from hashed words and character trigrams.
  It is a lexical stand-in for tests and the synthetic baseline, NOT a semantic model: it finds
  shared spellings, never shared meaning. A learned model replaces it only through the model
  registry, pinned by revision and hash, once SR01 has frozen the evaluation.
- `exact_top`: exact cosine over every candidate vector (a flat scan, the rank oracle), with a
  deterministic tiebreak on the candidates' given order.
- `reciprocal_rank_fusion`: RRF over channel rankings, missing channels allowed.
- `is_literal_identifier`: the frozen SR01 rule routing identifier queries to Exact.

No I/O and no case data here.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from ..schemas.text_chunks import ChunkingConfig, EmbedderPin
from .text import tokenize, utf16_offsets

CHUNKING = ChunkingConfig(chunker_revision="text-chunker-v1", window_tokens=64, stride_tokens=48)
RRF_K = 60
LITERAL_ROUTING_RULE = (
    "A query routes to Exact when it holds a double quote, a field prefix (name:), or only"
    " terms (split on white space) that each contain a digit."
)
_FIELD_PREFIX = re.compile(r"(?:^|[\s(])[A-Za-z_][A-Za-z0-9_]*:")

Vector = npt.NDArray[np.float32]


@dataclass(frozen=True)
class Window:
    start: int
    end: int
    """Code-point range in the unit, half-open."""
    start16: int
    end16: int
    """The same range in UTF-16 units."""


def windows(text: str, config: ChunkingConfig = CHUNKING) -> list[Window]:
    """The unit's windows in order; [] when it holds no token (nothing to chunk)."""
    toks = tokenize(text)
    if not toks:
        return []
    u16 = utf16_offsets(text)
    out: list[Window] = []
    i = 0
    while True:
        j = min(i + config.window_tokens, len(toks))
        s, e = toks[i].start, toks[j - 1].end
        out.append(Window(s, e, u16[s], u16[e]))
        if j == len(toks):
            return out
        i += config.stride_tokens


class SyntheticHashEmbedder:
    """Signed feature hashing of lower-cased words and their boundary-marked character
    trigrams, L2-normalized. Deterministic across runs and machines (BLAKE2b, no seed)."""

    pin = EmbedderPin(
        model_id="ryuzaki/synthetic-hash-embedding",
        revision="v1",
        dims=256,
        synthetic=True,
    )

    def _features(self, text: str) -> list[str]:
        out = []
        for t in tokenize(text):
            out.append("w:" + t.text)
            marked = f"#{t.text}#"
            out += ["c:" + marked[k : k + 3] for k in range(max(1, len(marked) - 2))]
        return out

    def embed(self, texts: Sequence[str]) -> npt.NDArray[np.float32]:
        dims = self.pin.dims
        out = np.zeros((len(texts), dims), dtype=np.float32)
        for row, text in enumerate(texts):
            for f in self._features(text):
                h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "big")
                out[row, h % dims] += 1.0 if (h >> 63) & 1 else -1.0
            norm = float(np.linalg.norm(out[row]))
            if norm > 0:
                out[row] /= norm
        return out


def exact_top(query: Vector, matrix: npt.NDArray[np.float32], k: int) -> list[tuple[int, float]]:
    """The `k` rows of `matrix` with the highest cosine to `query` (both L2-normalized), as
    (row, cosine), best first; ties keep the rows' order. Every row is scored (no index)."""
    if matrix.shape[0] == 0 or k <= 0:
        return []
    scores = matrix @ query
    order = np.lexsort((np.arange(len(scores)), -scores))[:k]
    return [(int(r), float(scores[r])) for r in order]


def is_literal_identifier(query: str) -> bool:
    """SR01: identifier queries in Hybrid are answered by Exact (`LITERAL_ROUTING_RULE`)."""
    if '"' in query or _FIELD_PREFIX.search(query):
        return True
    terms = query.split()
    return bool(terms) and all(any(ch.isdigit() for ch in t) for t in terms)


def reciprocal_rank_fusion(
    rankings: dict[str, list[str]], order: dict[str, int], k: int = RRF_K
) -> list[tuple[str, float]]:
    """Fuse channel rankings (channel -> item ids, best first) with RRF: score =
    sum over channels of 1 / (k + rank), rank 1-based; a channel that did not rank an item adds
    nothing. Ties go to the better best rank, then to `order` (the evidence order), then id."""
    score: dict[str, float] = {}
    best: dict[str, int] = {}
    for items in rankings.values():
        for r, item in enumerate(items, start=1):
            score[item] = score.get(item, 0.0) + 1.0 / (k + r)
            best[item] = min(best.get(item, r), r)
    return sorted(
        score.items(),
        key=lambda x: (-x[1], best[x[0]], order.get(x[0], len(order)), x[0]),
    )
