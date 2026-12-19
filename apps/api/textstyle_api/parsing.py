"""Upload parsing, speaker preview and corpus preparation via core (W1-B).

The upload format is picked by file extension, then by content for real-world exports:
- `.txt`  -> WhatsApp export if its lines look like one, else core `txt_chat`
  (`[YYYY-MM-DD HH:MM:SS] Speaker: text`, multi-line messages).
- `.json` -> Discord (DiscordChatExporter) or Telegram Desktop export if recognised, else core
  `json_chat` (`[{speaker, content, timestamp?, conversation_id?}]`).
- `.mbox` / `.eml` -> email: the sender's own words (quotes, forwards, signatures removed).
Core `txt_single` is not exposed: the request shapes have no field to name its speaker.

Speakers are exact parsed names and are never merged. Eligibility (system/bot/quote/
forward/empty/media) is core `classify`, the same rule set `prepare_corpus` applies.
Errors carry a fixed reason code plus the core message, which holds positions only.
"""

from __future__ import annotations

import hashlib
import unicodedata
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime

from textstyle_core.ingest import (
    ParseConfig,
    ParseError,
    ParseResult,
    RawMessage,
    list_speakers,
    parse,
    prepare_corpus,
)
from textstyle_core.ingest.importers import (
    detect_format_from,
    import_discord,
    import_email_bytes,
    import_mapped,
    import_telegram,
    import_whatsapp,
)
from textstyle_core.ingest.parsers import ChatFormat as CoreFormat
from textstyle_core.ingest.parsers import decode_input, identity_basis
from textstyle_core.normalize import EXCLUSION_REASONS, classify
from textstyle_core.quality import QualityConfig
from textstyle_core.schemas import AuthorSlot, Corpus, QualityReport
from textstyle_core.schemas.account_identity import IdentityBasis
from textstyle_core.windows import count_tokens

from .transport import ChatFormat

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


_IMPORTERS = {"whatsapp": import_whatsapp, "discord": import_discord, "telegram": import_telegram}


def refine_format(fmt: ChatFormat, filename: str, data: bytes) -> ChatFormat:
    """A `.txt`/`.json` upload that is really a WhatsApp/Discord/Telegram export."""
    if fmt not in ("txt", "json"):
        return fmt
    head = data[:16_000].decode("utf-8", errors="replace")[:4000]
    found = detect_format_from(filename, head)
    refined: dict[str, ChatFormat] = {
        "whatsapp_txt": "whatsapp",
        "discord_json": "discord",
        "telegram_json": "telegram",
    }
    return refined.get(found or "", fmt)


def parse_upload(
    data: bytes,
    fmt: ChatFormat,
    *,
    source_id: str,
    max_bytes: int,
    mapping: Mapping[str, str] | None = None,
) -> ParseResult:
    """`mapping` (role -> field path) is required for `mapped` files (CSV / JSON / JSON Lines
    read with core `import_mapped`) and ignored otherwise."""
    config = ParseConfig(max_bytes=max_bytes)
    try:
        if fmt == "mapped":
            if mapping is None:
                raise ParseError("a field mapping is required")
            return import_mapped(
                decode_input(data, config), mapping, source_id=source_id, config=config
            )
        if fmt == "email":
            if len(data) > max_bytes:
                raise ParseError("input exceeds max_bytes")
            if b"\x00" in data:
                raise ParseError("input contains NUL characters")
            is_mbox = data.lstrip().startswith(b"From ")
            return import_email_bytes(data, is_mbox=is_mbox, source_id=source_id, config=config)
        if fmt in _IMPORTERS:
            text = decode_input(data, config)
            return _IMPORTERS[fmt](text, source_id=source_id, config=config)
        return parse(data, _CORE_FORMAT[fmt], source_id=source_id, config=config)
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
    first_utc: datetime | None = None
    last_utc: datetime | None = None
    identity_basis: IdentityBasis = "display_name_only"


@dataclass(frozen=True)
class Preview:
    n_messages: int
    speakers: list[SpeakerCounts]
    excluded_reason_counts: dict[str, int]


