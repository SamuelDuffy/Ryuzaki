"""I3: LuarEncoder exposes per-message document vectors from the scoring pass.

No downloads: a tiny randomly initialised RoBERTa and a deterministic stand-in tokenizer are put
into a LuarEncoder. `_reference_encode` is the encode() path exactly as it was before I3
(copied verbatim from git), so the test proves the refactor left encode() bit-identical.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
import pytest
from textstyle_core.encoders._common import window_texts
from textstyle_core.encoders.luar import LuarEncoder, plan_batches_by_length, split_episode
from textstyle_core.schemas import Message, Window

torch = pytest.importorskip("torch")
transformers = pytest.importorskip("transformers")


class _Tokenizer:
    """Deterministic ids from characters, padded/truncated to max_length (pad id 1)."""

    def __call__(self, texts: list[str], *, max_length: int, **_: Any) -> dict[str, Any]:
        ids = np.ones((len(texts), max_length), dtype=np.int64)
        mask = np.zeros((len(texts), max_length), dtype=np.int64)
        for r, t in enumerate(texts):
            toks = [0, *[3 + ord(c) % 90 for c in t][: max_length - 2], 2]
            ids[r, : len(toks)] = toks
            mask[r, : len(toks)] = 1
        return {"input_ids": torch.from_numpy(ids), "attention_mask": torch.from_numpy(mask)}


def _tiny(max_episodes: int = 3) -> LuarEncoder:
    torch.manual_seed(0)
    cfg = transformers.RobertaConfig(
        vocab_size=100,
        hidden_size=32,
        num_hidden_layers=1,
        num_attention_heads=2,
        intermediate_size=64,
        max_position_embeddings=48,
        pad_token_id=1,
    )
    enc = LuarEncoder(max_tokens_per_message=16, max_episodes_per_batch=max_episodes)
    enc._torch = torch
    enc._tokenizer = _Tokenizer()
    enc._backbone = transformers.RobertaModel(cfg, add_pooling_layer=False).eval()
    enc._linear = torch.nn.Linear(32, 512).eval()
    enc.dim = 512
    return enc


def _reference_encode(
    self: LuarEncoder, windows: Sequence[Window], messages: Mapping[str, Message]
) -> np.ndarray:
    """LuarEncoder._episodes + encode before I3, verbatim."""

    def _episodes(input_ids: Any, attention_mask: Any) -> Any:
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

    texts = [window_texts(w, messages) for w in windows]
    subs: list[tuple[int, list[str]]] = [
        (i, t[a:b]) for i, t in enumerate(texts) for a, b in split_episode(len(t))
    ]
    sub_emb = np.zeros((len(subs), self.dim), dtype=np.float32)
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
            sub_emb[batch] = _episodes(ids, mask).float().cpu().numpy()
    norms = np.linalg.norm(sub_emb, axis=1, keepdims=True)
    sub_emb = sub_emb / np.maximum(norms, 1e-12)
    out = np.zeros((len(windows), self.dim), dtype=np.float32)
    counts = np.zeros(len(windows), dtype=np.float32)
    for j, (i, _) in enumerate(subs):
        out[i] += sub_emb[j]
        counts[i] += 1
    return (out / counts[:, None]).astype(np.float32)


def _data(sizes: Sequence[int]) -> tuple[list[Window], dict[str, Message]]:
    msgs: dict[str, Message] = {}
    windows = []
    for w, n in enumerate(sizes):
        ids = []
        for j in range(n):
            mid = f"w{w}m{j}"
            text = f"synthetic line {w * 7 + j} about soup and {'x' * (j % 5)}"
            msgs[mid] = Message(message_id=mid, author_id="a", platform="test", text=text)
            ids.append(mid)
        windows.append(Window(window_id=f"w{w}", corpus_id="c", message_ids=tuple(ids), n_tokens=0))
    return windows, msgs


# 1-message, sub-16, exactly 16, and multi-sub-episode windows (17, 35), repeated lengths.
SIZES = (5, 1, 16, 17, 5, 35, 10)


def test_encode_is_bit_identical_to_the_pre_i3_path() -> None:
    windows, msgs = _data(SIZES)
    enc = _tiny()
    new = enc.encode(windows, msgs)
    ref = _reference_encode(enc, windows, msgs)
    assert new.dtype == np.float32 and new.shape == (len(SIZES), 512)
    assert np.array_equal(new, ref)


def test_encode_with_documents_returns_the_same_embeddings_and_one_row_per_message() -> None:
    windows, msgs = _data(SIZES)
    enc = _tiny()
    emb, docs = enc.encode_with_documents(windows, msgs)
    assert np.array_equal(emb, enc.encode(windows, msgs))
    assert [d.shape for d in docs] == [(n, 32) for n in SIZES]
    # A message's document vector does not depend on its window or batch.
    alone, docs_alone = enc.encode_with_documents(windows[1:2], msgs)
    np.testing.assert_allclose(docs_alone[0], docs[1], atol=1e-6)
    np.testing.assert_allclose(alone[0], emb[1], atol=1e-6)


def test_set_embeddings_reproduce_encode_for_full_and_leave_one_out_windows() -> None:
    windows, msgs = _data(SIZES)
    enc = _tiny()
    emb, docs = enc.encode_with_documents(windows, msgs)
    for w, d in zip(windows, docs, strict=True):
        n = len(w.message_ids)
        full = enc.set_embeddings(d, [list(range(n))])
        np.testing.assert_allclose(full[0], emb[windows.index(w)], atol=1e-6)
        if n < 2:
            continue
        for i in (0, n // 2, n - 1):
            keep = [j for j in range(n) if j != i]
            sub = Window(
                window_id="s",
                corpus_id="c",
                message_ids=tuple(w.message_ids[j] for j in keep),
                n_tokens=0,
            )
            want = enc.encode([sub], msgs)[0]
            np.testing.assert_allclose(enc.set_embeddings(d, [keep])[0], want, atol=1e-6)


def test_set_embeddings_edge_cases() -> None:
    enc = _tiny()
    assert enc.set_embeddings(np.zeros((3, 32), dtype=np.float32), []).shape == (0, 512)
    with pytest.raises(ValueError):
        enc.set_embeddings(np.zeros((3, 32), dtype=np.float32), [[0], []])
    emb, docs = enc.encode_with_documents([], {})
    assert emb.shape == (0, 512) and docs == []
