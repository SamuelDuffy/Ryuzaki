"""Scenario `thread_exports` (SYNTHETIC ONLY: every account, message and id is invented).

Phase 08 acceptance set. Each seeded source thread is one conversation of a platform
(`PLATFORMS`: a Discord channel, a Telegram supergroup, an email thread, and a WhatsApp chat as
the control with no message ids). It is exported twice with frozen corruptions, plus a decoy
that reuses id strings in another namespace. The corruption plan is the same for every
platform; only the export format differs:

- E_a: the thread's first rows (its tail is truncated); a dropped row is in neither export;
- E_b: an overlapping later window, with adjacent rows shuffled, timestamps removed, one shared
  id carrying an incompatible record (altered text), and one shared id with a shifted time;
- E_c: another channel (another namespace) reusing E_b's id strings with other content, plus
  one row whose content and account repeat a source row (a possible duplicate, never joinable);
  for email, another thread root reusing the Message-IDs, the repeat in the true thread;
- Telegram only, E_d: a basic-group export with the same chat id reusing E_a's ids for other
  messages (ids numbered per account): the identity rule must join none of it.

WhatsApp exports carry no message id and cannot omit a time: they join nothing, and the plan's
undated rows keep their time there.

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
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from itertools import combinations
from typing import Any

from ryuzaki_core.ingest.importers import (
    import_discord,
    import_email_bytes,
    import_telegram,
    import_whatsapp,
)
from ryuzaki_core.ingest.parsers import ParseResult
from ryuzaki_core.ingest.projection import project_events
from ryuzaki_core.reconstruction import (
    ObservedMessage,
    Reconstruction,
    observed_messages,
    read_namespaces,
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
    platform: str
    exports: Mapping[str, bytes]
    """Export label (`a`, `b`, `c`, Telegram also `d`) -> export bytes in the platform's format."""
    truth: ThreadTruth = field(repr=False)


@dataclass(frozen=True)
class _Row:
    """One exported row before it is written in a platform's format."""

    native_id: str
    author: str
    text: str
    time: datetime | None
    reply_to: str | None = None
    """Native id of the message this row replies to."""
    root: str | None = None
    """Email only: native id of the thread root the row's headers state (None: it is a root)."""


def _rng(thread: int, platform: str) -> random.Random:
    if platform == "discord":  # the first slice's seeds, kept so its fixture is unchanged
        return random.Random(f"{SCENARIO}-{SCENARIO_VERSION}-{thread}")
    return random.Random(f"{SCENARIO}-{SCENARIO_VERSION}-{platform}-{thread}")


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


@dataclass(frozen=True)
class _Plan:
    channel: str
    decoy_channel: str
    rows: dict[str, list[_Row]]
    truth: ThreadTruth


def _plan(thread: int, platform: str, c: Corruption) -> _Plan:
    """The platform-independent corruption plan of one thread (frozen `CORRUPTION`)."""
    rng = _rng(thread, platform)
    channel, src = _source(thread, rng, c)
    n = len(src)
    root = src[0].native_id

    def row(m: SourceMessage, **over: Any) -> _Row:
        base = _Row(
            native_id=m.native_id,
            author=m.author,
            text=m.text,
            time=m.time,
            reply_to=None if m.reply_to is None else src[m.reply_to].native_id,
            root=None if m.index == 0 else root,
        )
        return replace(base, **over)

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
            over["text"] = m.text + " (amended)"
        if i in shifted:
            over["time"] = m.time + c.time_shift
        if i in no_time:
            over["time"] = None
        b_rows.append(row(m, **over))
    decoy_channel = f"88{thread + 1:04d}"
    decoys = rng.sample(b_idx, c.n_decoy_reused)
    c_rows = [
        row(src[i], text=f"unrelated note {k} ({thread})", reply_to=None, root=decoy_channel)
        for k, i in enumerate(decoys)
    ]
    dup = src[rng.randrange(n)]
    c_rows.append(row(dup, native_id=f"9{dup.native_id}", reply_to=None, root=root))
    rows = {"a": [row(src[i]) for i in a_idx], "b": b_rows, "c": c_rows}
    truth_rows: dict[str, tuple[int | None, ...]] = {
        "a": tuple(a_idx),
        "b": tuple(b_idx),
        "c": tuple([None] * len(c_rows)),
    }
    if platform == "telegram":
        # The same chat id with ids numbered per account (a basic group): equal ids, other
        # messages. The export states no per-chat id scope, so it must join nothing.
        rows["d"] = [
            row(src[i], text=f"other account note {k} ({thread})", reply_to=None)
            for k, i in enumerate(a_idx[: c.n_decoy_reused])
        ]
        truth_rows["d"] = tuple([None] * len(rows["d"]))
    truth = ThreadTruth(
        thread=thread,
        channel_id=channel,
        messages=tuple(src),
        rows=truth_rows,
        altered=frozenset(altered_text | shifted),
    )
    return _Plan(channel, decoy_channel, rows, truth)


