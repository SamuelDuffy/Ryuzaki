"""Matched conversation windows for one dyad (roadmap ER08): selection rules only, no scoring.

A port of the selection rules in Codex's exploratory pilot
(`experiments/forensic_research/accommodation/longitudinal.py` with the reader of
`robustness/public_pilot.py`), kept rule for rule so a parity test can compare the two on the
same synthetic records. What is ported:

- the message rules of the reader (quote-marked lines, a readable time, 8 to 150 words, a
  conversation), in the reader's order;
- `matched_replies`: per conversation with at least three eligible messages, each explicit
  reply from one account to another earlier message, at most one per ordered account pair per
  conversation, paired with the latest strictly earlier third-party message of the same
  conversation whose length is within a factor of two of the parent and whose text differs
  from both;
- the dyad rules of `summarize`: at least four matched replies, the last early reply and the
  first late reply at least 30 days apart, the first two and last two replies as the early and
  late windows, twelve distinct texts.

What is NOT ported: the pooled-sample rules (one dyad per account and conversation across the
whole sample) and everything after window selection (profile distances, the partner-minus-
control contrast, bootstrap, shuffle tail). Nothing here scores, tests or concludes; it builds
windows and says which rule excluded a dyad. Text enters these functions in memory and only
its exact equality and word count are used.
"""

from __future__ import annotations

from collections.abc import Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

ACCOMMODATION_REVISION = "1"
"""Bump when a selection rule changes."""

QUOTE_PREFIXES = (">", ":")
MIN_WORDS = 8
MAX_WORDS = 150
MIN_CONVERSATION_MESSAGES = 3
CONTROL_LENGTH_RATIO = (0.5, 2.0)
MIN_MATCHED_REPLIES = 4
REPLIES_PER_WINDOW = 2
MIN_GAP_DAYS = 30
DAY_SECONDS = 86400

MessageExclusion = Literal["quoted_lines", "undated", "length_out_of_range", "no_conversation"]
ReplyOutcome = Literal[
    "matched",
    "conversation_too_small",
    "parent_not_earlier",
    "dyad_already_matched_in_conversation",
    "no_matched_control",
]
DyadRule = Literal["fewer_than_four_matched_replies", "gap_below_minimum", "repeated_text"]


def message_exclusion(
    text: str, utc_seconds: float | None, conversation: Hashable | None
) -> MessageExclusion | None:
    """The reader's rule that drops one message, in the reader's order, or None."""
    body = text.strip()
    if any(line.lstrip().startswith(QUOTE_PREFIXES) for line in body.splitlines()):
        return "quoted_lines"
    if utc_seconds is None:
        return "undated"
    if not MIN_WORDS <= len(body.split()) <= MAX_WORDS:
        return "length_out_of_range"
    if conversation is None:
        return "no_conversation"
    return None


@dataclass(frozen=True)
class Post:
    """One eligible message. `key` is the caller's id (a message ref); `reply_to` is the key of
    the message it explicitly replies to, when that is known."""

    key: Hashable
    account: str
    time: float
    text: str
    reply_to: Hashable | None

    @property
    def length(self) -> int:
        return len(self.text.split())


@dataclass(frozen=True)
class MatchedReply:
    conversation: Hashable
    focal: Post
    parent: Post
    control: Post


@dataclass(frozen=True)
class Matching:
    rows: dict[tuple[str, str], list[MatchedReply]]
    """(focal account, partner account) -> matched replies, in the order they were found."""
    outcomes: dict[Hashable, ReplyOutcome]
    """Every explicit reply to another account's message of the same conversation, by key."""


