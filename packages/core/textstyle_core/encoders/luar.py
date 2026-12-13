"""LUAR adapter for rrivera1849/LUAR-MUD, pinned by revision.

The checkpoint's own `model.py`/`config.py` (trust_remote_code) were read and
hashed (docs/notes/W1-D.md) but are NOT executed. This module is a native port of
their non-memory-efficient forward path, loading the published safetensors
weights into a stock `transformers.RobertaModel` plus a linear head:

    per document:  RoBERTa last_hidden_state -> attention-masked mean pooling
    per episode:   self-attention softmax(X X^T / sqrt(768)) X over the E documents
                   -> max over E -> Linear(768, 512)

Mapping to Ryuzaki: each message in a window is one LUAR document (32 tokens).
LUAR was trained on episodes of 1-16 documents and evaluated at 16 (Rivera-Soto et al.
2021 §2; docs/references/luar.md). A window with more than MAX_DOCS_PER_EPISODE messages
is split into ceil(n/16) balanced contiguous sub-episodes. Each is encoded, and the
window embedding is the mean of the L2-normalised sub-episode embeddings. Single-episode
windows are L2-normalised too, which leaves cosine scores unchanged. LUAR has no
episode-level padding mask, so episodes in one batch must share the same length E;
sub-episodes are therefore grouped by length.

torch/transformers are imported lazily: importing this module does not need them.
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt

from ..schemas import Message, Window
from ._common import DEFAULT_HF_CACHE, optional_import, resolve_snapshot, window_texts

REPO_ID = "rrivera1849/LUAR-MUD"
REVISION = "f1db50251805ed69b43cf4f72ea2f0e231f36a1c"
# SHA256 of model.safetensors at REVISION (equals its Hugging Face LFS oid).
WEIGHTS_SHA256 = "443939bb2df7a31f73890e6013ae20021e1fffed47f6142fe813257e6501e63b"
# Only data files: the remote-code files config.py / model.py are never fetched here.
_ALLOW = (
    "config.json",
    "model.safetensors",
    "tokenizer.json",
    "tokenizer_config.json",
    "special_tokens_map.json",
    "vocab.json",
    "merges.txt",
)


MAX_DOCS_PER_EPISODE = 16
EPISODE_POLICY = "split16-meannorm-v1"


def split_episode(n_docs: int, max_docs: int = MAX_DOCS_PER_EPISODE) -> list[tuple[int, int]]:
    """Balanced contiguous [start, end) chunks of at most `max_docs` covering range(n_docs)."""
    if max_docs < 1:
        raise ValueError("max_docs must be >= 1")
    if n_docs <= 0:
        return []
    k = math.ceil(n_docs / max_docs)
    base, extra = divmod(n_docs, k)
    bounds, start = [], 0
    for j in range(k):
        end = start + base + (1 if j < extra else 0)
        bounds.append((start, end))
        start = end
    return bounds


def plan_episode_batches(windows: Sequence[Window], max_episodes: int) -> list[list[int]]:
    """Group window indices into batches whose episodes all have the same length."""
    return plan_batches_by_length([len(w.message_ids) for w in windows], max_episodes)


def plan_batches_by_length(lengths: Sequence[int], max_episodes: int) -> list[list[int]]:
    """Group indices into batches of equal length, at most `max_episodes` per batch.

    Deterministic: groups ordered by length, indices kept in input order.
    """
    if max_episodes < 1:
        raise ValueError("max_episodes must be >= 1")
    by_len: dict[int, list[int]] = defaultdict(list)
    for i, n in enumerate(lengths):
        by_len[n].append(i)
    batches: list[list[int]] = []
    for length in sorted(by_len):
        idx = by_len[length]
        batches.extend(idx[s : s + max_episodes] for s in range(0, len(idx), max_episodes))
    return batches


class LuarEncoder:
    """Window -> 512-d LUAR episode embedding (float32). CPU and inference_mode by default."""

    name = f"luar-mud+{EPISODE_POLICY}"
    revision = REVISION

    def __init__(
        self,
        cache_dir: Path = DEFAULT_HF_CACHE,
        device: str = "cpu",
        max_tokens_per_message: int = 32,
        max_episodes_per_batch: int = 8,
        local_files_only: bool = False,
    ) -> None:
        # 32 tokens per document is LUAR's training default (llnl/luar token_max_length).
        self.cache_dir = Path(cache_dir)
        self.device = device
        self.max_tokens = max_tokens_per_message
        self.max_episodes = max_episodes_per_batch
        self.local_files_only = local_files_only
        self._torch: Any = None
        self._tokenizer: Any = None
        self._backbone: Any = None
        self._linear: Any = None
        self.dim = 0

    def _load(self) -> None:
        if self._backbone is not None:
            return
        torch = optional_import("torch")
        transformers = optional_import("transformers")
        st = optional_import("safetensors.torch")
        path = resolve_snapshot(
            REPO_ID, REVISION, self.cache_dir, _ALLOW, local_files_only=self.local_files_only
        )
        cfg = json.loads((path / "config.json").read_text(encoding="utf-8"))
        if cfg.get("use_memory_efficient_attention"):
            raise ValueError("only the standard-attention LUAR path is ported")
        backbone = transformers.RobertaModel(
            transformers.RobertaConfig(**cfg["backbone_config"]), add_pooling_layer=True
        )
        hidden = int(backbone.config.hidden_size)
        linear = torch.nn.Linear(hidden, int(cfg["embedding_size"]))
        state = st.load_file(str(path / "model.safetensors"))
        prefix = "transformer."
        backbone.load_state_dict(
            {k[len(prefix) :]: v for k, v in state.items() if k.startswith(prefix)}, strict=True
        )
        linear.load_state_dict(
            {k[len("linear.") :]: v for k, v in state.items() if k.startswith("linear.")},
            strict=True,
        )
        self._torch = torch
        # Explicitly never run the checkpoint's custom code (see module docstring); without this
        # flag transformers asks interactively, which can block a server process.
        self._tokenizer = transformers.AutoTokenizer.from_pretrained(
            str(path), trust_remote_code=False
        )
        self._backbone = backbone.to(self.device).eval()
        self._linear = linear.to(self.device).eval()
        self.dim = int(cfg["embedding_size"])

    def _documents(self, flat_ids: Any, flat_mask: Any) -> Any:
        """Per-document vectors (N, hidden): RoBERTa last_hidden_state, attention-masked mean.
        Independent of which other documents share the episode."""
        torch = self._torch
        hidden = self._backbone(
            input_ids=flat_ids, attention_mask=flat_mask, return_dict=True
        ).last_hidden_state
        m = flat_mask.unsqueeze(-1).to(hidden.dtype)
        return (hidden * m).sum(dim=1) / torch.clamp(m.sum(dim=1), min=1e-9)

    def _head(self, docs: Any) -> Any:
        """The set-dependent part, (B, E, hidden) -> (B, 512): self-attention over the E
        documents, max over E, linear."""
        torch = self._torch
        scores = torch.matmul(docs, docs.transpose(-2, -1)) / math.sqrt(docs.size(-1))
        attended = torch.matmul(torch.softmax(scores, dim=-1), docs)
        return self._linear(attended.max(dim=1).values)

    def _episodes(self, input_ids: Any, attention_mask: Any) -> Any:
        """Port of LUAR.get_episode_embeddings (no memory-efficient attention)."""
        b, e, length = input_ids.shape
        docs = self._documents(
            input_ids.reshape(b * e, length), attention_mask.reshape(b * e, length)
        )
        return self._head(docs.reshape(b, e, -1))

    def encode(
        self, windows: Sequence[Window], messages: Mapping[str, Message]
    ) -> npt.NDArray[np.float32]:
        return self._encode(windows, messages, keep_documents=False)[0]

    def encode_with_documents(
        self, windows: Sequence[Window], messages: Mapping[str, Message]
    ) -> tuple[npt.NDArray[np.float32], list[npt.NDArray[np.float32]]]:
        """`encode` (bit-identical output) plus, per window, its messages' document vectors
        (n_messages, 768) in window order, from the same forward pass. `set_embeddings` turns
        any subset of them back into a window embedding without running RoBERTa again."""
        out, docs = self._encode(windows, messages, keep_documents=True)
        assert docs is not None
        return out, docs

    def _encode(
        self, windows: Sequence[Window], messages: Mapping[str, Message], *, keep_documents: bool
    ) -> tuple[npt.NDArray[np.float32], list[npt.NDArray[np.float32]] | None]:
        texts = [window_texts(w, messages) for w in windows]  # validates IDs before loading
        if not windows:
            return np.zeros((0, 512), dtype=np.float32), [] if keep_documents else None
        self._load()
        torch = self._torch
        # Sub-episodes: (owning window index, documents), at most MAX_DOCS_PER_EPISODE each.
        subs: list[tuple[int, list[str]]] = [
            (i, t[a:b]) for i, t in enumerate(texts) for a, b in split_episode(len(t))
        ]
        sub_emb = np.zeros((len(subs), self.dim), dtype=np.float32)
        sub_docs: list[npt.NDArray[np.float32]] = [np.zeros(0, dtype=np.float32)] * len(subs)
        with torch.inference_mode():
            for batch in plan_batches_by_length([len(d) for _, d in subs], self.max_episodes):
                e = len(subs[batch[0]][1])
                flat = [doc for j in batch for doc in subs[j][1]]
                tok = self._tokenizer(
                    flat,
                    max_length=self.max_tokens,
                    padding="max_length",
                    truncation=True,
                    return_tensors="pt",
                )
                ids = tok["input_ids"].reshape(len(batch), e, -1).to(self.device)
                mask = tok["attention_mask"].reshape(len(batch), e, -1).to(self.device)
                # Same operations, in the same order, as _episodes(ids, mask).
                b, _, length = ids.shape
                docs = self._documents(ids.reshape(b * e, length), mask.reshape(b * e, length))
                sub_emb[batch] = self._head(docs.reshape(b, e, -1)).float().cpu().numpy()
                if keep_documents:
                    d = docs.float().cpu().numpy().reshape(b, e, -1)
                    for k, j in enumerate(batch):
                        sub_docs[j] = d[k]
        norms = np.linalg.norm(sub_emb, axis=1, keepdims=True)
        sub_emb = sub_emb / np.maximum(norms, 1e-12)
        out = np.zeros((len(windows), self.dim), dtype=np.float32)
        counts = np.zeros(len(windows), dtype=np.float32)
        for j, (i, _) in enumerate(subs):
            out[i] += sub_emb[j]
            counts[i] += 1
        out = (out / counts[:, None]).astype(np.float32)
        if not keep_documents:
            return out, None
        per_window: list[list[npt.NDArray[np.float32]]] = [[] for _ in windows]
        for j, (i, _) in enumerate(subs):
            per_window[i].append(sub_docs[j])
        return out, [np.concatenate(p, axis=0) for p in per_window]

    def set_embeddings(
        self, documents: npt.NDArray[np.float32], sets: Sequence[Sequence[int]]
    ) -> npt.NDArray[np.float32]:
        """Window embedding for each ordered subset of `documents` (rows of a window's document
        vectors from `encode_with_documents`), as `encode` would embed a window holding those
        messages in that order: same sub-episode split, head, normalisation and mean. Only the
        head runs. Equal to `encode` up to float rounding (batch shapes differ), not bit-equal.
        Returns (len(sets), 512)."""
        if not sets:
            return np.zeros((0, 512), dtype=np.float32)
        if any(len(s) == 0 for s in sets):
            raise ValueError("every set needs at least one document")
        self._load()
        torch = self._torch
        subs: list[tuple[int, list[int]]] = []
        for si, idx in enumerate(sets):
            ix = list(idx)
            subs.extend((si, ix[a:b]) for a, b in split_episode(len(ix)))
        sub_emb = np.zeros((len(subs), self.dim), dtype=np.float32)
        docs_t = torch.from_numpy(np.ascontiguousarray(documents, dtype=np.float32))
        with torch.inference_mode():
            for batch in plan_batches_by_length([len(d) for _, d in subs], 256):
                x = docs_t[torch.tensor([subs[j][1] for j in batch])].to(self.device)
                sub_emb[batch] = self._head(x).float().cpu().numpy()
        sub_emb = sub_emb / np.maximum(np.linalg.norm(sub_emb, axis=1, keepdims=True), 1e-12)
        out = np.zeros((len(sets), self.dim), dtype=np.float32)
        counts = np.zeros(len(sets), dtype=np.float32)
        for j, (si, _) in enumerate(subs):
            out[si] += sub_emb[j]
            counts[si] += 1
        return (out / counts[:, None]).astype(np.float32)