# -- platform formats -------------------------------------------------------------------------


def _discord(channel: str, rows: Sequence[_Row]) -> bytes:
    msgs = []
    for r in rows:
        m: dict[str, Any] = {
            "id": r.native_id,
            "type": "Default",
            "timestamp": "" if r.time is None else r.time.isoformat(),
            "content": r.text,
            "author": {"id": f"user-{r.author}", "name": r.author, "isBot": False},
        }
        if r.reply_to is not None:
            m["reference"] = {"messageId": r.reply_to}
        msgs.append(m)
    doc = {
        "guild": {"id": "660001", "name": "synthetic guild"},
        "channel": {"id": channel, "type": "GuildTextChat"},
        "messages": msgs,
    }
    return json.dumps(doc, indent=1, sort_keys=True).encode()


def _telegram(chat: str, chat_type: str, rows: Sequence[_Row]) -> bytes:
    """Telegram Desktop single-chat JSON. Its `date` has no zone (written here in UTC)."""
    msgs = []
    for r in rows:
        m: dict[str, Any] = {
            "id": int(r.native_id),
            "type": "message",
            "from": r.author,
            "from_id": "user" + "".join(ch for ch in r.author if ch.isdigit()),
            "text": r.text,
        }
        if r.time is not None:
            m["date"] = r.time.strftime("%Y-%m-%dT%H:%M:%S")
            m["date_unixtime"] = str(int(r.time.timestamp()))
        if r.reply_to is not None:
            m["reply_to_message_id"] = int(r.reply_to)
        msgs.append(m)
    doc = {"name": "synthetic group", "type": chat_type, "id": int(chat), "messages": msgs}
    return json.dumps(doc, indent=1, sort_keys=True).encode()


def _mid(native_id: str) -> str:
    return f"<{native_id}@synthetic.invalid>"


def _mbox(thread: int, rows: Sequence[_Row]) -> bytes:
    """An mbox of plain-text messages. Each row's References name its thread root first."""
    out = []
    for r in rows:
        head = [
            f"From {r.author}@synthetic.invalid Sun Mar  1 09:00:00 2026",
            f"From: {r.author}@synthetic.invalid",
            f"To: list-{thread}@synthetic.invalid",
            f"Subject: {'Re: ' if r.root else ''}yard log {thread}",
        ]
        if r.time is not None:
            head.append("Date: " + r.time.strftime("%a, %d %b %Y %H:%M:%S +0000"))
        head.append(f"Message-ID: {_mid(r.native_id)}")
        if r.reply_to is not None:
            head.append(f"In-Reply-To: {_mid(r.reply_to)}")
        if r.root is not None:
            refs = [r.root] + ([r.reply_to] if r.reply_to not in (None, r.root) else [])
            head.append("References: " + " ".join(_mid(x) for x in refs if x is not None))
        head += ["MIME-Version: 1.0", "Content-Type: text/plain; charset=utf-8", ""]
        out.append("\n".join([*head, r.text, ""]))
    return "\n".join(out).encode()


def _whatsapp(rows: Sequence[_Row]) -> bytes:
    """A WhatsApp Android text export (month first, minutes only, no ids). It cannot omit a
    row's time, so a row the plan leaves undated keeps its source time."""
    lines = []
    for r in rows:
        t = r.time
        assert t is not None
        lines.append(f"{t:%m/%d/%Y, %H:%M} - {r.author}: {r.text}")
    return ("\n".join(lines) + "\n").encode()


