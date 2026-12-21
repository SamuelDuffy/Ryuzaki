"""Reviewed number-to-alias links (gap 11): state transitions and controls, case-independent.

The API (`ryuzaki_api.number_links`) stores links and resolves their sources; this module holds
the rules that need no storage:
- `next_status`: the only allowed transitions (proposed -> confirmed | rejected,
  confirmed -> revoked). Rejected and revoked are final; nothing is ever deleted.
- `controls`: what an examiner must see beside a link. Links that share a number with another
  alias are never merged or chained: an overlapping window is `shared_number`, a disjoint one
  `recycled_number`. An account with the same label in another exhibit is a different account
  (`same_label_other_exhibit`). A number with no E.164 form is flagged (`number_not_e164`).
- `export_state`: an export stands only while every link it held is still confirmed.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

from .schemas.cdr import CdrRecord
from .schemas.identifiers import ParsedIdentifier
from .schemas.number_links import (
    NumberLinkAlias,
    NumberLinkControl,
    NumberLinkOpKind,
    NumberLinkScope,
    NumberLinkStatus,
)

LIMITS = (
    "proposal_is_not_an_assertion",
    "confirmed_link_is_an_examiner_assertion_not_a_computed_result",
    "no_merge_of_number_and_alias_identities",
    "shared_or_recycled_numbers_stay_separate_links",
    "same_label_in_another_exhibit_is_another_account",
    "confidence_is_the_examiners_stated_level_not_a_probability",
    "revoked_links_are_left_out_of_display_exports_and_correlation",
)

_NEXT: dict[tuple[NumberLinkStatus, NumberLinkOpKind], NumberLinkStatus] = {
    ("proposed", "confirm"): "confirmed",
    ("proposed", "reject"): "rejected",
    ("confirmed", "revoke"): "revoked",
}


def next_status(status: NumberLinkStatus, op: NumberLinkOpKind) -> NumberLinkStatus | None:
    """The status after `op`, or None when `op` is not allowed from `status`."""
    return _NEXT.get((status, op))


def overlaps(a: NumberLinkScope, b: NumberLinkScope) -> bool:
    """Whether two validity windows share an instant (an open side is unbounded)."""
    lo = max((t for t in (a.valid_from, b.valid_from) if t is not None), default=None)
    hi = min((t for t in (a.valid_to, b.valid_to) if t is not None), default=None)
    return lo is None or hi is None or lo < hi


class LinkView:
    """The fields `controls` reads from a stored link."""

    def __init__(
        self,
        link_id: str,
        status: NumberLinkStatus,
        number: tuple[str, str],
        alias: NumberLinkAlias,
        scope: NumberLinkScope,
    ) -> None:
        self.link_id = link_id
        self.status = status
        self.number = number
        self.alias = alias
        self.scope = scope


_LIVE: frozenset[NumberLinkStatus] = frozenset({"proposed", "confirmed"})


def controls(
    link: LinkView,
    others: Sequence[LinkView],
    accounts: Mapping[str, Iterable[str]],
    unresolved: bool = False,
) -> tuple[NumberLinkControl, ...]:
    """The controls of `link` against the case's other links and accounts.

    `accounts` maps each message exhibit to its account labels. Only proposed and confirmed
    links count as rivals: a rejected or revoked link asserts nothing."""
    out: list[NumberLinkControl] = []
    if link.number[1] != "e164":
        out.append(NumberLinkControl(kind="number_not_e164"))
    for o in others:
        if o.link_id == link.link_id or o.status not in _LIVE or o.number != link.number:
            continue
        if o.alias == link.alias:
            continue
        kind = "shared_number" if overlaps(link.scope, o.scope) else "recycled_number"
        out.append(NumberLinkControl(kind=kind, link_id=o.link_id, alias=o.alias))
    label = link.alias.account.casefold()
    for fid in sorted(accounts, key=lambda f: int(f[1:])):
        if fid == link.alias.file_id:
            continue
        for acc in sorted(accounts[fid]):
            if acc.casefold() == label:
                out.append(
                    NumberLinkControl(
                        kind="same_label_other_exhibit",
                        alias=NumberLinkAlias(file_id=fid, account=acc),
                    )
                )
    if unresolved:
        out.append(NumberLinkControl(kind="source_unresolved"))
    return tuple(out)


def export_state(
    link_ids: Sequence[str], status: Mapping[str, NumberLinkStatus]
) -> tuple[str, ...]:
    """The links of an export that are no longer confirmed (empty: the export stands)."""
    return tuple(i for i in link_ids if status.get(i) != "confirmed")


def cdr_identifiers(records: Sequence[CdrRecord]) -> list[ParsedIdentifier]:
    """The served and other-party numbers of CDR rows as record identifiers (cross-case
    correlation): one per number a row holds, by record index, under the column it was
    written in. A row that assigns no side (unknown call type, malformed row) gives none."""
    out: list[ParsedIdentifier] = []
    for r in records:
        for p in (r.served, r.other):
            if p is None:
                continue
            column = next((c.column for c in r.raw if c.value == p.original), None)
            out.append(
                ParsedIdentifier(
                    source="record_column", item=r.record_index, column=column, phone=p
                )
            )
    return out
