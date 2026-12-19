"""Run both parsers on one export and compare them (BT07, experimental).

Every finding names what was seen, by which parser, and where in the original. Nothing here
decides which parser is right. A loss that both parsers share and the source scan cannot see is
not reported, which is why the result always carries the agreement notice."""

from __future__ import annotations

from collections import Counter, defaultdict
from hashlib import sha256
from typing import Literal

from ..schemas.parser_compare import (
    FINDINGS_MAX,
    PARSER_AGREEMENT_NOTICE,
    FieldView,
    Finding,
    FindingKind,
    KindCount,
    ParserComparePayload,
    ParserId,
    ParserSummary,
    SourceLink,
)
from . import dom_parser, stream_parser
from .model import FIELD_NAMES, TEXT_FIELDS, Parsed, Read, Row
from .witness import collapsed_whitespace

SNIFF_BYTES = 4096
_ATTR_FIELD = {
    "body": "body",
    "address": "address",
    "date": "time",
    "text": "body",
    "type": "direction",
    "msg_box": "direction",
    "read": "read",
    "_id": "native_id",
    "m_id": "native_id",
}
_ORDER: tuple[FindingKind, ...] = (
    "unterminated_document",
    "unparsed_remainder",
    "count_mismatch",
    "unreadable_row",
    "only_in_one_parser",
    "field_disagreement",
    "field_unreadable",
    "unplaced_time",
    "conversion",
    "source_normalization",
    "duplicate_id",
    "unknown_field",
    "unknown_element",
    "unread_attachment",
)
_APPROACH: dict[ParserId, str] = {
    "stream": "Streaming: expat events in chunks; restarts after an error; knows byte offsets.",
    "dom": "DOM: ElementTree tree; after an error keeps the longest clean prefix; knows rows only.",
}


def is_sms_backup(data: bytes) -> bool:
    return b"<smses" in data[:SNIFF_BYTES]


def _digest(text: str) -> str:
    return sha256(text.encode("utf-8", "surrogatepass")).hexdigest()[:12]


def view(name: str, r: Read | None) -> FieldView | None:
    if r is None:
        return None
    if r.status != "ok" or r.value is None:
        return FieldView(status=r.status)
    if name in TEXT_FIELDS:
        text = str(r.value)
        return FieldView(status="ok", digest=_digest(text), length=len(text))
    return FieldView(status="ok", shown=str(r.value))


def _same(a: Read, b: Read) -> bool:
    return (a.status, a.value) == (b.status, b.value)


class _Both:
    """The two readings aligned by ordinal."""

    def __init__(self, a: Parsed, b: Parsed) -> None:
        self.a, self.b = a, b
        self.rows: dict[ParserId, dict[int, Row]] = {
            "stream": {r.ordinal: r for r in a.rows},
            "dom": {r.ordinal: r for r in b.rows},
        }
        self.bad_offsets = {
            i.ordinal: i for i in a.issues if i.kind == "unreadable_row" and i.ordinal is not None
        }

    def link(self, ordinal: int) -> SourceLink:
        row = self.rows["stream"].get(ordinal)
        if row is not None:
            return SourceLink(ordinal=ordinal, byte_offset=row.byte_offset, line=row.line)
        bad = self.bad_offsets.get(ordinal)
        if bad is not None:
            return SourceLink(ordinal=ordinal, byte_offset=bad.byte_offset, line=bad.line)
        return SourceLink(ordinal=ordinal)


PARSERS_REVISION = "1"
_PARSERS: tuple[ParserId, ParserId] = ("stream", "dom")
Who = ParserId | Literal["both"]


def _who(seen: set[ParserId]) -> Who:
    return "both" if len(seen) == 2 else next(iter(seen))


def _issue_findings(both: _Both) -> list[Finding]:
    """What each parser itself reports: damaged rows, where it stopped, unknown elements."""
    out: list[Finding] = []
    elem: dict[int, set[ParserId]] = defaultdict(set)
    for p, parsed in zip(_PARSERS, (both.a, both.b), strict=True):
        for i in parsed.issues:
            if i.kind == "unknown_element" and i.ordinal is not None:
                elem[i.ordinal].add(p)
                continue
            link = SourceLink(ordinal=i.ordinal, byte_offset=i.byte_offset, line=i.line)
            if p == "stream" and i.ordinal is not None:
                link = both.link(i.ordinal)
            out.append(Finding(kind=i.kind, parser=p, code=i.code[:80], link=link))
    for o, seen in elem.items():
        out.append(
            Finding(
                kind="unknown_element",
                parser=_who(seen),
                code="element_not_sms_or_mms",
                link=both.link(o),
            )
        )
    return out


def _count_findings(both: _Both, declared: int | None) -> list[Finding]:
    if declared is None:
        return []
    n = {p: len(both.rows[p]) for p in _PARSERS}
    off = {p for p in _PARSERS if n[p] != declared}
    if not off:
        return []
    if len(off) == 2 and n["stream"] == n["dom"]:
        code = f"declared={declared} read={n['stream']}"
        return [Finding(kind="count_mismatch", parser="both", code=code)]
    return [
        Finding(kind="count_mismatch", parser=p, code=f"declared={declared} read={n[p]}")
        for p in _PARSERS
        if p in off
    ]


