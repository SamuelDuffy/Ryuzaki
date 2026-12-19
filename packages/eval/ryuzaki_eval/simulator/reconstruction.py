"""Scenario `thread_exports` (SYNTHETIC ONLY: every account, message and id is invented).

Phase 08 acceptance set. Each seeded source thread is one Discord channel; it is exported twice
with frozen corruptions, plus a decoy channel that reuses id strings in another namespace:

- E_a: the thread's first rows (its tail is truncated); a dropped row is in neither export;
- E_b: an overlapping later window, with adjacent rows shuffled, timestamps removed, one shared
  id carrying an incompatible record (altered text), and one shared id with a shifted time;
- E_c: another channel (another namespace) reusing E_b's id strings with other content, plus
  one row whose content and account repeat a source row (a possible duplicate, never joinable).

The corruption parameters and the evaluation rules are frozen below (`CORRUPTION`, `RULES`)
before any evaluation. Threads whose index is a multiple of `HELD_OUT_EVERY` are withheld from
development: `development_threads()` never yields them, `held_out_threads()` yields only them.

The truth (`ThreadTruth`) maps every exported row to its source message and is never written
into an export. `evaluate` scores a reconstruction against it.
"""

from __future__ import annotations

import hashlib
import json
import random
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from itertools import combinations
from typing import Any

from ryuzaki_core.ingest.importers import import_discord
from ryuzaki_core.ingest.projection import project_events
from ryuzaki_core.reconstruction import (
    Reconstruction,
    grounded_namespace,
    observed_messages,
    reconstruct,
)
from ryuzaki_core.schemas.reconstruction import ReconstructedRecord, ReconstructionDecision

SCENARIO = "thread_exports"
SCENARIO_VERSION = "1"
HELD_OUT_EVERY = 5
N_THREADS = 40


@dataclass(frozen=True)
class Corruption:
    """Frozen corruption parameters (CORRUPTION)."""

    n_messages: tuple[int, int] = (14, 22)
    tail_cut: tuple[int, int] = (3, 6)
    """Rows of the source missing from the end of E_a (truncation)."""
    overlap: tuple[int, int] = (5, 8)
    """Rows E_a and E_b share (overlap)."""
    n_swaps: int = 1
    """Adjacent row pairs swapped in E_b (shuffled rows)."""
    n_missing_time: int = 2
    """E_b rows with no timestamp (missing timestamps)."""
    n_altered: int = 1
    """Shared ids in E_b whose text differs (incompatible record under a shared id)."""
    n_time_shifted: int = 1
    """Shared ids in E_b whose time differs by `time_shift` (incompatible time)."""
    time_shift: timedelta = timedelta(minutes=7)
    n_decoy_reused: int = 3
    """E_c rows reusing E_b id strings in another channel (reused ids in another namespace)."""
    n_dropped: int = 1
    """Source rows in neither export (a message both exports lack): replies to it are
    unresolvable."""
    reply_rate: float = 0.35


CORRUPTION = Corruption()

RULES = (
    "duplicate_precision: occurrence pairs across exhibits inside `combined` records that are "
    "the same source message, over all such pairs",
    "duplicate_recall: unaltered source messages exported in two exhibits whose occurrences "
    "are in one `combined` record, over all such messages",
    "false_merges: occurrence pairs in one record (any kind but examiner) that are different "
    "source messages; required 0",
    "conflicts_exposed: altered or time-shifted shared ids shown as `conflict`, over all such",
    "reply_precision: resolved replies whose target record holds the true target, over all "
    "resolved replies",
    "order_accuracy: record pairs whose intervals do not overlap, ordered as the source, over "
    "all such comparable pairs",
    "unresolved_coverage: replies whose true target is in no export shown `target_missing`, "
    "over all such replies",
    "interval_containment: `bounded` records whose source time lies in the bounds, over all "
    "bounded records",
    "fabricated_events: records whose occurrences are not exported rows, plus records without "
    "occurrences; required 0",
)

_WORDS = (
    ("check", "move", "log", "hold", "clear", "tag", "count", "swap"),
    ("crate", "berth", "ramp", "manifest", "pallet", "gate", "rope", "tender"),
    ("north", "east", "dock two", "the slip", "bay four", "the yard", "pier six"),
)