def preview(parsed: ParseResult, importer: str) -> Preview:
    """Eligible message/token counts per exact speaker name, plus exclusions over all speakers.

    Speakers with no eligible message (e.g. SYSTEM, bots) are left out of `speakers`; their
    messages show up in `excluded_reason_counts`. Order: most messages first, then first
    appearance in the file.
    """
    n_msgs: Counter[str] = Counter()
    n_toks: Counter[str] = Counter()
    reasons: Counter[str] = Counter()
    span: dict[str, tuple[datetime, datetime]] = {}
    basis: dict[str, IdentityBasis] = {}
    for raw in parsed.messages:
        basis.setdefault(raw.speaker, identity_basis(importer, raw))
        result = classify(raw.text, raw.speaker)
        if result.reason is not None:
            reasons[result.reason] += 1
            continue
        n_msgs[raw.speaker] += 1
        n_toks[raw.speaker] += count_tokens(result.text)
        ts = raw.timestamp_utc
        if ts is not None:
            lo, hi = span.get(raw.speaker, (ts, ts))
            span[raw.speaker] = (min(lo, ts), max(hi, ts))
    speakers = [
        SpeakerCounts(
            s.name,
            n_msgs[s.name],
            n_toks[s.name],
            span[s.name][0] if s.name in span else None,
            span[s.name][1] if s.name in span else None,
            basis[s.name],
        )
        for s in list_speakers(parsed)
        if n_msgs[s.name]
    ]
    speakers.sort(key=lambda s: -s.n_messages)  # stable: ties keep first-appearance order
    return Preview(
        n_messages=sum(n_msgs.values()),
        speakers=speakers,
        excluded_reason_counts={r: reasons[r] for r in EXCLUSION_REASONS if reasons[r]},
    )


def eligible_texts(parsed: ParseResult) -> dict[str, list[str]]:
    """Eligible message texts per exact speaker name, in file order: the same texts
    `prepare_side` gives the comparison (core `classify`, default eligibility). For the
    register gate only; never returned, logged or stored."""
    out: dict[str, list[str]] = {}
    for raw in parsed.messages:
        result = classify(raw.text, raw.speaker)
        if result.reason is None:
            out.setdefault(raw.speaker, []).append(result.text)
    return out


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
    return prepared.corpus, prepared.quality


@dataclass(frozen=True)
class PooledPart:
    """What one pooled (non-first) account added to its side, after de-duplication."""

    n_used: int
    """Usable messages it added."""
    n_duplicates_removed: int
    """Usable messages dropped because the same message was already in the pooled union."""


def _message_key(m: RawMessage) -> str:
    """SHA-256 of (UTC timestamp if present, text with Unicode NFC and whitespace collapsed)."""
    ts = m.timestamp_utc.isoformat() if m.timestamp_utc is not None else ""
    text = " ".join(unicodedata.normalize("NFC", m.text).split())
    return hashlib.sha256(f"{ts}\x00{text}".encode()).hexdigest()


def prepare_pooled_side(
    parts: list[tuple[ParseResult, str]],
    *,
    corpus_id: str,
    author_slot: AuthorSlot,
    quality_config: QualityConfig,
) -> tuple[Corpus, QualityReport, list[PooledPart]]:
    """One side made of several accounts the examiner linked as one person (F6b): the union of
    each (file, exact speaker) account's messages, in the order given (the side's own account
    first), then the same selection, windows and quality gate as `prepare_side`. Other
    speakers' messages never enter, even when they share a name with a pooled account in
    another file. One part is exactly `prepare_side`.

    Overlapping exports must not inflate the sample (and so the calibration band): a message of
    a pooled account is dropped when its `_message_key` already occurred in the union. The side's
    own account is kept exactly as it is without pooling. Returns one `PooledPart` per pooled
    account (`parts[1:]`)."""
    if len(parts) == 1:
        parsed, speaker = parts[0]
        corpus, quality = prepare_side(
            parsed,
            speaker,
            corpus_id=corpus_id,
            author_slot=author_slot,
            quality_config=quality_config,
        )
        return corpus, quality, []
    own_parsed, own_speaker = parts[0]
    raws = [m for m in own_parsed.messages if m.speaker == own_speaker]
    seen = {_message_key(m) for m in raws}
    added: list[PooledPart] = []
    for parsed, speaker in parts[1:]:
        n_used = n_dup = 0
        for m in parsed.messages:
            if m.speaker != speaker:
                continue
            usable = classify(m.text, m.speaker).reason is None
            key = _message_key(m)
            if key in seen:
                n_dup += usable
                continue
            seen.add(key)
            raws.append(m)
            n_used += usable
        added.append(PooledPart(n_used, n_dup))
    merged = ParseResult(
        source_id=own_parsed.source_id,
        format=own_parsed.format,
        # Re-indexed in order, so message ids stay unique across the pooled files.
        messages=tuple(replace(m, index=i) for i, m in enumerate(raws)),
        n_unparsed_lines=sum(p.n_unparsed_lines for p, _ in parts),
        n_bad_timestamps=sum(p.n_bad_timestamps for p, _ in parts),
    )
    prepared = prepare_corpus(
        merged,
        # Only names still present: a pooled account may add nothing after de-duplication.
        {m.speaker for m in raws},
        corpus_id=corpus_id,
        author_slot=author_slot,
        author_id=own_speaker,
        platform="upload",
        quality_config=quality_config,
    )
    return prepared.corpus, prepared.quality, added
