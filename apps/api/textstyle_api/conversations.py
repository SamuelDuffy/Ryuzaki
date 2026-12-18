"""Conversation separation between the two sides (forum route; owner decision 2026-12-14).

The forum re-check (experiments/notes/forum-recheck.md) measured different writers whose
messages come from the SAME conversation, and their false-SUPPORTS rate failed the predeclared
rule in every size condition, for the deployed and the candidate forum routes. So on the forum
route "the known and questioned writing come from the same conversation" is a condition that
was not validated for SUPPORTS (docs/notes/forum-same-conversation.md).

This module establishes, from parse metadata only (never text), whether the two sides share a
conversation, and loads the re-check's measured rates for the loaded profile. Conversation
identity follows Phase 01's ConversationRef: it is exhibit-scoped (the exhibit is the file's
SHA-256, so the same bytes are one exhibit whatever slot or id they were uploaded under) and two
exhibits are never merged because a label or native id is equal. No importer establishes a
platform namespace (docs/notes/01-foundation.md), so there is no cross-exhibit identity.

- A message's conversation key is (exhibit SHA-256, native conversation id). An importer that
  gives the whole file as the conversation (txt_chat, WhatsApp, and the Discord/Telegram
  fallback when the export has no channel/chat id) sets `conversation_id = source_id`; that is
  recorded as the exhibit itself, so the slot name an upload came in under never matters.
- Every usable message of a side is read (core `classify`, the selection the comparison uses),
  across the side's own account and any pooled accounts. This is a superset of the scored
  subsample, so a shared conversation anywhere in the side counts (conservative).
"""

from __future__ import annotations

import functools
import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from textstyle_core.ingest import ParseResult, RawMessage
from textstyle_core.normalize import classify

from .settings import _REPO_ROOT

WHOLE_EXHIBIT = ""
"""Native-id slot of a key whose conversation is the whole exhibit (conversation_id = source_id)."""

FORUM_ROUTE = "forum"
"""The only route the condition applies to. Other routes need their own evidence."""

FORUM_RECHECK_ANALYSES = (
    "artifacts/analyses/forum_recheck-deployed-fresh2016-c46d83ed",
    "artifacts/analyses/forum_recheck-candidate-fresh2016-e9d17ce1",
)
"""The re-check's fresh-test applies, one per forum profile it measured (the deployed
bac18e3a and the candidate f097d30a). Each report.json names the bundle SHA-256 it scored; the
profile loaded here is matched by that hash. Every rate shown is copied from these files."""

SameConversation = Literal["shared", "separate", "ids_missing", "ids_repeat_across_exhibits"]


@dataclass(frozen=True)
class SideConversations:
    """Conversation metadata of one side's usable messages (no text, no labels kept elsewhere)."""

    keys: frozenset[tuple[str, str]]
    """(exhibit SHA-256, native conversation id or WHOLE_EXHIBIT) of every message that has one."""
    n_messages: int
    n_without: int
    """Usable messages that carry no conversation id."""


@dataclass(frozen=True)
class ConversationFacts:
    known: SideConversations
    questioned: SideConversations

    def status(self) -> tuple[SameConversation, int]:
        """Whether the sides share a conversation, and how many conversations they share.

        - shared: a key (exhibit, conversation) is on both sides, whatever else is missing;
        - ids_missing: a side has messages without a conversation id, so a shared
          conversation cannot be ruled out;
        - ids_repeat_across_exhibits: different exhibits use the same native conversation id.
          Refs are exhibit-scoped, so they are not merged, but separation is not established;
        - separate: every message carries an id and no conversation is on both sides."""
        k, q = self.known, self.questioned
        shared = k.keys & q.keys
        if shared:
            return "shared", len(shared)
        if k.n_without or q.n_without:
            return "ids_missing", 0
        ids_k = {c for _, c in k.keys if c != WHOLE_EXHIBIT}
        ids_q = {c for _, c in q.keys if c != WHOLE_EXHIBIT}
        if ids_k & ids_q:
            return "ids_repeat_across_exhibits", 0
        return "separate", 0