@dataclass(frozen=True)
class SourceMessage:
    index: int
    native_id: str
    author: str
    text: str
    time: datetime
    reply_to: int | None


@dataclass(frozen=True)
class ThreadTruth:
    thread: int
    channel_id: str
    messages: tuple[SourceMessage, ...]
    rows: Mapping[str, tuple[int | None, ...]]
    """Per export label, the source index of each row in file order (None: decoy row)."""
    altered: frozenset[int]
    """Source indices whose E_b copy is incompatible with E_a's (text or time)."""


@dataclass(frozen=True)
class ThreadExports:
    exports: Mapping[str, bytes]
    """Export label (`a`, `b`, `c`) -> DiscordChatExporter JSON bytes."""
    truth: ThreadTruth = field(repr=False)


def _rng(thread: int) -> random.Random:
    return random.Random(f"{SCENARIO}-{SCENARIO_VERSION}-{thread}")


def _source(thread: int, rng: random.Random, c: Corruption) -> tuple[str, list[SourceMessage]]:
    n = rng.randint(*c.n_messages)
    authors = [f"acct-{thread}-{k}" for k in range(3)]
    t = datetime(2026, 3, 1, 9, 0, tzinfo=UTC) + timedelta(days=thread)
    out: list[SourceMessage] = []
    for i in range(n):
        t += timedelta(minutes=rng.randint(2, 30))
        verb, noun, place = (rng.choice(w) for w in _WORDS)
        reply = rng.randrange(i) if i and rng.random() < c.reply_rate else None
        out.append(
            SourceMessage(
                index=i,
                native_id=f"{thread + 1}{i + 100:04d}",
                author=rng.choice(authors),
                text=f"{verb} the {noun} at {place} ({thread}.{i})",
                time=t,
                reply_to=reply,
            )
        )
    return f"77{thread + 1:04d}", out


def _row(m: SourceMessage, ids: Sequence[SourceMessage], **over: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": m.native_id,
        "type": "Default",
        "timestamp": m.time.isoformat(),
        "content": m.text,
        "author": {"id": f"user-{m.author}", "name": m.author, "isBot": False},
    }
    if m.reply_to is not None:
        row["reference"] = {"messageId": ids[m.reply_to].native_id}
    row.update(over)
    return row


def _export(channel: str, rows: list[dict[str, Any]]) -> bytes:
    doc = {
        "guild": {"id": "660001", "name": "synthetic guild"},
        "channel": {"id": channel, "type": "GuildTextChat"},
        "messages": rows,
    }
    return json.dumps(doc, indent=1, sort_keys=True).encode()


def build_thread(thread: int, c: Corruption = CORRUPTION) -> ThreadExports:
    rng = _rng(thread)
    channel, src = _source(thread, rng, c)
    n = len(src)
    a_end = n - rng.randint(*c.tail_cut)
    b_start = max(1, a_end - rng.randint(*c.overlap))
    dropped = set(rng.sample(range(1, n - 1), c.n_dropped))
    a_idx = [i for i in range(a_end) if i not in dropped]
    b_idx = [i for i in range(b_start, n) if i not in dropped]
    for _ in range(c.n_swaps):
        k = rng.randrange(len(b_idx) - 1)
        b_idx[k], b_idx[k + 1] = b_idx[k + 1], b_idx[k]
    shared = sorted(set(a_idx) & set(b_idx))
    picks = rng.sample(shared, c.n_altered + c.n_time_shifted)
    altered_text, shifted = set(picks[: c.n_altered]), set(picks[c.n_altered :])
    only_b = [i for i in b_idx if i not in shared]
    no_time = set(rng.sample(only_b + [i for i in shared if i not in picks], c.n_missing_time))
    b_rows = []
    for i in b_idx:
        m = src[i]
        over: dict[str, Any] = {}
        if i in altered_text:
            over["content"] = m.text + " (amended)"
        if i in shifted:
            over["timestamp"] = (m.time + c.time_shift).isoformat()
        if i in no_time:
            over["timestamp"] = ""
        b_rows.append(_row(m, src, **over))
    decoys = rng.sample(b_idx, c.n_decoy_reused)
    c_rows = [
        _row(src[i], src, content=f"unrelated note {k} ({thread})", reference=None)
        for k, i in enumerate(decoys)
    ]
    for r in c_rows:
        r.pop("reference")
    dup = src[rng.randrange(n)]
    c_rows.append(_row(dup, src, id=f"9{dup.native_id}"))
    c_rows[-1].pop("reference", None)
    truth = ThreadTruth(
        thread=thread,
        channel_id=channel,
        messages=tuple(src),
        rows={
            "a": tuple(a_idx),
            "b": tuple(b_idx),
            "c": tuple([None] * len(decoys) + [None]),
        },
        altered=frozenset(altered_text | shifted),
    )
    exports = {
        "a": _export(channel, [_row(src[i], src) for i in a_idx]),
        "b": _export(channel, b_rows),
        "c": _export(f"88{thread + 1:04d}", c_rows),
    }
    return ThreadExports(exports, truth)


