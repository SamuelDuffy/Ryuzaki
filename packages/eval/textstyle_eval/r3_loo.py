"""R3 prototype: leave-one-message-out contributions for the deployed LUAR comparison.

LUAR embeds a set of messages in two stages: (1) each message (document) independently
through RoBERTa + attention-masked mean pooling -> 768-d, (2) the set-dependent head:
self-attention over the documents of a sub-episode, max over documents, Linear(768, 512).
Only stage 2 depends on which messages are in the set, so the document vectors are computed
once per message and every leave-one-out set reuses them. The sub-episode split
(encoders.luar.split_episode) and the mean of L2-normalised sub-episode embeddings are
reproduced exactly; check_equivalence() compares against the deployed scorer.

No message text leaves this module: callers get vectors, scores and positions only.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Sequence
from typing import Any

import numpy as np
import numpy.typing as npt
from textstyle_core.encoders.luar import LuarEncoder, split_episode

F32 = npt.NDArray[np.float32]


class LooLuar:
    """Document-vector cache + set head on top of a loaded LuarEncoder (same weights)."""

    def __init__(self, enc: LuarEncoder, doc_batch: int = 64) -> None:
        enc._load()
        self.enc = enc
        self.torch: Any = enc._torch
        self.doc_batch = doc_batch

    def doc_vectors(self, texts: Sequence[str]) -> Any:
        """(n, 768) RoBERTa masked-mean document vectors, as LuarEncoder._episodes computes."""
        torch, enc = self.torch, self.enc
        out = []
        with torch.inference_mode():
            for s in range(0, len(texts), self.doc_batch):
                tok = enc._tokenizer(
                    list(texts[s : s + self.doc_batch]),
                    max_length=enc.max_tokens,
                    padding="max_length",
                    truncation=True,
                    return_tensors="pt",
                )
                ids = tok["input_ids"].to(enc.device)
                mask = tok["attention_mask"].to(enc.device)
                hidden = enc._backbone(
                    input_ids=ids, attention_mask=mask, return_dict=True
                ).last_hidden_state
                m = mask.unsqueeze(-1).to(hidden.dtype)
                out.append((hidden * m).sum(dim=1) / torch.clamp(m.sum(dim=1), min=1e-9))
        return torch.cat(out, dim=0)

    def set_embeddings(self, docs: Any, sets: Sequence[Sequence[int]]) -> F32:
        """Side embedding for each index set (ordered), exactly as LuarEncoder.encode would
        embed a window holding those messages in that order: (len(sets), 512)."""
        torch, enc = self.torch, self.enc
        subs: list[tuple[int, list[int]]] = []
        for si, idx in enumerate(sets):
            idx = list(idx)
            subs.extend((si, idx[a:b]) for a, b in split_episode(len(idx)))
        sub_emb = torch.zeros((len(subs), enc.dim))
        by_len: dict[int, list[int]] = defaultdict(list)
        for j, (_, d) in enumerate(subs):
            by_len[len(d)].append(j)
        with torch.inference_mode():
            for js in by_len.values():
                x = docs[torch.tensor([subs[j][1] for j in js])]  # (B, E, 768)
                sc = torch.matmul(x, x.transpose(-2, -1)) / math.sqrt(x.size(-1))
                att = torch.matmul(torch.softmax(sc, dim=-1), x)
                sub_emb[js] = enc._linear(att.max(dim=1).values).float()
        se = sub_emb.numpy()
        se = se / np.maximum(np.linalg.norm(se, axis=1, keepdims=True), 1e-12)
        out = np.zeros((len(sets), enc.dim), dtype=np.float32)
        cnt = np.zeros(len(sets), dtype=np.float32)
        for j, (si, _) in enumerate(subs):
            out[si] += se[j]
            cnt[si] += 1
        return (out / cnt[:, None]).astype(np.float32)


def cos_rows(a: F32, b: F32) -> npt.NDArray[np.float64]:
    """Row-wise cosine (broadcasts a single row)."""
    a = a / np.maximum(np.linalg.norm(a, axis=-1, keepdims=True), 1e-12)
    b = b / np.maximum(np.linalg.norm(b, axis=-1, keepdims=True), 1e-12)
    return np.asarray((a * b).sum(axis=-1), dtype=np.float64)


def loo_cosines(
    model: LooLuar, dk: Any, dq: Any
) -> tuple[float, npt.NDArray[np.float64], npt.NDArray[np.float64]]:
    """Full cosine and the cosine with each known / each questioned message left out."""
    nk, nq = int(dk.shape[0]), int(dq.shape[0])
    full_k = list(range(nk))
    full_q = list(range(nq))
    ek = model.set_embeddings(dk, [full_k] + [full_k[:i] + full_k[i + 1 :] for i in full_k])
    eq = model.set_embeddings(dq, [full_q] + [full_q[:i] + full_q[i + 1 :] for i in full_q])
    full = float(cos_rows(ek[0], eq[0]))
    return full, cos_rows(ek[1:], eq[0:1]), cos_rows(ek[0:1], eq[1:])


def removed_cosines(
    model: LooLuar, dk: Any, dq: Any, removals: Sequence[tuple[Sequence[int], Sequence[int]]]
) -> npt.NDArray[np.float64]:
    """Cosine after jointly removing (known positions, questioned positions), per removal."""
    nk, nq = int(dk.shape[0]), int(dq.shape[0])
    ks = [[i for i in range(nk) if i not in set(rk)] for rk, _ in removals]
    qs = [[i for i in range(nq) if i not in set(rq)] for _, rq in removals]
    return cos_rows(model.set_embeddings(dk, ks), model.set_embeddings(dq, qs))


def vertex_bootstrap_mean(
    values: npt.NDArray[np.float64],
    author_a: Sequence[str],
    author_b: Sequence[str],
    *,
    n_resamples: int = 1000,
    seed: int = 0,
) -> dict[str, Any]:
    """Mean with a 95% author-grouped vertex bootstrap CI (same scheme as
    textstyle_eval.metrics.bootstrap._author_sampler: resample authors, weight each pair by
    the multiplicity of its author, or the product for different-author pairs)."""
    v = np.asarray(values, dtype=float)
    authors, inv = np.unique(
        np.concatenate([np.asarray(author_a), np.asarray(author_b)]), return_inverse=True
    )
    n = len(v)
    ia, ib = inv[:n], inv[n:]
    same = ia == ib
    rng = np.random.default_rng(seed)
    stats = []
    for _ in range(n_resamples):
        m = np.bincount(rng.integers(0, authors.size, authors.size), minlength=authors.size)
        w = np.where(same, m[ia], m[ia] * m[ib]).astype(float)
        if w.sum() > 0:
            stats.append(float((w * v).sum() / w.sum()))
    lo, hi = np.percentile(stats, [2.5, 97.5])
    return {
        "mean": float(v.mean()),
        "ci_lower": float(lo),
        "ci_upper": float(hi),
        "n_pairs": n,
        "n_authors": int(authors.size),
        "estimation_method": (
            f"author-grouped vertex bootstrap, {n_resamples} resamples, seed {seed}"
        ),
    }
