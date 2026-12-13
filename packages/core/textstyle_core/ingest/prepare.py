"""End-to-end preparation of one side of a comparison: select -> view -> windows -> quality.

Windows and quality statistics are always computed on the STYLE view, so window
boundaries and message IDs are identical for both views; this lets evaluation
compare the style and masked views on exactly the same windows (outline 06.4).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from textstyle_core.normalize import EligibilityConfig, mask_sensitive
from textstyle_core.quality import CorpusStats, QualityConfig, assess_quality, corpus_stats
from textstyle_core.schemas import AuthorSlot, Corpus, Message, QualityReport
from textstyle_core.windows import WindowConfig, WindowingResult, build_windows

from .parsers import ParseResult, RawMessage
from .selection import SpeakerSelection, select_speaker

View = Literal["style", "masked"]


@dataclass(frozen=True)
class PreparedCorpus:
    corpus: Corpus
    """Messages in the requested view."""
    windowing: WindowingResult
    quality: QualityReport
    stats: CorpusStats
    view: View
    mask_replacements: dict[str, int]
    """Placeholder -> count over the corpus (empty for the style view)."""


def mask_messages(
    messages: Iterable[Message], known_names: Iterable[str] = ()
) -> tuple[tuple[Message, ...], dict[str, int]]:
    """Masked copies of `messages` (same IDs) and total replacement counts."""
    names = tuple(known_names)
    totals: Counter[str] = Counter()
    out: list[Message] = []
    for m in messages:
        masked = mask_sensitive(m.text, names)
        totals.update(masked.replacements)
        out.append(m.model_copy(update={"text": masked.text}))
    return tuple(out), dict(sorted(totals.items()))


def below_message_floor(n_eligible: int, quality_config: QualityConfig | None = None) -> bool:
    """True when `n_eligible` messages can never pass the quality gate, whatever their content.

    Exactly the gate's own message-count rule (`assess_quality`: fewer than `min_messages`
    raises `very_few_messages`, which blocks when listed in `blocking_warnings`), checked
    before windows and corpus statistics are built. False means "not ruled out", not "passes".
    """
    cfg = quality_config or QualityConfig()
    return n_eligible < cfg.min_messages and "very_few_messages" in cfg.blocking_warnings


def prepare_corpus(
    parsed: ParseResult,
    speakers: str | Iterable[str],
    *,
    corpus_id: str,
    author_slot: AuthorSlot,
    author_id: str,
    platform: str,
    view: View = "style",
    source_dataset: str = "upload",
    eligibility: EligibilityConfig | None = None,
    window_config: WindowConfig | None = None,
    quality_config: QualityConfig | None = None,
    groups: Mapping[str, Sequence[RawMessage]] | None = None,
) -> PreparedCorpus:
    """Masked view replaces every speaker name in the file with ``<NAME>``.

    `groups` (from `group_by_speaker`) only speeds up the selection; see `select_speaker`.
    """
    selection = select_speaker(
        parsed,
        speakers,
        author_id=author_id,
        platform=platform,
        eligibility=eligibility,
        groups=groups,
    )
    return prepare_selection(
        parsed,
        selection,
        corpus_id=corpus_id,
        author_slot=author_slot,
        view=view,
        source_dataset=source_dataset,
        window_config=window_config,
        quality_config=quality_config,
    )


def prepare_selection(
    parsed: ParseResult,
    selection: SpeakerSelection,
    *,
    corpus_id: str,
    author_slot: AuthorSlot,
    view: View = "style",
    source_dataset: str = "upload",
    window_config: WindowConfig | None = None,
    quality_config: QualityConfig | None = None,
) -> PreparedCorpus:
    """The rest of `prepare_corpus` (windows, quality, view) for an existing selection of
    `parsed`, so a caller can check `below_message_floor` between the two steps."""
    windowing = build_windows(selection.messages, corpus_id=corpus_id, config=window_config)
    stats = corpus_stats(selection.messages)
    quality = assess_quality(
        selection.messages,
        n_windows=len(windowing.windows),
        excluded_reason_counts=selection.excluded_reason_counts,
        n_partial_quotes=selection.n_partial_quotes,
        config=quality_config,
        stats=stats,
    )
    messages = selection.messages
    replacements: dict[str, int] = {}
    if view == "masked":
        names = {m.speaker for m in parsed.messages}
        messages, replacements = mask_messages(messages, names)
    corpus = Corpus(
        corpus_id=corpus_id,
        author_slot=author_slot,
        messages=messages,
        source_dataset=source_dataset,
    )
    return PreparedCorpus(corpus, windowing, quality, stats, view, replacements)