def match_replies(threads: Mapping[Hashable, Mapping[Hashable, Post]]) -> Matching:
    """`matched_replies` of the pilot, plus the outcome of each explicit reply.

    `threads` maps a conversation to its eligible posts by key, in source order (the order
    the sort falls back on for equal times)."""
    rows: dict[tuple[str, str], list[MatchedReply]] = {}
    outcomes: dict[Hashable, ReplyOutcome] = {}
    for root, thread in threads.items():
        if len(thread) < MIN_CONVERSATION_MESSAGES:
            for post in thread.values():
                parent = thread.get(post.reply_to) if post.reply_to is not None else None
                if parent is not None and parent.account != post.account:
                    outcomes[post.key] = "conversation_too_small"
            continue
        posts = sorted(thread.values(), key=lambda p: p.time)
        used: set[tuple[str, str]] = set()
        for focal in posts:
            parent = thread.get(focal.reply_to) if focal.reply_to is not None else None
            if parent is None or focal.account == parent.account:
                continue
            if parent.time >= focal.time:
                outcomes[focal.key] = "parent_not_earlier"
                continue
            dyad = (focal.account, parent.account)
            if dyad in used:
                outcomes[focal.key] = "dyad_already_matched_in_conversation"
                continue
            outcomes[focal.key] = "no_matched_control"
            for control in reversed(posts):
                if (
                    control.time < parent.time
                    and control.account not in dyad
                    and CONTROL_LENGTH_RATIO[0]
                    <= control.length / parent.length
                    <= CONTROL_LENGTH_RATIO[1]
                    and len({focal.text, parent.text, control.text}) == 3
                ):
                    rows.setdefault(dyad, []).append(MatchedReply(root, focal, parent, control))
                    used.add(dyad)
                    outcomes[focal.key] = "matched"
                    break
    return Matching(rows, outcomes)


@dataclass(frozen=True)
class DyadSelection:
    replies: tuple[MatchedReply, ...]
    """The dyad's matched replies sorted by reply time."""
    excluded_by: DyadRule | None
    gap_seconds: float | None
    """From the last early reply to the first late reply (None below four replies)."""
    n_distinct_texts: int | None
    """Distinct texts among the twelve window messages (None before that rule is reached)."""

    @property
    def early(self) -> tuple[MatchedReply, ...]:
        return () if self.excluded_by else self.replies[:REPLIES_PER_WINDOW]

    @property
    def late(self) -> tuple[MatchedReply, ...]:
        return () if self.excluded_by else self.replies[-REPLIES_PER_WINDOW:]


def select_windows(replies: Iterable[MatchedReply]) -> DyadSelection:
    """The dyad rules of `summarize`, in its order."""
    ordered = tuple(sorted(replies, key=lambda r: r.focal.time))
    if len(ordered) < MIN_MATCHED_REPLIES:
        return DyadSelection(ordered, "fewer_than_four_matched_replies", None, None)
    gap = ordered[-2].focal.time - ordered[1].focal.time
    if gap < MIN_GAP_DAYS * DAY_SECONDS:
        return DyadSelection(ordered, "gap_below_minimum", gap, None)
    chosen = (*ordered[:REPLIES_PER_WINDOW], *ordered[-REPLIES_PER_WINDOW:])
    texts = {p.text for r in chosen for p in (r.focal, r.parent, r.control)}
    if len(texts) != 3 * len(chosen):
        return DyadSelection(ordered, "repeated_text", gap, len(texts))
    return DyadSelection(ordered, None, gap, len(texts))


def candidate_counts(matching: Matching) -> tuple[int, int]:
    """The pilot's first two counts: dyads with any matched reply, and those meeting the
    four-reply and minimum-gap rules (for the parity test)."""
    eligible = 0
    for replies in matching.rows.values():
        sel = select_windows(replies)
        eligible += sel.excluded_by not in ("fewer_than_four_matched_replies", "gap_below_minimum")
    return len(matching.rows), eligible


def selected_keys(sel: DyadSelection) -> Sequence[tuple[Hashable, Hashable, Hashable]]:
    """(focal, parent, control) keys of the early then late window (empty when excluded)."""
    return [(r.focal.key, r.parent.key, r.control.key) for r in (*sel.early, *sel.late)]
