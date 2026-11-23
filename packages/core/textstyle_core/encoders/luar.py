"""LUAR adapter for rrivera1849/LUAR-MUD, pinned by revision.

The checkpoint's own `model.py`/`config.py` (trust_remote_code) were read and
hashed (docs/notes/W1-D.md) but are NOT executed. This module is a native port of
their non-memory-efficient forward path, loading the published safetensors
weights into a stock `transformers.RobertaModel` plus a linear head:

    per document:  RoBERTa last_hidden_state -> attention-masked mean pooling
    per episode:   self-attention softmax(X X^T / sqrt(768)) X over the E documents
                   -> max over E -> Linear(768, 512)

Mapping to TextStyle: one Window = one LUAR episode; each message in the window is
one document. LUAR has no episode-level padding mask, so episodes in one batch must
share the same length E; windows are therefore grouped by message count.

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


def plan_episode_batches(windows: Sequence[Window], max_episodes: int) -> list[list[int]]:
    """Group window indices into batches whose episodes all have the same length.

    Deterministic: groups ordered by episode length, indices kept in input order.
    """
    if max_episodes < 1:
        raise ValueError("max_episodes must be >= 1")
    by_len: dict[int, list[int]] = defaultdict(list)
    for i, w in enumerate(windows):
        by_len[len(w.message_ids)].append(i)
    batches: list[list[int]] = []
    for length in sorted(by_len):
        idx = by_len[length]
        batches.extend(idx[s : s + max_episodes] for s in range(0, len(idx), max_episodes))
    return batches


class LuarEncoder:
    """Window -> 512-d LUAR episode embedding (float32). CPU and inference_mode by default."""

    name = "luar-mud"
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
        self._tokenizer = transformers.AutoTokenizer.from_pretrained(str(path))
        self._backbone = backbone.to(self.device).eval()
        self._linear = linear.to(self.device).eval()
        self.dim = int(cfg["embedding_size"])

    def _episodes(self, input_ids: Any, attention_mask: Any) -> Any:
        """Port of LUAR.get_episode_embeddings (no memory-efficient attention)."""
        torch = self._torch
        b, e, length = input_ids.shape
        flat_ids = input_ids.reshape(b * e, length)
        flat_mask = attention_mask.reshape(b * e, length)
        hidden = self._backbone(
            input_ids=flat_ids, attention_mask=flat_mask, return_dict=True
        ).last_hidden_state
        m = flat_mask.unsqueeze(-1).to(hidden.dtype)
        docs = (hidden * m).sum(dim=1) / torch.clamp(m.sum(dim=1), min=1e-9)
        docs = docs.reshape(b, e, -1)
        scores = torch.matmul(docs, docs.transpose(-2, -1)) / math.sqrt(docs.size(-1))
        attended = torch.matmul(torch.softmax(scores, dim=-1), docs)
        return self._linear(attended.max(dim=1).values)

    def encode(
        self, windows: Sequence[Window], messages: Mapping[str, Message]
    ) -> npt.NDArray[np.float32]:
        texts = [window_texts(w, messages) for w in windows]  # validates IDs before loading
        if not windows:
            return np.zeros((0, 512), dtype=np.float32)
        self._load()
        torch = self._torch
        out = np.zeros((len(windows), self.dim), dtype=np.float32)
        with torch.inference_mode():
            for batch in plan_episode_batches(windows, self.max_episodes):
                e = len(windows[batch[0]].message_ids)
                flat = [t for i in batch for t in texts[i]]
                tok = self._tokenizer(
                    flat,
                    max_length=self.max_tokens,
                    padding="max_length",
                    truncation=True,
                    return_tensors="pt",
                )
                ids = tok["input_ids"].reshape(len(batch), e, -1).to(self.device)
                mask = tok["attention_mask"].reshape(len(batch), e, -1).to(self.device)
                emb = self._episodes(ids, mask).float().cpu().numpy()
                out[batch] = emb
        return out