def development_threads(n: int = N_THREADS) -> Iterator[int]:
    return (t for t in range(n) if t % HELD_OUT_EVERY)


def held_out_threads(n: int = N_THREADS) -> Iterator[int]:
    return (t for t in range(n) if not t % HELD_OUT_EVERY)


FILES = {"E1": "a", "E2": "b", "E3": "c"}
"""Exhibit label of each export when a thread is reconciled."""


def reconstruct_thread(
    thread: int, decisions: Sequence[ReconstructionDecision] = ()
) -> tuple[Reconstruction, ThreadTruth]:
    """Import a thread's exports as Discord exhibits E1-E3 through the product's own parse,
    projection and reconstruction (no API), with no ER09 relations."""
    th = build_thread(thread)
    msgs = []
    for fid, lab in FILES.items():
        data = th.exports[lab]
        parsed = import_discord(data.decode(), source_id=fid)
        events = project_events(
            parsed,
            case_id="0" * 32,
            file_id=fid,
            file_sha256=hashlib.sha256(data).hexdigest(),
            importer="discord",
            revision="0" * 32,
        )
        msgs += observed_messages(parsed, events, grounded_namespace("discord", parsed)[1])
    return reconstruct(msgs, decisions, {}), th.truth


def run(threads: Iterator[int]) -> dict[str, Any]:
    """Reconstruct and score `threads`; per-thread scores and their pooled ratios."""
    per = []
    for t in threads:
        rec, truth = reconstruct_thread(t)
        per.append(evaluate(rec.records, truth, FILES))
    return {"scenario": SCENARIO, "version": SCENARIO_VERSION, "pooled": pool(per), "threads": per}


# -- evaluation -------------------------------------------------------------------------------


def _ratio(num: int, den: int) -> dict[str, int | float | None]:
    return {"numerator": num, "denominator": den, "value": (num / den) if den else None}


