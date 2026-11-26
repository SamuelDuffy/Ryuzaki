"""Integrity audit run before any split or evaluation (outline 05A.11).

The audit removes bot/deleted authors and placeholder messages, drops exact and
near-duplicate messages (keeping the first by message_id) and flags authors with
too little text. It reports counts only; no message text leaves this module.
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from datasketch import MinHash, MinHashLSH  # type: ignore[import-untyped]
from textstyle_core.schemas import DatasetAudit, Message

# Accounts that are not people. Suffix "bot" only after "_"/"-" or as CamelCase "Bot"
# so names like "Talbot" survive; whole-name "bot..." prefixes are not matched.
DEFAULT_EXCLUDED_AUTHORS = frozenset({"[deleted]", "[removed]", "automoderator", "deleted"})
DEFAULT_BOT_PATTERN = r"(?:[_\-][Bb][Oo][Tt]|Bot)$"
PLACEHOLDER_TEXTS = frozenset({"", "[deleted]", "[removed]"})

_WS = re.compile(r"\s+")


def normalize_text(text: str) -> str:
    """Lowercase and collapse whitespace. Used for duplicate detection only."""
    return _WS.sub(" ", text.strip().lower())


def text_fingerprint(text: str) -> str:
    return hashlib.sha256(normalize_text(text).encode("utf-8")).hexdigest()


def n_tokens(text: str) -> int:
    return len(text.split())


def _shingles(norm: str, k: int) -> set[bytes]:
    return {norm[i : i + k].encode("utf-8") for i in range(len(norm) - k + 1)}


@dataclass(frozen=True)
class AuditConfig:
    min_messages: int = 20
    min_tokens: int = 0
    near_dup_threshold: float = 0.8
    near_dup_num_perm: int = 128
    shingle_size: int = 5
    # Texts with fewer shingles than this are checked for exact duplicates only:
    # MinHash on a handful of shingles is noise.
    near_dup_min_shingles: int = 10
    # Texts whose normalized length is below this are exempt from EXACT-duplicate removal.
    # 0 (default) = remove every exact duplicate (original behaviour, keeps existing datasets
    # identical). For SMS/chat, set it so independent short replies ("ok", "haha") from
    # different people are kept: they are common style, not copy-paste spam.
    exact_dup_min_chars: int = 0
    bot_pattern: str = DEFAULT_BOT_PATTERN
    excluded_authors: frozenset[str] = DEFAULT_EXCLUDED_AUTHORS
    # (min_messages, min_tokens) of ANOTHER build: authors who would be eligible there are
    # dropped here. Builds a FRESH population that build never used (e.g. a new sealed test).
    # None (default) = no effect, existing datasets unchanged.
    exclude_if_eligible_under: tuple[int, int] | None = None


@dataclass
class AuditResult:
    audit: DatasetAudit
    clean_messages: list[Message]
    eligible_authors: list[str]
    low_text_authors: list[str]
    excluded_authors: list[str] = field(default_factory=list)


def is_bot_or_deleted(author_id: str, config: AuditConfig) -> bool:
    if author_id.lower() in config.excluded_authors:
        return True
    return re.search(config.bot_pattern, author_id) is not None


class NearDuplicateIndex:
    """MinHash LSH over character shingles of normalized text."""

    def __init__(self, config: AuditConfig) -> None:
        self._config = config
        self._lsh = MinHashLSH(
            threshold=config.near_dup_threshold, num_perm=config.near_dup_num_perm
        )

    def minhash(self, text: str) -> MinHash | None:
        norm = normalize_text(text)
        if len(norm) < self._config.exact_dup_min_chars:
            return None  # exempt short texts from near-dup removal too (see exact_dup_min_chars)
        sh = _shingles(norm, self._config.shingle_size)
        if len(sh) < self._config.near_dup_min_shingles:
            return None
        mh = MinHash(num_perm=self._config.near_dup_num_perm, seed=1)
        mh.update_batch(list(sh))
        return mh

    def query_then_insert(self, key: str, mh: MinHash) -> list[str]:
        hits: list[str] = self._lsh.query(mh)
        self._lsh.insert(key, mh)
        return hits


def exact_dup_eligible(text: str, config: AuditConfig) -> bool:
    return len(normalize_text(text)) >= config.exact_dup_min_chars


def find_near_duplicate_pairs(
    messages: Sequence[Message], config: AuditConfig | None = None
) -> list[tuple[str, str]]:
    """Return (earlier_id, later_id) pairs whose texts are exact or near duplicates."""
    cfg = config or AuditConfig()
    index = NearDuplicateIndex(cfg)
    seen_exact: dict[str, str] = {}
    pairs: list[tuple[str, str]] = []
    for m in sorted(messages, key=lambda x: x.message_id):
        if exact_dup_eligible(m.text, cfg):
            fp = text_fingerprint(m.text)
            if fp in seen_exact:
                pairs.append((seen_exact[fp], m.message_id))
                continue
            seen_exact[fp] = m.message_id
        mh = index.minhash(m.text)
        if mh is None:
            continue
        pairs.extend(
            (hit, m.message_id) for hit in sorted(index.query_then_insert(m.message_id, mh))
        )
    return pairs


def audit_messages(
    messages: Iterable[Message],
    *,
    dataset_id: str,
    author_id_semantics: str,
    config: AuditConfig | None = None,
    extra_warnings: Sequence[str] = (),
) -> AuditResult:
    """Clean `messages` and return counts plus the surviving messages.

    Order of operations: drop bot/deleted authors -> drop placeholder texts ->
    drop exact duplicates -> drop near duplicates -> flag low-text authors.
    Messages are processed in message_id order so the kept copy is deterministic.
    """
    cfg = config or AuditConfig()
    warnings = list(extra_warnings)
    all_msgs = sorted(messages, key=lambda m: m.message_id)
    ids = [m.message_id for m in all_msgs]
    if len(ids) != len(set(ids)):
        raise ValueError("input contains duplicate message_id values; deduplicate in the adapter")
    authors_all = {m.author_id for m in all_msgs}
    bot_authors = sorted(a for a in authors_all if is_bot_or_deleted(a, cfg))
    bot_set = set(bot_authors)

    n_placeholder = 0
    n_exact = 0
    n_near = 0
    seen_exact: set[str] = set()
    index = NearDuplicateIndex(cfg)
    kept: list[Message] = []
    for m in all_msgs:
        if m.author_id in bot_set:
            continue
        if normalize_text(m.text) in PLACEHOLDER_TEXTS:
            n_placeholder += 1
            continue
        if exact_dup_eligible(m.text, cfg):
            fp = text_fingerprint(m.text)
            if fp in seen_exact:
                n_exact += 1
                continue
            seen_exact.add(fp)
        mh = index.minhash(m.text)
        if mh is not None and index.query_then_insert(m.message_id, mh):
            n_near += 1
            continue
        kept.append(m)
    if n_placeholder:
        warnings.append(f"dropped {n_placeholder} empty/placeholder messages")

    per_author_msgs: dict[str, int] = defaultdict(int)
    per_author_tokens: dict[str, int] = defaultdict(int)
    for m in kept:
        per_author_msgs[m.author_id] += 1
        per_author_tokens[m.author_id] += n_tokens(m.text)
    # Authors whose every message was removed count as low-text too.
    low = sorted(
        a
        for a in authors_all - bot_set
        if per_author_msgs[a] < cfg.min_messages or per_author_tokens[a] < cfg.min_tokens
    )
    low_set = set(low)
    eligible = sorted(a for a in per_author_msgs if a not in low_set)
    if cfg.exclude_if_eligible_under is not None:
        om, ot = cfg.exclude_if_eligible_under
        n_before = len(eligible)
        eligible = [
            a for a in eligible if not (per_author_msgs[a] >= om and per_author_tokens[a] >= ot)
        ]
        warnings.append(
            f"fresh population: dropped {n_before - len(eligible)} author(s) eligible under "
            f"min_messages={om}, min_tokens={ot}"
        )

    audit = DatasetAudit(
        dataset_id=dataset_id,
        n_messages=len(all_msgs),
        n_authors=len(authors_all),
        n_exact_duplicates=n_exact,
        n_near_duplicates=n_near,
        n_bot_or_deleted_authors=len(bot_authors),
        n_low_text_authors=len(low),
        author_id_semantics=author_id_semantics,
        warnings=warnings,
    )
    return AuditResult(
        audit=audit,
        clean_messages=[m for m in kept if m.author_id not in low_set]
        if cfg.exclude_if_eligible_under is None
        else [m for m in kept if m.author_id in set(eligible)],
        eligible_authors=eligible,
        low_text_authors=low,
        excluded_authors=bot_authors,
    )