def side_conversations(parts: Sequence[tuple[ParseResult, str, str]]) -> SideConversations:
    """One side from its accounts: (parsed file, exact speaker, file SHA-256) each."""
    return account_conversations(
        [(tuple(m for m in p.messages if m.speaker == s), p.source_id, sha) for p, s, sha in parts]
    )


def account_conversations(
    parts: Sequence[tuple[Sequence[RawMessage], str, str]],
) -> SideConversations:
    """One side from its accounts' own raw messages: (messages, file source_id, file SHA-256)
    each. Only usable messages (core `classify`) count."""
    keys: set[tuple[str, str]] = set()
    n = without = 0
    for raws, source_id, sha in parts:
        for m in raws:
            if classify(m.text, m.speaker).reason is not None:
                continue
            n += 1
            conv = m.conversation_id
            if conv is None:
                without += 1
            else:
                keys.add((sha, WHOLE_EXHIBIT if conv == source_id else conv))
    return SideConversations(frozenset(keys), n, without)


def facts_for(
    known: Sequence[tuple[ParseResult, str, bytes]],
    questioned: Sequence[tuple[ParseResult, str, bytes]],
) -> ConversationFacts:
    """Both sides from (parsed file, exact speaker, file bytes) accounts."""

    def side(parts: Sequence[tuple[ParseResult, str, bytes]]) -> SideConversations:
        return side_conversations([(p, s, hashlib.sha256(d).hexdigest()) for p, s, d in parts])

    return ConversationFacts(side(known), side(questioned))


@functools.cache
def _analyses() -> tuple[tuple[str, dict[str, Any]], ...]:
    """The re-check reports, each checked against its committed checksums.sha256."""
    out = []
    for rel in FORUM_RECHECK_ANALYSES:
        d = _REPO_ROOT / rel
        body = (d / "report.json").read_bytes()
        sums: dict[str, str] = {}
        for line in (d / "checksums.sha256").read_text().splitlines():
            if line.strip():
                digest, name = line.split(maxsplit=1)
                sums[name.strip()] = digest
        if sums.get("report.json") != hashlib.sha256(body).hexdigest():
            raise ValueError(f"{rel}/report.json does not match its checksums.sha256")
        out.append((f"{rel}/report.json", json.loads(body)))
    return tuple(out)


def forum_evidence(bundle_sha256: str | None) -> dict[str, Any] | None:
    """The re-check's same-conversation results for the profile with this bundle hash, as
    {source, rule, cells: [{known, questioned, false_supports, n_authors, ci_upper, passes}]},
    or None when the re-check did not measure this profile. Values are copied, not computed."""
    if bundle_sha256 is None:
        return None
    for source, r in _analyses():
        if r.get("profile_bundle_sha256") != bundle_sha256 or r.get("register") != FORUM_ROUTE:
            continue
        cells = []
        for c in r["conditions"]:
            k, q = (int(x) for x in c["condition"].split("x"))
            neg = c["different_author"]["negative_same_conversation"]
            cells.append(
                {
                    "known": k,
                    "questioned": q,
                    "false_supports": dict(neg["supports"]),
                    "n_authors": int(neg["n_authors"]),
                    "passes": bool(c["rule"]["negative_same_conversation"]["passes"]),
                }
            )
        return {
            "source": source,
            "profile": r["profile"],
            "max_upper_ci": float(r["decision_rule"]["max_false_supports_upper_ci"]),
            "cells": cells,
        }
    return None


def cell_for(evidence: dict[str, Any], n_known: int, n_questioned: int) -> dict[str, Any] | None:
    """The measured condition to cite: the largest known count <= the case's, then the largest
    questioned count <= the case's (never more text than the case had, as `lookup` does)."""
    cells = evidence["cells"]
    fit = [c for c in cells if c["known"] <= n_known and c["questioned"] <= n_questioned]
    return max(fit, key=lambda c: (c["known"], c["questioned"]), default=None)