def build_thread(
    thread: int, c: Corruption = CORRUPTION, platform: str = "discord"
) -> ThreadExports:
    p = _plan(thread, platform, c)
    if platform == "whatsapp":
        src = {m.native_id: m.time for m in p.truth.messages}
        for lab, rows in p.rows.items():
            p.rows[lab] = [
                r if r.time is not None else replace(r, time=src[r.native_id]) for r in rows
            ]
    if platform == "discord":
        exports = {
            "a": _discord(p.channel, p.rows["a"]),
            "b": _discord(p.channel, p.rows["b"]),
            "c": _discord(p.decoy_channel, p.rows["c"]),
        }
    elif platform == "telegram":
        exports = {
            "a": _telegram(p.channel, "private_supergroup", p.rows["a"]),
            "b": _telegram(p.channel, "private_supergroup", p.rows["b"]),
            "c": _telegram(p.decoy_channel, "private_supergroup", p.rows["c"]),
            "d": _telegram(p.channel, "private_group", p.rows["d"]),
        }
    elif platform == "email":
        exports = {lab: _mbox(thread, rows) for lab, rows in p.rows.items()}
    elif platform == "whatsapp":
        exports = {lab: _whatsapp(rows) for lab, rows in p.rows.items()}
    else:
        raise ValueError(f"unknown platform {platform!r}")
    return ThreadExports(platform, exports, p.truth)


def development_threads(n: int = N_THREADS) -> Iterator[int]:
    return (t for t in range(n) if t % HELD_OUT_EVERY)


def held_out_threads(n: int = N_THREADS) -> Iterator[int]:
    return (t for t in range(n) if not t % HELD_OUT_EVERY)


PLATFORMS = ("discord", "telegram", "email", "whatsapp")
"""`discord`, `telegram` and `email` are grounded formats; `whatsapp` (no message ids) is the
control: it must join nothing."""
FILES_BY_PLATFORM: dict[str, dict[str, str]] = {
    "discord": {"E1": "a", "E2": "b", "E3": "c"},
    "telegram": {"E1": "a", "E2": "b", "E3": "c", "E4": "d"},
    "email": {"E1": "a", "E2": "b", "E3": "c"},
    "whatsapp": {"E1": "a", "E2": "b", "E3": "c"},
}
"""Exhibit label of each export when a thread is reconciled."""
FILES = FILES_BY_PLATFORM["discord"]
EXTENSIONS = {"discord": "json", "telegram": "json", "email": "mbox", "whatsapp": "txt"}


def parse_export(platform: str, data: bytes, source_id: str) -> ParseResult:
    """An export read by the product's own importer for `platform`."""
    if platform == "discord":
        return import_discord(data.decode(), source_id=source_id)
    if platform == "telegram":
        return import_telegram(data.decode(), source_id=source_id)
    if platform == "email":
        return import_email_bytes(data, is_mbox=True, source_id=source_id)
    return import_whatsapp(data.decode(), source_id=source_id)


def observe_exports(platform: str, exports: Mapping[str, bytes]) -> list[ObservedMessage]:
    """Exhibit label -> export bytes, through the product's parse, projection and identity
    rule (no API)."""
    msgs = []
    for fid, data in exports.items():
        parsed = parse_export(platform, data, fid)
        events = project_events(
            parsed,
            case_id="0" * 32,
            file_id=fid,
            file_sha256=hashlib.sha256(data).hexdigest(),
            importer=platform,
            revision="0" * 32,
        )
        msgs += observed_messages(parsed, events, read_namespaces(platform, parsed, data))
    return msgs


def reconstruct_thread(
    thread: int, decisions: Sequence[ReconstructionDecision] = (), platform: str = "discord"
) -> tuple[Reconstruction, ThreadTruth]:
    """Reconstruct a thread's exports as exhibits E1.. with no ER09 relations."""
    th = build_thread(thread, platform=platform)
    files = FILES_BY_PLATFORM[platform]
    msgs = observe_exports(platform, {fid: th.exports[lab] for fid, lab in files.items()})
    return reconstruct(msgs, decisions, {}), th.truth


def run(threads: Iterator[int], platform: str = "discord") -> dict[str, Any]:
    """Reconstruct and score `threads`; per-thread scores and their pooled ratios."""
    per = []
    for t in threads:
        rec, truth = reconstruct_thread(t, platform=platform)
        per.append(evaluate(rec.records, truth, FILES_BY_PLATFORM[platform]))
    return {
        "scenario": SCENARIO,
        "version": SCENARIO_VERSION,
        "platform": platform,
        "pooled": pool(per),
        "threads": per,
    }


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
