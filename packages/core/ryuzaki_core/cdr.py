"""Case-level reconciliation of normalized CDR exhibits (competitor gap 5, `cdr-v1`).

Rows come from `ingest.cdr_records.read_cdr`, one exhibit at a time. Here they are put together
in exhibit order:

- **Duplicates.** Two normalized rows are the same call event when the served number, the other
  party (each by its compared form), the event type, the direction, the UTC start and the
  duration are all equal. The first copy in exhibit order (then row order) is kept; a later copy
  is excluded `duplicate_in_same_upload` or `duplicate_in_other_upload` and names the kept row.
- **Overlapping uploads.** Two exhibits whose normalized periods overlap are listed with the
  shared period, how many events in it are in both and how many in one export only.
- **Connections.** Normalized, kept events grouped by served number and other party, with
  observed counts only. A number with no E.164 form is never merged with one that has one.

Nothing is guessed or scored: this is exact equality of normalized values.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from .schemas.artifacts import ArtifactRef
from .schemas.cdr import (
    CdrConnection,
    CdrEventRow,
    CdrExclusion,
    CdrNumberKey,
    CdrOverlap,
    CdrProfileName,
    CdrReasonCount,
    CdrRecord,
)
from .schemas.identifiers import ParsedPhoneNumber

LIMITS = (
    "carrier_records_only",
    "not_a_handset_location",
    "no_person_attribution",
    "numbers_compared_exactly",
    "time_zones_as_declared",
    "profiles_as_documented",
)


@dataclass(frozen=True)
class CdrExhibitRows:
    file_id: str
    profile: CdrProfileName
    records: tuple[CdrRecord, ...]
    refs: tuple[ArtifactRef, ...]


def number_key(p: ParsedPhoneNumber) -> CdrNumberKey:
    if p.e164 is not None:
        return CdrNumberKey(compared=p.e164, status="e164")
    return CdrNumberKey(compared=(p.digits or p.original.strip())[:80], status=p.status)


_EventKey = tuple[str, str, str, str, str, str, datetime, int]


def event_key(r: CdrRecord) -> _EventKey:
    assert r.served and r.other and r.event_type and r.direction and r.start_utc
    assert r.duration_s is not None
    s, o = number_key(r.served), number_key(r.other)
    return (
        s.status,
        s.compared,
        o.status,
        o.compared,
        r.event_type,
        r.direction,
        r.start_utc,
        r.duration_s,
    )


@dataclass(frozen=True)
class Reconciled:
    rows: tuple[CdrEventRow, ...]
    connections: tuple[CdrConnection, ...]
    overlaps: tuple[CdrOverlap, ...]
    excluded_by_reason: tuple[CdrReasonCount, ...]


def reconcile(exhibits: Sequence[CdrExhibitRows]) -> Reconciled:
    kept: dict[_EventKey, tuple[str, ArtifactRef]] = {}
    rows: list[CdrEventRow] = []
    for x in exhibits:
        for rec, ref in zip(x.records, x.refs, strict=True):
            reasons: tuple[CdrExclusion, ...] = rec.reasons
            dup: ArtifactRef | None = None
            if not reasons:
                k = event_key(rec)
                first = kept.get(k)
                if first is None:
                    kept[k] = (x.file_id, ref)
                else:
                    reasons = (
                        "duplicate_in_same_upload"
                        if first[0] == x.file_id
                        else "duplicate_in_other_upload",
                    )
                    dup = first[1]
            rows.append(
                CdrEventRow(
                    ref=ref,
                    artifact_id=ref.artifact_id(),
                    file_id=x.file_id,
                    profile=x.profile,
                    status="excluded" if reasons else "normalized",
                    reasons=reasons,
                    record=rec,
                    duplicate_of=dup,
                )
            )
    by_reason = Counter(r for row in rows for r in row.reasons)
    return Reconciled(
        rows=tuple(rows),
        connections=_connections(rows),
        overlaps=_overlaps(exhibits),
        excluded_by_reason=tuple(
            CdrReasonCount(reason=k, count=v) for k, v in sorted(by_reason.items())
        ),
    )


def _connections(rows: Sequence[CdrEventRow]) -> tuple[CdrConnection, ...]:
    groups: dict[tuple[str, str, str, str], list[CdrEventRow]] = defaultdict(list)
    for row in rows:
        if row.status != "normalized":
            continue
        r = row.record
        assert r.served and r.other
        s, o = number_key(r.served), number_key(r.other)
        groups[(s.status, s.compared, o.status, o.compared)].append(row)
    out = []
    for (ss, sc, os_, oc), g in groups.items():
        recs = [row.record for row in g]
        times = [r.start_utc for r in recs if r.start_utc is not None]
        out.append(
            CdrConnection(
                served=CdrNumberKey(compared=sc, status=ss),
                other=CdrNumberKey(compared=oc, status=os_),
                n_events=len(recs),
                n_outgoing=sum(r.direction == "outgoing" for r in recs),
                n_incoming=sum(r.direction == "incoming" for r in recs),
                n_voice=sum(r.event_type == "voice" for r in recs),
                n_sms=sum(r.event_type == "sms" for r in recs),
                total_duration_s=sum(r.duration_s or 0 for r in recs),
                first_utc=min(times),
                last_utc=max(times),
                file_ids=tuple(dict.fromkeys(row.file_id for row in g)),
            )
        )
    return tuple(sorted(out, key=lambda c: (-c.n_events, c.served.compared, c.other.compared)))


def _overlaps(exhibits: Sequence[CdrExhibitRows]) -> tuple[CdrOverlap, ...]:
    events = [[r for r in x.records if not r.reasons] for x in exhibits]
    out = []
    for i in range(len(exhibits)):
        for j in range(i + 1, len(exhibits)):
            a, b = events[i], events[j]
            if not a or not b:
                continue
            start = max(min(_t(r) for r in a), min(_t(r) for r in b))
            end = min(max(_t(r) for r in a), max(_t(r) for r in b))
            if start > end:
                continue
            ka = Counter(event_key(r) for r in a if start <= _t(r) <= end)
            kb = Counter(event_key(r) for r in b if start <= _t(r) <= end)
            both = sum((ka & kb).values())
            out.append(
                CdrOverlap(
                    file_ids=(exhibits[i].file_id, exhibits[j].file_id),
                    start_utc=start,
                    end_utc=end,
                    n_duplicates=both,
                    n_only_first=sum(ka.values()) - both,
                    n_only_second=sum(kb.values()) - both,
                )
            )
    return tuple(out)


def _t(r: CdrRecord) -> datetime:
    assert r.start_utc is not None
    return r.start_utc
