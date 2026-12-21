"""Rules of the custody log (schemas/custody.py, roadmap LE01) and the hash chain it shares with
the lifecycle log (schemas/lifecycle.py). Pure functions; the API stores and audits.

- `seal` / `verify_chain`: each event carries its predecessor's SHA-256 and its own.
- `fold`: an item's current state from its events, corrections applied.
- `check_*`: what an appended event must satisfy (fixed error codes).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any, TypeVar

from pydantic import BaseModel

from .schemas.custody import CORRECTABLE, CustodyEvent, CustodyItemState, CustodyStatus

GENESIS = "0" * 64

M = TypeVar("M", bound=BaseModel)


def _digest(fields: dict[str, Any]) -> str:
    body = {k: v for k, v in fields.items() if k != "event_sha256"}
    text = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def seal(model: type[M], fields: dict[str, Any], prev: Sequence[BaseModel]) -> M:
    """A new event appended after `prev`: its seq, prev_sha256 and event_sha256 filled in."""
    last = prev[-1] if prev else None
    draft = model.model_validate(
        {
            **fields,
            "seq": len(prev) + 1,
            "prev_sha256": getattr(last, "event_sha256", GENESIS),
            "event_sha256": GENESIS,
        }
    )
    return draft.model_copy(update={"event_sha256": _digest(draft.model_dump(mode="json"))})


def verify_chain(events: Sequence[BaseModel]) -> list[str]:
    """Problems found (empty = intact): numbering, links and each event's own digest."""
    problems: list[str] = []
    prev = GENESIS
    for i, e in enumerate(events, start=1):
        d = e.model_dump(mode="json")
        if d.get("seq") != i:
            problems.append(f"event {i}: numbered {d.get('seq')}")
        if d.get("prev_sha256") != prev:
            problems.append(f"event {i}: does not follow the event before it")
        if _digest(d) != d.get("event_sha256"):
            problems.append(f"event {i}: its contents changed after it was recorded")
        prev = str(d.get("event_sha256"))
    return problems


def is_append(before: Sequence[BaseModel], after: Sequence[BaseModel]) -> bool:
    """True when `after` keeps every event of `before`, unchanged and in order."""
    return len(after) >= len(before) and all(
        a.model_dump(mode="json") == b.model_dump(mode="json")
        for a, b in zip(before, after, strict=False)
    )


# -- folding ----------------------------------------------------------------------------------


def effective(events: Sequence[CustodyEvent]) -> dict[str, CustodyEvent]:
    """Each recorded event as it stands after its corrections (latest correction wins)."""
    out = {e.event_id: e for e in events if e.kind != "corrected"}
    for c in events:
        if c.kind != "corrected" or c.supersedes is None or c.supersedes not in out:
            continue
        target = out[c.supersedes]
        changes: dict[str, Any] = {}
        for f in CORRECTABLE.get(target.kind, frozenset()):
            value = getattr(c, f)
            if value is not None:
                changes["at" if f == "corrected_at" else f] = value
        out[target.event_id] = target.model_copy(update=changes)
    return out


def fold(events: Sequence[CustodyEvent]) -> dict[str, CustodyItemState]:
    """Every item's current state, in registration order."""
    eff = effective(events)
    by_item: dict[str, list[CustodyEvent]] = {}
    for e in events:
        by_item.setdefault(e.item_id, []).append(e)
    items: dict[str, CustodyItemState] = {}
    for item_id, evs in by_item.items():
        reg = next((eff[e.event_id] for e in evs if e.kind == "registered"), None)
        if reg is None:
            continue
        exhibits, requests = reg.exhibit_ids or (), reg.request_ids or ()
        holder, location, condition = reg.to_party, reg.location, reg.condition
        status: CustodyStatus = "in_custody"
        last_transfer: CustodyEvent | None = None
        acknowledged: set[str] = set()
        for raw in evs:
            if raw.kind == "relinked":
                exhibits, requests = raw.exhibit_ids or (), raw.request_ids or ()
            elif raw.kind == "transferred":
                last_transfer = eff[raw.event_id]
                holder, location = last_transfer.to_party, last_transfer.location
                condition = last_transfer.condition
            elif raw.kind == "received" and raw.acknowledges is not None:
                acknowledged.add(raw.acknowledges)
                if last_transfer is not None and raw.acknowledges == last_transfer.event_id:
                    condition = eff[raw.event_id].condition
        pending: str | None = None
        if last_transfer is not None:
            if last_transfer.reason == "return":
                status = "returned"  # it left the lab: no receipt is expected here
            elif last_transfer.event_id not in acknowledged:
                status, pending = "awaiting_receipt", last_transfer.event_id
        items[item_id] = CustodyItemState(
            item_id=item_id,
            description=reg.description or "",
            item_kind=reg.item_kind or "other",
            exhibit_ids=tuple(exhibits),
            request_ids=tuple(requests),
            holder=holder or "",
            location=location or "",
            condition=condition or "not_recorded",
            status=status,
            pending_transfer_id=pending,
            registered_at=reg.at,
            last_event_at=max(eff[e.event_id].at for e in evs if e.event_id in eff),
            n_events=len(evs),
            n_corrections=sum(1 for e in evs if e.kind == "corrected"),
        )
    return items


# -- checks on a new event --------------------------------------------------------------------


def check_time(at: datetime, now: datetime) -> str | None:
    return "time_in_future" if at > now else None


def check_transfer(state: CustodyItemState | None, from_party: str, at: datetime) -> str | None:
    if state is None:
        return "unknown_item"
    if state.pending_transfer_id is not None:
        return "receipt_pending"
    if from_party.strip().casefold() != state.holder.strip().casefold():
        return "from_not_current_holder"
    if at < state.last_event_at:
        return "out_of_order"
    return None


def check_receipt(
    state: CustodyItemState | None, events: Sequence[CustodyEvent], acknowledges: str, at: datetime
) -> str | None:
    if state is None:
        return "unknown_item"
    target = next((e for e in events if e.event_id == acknowledges), None)
    if target is None or target.item_id != state.item_id or target.kind != "transferred":
        return "not_a_transfer"
    if state.pending_transfer_id != acknowledges:
        return "not_awaiting_receipt"
    if at < effective(events)[acknowledges].at:
        return "out_of_order"
    return None


def check_correction(
    events: Sequence[CustodyEvent], item_id: str, supersedes: str, fields: dict[str, Any]
) -> str | None:
    target = next((e for e in events if e.event_id == supersedes), None)
    if target is None or target.item_id != item_id:
        return "unknown_event"
    allowed = CORRECTABLE.get(target.kind)
    if allowed is None:
        return "not_correctable"
    sent = {k for k, v in fields.items() if v is not None}
    if not sent:
        return "nothing_corrected"
    if sent - allowed:
        return "field_not_correctable"
    return None