def _field_findings(link: SourceLink, ra: Row | None, rb: Row | None) -> list[Finding]:
    out: list[Finding] = []
    for name in FIELD_NAMES:
        fa = ra.fields[name] if ra else None
        fb = rb.fields[name] if rb else None
        if fa is not None and fb is not None and not _same(fa, fb):
            out.append(
                Finding(
                    kind="field_disagreement",
                    link=link,
                    field=name,
                    stream=view(name, fa),
                    dom=view(name, fb),
                )
            )
        for p, f in zip(_PARSERS, (fa, fb), strict=True):
            if f is None:
                continue
            if f.status == "unreadable":
                out.append(
                    Finding(
                        kind="field_unreadable",
                        parser=p,
                        link=link,
                        field=name,
                        code="value_not_valid",
                    )
                )
            if f.status == "unplaced":
                out.append(
                    Finding(
                        kind="unplaced_time",
                        parser=p,
                        link=link,
                        field=name,
                        code="no_zone_in_source",
                    )
                )
            if f.conversion is not None:
                out.append(
                    Finding(kind="conversion", parser=p, link=link, field=name, code=f.conversion)
                )
    return out


def _row_extras(link: SourceLink, ra: Row | None, rb: Row | None) -> list[Finding]:
    """Unknown attributes and attachment parts neither parser read."""
    out: list[Finding] = []
    unknown: dict[str, set[ParserId]] = defaultdict(set)
    unread: dict[ParserId, int] = {}
    for p, r in zip(_PARSERS, (ra, rb), strict=True):
        if r is None:
            continue
        for n in r.unknown_attrs:
            unknown[n].add(p)
        if r.n_unread_parts:
            unread[p] = r.n_unread_parts
    for n, seen in sorted(unknown.items()):
        out.append(
            Finding(
                kind="unknown_field",
                parser=_who(seen),
                link=link,
                field=n[:40],
                code="attribute_not_in_format",
            )
        )
    if unread:
        same = len(unread) == 2 and unread["stream"] == unread["dom"]
        for p in ("stream",) if same else tuple(unread):
            out.append(
                Finding(
                    kind="unread_attachment",
                    parser="both" if same else p,
                    link=link,
                    code=f"parts_not_read={unread[p]}",
                )
            )
    return out


def _source_findings(data: bytes, link: SourceLink, ra: Row | None) -> list[Finding]:
    if ra is None or ra.byte_offset is None:
        return []
    return [
        Finding(
            kind="source_normalization",
            parser="both",
            link=link,
            field=_ATTR_FIELD.get(attr, attr)[:40],
            code=f"xml_attribute_whitespace_collapsed={n_chars}",
        )
        for attr, n_chars in sorted(collapsed_whitespace(data, ra.byte_offset).items())
    ]


def _duplicate_findings(both: _Both) -> list[Finding]:
    by_id: dict[str, set[int]] = defaultdict(set)
    for p in _PARSERS:
        for o, r in both.rows[p].items():
            nid = r.fields["native_id"]
            if nid.status == "ok" and nid.value is not None:
                by_id[str(nid.value)].add(o)
    out = []
    for value, rows in sorted(by_id.items(), key=lambda kv: min(kv[1])):
        if len(rows) > 1:
            first = sorted(rows)
            out.append(
                Finding(
                    kind="duplicate_id",
                    parser="both",
                    link=both.link(first[0]),
                    field="native_id",
                    ordinals=tuple(first[:50]),
                    stream=FieldView(status="ok", digest=_digest(value), length=len(value)),
                    code=f"rows={len(first)}",
                )
            )
    return out


def compare(data: bytes) -> ParserComparePayload:
    a, b = stream_parser.parse(data), dom_parser.parse(data)
    both = _Both(a, b)
    declared = a.declared_count if a.declared_count is not None else b.declared_count
    found = _issue_findings(both) + _count_findings(both, declared)
    for o in sorted(set(both.rows["stream"]) | set(both.rows["dom"])):
        ra, rb = both.rows["stream"].get(o), both.rows["dom"].get(o)
        link = both.link(o)
        if ra is None or rb is None:
            found.append(
                Finding(
                    kind="only_in_one_parser",
                    parser="dom" if ra is None else "stream",
                    link=link,
                    code="read_by_this_parser_only",
                )
            )
        found += _field_findings(link, ra, rb) + _row_extras(link, ra, rb)
        found += _source_findings(data, link, ra)
    found += _duplicate_findings(both)
    found.sort(
        key=lambda f: (
            f.link.ordinal if f.link and f.link.ordinal is not None else -1,
            _ORDER.index(f.kind),
        )
    )
    counts = Counter((f.kind, f.parser) for f in found)
    return ParserComparePayload(
        file_sha256=sha256(data).hexdigest(),
        n_bytes=len(data),
        declared_count=declared,
        parsers=(_summary("stream", both), _summary("dom", both)),
        counts=tuple(
            KindCount(kind=k, parser=p, count=n)
            for (k, p), n in sorted(
                counts.items(), key=lambda kv: (_ORDER.index(kv[0][0]), str(kv[0][1]))
            )
        ),
        n_findings=len(found),
        findings_truncated=len(found) > FINDINGS_MAX,
        findings=tuple(found[:FINDINGS_MAX]),
        notice=PARSER_AGREEMENT_NOTICE,
    )


def _summary(p: ParserId, both: _Both) -> ParserSummary:
    other: ParserId = "dom" if p == "stream" else "stream"
    parsed = both.a if p == "stream" else both.b
    rows = both.rows[p].values()
    return ParserSummary(
        parser=p,
        approach=_APPROACH[p],
        records_read=len(both.rows[p]),
        unreadable_rows=sum(i.kind == "unreadable_row" for i in parsed.issues),
        not_read_but_other_did=len(set(both.rows[other]) - set(both.rows[p])),
        rows_with_conversions=sum(any(f.conversion for f in r.fields.values()) for r in rows),
        unplaced_times=sum(r.fields["time"].status == "unplaced" for r in rows),
        unknown_field_rows=sum(bool(r.unknown_attrs) for r in rows),
        unread_attachment_rows=sum(r.n_unread_parts > 0 for r in rows),
        stopped_early=parsed.stopped_early,
    )
