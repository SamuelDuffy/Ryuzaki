"""Upload parsing, speaker preview and corpus preparation via core (W1-B).

The upload format is picked by file extension:
- `.txt`  -> core `txt_chat` (`[YYYY-MM-DD HH:MM:SS] Speaker: text`, multi-line messages).
- `.json` -> core `json_chat` (`[{speaker, content, timestamp?, conversation_id?}]`).
Core `txt_single` is not exposed: the request shapes have no field to name its speaker.

Speakers are exact parsed names and are never merged. Eligibility (system/bot/quote/
forward/empty/media) is core `classify`, the same rule set `prepare_corpus` applies.
Errors carry a fixed reason code plus the core message, which holds positions only.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from textstyle_core.ingest import (
    ParseConfig,
    ParseError,
    ParseResult,
    list_speakers,
    parse,
    prepare_corpus,
)
from textstyle_core.ingest.parsers import ChatFormat as CoreFormat
from textstyle_core.normalize import EXCLUSION_REASONS, classify
from textstyle_core.quality import QualityConfig
from textstyle_core.schemas import AuthorSlot, Corpus, QualityReport
from textstyle_core.windows import TOKENIZER_NAME, count_tokens

from .transport import ChatFormat

# Core has no parser version constant; bump this when the core ingest behaviour changes.
PARSER_VERSION = f"textstyle-core-ingest-1+{TOKENIZER_NAME}"

_CORE_FORMAT: dict[ChatFormat, CoreFormat] = {"txt": "txt_chat", "json": "json_chat"}

# Core ParseError message prefix -> stable API reason code.
_REASONS = (
    ("unsupported encoding", "not_utf8"),
    ("invalid JSON", "invalid_json"),
    ("top-level JSON", "json_not_array"),
    ("item ", "invalid_json_item"),
    ("input contains NUL", "binary_content"),
    ("input exceeds max_bytes", "too_large"),
    ("input exceeds max_messages", "too_many_messages"),
)


class UnusableUpload(Exception):
    """Unusable contents. `reason` is a fixed code; `detail` holds positions only."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


def parse_upload(data: bytes, fmt: ChatFormat, *, source_id: str, max_bytes: int) -> ParseResult:
    try:
        return parse(
            data, _CORE_FORMAT[fmt], source_id=source_id, config=ParseConfig(max_bytes=max_bytes)
        )
    except ParseError as e:
        detail = str(e)
        reason = next((code for p, code in _REASONS if detail.startswith(p)), "unreadable")
        raise UnusableUpload(reason, detail) from None


@dataclass(frozen=True)
class SpeakerCounts:
    speaker: str
    n_messages: int
    """Eligible messages."""
    n_tokens: int


@dataclass(frozen=True)
class Preview:
    n_messages: int
    speakers: list[SpeakerCounts]
    excluded_reason_counts: dict[str, int]


def preview(parsed: ParseResult) -> Preview:
    """Eligible message/token counts per exact speaker name, plus exclusions over all speakers.

    Speakers with no eligible message (e.g. SYSTEM, bots) are left out of `speakers`; their
    messages show up in `excluded_reason_counts`. Order: most messages first, then first
    appearance in the file.
    """
    n_msgs: Counter[str] = Counter()
    n_toks: Counter[str] = Counter()
    reasons: Counter[str] = Counter()
    for raw in parsed.messages:
        result = classify(raw.text, raw.speaker)
        if result.reason is not None:
            reasons[result.reason] += 1
            continue
        n_msgs[raw.speaker] += 1
        n_toks[raw.speaker] += count_tokens(result.text)
    speakers = [
        SpeakerCounts(s.name, n_msgs[s.name], n_toks[s.name])
        for s in list_speakers(parsed)
        if n_msgs[s.name]
    ]
    speakers.sort(key=lambda s: -s.n_messages)  # stable: ties keep first-appearance order
    return Preview(
        n_messages=sum(n_msgs.values()),
        speakers=speakers,
        excluded_reason_counts={r: reasons[r] for r in EXCLUSION_REASONS if reasons[r]},
    )


def has_speaker(parsed: ParseResult, speaker: str) -> bool:
    return any(m.speaker == speaker for m in parsed.messages)


def prepare_side(
    parsed: ParseResult,
    speaker: str,
    *,
    corpus_id: str,
    author_slot: AuthorSlot,
    quality_config: QualityConfig,
) -> tuple[Corpus, QualityReport]:
    """Style-view corpus of exactly `speaker` and its quality report with corpus stats filled."""
    prepared = prepare_corpus(
        parsed,
        speaker,
        corpus_id=corpus_id,
        author_slot=author_slot,
        author_id=speaker,
        platform="upload",
        quality_config=quality_config,
    )
    q, st = prepared.quality, prepared.stats
    quality = QualityReport.model_validate(
        {
            **q.model_dump(),
            "n_total_messages": q.eligible_messages + sum(q.excluded_reason_counts.values()),
            "unique_words": st.unique_words,
            "n_conversations": st.n_conversations,
            "time_span_seconds": st.time_span_seconds,
        }
    )
    return prepared.corpus, quality
