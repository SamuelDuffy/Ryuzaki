"""Evidence-quality checks before scoring (T07).

Run on exactly the messages a comparison would score (the same selection, pooling and quality
gate as `run_comparison`), these checks report what can make a style comparison unreadable:

- `identical_evidence`: most questioned messages also appear on the known side.
- `overlapping_exports`: messages with the same timestamp and text on both sides (the same
  conversation exported twice, or an account renamed between exports).
- `copied_text`: whole messages of 6+ words, or passages of 8+ consecutive words, on both sides.
  Shared topic or vocabulary is not copying: only verbatim word sequences count.
- `duplicate_messages`: a side repeating its own messages of 6+ words.
- `sparse_input`: a side the quality gate would refuse (the comparison will be INCONCLUSIVE).
- `unparseable_input`: lines or timestamps the parser could not read.
- `dates_missing` / `dates_partial`: usable messages without a readable timestamp.
- `unbalanced_writing`: one side has many times the other's words.

Each issue carries a fixed effect code (how it bears on eligibility), counts and fixed
sentences; never message text. The triggers are review thresholds for the examiner, not model
thresholds: nothing here changes a score, a calibration or a decision. The checks do not detect
machine-generated text or deliberate imitation, and passing them is no evidence against either.
"""

from __future__ import annotations

import hashlib
import unicodedata
from collections.abc import Iterable, Sequence
from typing import Any

from textstyle_core.ingest import ParseResult
from textstyle_core.quality import QualityConfig
from textstyle_core.schemas import Message
from textstyle_core.windows import tokenize

from .audit import canonical, sha256_hex
from .errors import ApiError
from .parsing import prepare_pooled_side
from .transport import (
    EVIDENCE_CHECKS_VERSION,
    EvidenceEffect,
    EvidenceIssue,
    EvidenceIssueCode,
    EvidenceQuality,
    EvidenceReview,
    EvidenceReviewIn,
    EvidenceSideFacts,
    EvidenceSourceRef,
    EvidenceSources,
    FieldMapping,
)

MIN_COPY_WORDS = 6
"""A whole message shared across (or repeated within) sides counts only from this many words:
short replies ("ok see you then") are shared by many writers."""
PASSAGE_WORDS = 8
"""A shared passage is this many consecutive words in the same order."""
IDENTICAL_SHARE = 0.8
"""`identical_evidence` when at least this share of the questioned messages of 3+ words..."""
IDENTICAL_MIN = 5
"""...and at least this many of them also appear on the known side."""
DUPLICATE_SHARE = 0.1
"""`duplicate_messages` when repeats exceed this share of a side's usable messages."""
UNPARSED_SHARE = 0.05
"""`unparseable_input` needs review above this share of unread lines per usable message."""
IMBALANCE_RATIO = 10.0
"""`unbalanced_writing` when one side has at least this many times the other's words."""

PARAMS: dict[str, float] = {
    k: float(v)
    for k, v in {
        "min_copy_words": MIN_COPY_WORDS,
        "passage_words": PASSAGE_WORDS,
        "identical_share": IDENTICAL_SHARE,
        "identical_min": IDENTICAL_MIN,
        "duplicate_share": DUPLICATE_SHARE,
        "unparsed_share": UNPARSED_SHARE,
        "imbalance_ratio": IMBALANCE_RATIO,
    }.items()
}

LIMITS = (
    "These checks find shared, repeated, thin or undated material in the two sides. They do not "
    "detect machine-generated text or deliberate imitation of someone's style, and passing them "
    "is no evidence against either."
)

EFFECT_TEXT: dict[EvidenceEffect, str] = {
    "not_comparable": "The two sides are largely the same text, so comparing their style cannot "
    "test whether one person wrote both. Do not rely on a result for this pair.",
    "may_inflate_similarity": "Text present on both sides makes them look alike whoever wrote "
    "it, which can push the result towards common authorship. Check where it comes from "
    "(quoting, forwarding, a shared export) and remove it if it is not the account's own "
    "writing.",
    "distorts_sample": "Repeated or unread material changes what the side's sample represents, "
    "so the result describes less writing than the counts suggest.",
    "inconclusive_expected": "The quality gate will refuse this side, so the comparison will "
    "answer INCONCLUSIVE.",
    "conditions_unknown": "The time between the two sides cannot be established, so whether "
    "this comparison is within the validated conditions is unknown.",
    "outside_scope_possible": "The two sides differ greatly in size; check that both are within "
    "the ranges the method was validated on.",
}