@dataclass
class _Scored:
    """Each record with the source messages its occurrences are copies of (None: decoy)."""

    records: Sequence[ReconstructedRecord]
    truth: ThreadTruth
    files: Mapping[str, str]

    def __post_init__(self) -> None:
        rows = self.truth.rows
        self.srcs: dict[str, list[int | None]] = {
            r.record_id: [rows[self.files[o.ref.file_id]][o.ref.row_index] for o in r.occurrences]
            for r in self.records
        }

    def one_source(self, r: ReconstructedRecord) -> SourceMessage | None:
        ss = {s for s in self.srcs[r.record_id] if s is not None}
        return self.truth.messages[next(iter(ss))] if len(ss) == 1 else None

    def fabricated(self) -> int:
        rows = self.truth.rows
        exported = {(f, i) for f, lab in self.files.items() for i in range(len(rows[lab]))}
        return sum(
            (not r.occurrences)
            + sum((o.ref.file_id, o.ref.row_index) not in exported for o in r.occurrences)
            for r in self.records
        )

    def merges(self) -> tuple[int, int, int, set[int], set[int]]:
        """False merges, cross-exhibit pairs in combined records, how many are right, and the
        sources of combined and of conflict records."""
        false = pairs = ok = 0
        combined: set[int] = set()
        conflict: set[int] = set()
        for r in self.records:
            ss = self.srcs[r.record_id]
            if not r.kind.startswith("examiner"):
                false += sum(x is None or x != y for x, y in combinations(ss, 2))
            known = {s for s in ss if s is not None}
            if r.kind == "conflict":
                conflict |= known
            if r.kind != "combined":
                continue
            combined |= known
            for (o1, s1), (o2, s2) in combinations(zip(r.occurrences, ss, strict=True), 2):
                if o1.ref.file_id != o2.ref.file_id:
                    pairs += 1
                    ok += s1 is not None and s1 == s2
        return false, pairs, ok, combined, conflict

    def replies(self) -> tuple[int, int, int, int]:
        """Resolved replies, how many hit the true target; replies whose target is in no
        export, how many are shown missing."""
        exported = (set(self.truth.rows["a"]) | set(self.truth.rows["b"])) - {None}
        resolved = ok = absent = shown = 0
        for r in self.records:
            m = self.one_source(r)
            if r.reply is None or m is None:
                continue
            if r.reply.target_record_id is not None:
                resolved += 1
                ok += m.reply_to is not None and m.reply_to in self.srcs[r.reply.target_record_id]
            if m.reply_to is not None and m.reply_to not in exported:
                absent += 1
                shown += r.reply.status == "target_missing"
        return resolved, ok, absent, shown

    def order(self) -> tuple[int, int]:
        """Record pairs whose time intervals do not overlap, and how many follow the source."""
        timed = [
            (r.time.earliest, r.time.latest, m.index)
            for r in self.records
            if (m := self.one_source(r)) is not None
            and r.time.earliest is not None
            and r.time.latest is not None
        ]
        comparable = ordered = 0
        for (lo1, hi1, s1), (lo2, hi2, s2) in combinations(timed, 2):
            if hi1 < lo2 or hi2 < lo1:
                comparable += 1
                ordered += (s1 < s2) == (hi1 < lo2)
        return comparable, ordered

    def containment(self) -> tuple[int, int]:
        bounded = inside = 0
        for r in self.records:
            m = self.one_source(r)
            if r.time.status != "bounded" or m is None:
                continue
            bounded += 1
            lo, hi = r.time.earliest, r.time.latest
            inside += (lo is None or lo <= m.time) and (hi is None or m.time <= hi)
        return bounded, inside


def evaluate(
    records: Sequence[ReconstructedRecord], truth: ThreadTruth, files: Mapping[str, str]
) -> dict[str, Any]:
    """Score reconstructed records against the truth (RULES). `files` maps an exhibit label
    (E1..) to the export label (`a`, `b`, `c`). Ratios carry their counts; a ratio with no
    denominator is None (not applicable), never a placeholder."""
    s = _Scored(records, truth, files)
    false, pairs, ok, combined, conflict = s.merges()
    clean = (set(truth.rows["a"]) & set(truth.rows["b"])) - {None} - truth.altered
    resolved, resolved_ok, absent, shown = s.replies()
    comparable, ordered = s.order()
    bounded, inside = s.containment()
    return {
        "thread": truth.thread,
        "duplicate_precision": _ratio(ok, pairs),
        "duplicate_recall": _ratio(len(clean & combined), len(clean)),
        "false_merges": false,
        "conflicts_exposed": _ratio(len(truth.altered & conflict), len(truth.altered)),
        "reply_precision": _ratio(resolved_ok, resolved),
        "order_accuracy": _ratio(ordered, comparable),
        "unresolved_coverage": _ratio(shown, absent),
        "interval_containment": _ratio(inside, bounded),
        "fabricated_events": s.fabricated(),
    }


def pool(per_thread: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Sum the per-thread counts into one ratio per rule."""
    out: dict[str, Any] = {"n_threads": len(per_thread)}
    for k in ("false_merges", "fabricated_events"):
        out[k] = sum(int(x[k]) for x in per_thread)
    for k, v in per_thread[0].items() if per_thread else ():
        if isinstance(v, dict):
            out[k] = _ratio(
                sum(int(x[k]["numerator"]) for x in per_thread),
                sum(int(x[k]["denominator"]) for x in per_thread),
            )
    return out
