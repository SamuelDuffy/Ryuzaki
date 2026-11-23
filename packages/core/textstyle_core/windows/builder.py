"""Non-overlapping windows of approximately K tokens that keep messages intact (06.6).

Policy (deterministic, input order preserved; callers pass chronological order):

1. Each message counts ``min(count_tokens(text), max_message_tokens)`` tokens.
   Longer messages are flagged as capped; consumers must truncate them with
   ``truncate_to_tokens(text, max_message_tokens)`` before encoding (memory cap).
2. Messages are appended to the current window in order. Before appending, the
   window is closed if it already has >= K tokens, or if appending would overshoot
   K by more than the window currently undershoots it (closest-to-K rule). A
   single message is never split, so one long message can form its own window.
3. A final window with fewer than ``min_window_fraction * K`` tokens is dropped and
   its messages are reported in ``n_dropped_messages`` (default 0.5).
4. Windows never overlap: every message is in at most one window.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from textstyle_core.schemas import Message, Window

from .tokenizer import TOKENIZER_NAME, count_tokens


@dataclass(frozen=True)
class WindowConfig:
    """`target_tokens` (K) is an experiment parameter; the defaults are provisional."""

    target_tokens: int = 128
    max_message_tokens: int = 512
    min_window_fraction: float = 0.5

    def __post_init__(self) -> None:
        if self.target_tokens < 1:
            raise ValueError("target_tokens must be >= 1")
        if self.max_message_tokens < 1:
            raise ValueError("max_message_tokens must be >= 1")
        if not 0.0 <= self.min_window_fraction <= 1.0:
            raise ValueError("min_window_fraction must be in [0, 1]")


@dataclass(frozen=True)
class WindowingResult:
    windows: tuple[Window, ...]
    tokenizer: str
    n_dropped_messages: int
    n_capped_messages: int


def build_windows(
    messages: Sequence[Message], *, corpus_id: str, config: WindowConfig | None = None
) -> WindowingResult:
    cfg = config or WindowConfig()
    k = cfg.target_tokens
    groups: list[tuple[list[str], int]] = []
    cur_ids: list[str] = []
    cur = 0
    capped = 0
    for msg in messages:
        n = count_tokens(msg.text)
        if n > cfg.max_message_tokens:
            n = cfg.max_message_tokens
            capped += 1
        if cur_ids and (cur >= k or (cur + n - k) > (k - cur)):
            groups.append((cur_ids, cur))
            cur_ids, cur = [], 0
        cur_ids.append(msg.message_id)
        cur += n
    dropped = 0
    if cur_ids:
        if cur >= cfg.min_window_fraction * k and cur > 0:
            groups.append((cur_ids, cur))
        else:
            dropped = len(cur_ids)
    windows = tuple(
        Window(
            window_id=f"{corpus_id}_w{i:05d}",
            corpus_id=corpus_id,
            message_ids=tuple(ids),
            n_tokens=n_tok,
        )
        for i, (ids, n_tok) in enumerate(groups)
    )
    return WindowingResult(windows, TOKENIZER_NAME, dropped, capped)