Side = tuple[ParseResult, str]
SourceFile = tuple[str, FieldMapping | None]
"""The SHA-256 of a side part's file bytes and the field mapping it was parsed with."""


def _fold(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def _words(text: str) -> list[str]:
    return [t.casefold() for t in tokenize(unicodedata.normalize("NFC", text)) if t[0].isalnum()]


def _passages(words: Sequence[str]) -> set[str]:
    return {
        hashlib.sha256("\x00".join(words[i : i + PASSAGE_WORDS]).encode()).hexdigest()
        for i in range(len(words) - PASSAGE_WORDS + 1)
    }


def _distinct_parses(parts: Iterable[Side], side_files: Sequence[SourceFile]) -> list[ParseResult]:
    """One parse per source (file hash and mapping), however the parts were packaged: the
    same exhibit pooled twice counts its parser diagnostics once, whether the caller reused
    one `ParseResult` (a spec) or parsed each repeated upload separately."""
    seen: dict[tuple[str, str | None], ParseResult] = {}
    for (parsed, _), (sha, mapping) in zip(parts, side_files, strict=True):
        key = (sha, None if mapping is None else canonical(mapping.model_dump(mode="json")))
        seen.setdefault(key, parsed)
    return list(seen.values())


def _side(
    parts: list[Side], slot: str, cfg: QualityConfig, side_files: Sequence[SourceFile]
) -> tuple[list[Message], EvidenceSideFacts]:
    corpus, quality, _ = prepare_pooled_side(
        parts,
        corpus_id=f"evidence-check-{slot}",
        author_slot="A" if slot == "known" else "B",
        quality_config=cfg,
    )
    msgs = list(corpus.messages)
    seen: set[str] = set()
    repeated = 0
    n_words = 0
    for m in msgs:
        words = _words(m.text)
        n_words += len(words)
        if len(words) < MIN_COPY_WORDS:
            continue
        key = _fold(m.text)
        repeated += key in seen
        seen.add(key)
    parses = _distinct_parses(parts, side_files)
    return msgs, EvidenceSideFacts(
        n_messages=len(msgs),
        n_words=n_words,
        n_dated=sum(m.timestamp_utc is not None for m in msgs),
        n_unparsed_lines=sum(p.n_unparsed_lines for p in parses),
        n_bad_timestamps=sum(p.n_bad_timestamps for p in parses),
        n_repeated=repeated,
        quality_warnings=list(quality.warnings),
        sufficient=quality.sufficient,
    )


def _issue(
    code: EvidenceIssueCode,
    severity: str,
    effect: EvidenceEffect,
    side: str,
    counts: dict[str, int],
    message: str,
) -> EvidenceIssue:
    return EvidenceIssue.model_validate(
        {
            "code": code,
            "severity": severity,
            "effect": effect,
            "side": side,
            "counts": counts,
            "message": message,
            "effect_text": EFFECT_TEXT[effect],
        }
    )


def _shared(known: list[Message], questioned: list[Message]) -> list[EvidenceIssue]:
    """Material on both sides: identical evidence, overlapping exports, copied text."""
    k_text = {_fold(m.text) for m in known}
    k_timed = {
        (m.timestamp_utc.isoformat(), _fold(m.text)) for m in known if m.timestamp_utc is not None
    }
    k_passages: set[str] = set()
    for m in known:
        k_passages |= _passages(_words(m.text))
    n_substantive = n_in_known = same_time = same_text = passages = 0
    for m in questioned:
        words, key = _words(m.text), _fold(m.text)
        if len(words) >= 3:
            n_substantive += 1
            n_in_known += key in k_text
        timed = m.timestamp_utc is not None and (m.timestamp_utc.isoformat(), key) in k_timed
        if timed and len(words) >= 3:
            same_time += 1
        elif len(words) >= MIN_COPY_WORDS and key in k_text:
            same_text += 1
        elif _passages(words) & k_passages:
            passages += 1
    if n_in_known >= IDENTICAL_MIN and n_in_known >= IDENTICAL_SHARE * n_substantive:
        return [
            _issue(
                "identical_evidence",
                "review",
                "not_comparable",
                "across",
                {"n_shared": n_in_known, "n_questioned": n_substantive, "n_same_time": same_time},
                f"{n_in_known} of {n_substantive} questioned messages of 3 or more words also "
                "appear on the known side.",
            )
        ]
    out = []
    if same_time:
        out.append(
            _issue(
                "overlapping_exports",
                "review",
                "may_inflate_similarity",
                "across",
                {"n_messages": same_time},
                f"{same_time} questioned {'message has' if same_time == 1 else 'messages have'} "
                "the same timestamp and text as a known message: the exports overlap.",
            )
        )
    if same_text or passages:
        parts = []
        if same_text:
            parts.append(
                f"{_n(same_text, 'questioned message')} of {MIN_COPY_WORDS} or more words "
                f"{'repeats' if same_text == 1 else 'repeat'} a known message word for word"
            )
        if passages:
            parts.append(
                f"{_n(passages, 'questioned message')} "
                f"{'shares' if passages == 1 else 'share'} a passage of {PASSAGE_WORDS} or more "
                "consecutive words with the known side"
            )
        out.append(
            _issue(
                "copied_text",
                "review",
                "may_inflate_similarity",
                "across",
                {"n_same_message": same_text, "n_shared_passage": passages},
                "; ".join(parts) + ".",
            )
        )
    return out


def _n(n: int, noun: str) -> str:
    return f"{n} {noun}{'' if n == 1 else 's'}"


def _per_side(side: str, f: EvidenceSideFacts) -> list[EvidenceIssue]:
    out = []
    if not f.sufficient:
        out.append(
            _issue(
                "sparse_input",
                "info",
                "inconclusive_expected",
                side,
                {"n_messages": f.n_messages, "n_words": f.n_words},
                f"The {side} side has {f.n_messages} usable messages ({f.n_words} words), "
                "below what the quality gate accepts.",
            )
        )
    if f.n_repeated >= 2 and f.n_repeated > DUPLICATE_SHARE * f.n_messages:
        out.append(
            _issue(
                "duplicate_messages",
                "review",
                "distorts_sample",
                side,
                {"n_repeated": f.n_repeated, "n_messages": f.n_messages},
                f"{f.n_repeated} of the {side} side's {f.n_messages} usable messages repeat an "
                f"earlier message of {MIN_COPY_WORDS} or more words.",
            )
        )
    if f.n_unparsed_lines or f.n_bad_timestamps:
        heavy = f.n_unparsed_lines > UNPARSED_SHARE * max(f.n_messages, 1)
        out.append(
            _issue(
                "unparseable_input",
                "review" if heavy else "info",
                "distorts_sample",
                side,
                {"n_unparsed_lines": f.n_unparsed_lines, "n_bad_timestamps": f.n_bad_timestamps},
                f"The {side} side's file has {f.n_unparsed_lines} lines that could not be read "
                f"as messages and {f.n_bad_timestamps} unreadable timestamps.",
            )
        )
    return out


def _dates(known: EvidenceSideFacts, questioned: EvidenceSideFacts) -> list[EvidenceIssue]:
    sides = (("known", known), ("questioned", questioned))
    undated = [s for s, f in sides if f.n_messages and f.n_dated == 0]
    partial = [s for s, f in sides if 0 < f.n_dated < f.n_messages]
    out = []
    if undated:
        where = "both" if len(undated) == 2 else undated[0]
        out.append(
            _issue(
                "dates_missing",
                "review",
                "conditions_unknown",
                where,
                {f"n_undated_{s}": f.n_messages for s, f in sides if s in undated},
                f"No usable message on the {'two sides' if where == 'both' else where + ' side'} "
                "has a readable date.",
            )
        )
    for s in partial:
        f = known if s == "known" else questioned
        out.append(
            _issue(
                "dates_partial",
                "info",
                "conditions_unknown",
                s,
                {"n_dated": f.n_dated, "n_messages": f.n_messages},
                f"{f.n_messages - f.n_dated} of the {s} side's {f.n_messages} usable messages "
                "have no readable date; the time between the sides is measured on the rest.",
            )
        )
    return out


def _balance(known: EvidenceSideFacts, questioned: EvidenceSideFacts) -> list[EvidenceIssue]:
    lo, hi = sorted((known.n_words, questioned.n_words))
    if lo == 0 or hi < IMBALANCE_RATIO * lo:
        return []
    bigger = "known" if known.n_words >= questioned.n_words else "questioned"
    return [
        _issue(
            "unbalanced_writing",
            "info",
            "outside_scope_possible",
            "both",
            {"n_words_known": known.n_words, "n_words_questioned": questioned.n_words},
            f"The {bigger} side has {hi // lo} times as many words as the other "
            f"({known.n_words} known, {questioned.n_words} questioned).",
        )
    ]


def _sources(
    known: list[Side],
    questioned: list[Side],
    files: tuple[Sequence[SourceFile], Sequence[SourceFile]],
) -> EvidenceSources:
    def refs(parts: list[Side], side_files: Sequence[SourceFile]) -> list[EvidenceSourceRef]:
        if len(parts) != len(side_files):
            raise ValueError("one source file per side part")
        return [
            EvidenceSourceRef(
                file_sha256=sha,
                account_sha256=sha256_hex(account),
                mapping_sha256=None
                if mapping is None
                else sha256_hex(canonical(mapping.model_dump(mode="json"))),
            )
            for (_, account), (sha, mapping) in zip(parts, side_files, strict=True)
        ]

    return EvidenceSources(
        known=refs(known, files[0]),
        questioned=refs(questioned, files[1]),
        known_side="pooled_union_dedup" if len(known) > 1 else "single_account",
        questioned_side="pooled_union_dedup" if len(questioned) > 1 else "single_account",
    )


def evidence_checks(
    known: list[Side],
    questioned: list[Side],
    cfg: QualityConfig,
    files: tuple[Sequence[SourceFile], Sequence[SourceFile]],
) -> EvidenceQuality:
    """The checks for one comparison. Each side is its own account first, then any pooled
    accounts, exactly as `run_comparison` receives them. `files` gives each part's file hash
    and mapping, in the same order: the checks' hash binds them (with the hashed account names
    and the pooling), so a review names exactly the evidence it reviewed."""
    k_msgs, k = _side(known, "known", cfg, files[0])
    q_msgs, q = _side(questioned, "questioned", cfg, files[1])
    issues = [
        *_shared(k_msgs, q_msgs),
        *_per_side("known", k),
        *_per_side("questioned", q),
        *_dates(k, q),
        *_balance(k, q),
    ]
    status = (
        "review" if any(i.severity == "review" for i in issues) else "info" if issues else "clear"
    )
    content: dict[str, Any] = {
        "checks_version": EVIDENCE_CHECKS_VERSION,
        "params": PARAMS,
        "status": status,
        "known": k.model_dump(mode="json"),
        "questioned": q.model_dump(mode="json"),
        "issues": [i.model_dump(mode="json") for i in issues],
        "limits": LIMITS,
        "sources": _sources(known, questioned, files).model_dump(mode="json"),
    }
    return EvidenceQuality.model_validate(content | {"checks_sha256": checks_sha256(content)})


def checks_sha256(content: dict[str, Any]) -> str:
    return sha256_hex(canonical({k: v for k, v in content.items() if k != "checks_sha256"}))


def needs_review(q: EvidenceQuality) -> list[EvidenceIssueCode]:
    return [i.code for i in q.issues if i.severity == "review"]


def accept_review(review: EvidenceReviewIn | None, q: EvidenceQuality) -> EvidenceReview | None:
    """The examiner's review of the checks shown before Compare, checked against the checks of
    what is actually being scored. None = no review was sent (recorded as not reviewed)."""
    if review is None:
        return None
    if review.checks_sha256 != q.checks_sha256:
        raise ApiError(
            409,
            "evidence_review_stale",
            "The evidence checks reviewed are not those of the files sent. Review them again.",
        )
    missing = sorted(set(needs_review(q)) - set(review.reviewed))
    if missing:
        raise ApiError(
            409,
            "evidence_review_incomplete",
            f"These evidence issues were not reviewed: {', '.join(missing)}.",
        )
    return EvidenceReview(
        checks_sha256=q.checks_sha256,
        reviewed=sorted(set(review.reviewed) & {i.code for i in q.issues}),
        via="workspace_review",
    )
