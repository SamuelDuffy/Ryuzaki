"""STAR adapter for AIDA-UPM/star, pinned by revision.

Verified from the model card at REVISION (no remote code in the repo):
  - architecture: stock RobertaModel (roberta-large, hidden 1024);
  - tokenizer: roberta-large BPE (the repo ships the same vocab/merges files);
  - embedding: `pooler_output` (RoBERTa pooler = dense + tanh on the <s> token),
    NOT sentence-transformers mean pooling and no L2 normalisation.
Caveat: the authors' training repo (jahuerta92/star, model.py) also defines a
mean-pooling + linear-head variant. The card is authoritative for this checkpoint,
and loading fails loudly if pooler weights are missing (i.e. would be random-init).

Mapping to TextStyle: one Window -> one sequence (messages joined with "\\n"),
truncated at 512 tokens (STAR's CHUNK_SIZE). That joining is OUR convention; STAR
was trained on individual posts, so per-window inputs are out of its training shape.

Weights are only published as pytorch_model.bin (pickle). transformers loads it
with torch.load(weights_only=True), which refuses arbitrary objects.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt

from ..schemas import Message, Window
from ._common import DEFAULT_HF_CACHE, optional_import, resolve_snapshot, window_texts

REPO_ID = "AIDA-UPM/star"
REVISION = "e2a08d0b3cf2dc78548e131045faec351ac46b33"
WEIGHTS_SHA256 = "5fa20a4f7f3117ca90d8e91bb439053a15ae46a99d1b500483244cc176ca36e8"
_ALLOW = (
    "config.json",
    "pytorch_model.bin",
    "tokenizer.json",
    "tokenizer_config.json",
    "special_tokens_map.json",
    "vocab.json",
    "merges.txt",
)
MAX_TOKENS = 512
DIM = 1024


class StarEncoder:
    """Window -> 1024-d STAR pooler_output embedding (float32)."""

    name = "star"
    revision = REVISION

    def __init__(
        self,
        cache_dir: Path = DEFAULT_HF_CACHE,
        device: str = "cpu",
        batch_size: int = 8,
        local_files_only: bool = False,
    ) -> None:
        self.cache_dir = Path(cache_dir)
        self.device = device
        self.batch_size = batch_size
        self.local_files_only = local_files_only
        self._torch: Any = None
        self._tokenizer: Any = None
        self._model: Any = None

    def _load(self) -> None:
        if self._model is not None:
            return
        torch = optional_import("torch")
        transformers = optional_import("transformers")
        path = resolve_snapshot(
            REPO_ID, REVISION, self.cache_dir, _ALLOW, local_files_only=self.local_files_only
        )
        model, info = transformers.RobertaModel.from_pretrained(
            str(path), add_pooling_layer=True, output_loading_info=True
        )
        if info.get("missing_keys"):
            raise RuntimeError(f"STAR checkpoint is missing weights: {info['missing_keys']}")
        self._torch = torch
        self._tokenizer = transformers.AutoTokenizer.from_pretrained(str(path))
        self._model = model.to(self.device).eval()

    def encode(
        self, windows: Sequence[Window], messages: Mapping[str, Message]
    ) -> npt.NDArray[np.float32]:
        texts = ["\n".join(window_texts(w, messages)) for w in windows]
        if not windows:
            return np.zeros((0, DIM), dtype=np.float32)
        self._load()
        out = np.zeros((len(windows), DIM), dtype=np.float32)
        with self._torch.inference_mode():
            for s in range(0, len(texts), self.batch_size):
                tok = self._tokenizer(
                    texts[s : s + self.batch_size],
                    max_length=MAX_TOKENS,
                    padding=True,
                    truncation=True,
                    return_tensors="pt",
                ).to(self.device)
                res = self._model(input_ids=tok["input_ids"], attention_mask=tok["attention_mask"])
                out[s : s + self.batch_size] = res.pooler_output.float().cpu().numpy()
        return out
