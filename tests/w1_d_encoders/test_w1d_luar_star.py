"""W1-D: real-model adapters. Fast tests never import torch; the slow test loads LUAR.

The slow test is gated on user approval of the LUAR remote-code audit
(docs/notes/W1-D.md). It does not run remote code itself (native port), but it does
download/load the real weights and run inference, so it must not run before approval.
"""

from __future__ import annotations

import subprocess
import sys

import numpy as np
import pytest
from textstyle_core.encoders import LuarEncoder, StarEncoder
from textstyle_core.encoders.luar import plan_episode_batches
from textstyle_core.schemas import Encoder, Message, Window

from .w1d_helpers import fixed_windows, make_corpus


def _w(i: int, n: int) -> Window:
    return Window(
        window_id=f"w{i}",
        corpus_id="c",
        message_ids=tuple(f"m{i}_{j}" for j in range(n)),
        n_tokens=0,
    )


def test_importing_adapters_does_not_import_torch() -> None:
    code = (
        "import sys, textstyle_core.encoders, textstyle_core.scoring;"
        "sys.exit(1 if 'torch' in sys.modules or 'transformers' in sys.modules else 0)"
    )
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0


def test_adapters_satisfy_encoder_protocol_without_loading() -> None:
    luar = LuarEncoder()
    star = StarEncoder()
    assert isinstance(luar, Encoder) and isinstance(star, Encoder)
    assert len(luar.revision) == 40 and len(star.revision) == 40
    assert luar.device == "cpu" and star.device == "cpu"
    assert luar.encode([], {}).shape == (0, 512)
    assert star.encode([], {}).shape == (0, 1024)


def test_episode_batches_group_equal_lengths() -> None:
    windows = [_w(0, 3), _w(1, 5), _w(2, 3), _w(3, 3), _w(4, 5), _w(5, 1)]
    batches = plan_episode_batches(windows, max_episodes=2)
    assert batches == [[5], [0, 2], [3], [1, 4]]
    for b in batches:
        assert len({len(windows[i].message_ids) for i in b}) == 1
    assert sorted(i for b in batches for i in b) == list(range(len(windows)))
    with pytest.raises(ValueError):
        plan_episode_batches(windows, max_episodes=0)


@pytest.mark.slow
def test_luar_real_model_shape_dtype_determinism(by_author: dict[str, list[Message]]) -> None:
    """Requires `uv sync --all-extras` and user approval (docs/notes/W1-D.md)."""
    msgs = by_author["p07"][:20] + by_author["p08"][:13]
    msgmap = {m.message_id: m for m in msgs}
    windows = fixed_windows(make_corpus(msgs, "c"), size=4)  # mixed episode lengths (4 and 1)
    enc = LuarEncoder(max_episodes_per_batch=3)
    e1 = enc.encode(windows, msgmap)
    assert e1.shape == (len(windows), 512)
    assert e1.dtype == np.float32
    assert np.isfinite(e1).all()
    e2 = LuarEncoder(max_episodes_per_batch=16).encode(windows, msgmap)
    np.testing.assert_allclose(e1, e2, rtol=1e-4, atol=1e-5)  # batching-invariant
    e3 = enc.encode(list(reversed(windows)), msgmap)
    np.testing.assert_allclose(e1, e3[::-1], rtol=1e-4, atol=1e-5)


@pytest.mark.slow
def test_star_real_model_shape_dtype_determinism(by_author: dict[str, list[Message]]) -> None:
    """Requires `uv sync --all-packages --all-extras`; approved by the user 2026-11-23."""
    msgs = by_author["p07"][:12] + by_author["p08"][:9]
    msgmap = {m.message_id: m for m in msgs}
    windows = fixed_windows(make_corpus(msgs, "c"), size=4)
    enc = StarEncoder(batch_size=2)
    e1 = enc.encode(windows, msgmap)
    assert e1.shape[0] == len(windows)
    assert e1.dtype == np.float32
    assert np.isfinite(e1).all()
    e2 = StarEncoder(batch_size=8).encode(windows, msgmap)
    np.testing.assert_allclose(e1, e2, rtol=1e-4, atol=1e-4)  # batching-invariant


def test_split_episode_balanced_and_capped() -> None:
    from textstyle_core.encoders.luar import MAX_DOCS_PER_EPISODE, split_episode

    assert split_episode(0) == []
    assert split_episode(1) == [(0, 1)]
    assert split_episode(16) == [(0, 16)]
    assert split_episode(17) == [(0, 9), (9, 17)]
    assert split_episode(40) == [(0, 14), (14, 27), (27, 40)]
    for n in range(1, 200):
        chunks = split_episode(n)
        assert chunks[0][0] == 0 and chunks[-1][1] == n
        assert all(a < b <= a + MAX_DOCS_PER_EPISODE for a, b in chunks)
        assert all(chunks[k][1] == chunks[k + 1][0] for k in range(len(chunks) - 1))
        sizes = [b - a for a, b in chunks]
        assert max(sizes) - min(sizes) <= 1


@pytest.mark.slow
def test_luar_long_window_equals_mean_of_sub_episodes(by_author: dict[str, list[Message]]) -> None:
    """A 40-message window is encoded as the mean of its 3 normalised sub-episode embeddings."""
    from textstyle_core.encoders.luar import split_episode

    msgs = by_author["p07"][:40]
    msgmap = {m.message_id: m for m in msgs}
    long_window = fixed_windows(make_corpus(msgs, "c"), size=40)
    assert len(long_window[0].message_ids) == 40
    enc = LuarEncoder(max_episodes_per_batch=2)
    e_long = enc.encode(long_window, msgmap)
    ids = long_window[0].message_ids
    parts = [
        Window(window_id=f"part{a}", corpus_id="c", message_ids=ids[a:b], n_tokens=0)
        for a, b in split_episode(len(ids))
    ]
    assert [len(w.message_ids) for w in parts] == [14, 13, 13]
    e_parts = enc.encode(parts, msgmap)  # each part <= 16 docs: one episode each
    np.testing.assert_allclose(np.linalg.norm(e_parts, axis=1), 1.0, atol=1e-5)
    np.testing.assert_allclose(e_long[0], e_parts.mean(axis=0), rtol=1e-4, atol=1e-5)
    assert float(np.linalg.norm(e_long[0])) <= 1.0 + 1e-6
