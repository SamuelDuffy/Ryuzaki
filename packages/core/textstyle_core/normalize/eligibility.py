"""Text-eligibility rules (outline 06.5): decide whether a message is authored style text.

Rules are applied in this order and the first match wins:

1. ``system``  - speaker is a configured system speaker (default ``SYSTEM``), or the
   text is a deletion notice such as "This message was deleted".
2. ``bot``     - text starts with ``[bot]``, the speaker name contains ``[bot]``, or
   the speaker is a configured bot name.
3. ``empty``   - nothing left after stripping whitespace.
4. ``media``   - text is only an attachment placeholder (``<Media omitted>`` ...).
5. ``forward`` - text starts with a forwarded-message header.
6. ``quote``   - every non-blank line starts with ``>``. If only SOME lines are
   quoted, the quoted lines are removed (they are not authored by the speaker)
   and the message is kept and flagged ``partial_quote``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

ExclusionReason = Literal["system", "bot", "quote", "forward", "empty", "media"]
EXCLUSION_REASONS: tuple[ExclusionReason, ...] = (
    "system",
    "bot",
    "quote",
    "forward",
    "empty",
    "media",
)


def _fold(values: tuple[str, ...]) -> frozenset[str]:
    return frozenset(v.casefold() for v in values)


@dataclass(frozen=True)
class EligibilityConfig:
    """Patterns are compared after ``casefold()`` and surrounding-whitespace strip."""

    system_speakers: tuple[str, ...] = ("system",)
    bot_speakers: tuple[str, ...] = ()
    bot_marker: str = "[bot]"
    media_placeholders: tuple[str, ...] = (
        "<media omitted>",
        "<attachment>",
        "<image omitted>",
        "<video omitted>",
        "<audio omitted>",
        "<sticker omitted>",
        "<gif omitted>",
        "<document omitted>",
        "image omitted",
        "video omitted",
        "audio omitted",
        "sticker omitted",
        "gif omitted",
        "document omitted",
    )
    deleted_notices: tuple[str, ...] = (
        "this message was deleted",
        "you deleted this message",
        "this message was deleted.",
    )
    forward_prefixes: tuple[str, ...] = (
        "forwarded message:",
        "---------- forwarded message",
        "fwd:",
    )
    quote_prefix: str = ">"
    _folded: dict[str, frozenset[str]] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "_folded",
            {
                "system": _fold(self.system_speakers),
                "bot": _fold(self.bot_speakers),
                "media": _fold(self.media_placeholders),
                "deleted": _fold(self.deleted_notices),
            },
        )


@dataclass(frozen=True)
class Eligibility:
    """Outcome for one message. `text` is the (possibly quote-stripped) authored text."""

    reason: ExclusionReason | None
    text: str = field(repr=False)
    partial_quote: bool = False

    @property
    def eligible(self) -> bool:
        return self.reason is None


def classify(
    text: str, speaker: str | None = None, config: EligibilityConfig | None = None
) -> Eligibility:
    cfg = config or EligibilityConfig()
    folded = cfg._folded
    stripped = text.strip()
    low = stripped.casefold()
    spk = (speaker or "").strip().casefold()

    if spk in folded["system"] or low in folded["deleted"]:
        return Eligibility("system", text)
    marker = cfg.bot_marker.casefold()
    if low.startswith(marker) or (marker and marker in spk) or spk in folded["bot"]:
        return Eligibility("bot", text)
    if not stripped:
        return Eligibility("empty", text)
    if low in folded["media"]:
        return Eligibility("media", text)
    if any(low.startswith(p.casefold()) for p in cfg.forward_prefixes):
        return Eligibility("forward", text)

    lines = text.split("\n")
    quoted = [ln.lstrip().startswith(cfg.quote_prefix) for ln in lines]
    nonblank = [q for q, ln in zip(quoted, lines, strict=True) if ln.strip()]
    if all(nonblank):
        return Eligibility("quote", text)
    if any(nonblank):
        kept = "\n".join(ln for q, ln in zip(quoted, lines, strict=True) if not q)
        return Eligibility(None, kept.strip("\n"), partial_quote=True)
    return Eligibility(None, text)
