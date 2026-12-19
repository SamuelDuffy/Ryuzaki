"""Text reuse retrieval: versioned exact/normalized views and verified passage matching
(roadmap Phase 03). Text is read inside the call only; results hold indices and spans."""

from .retrieve import REUSE_REVISION, Findings, Group, Hit, Occurrence, ReuseParams, find_reuse
from .text import NORMALIZATION_VERSION, TOKENIZER_VERSION, TextView, text_view, utf16_offset

__all__ = [
    "NORMALIZATION_VERSION",
    "REUSE_REVISION",
    "TOKENIZER_VERSION",
    "Findings",
    "Group",
    "Hit",
    "Occurrence",
    "ReuseParams",
    "TextView",
    "find_reuse",
    "text_view",
    "utf16_offset",
]
