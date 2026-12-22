"""Mail and containers (FF08): mailbox records, MIME part ancestry with byte spans, attachment
bytes by pointer, repeated content, bounded archive listings and PST detection.

Profiles:
- `mbox` / `eml`: read. Records are split by the email importer's own rule (`split_mbox`), so
  record N here is source record N there. Each MIME part gets an IMAP-style path ("1", "1.2"),
  its parent, its role, declared names and the byte span of its entity and encoded body in the
  exhibit. Spans come from a boundary scanner run beside the standard parser; where the two
  disagree the spans of that record are withheld (`spans_resolved = False`), never guessed.
- `zip`: read with `archive_inspect` (bounded). A ZIP attachment is listed the same way.
- `pst` / `ost`: detected from the header (format variant and encryption method), not read: no
  PST reader is installed in this build. The reason is shown with the exhibit.
- `gzip`, `7z`, `rar`, `tar`: detected by signature, not opened.

Nothing is written: attachment and member bytes are decoded from the exhibit on request, so the
exhibit stays the one original copy however often the same bytes recur (`RepeatGroup`).
Encrypted bodies (S/MIME, PGP/MIME) and encrypted archive members are reported, never opened.
"""

from __future__ import annotations

import email
import email.policy
import hashlib
import re
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from email.message import EmailMessage, Message
from email.utils import parseaddr, parsedate_to_datetime

from ..file_checks import detect_type
from ..normalize import style_view
from ..schemas.mail import (
    ArchiveListing,
    ByteSpan,
    ContainerProfile,
    HtmlReport,
    MailLimits,
    MailPart,
    MailPointer,
    MailRecord,
    MemberReadState,
    NotImportedReason,
    PartRole,
    RepeatGroup,
)
from .archive_inspect import Budget, inspect_zip, is_zip, member_bytes
from .importers import _plain_body, clean_sender_bodies, strip_email_body
from .mail_html import sanitize_html

PST_REASON = (
    "PST/OST mailbox detected from its header but not read: no PST reader is installed in this "
    "build. Its bytes are kept unchanged."
)
_UNOPENED = {
    "gzip": "gzip stream detected; not opened by this build.",
    "7z": "7-Zip archive detected; not opened by this build.",
    "rar": "RAR archive detected; not opened by this build.",
    "tar": "tar archive detected; not opened by this build.",
}
_HEADER_LINE = re.compile(rb"^[!-9;-~]{1,76}:", re.M)


class PointerError(ValueError):
    """A pointer that names nothing readable. `code` is fixed text."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# -- profiles ---------------------------------------------------------------------------------


def _looks_rfc822(data: bytes) -> bool:
    head = data[:4096]
    head_end = re.search(rb"\r?\n\r?\n", head)
    block = head[: head_end.start()] if head_end else head
    names = {m.group().rstrip(b":").lower() for m in _HEADER_LINE.finditer(block)}
    return b"from" in names and bool(names & {b"date", b"message-id", b"mime-version"})


def is_mbox(data: bytes) -> bool:
    return data.lstrip().startswith(b"From ")


def pst_variant(data: bytes) -> tuple[ContainerProfile, str] | None:
    """PST/OST header facts ([MS-PST] 2.2.2.6): client magic, format version and crypt method."""
    if len(data) < 24 or not data.startswith(b"!BDN"):
        return None
    profile: ContainerProfile = "ost" if data[8:10] == b"SO" else "pst"
    ver = int.from_bytes(data[10:12], "little")
    if ver in (14, 15):
        kind, crypt_at = "ANSI", 461
    elif ver >= 23:
        kind, crypt_at = "Unicode" + (" 4K" if ver == 36 else ""), 513
    else:
        return profile, f"unknown format version {ver}"
    crypt = data[crypt_at] if len(data) > crypt_at else None
    method = {0: "no encryption", 1: "compressible encryption", 2: "high encryption"}.get(
        crypt if crypt is not None else -1, "encryption method not readable"
    )
    if crypt == 0x10:
        method = "Exchange encryption"
    return profile, f"{kind}, {method}"


def profile_of(data: bytes) -> tuple[ContainerProfile, str | None] | None:
    """The container profile by content only (never the file name), or None."""
    pst = pst_variant(data)
    if pst is not None:
        return pst
    if is_zip(data):
        return "zip", None
    sig = detect_type(data[:4096]).signature
    if sig in ("gzip", "7z", "rar"):
        return sig, None  # type: ignore[return-value]
    if len(data) > 262 and data[257:262] == b"ustar":
        return "tar", None
    if is_mbox(data):
        return "mbox", None
    if _looks_rfc822(data):
        return "eml", None
    return None


def unopened_reason(profile: ContainerProfile) -> str | None:
    if profile in ("pst", "ost"):
        return PST_REASON
    return _UNOPENED.get(profile)


# -- records and spans ------------------------------------------------------------------------


def record_spans(data: bytes) -> list[tuple[int, int]]:
    """Byte spans of the records, the same split as `importers.split_mbox` (a line starting
    with ``From `` opens a record and is not part of it); a single message is one record."""
    if not is_mbox(data):
        return [(0, len(data))] if data.strip() else []
    out: list[tuple[int, int]] = []
    start: int | None = None
    pos = 0
    for line in data.splitlines(keepends=True):
        if line.startswith(b"From "):
            if start is not None and start < pos:
                out.append((start, pos))
            start = pos + len(line)
        elif start is None:
            start = pos
        pos += len(line)
    if start is not None and data[start:].strip():
        out.append((start, len(data)))
    return out


@dataclass(frozen=True)
class _Span:
    entity: tuple[int, int]
    body: tuple[int, int]
    children: tuple[_Span, ...]


_NL = re.compile(rb"\r?\n")


def _body_start(raw: bytes, start: int, end: int) -> int:
    if raw.startswith((b"\r\n", b"\n"), start):  # no headers at all
        return start + (2 if raw.startswith(b"\r\n", start) else 1)
    m = re.compile(rb"\r?\n\r?\n").search(raw, start, end)
    return end if m is None else m.end()


def _delimited(raw: bytes, body: int, end: int, delim: bytes) -> list[tuple[int, int]]:
    """Entity spans between delimiter lines (RFC 2046: the line break before a delimiter belongs
    to the delimiter)."""
    parts: list[tuple[int, int]] = []
    open_at: int | None = None
    pos = body
    while pos < end:
        m = _NL.search(raw, pos, end)
        line_end, nxt = (m.start(), m.end()) if m else (end, end)
        line = raw[pos:line_end].rstrip(b" \t")
        if line in (delim, delim + b"--"):
            if open_at is not None:
                prev = pos - 2 if raw[pos - 2 : pos] == b"\r\n" else pos - 1
                parts.append((open_at, max(open_at, prev)))
            if line != delim:
                return parts
            open_at = nxt
        pos = nxt
    if open_at is not None:
        parts.append((open_at, end))
    return parts


def _scan(raw: bytes, start: int, end: int, node: Message) -> _Span | None:
    body = _body_start(raw, start, end)
    if node.get_content_type() == "message/rfc822":
        inner = node.get_payload()
        if not isinstance(inner, list) or len(inner) != 1 or not isinstance(inner[0], Message):
            return None
        child = _scan(raw, body, end, inner[0])
        return None if child is None else _Span((start, end), (body, end), (child,))
    if not node.is_multipart():
        return _Span((start, end), (body, end), ())
    boundary = node.get_boundary()
    kids = node.get_payload()
    if not boundary or not isinstance(kids, list):
        return None
    parts = _delimited(raw, body, end, b"--" + boundary.encode("ascii", "replace"))
    if len(parts) != len(kids):
        return None
    children = []
    for (s, e), kid in zip(parts, kids, strict=True):
        c = _scan(raw, s, e, kid)
        if c is None:
            return None
        children.append(c)
    return _Span((start, end), (body, end), tuple(children))


def _children(node: Message) -> list[Message]:
    if node.get_content_type() == "message/rfc822" or node.is_multipart():
        kids = node.get_payload()
        return [k for k in kids if isinstance(k, Message)] if isinstance(kids, list) else []
    return []


def _iter_parts(
    msg: EmailMessage, span: _Span | None
) -> Iterator[tuple[Message, str, str | None, int, _Span | None]]:
    """IMAP-style section numbers: a multipart root's children are 1, 2, ...; a single-part
    message's body is 1. The root multipart itself is not listed."""
    if msg.is_multipart():
        for i, kid in enumerate(_children(msg), 1):
            ks = span.children[i - 1] if span is not None else None
            yield from _walk_sub(kid, str(i), None, 0, ks)
    else:
        yield msg, "1", None, 0, span


def _walk_sub(
    node: Message, path: str, parent: str | None, depth: int, span: _Span | None
) -> Iterator[tuple[Message, str, str | None, int, _Span | None]]:
    yield node, path, parent, depth, span
    for i, kid in enumerate(_children(node), 1):
        ks = span.children[i - 1] if span is not None else None
        yield from _walk_sub(kid, f"{path}.{i}", path, depth + 1, ks)


def _str(v: object, n: int = 300) -> str | None:
    s = str(v).strip() if v is not None else ""
    return s[:n] if s else None


def _decoded(part: Message) -> bytes | None:
    if part.is_multipart():
        return None
    try:
        payload = part.get_payload(decode=True)
    except (LookupError, ValueError, AssertionError):
        return None
    return payload if isinstance(payload, bytes) else None


def _role(part: Message, body_ids: dict[int, PartRole]) -> PartRole:
    if id(part) in body_ids:
        return body_ids[id(part)]
    if part.get_content_type() == "message/rfc822":
        return "embedded_message"
    if part.is_multipart():
        return "other"
    try:
        name = part.get_filename()
    except (LookupError, ValueError):
        name = None
    disp = part.get_content_disposition()
    if disp == "attachment" or name:
        return "attachment"
    if part.get("Content-ID") or disp == "inline":
        return "inline"
    return "other"


def _bodies(msg: EmailMessage) -> dict[int, PartRole]:
    out: dict[int, PartRole] = {}
    for kind, role in (("plain", "body_plain"), ("html", "body_html")):
        try:
            b = msg.get_body(preferencelist=(kind,))
        except (LookupError, ValueError):
            b = None
        if b is not None:
            out[id(b)] = role  # type: ignore[assignment]
    return out


def _parse(raw: bytes) -> EmailMessage:
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    assert isinstance(msg, EmailMessage)  # policy.default always yields EmailMessage
    return msg


@dataclass
class _Ctx:
    limits: MailLimits
    budget: Budget
    file_id: str


def _part(
    node: Message,
    path: str,
    parent: str | None,
    depth: int,
    span: _Span | None,
    role: PartRole,
    ctx: _Ctx,
) -> MailPart:
    data = _decoded(node)
    try:
        filename = node.get_filename()
    except (LookupError, ValueError):
        filename = None
    archive: ArchiveListing | None = None
    if data is not None and is_zip(data):
        archive = inspect_zip(data, ctx.budget, 1)
    return MailPart(
        path=path,
        parent=parent,
        depth=depth,
        content_type=node.get_content_type()[:120],
        role=role,
        disposition=node.get_content_disposition(),
        filename=_str(filename),
        content_id=_str(node.get("Content-ID"), 200),
        transfer_encoding=_str(node.get("Content-Transfer-Encoding"), 40),
        entity_span=None if span is None else ByteSpan(start=span.entity[0], end=span.entity[1]),
        body_span=None if span is None else ByteSpan(start=span.body[0], end=span.body[1]),
        n_bytes=None if data is None else len(data),
        sha256=None if data is None else hashlib.sha256(data).hexdigest(),
        detected_type=None if data is None else detect_type(data).media_type,
        archive=archive,
    )


def _date(msg: EmailMessage) -> tuple[str | None, datetime | None]:
    raw = msg.get("Date")
    if raw is None:
        return None, None
    try:
        ts = parsedate_to_datetime(str(raw))
    except (TypeError, ValueError, IndexError):
        return _str(raw, 64), None
    if ts is None:
        return _str(raw, 64), None
    return _str(raw, 64), (ts if ts.tzinfo else ts.replace(tzinfo=UTC)).astimezone(UTC)


def importer_rows(raws: list[bytes]) -> list[int | NotImportedReason]:
    """For each record, the email importer's message row or why it has none. The same steps as
    `importers._import_email_messages` (sender, plain body, quote stripping, the per-sender
    signature rule); a parity test holds them together."""
    cand: list[tuple[int, str, str]] = []
    out: list[int | NotImportedReason] = []
    for i, b in enumerate(raws):
        m = _parse(b)
        sender = parseaddr(str(m.get("From") or ""))[1].lower()
        body = _plain_body(m)
        if not sender:
            out.append("no_sender")
        elif not body:
            out.append("no_plain_body")
        else:
            out.append("empty_after_cleaning")  # replaced below when kept
            cand.append((i, sender, strip_email_body(style_view(body))))
    by_sender: dict[str, list[int]] = defaultdict(list)
    for k, (_, sender, _) in enumerate(cand):
        by_sender[sender].append(k)
    texts = [t for _, _, t in cand]
    for idxs in by_sender.values():
        for k, t in zip(idxs, clean_sender_bodies([texts[k] for k in idxs]), strict=True):
            texts[k] = t
    row = 0
    for (i, _, _), text in zip(cand, texts, strict=True):
        if text:
            out[i] = row
            row += 1
    return out


@dataclass(frozen=True)
class RecordRead:
    record: MailRecord
    """`row` is left None here: the API binds rows to a MessageRef."""
    row_index: int | None


def read_records(
    data: bytes, file_id: str, limits: MailLimits, budget: Budget, *, imported: bool
) -> tuple[list[RecordRead], int]:
    spans = record_spans(data)
    listed = spans[: limits.max_records]
    raws = [data[s:e] for s, e in listed]
    rows: list[int | NotImportedReason] = (
        importer_rows(raws) if imported else ["not_imported"] * len(raws)
    )
    ctx = _Ctx(limits, budget, file_id)
    out = []
    for item, ((s, e), raw, row) in enumerate(zip(listed, raws, rows, strict=True)):
        out.append(_record(item, s, e, raw, row, ctx))
    return out, len(spans) - len(listed)


def _record(
    item: int, s: int, e: int, raw: bytes, row: int | NotImportedReason, ctx: _Ctx
) -> RecordRead:
    msg = _parse(raw)
    root = _scan(raw, 0, len(raw), msg)
    shifted = None if root is None else _shift(root, s)
    bodies = _bodies(msg)
    parts: list[MailPart] = []
    n_total = 0
    for node, path, parent, depth, span in _iter_parts(msg, shifted):
        n_total += 1
        if len(parts) < ctx.limits.max_parts_per_record:
            parts.append(_part(node, path, parent, depth, span, _role(node, bodies), ctx))
    date_native, date_utc = _date(msg)
    roles = [p.role for p in parts]
    ctype = msg.get_content_type()
    rec = MailRecord(
        item=item,
        span=ByteSpan(start=s, end=e),
        native_id=_str(msg.get("Message-ID")),
        sender=parseaddr(str(msg.get("From") or ""))[1].lower() or None,
        date_native=date_native,
        date_utc=date_utc,
        not_imported=None if isinstance(row, int) else row,
        has_plain="body_plain" in roles,
        has_html="body_html" in roles,
        encrypted_body=ctype in ("multipart/encrypted", "application/pkcs7-mime")
        or any(
            p.content_type in ("application/pkcs7-mime", "application/pgp-encrypted") for p in parts
        ),
        n_parts=n_total,
        n_attachments=roles.count("attachment"),
        n_inline=roles.count("inline"),
        n_parts_not_listed=n_total - len(parts),
        spans_resolved=root is not None,
        parts=parts,
    )
    return RecordRead(rec, row if isinstance(row, int) else None)


def _shift(span: _Span, by: int) -> _Span:
    return _Span(
        (span.entity[0] + by, span.entity[1] + by),
        (span.body[0] + by, span.body[1] + by),
        tuple(_shift(c, by) for c in span.children),
    )


# -- repeats ----------------------------------------------------------------------------------


def repeats(
    file_id: str, records: list[MailRecord], archive: ArchiveListing | None
) -> list[RepeatGroup]:
    """Decoded bytes that occur more than once in the exhibit (attachments, inline parts and
    archive members alike; message bodies excluded)."""
    seen: dict[str, list[tuple[MailPointer, str | None, int]]] = defaultdict(list)

    def members(listing: ArchiveListing, base: MailPointer) -> None:
        for m in listing.members:
            ptr = base.model_copy(update={"members": [*base.members, m.index]})
            if m.sha256 is not None and m.n_bytes:
                seen[m.sha256].append((ptr, m.name, m.n_bytes))
            if m.archive is not None:
                members(m.archive, ptr)

    for r in records:
        for p in r.parts:
            ptr = MailPointer(file_id=file_id, item=r.item, part=p.path)
            if p.sha256 and p.n_bytes and p.role not in ("body_plain", "body_html"):
                seen[p.sha256].append((ptr, p.filename, p.n_bytes))
            if p.archive is not None:
                members(p.archive, ptr)
    if archive is not None:
        members(archive, MailPointer(file_id=file_id))
    return [
        RepeatGroup(
            sha256=h,
            n_bytes=occ[0][2],
            occurrences=[o[0] for o in occ],
            names=[o[1] for o in occ],
        )
        for h, occ in sorted(seen.items(), key=lambda kv: (-len(kv[1]), kv[0]))
        if len(occ) > 1
    ]


# -- pointers ---------------------------------------------------------------------------------


def _find_part(msg: EmailMessage, path: str) -> Message | None:
    return next((n for n, p, *_ in _iter_parts(msg, None) if p == path), None)


def record_message(data: bytes, item: int, limits: MailLimits) -> EmailMessage:
    spans = record_spans(data)
    if item >= min(len(spans), limits.max_records):
        raise PointerError("ref_not_found", "No mailbox record has that number.")
    s, e = spans[item]
    return _parse(data[s:e])


_STATE_TEXT: dict[MemberReadState, str] = {
    "encrypted": "The member is encrypted; it is not opened and no password is tried.",
    "directory": "The member is a directory.",
    "truncated": "The member's data runs past the end of the archive.",
    "crc_mismatch": "The member's bytes do not match its stored checksum.",
    "unsupported_method": "The member's compression method is not supported.",
}


def pointer_bytes(data: bytes, ptr: MailPointer, limits: MailLimits) -> tuple[bytes, str | None]:
    """The decoded bytes a pointer names, with the declared name of the last step."""
    name: str | None = None
    cur = data
    if ptr.item is not None:
        if ptr.part is None:
            raise PointerError("pointer_invalid", "A mailbox pointer names a part.")
        part = _find_part(record_message(data, ptr.item, limits), ptr.part)
        got = None if part is None else _decoded(part)
        if got is None:
            raise PointerError("ref_not_found", "No part with content has that path.")
        try:
            name = part.get_filename() if part is not None else None
        except (LookupError, ValueError):
            name = None
        cur = got
    elif ptr.part is not None:
        raise PointerError("pointer_invalid", "Only a mailbox pointer names a part.")
    for depth, idx in enumerate(ptr.members):
        if depth >= limits.max_depth or not is_zip(cur):
            raise PointerError("ref_not_found", "No archive member at that position.")
        res = member_bytes(cur, idx, limits)
        if res is None:
            raise PointerError("ref_not_found", "No archive member at that position.")
        if isinstance(res, str):
            raise PointerError(f"member_{res}", _STATE_TEXT.get(res, "The member is over a limit."))
        cur = res
        name = None
    if not ptr.members and ptr.item is None:
        raise PointerError("pointer_invalid", "The pointer names the whole exhibit.")
    return cur, name


def html_view(data: bytes, item: int, limits: MailLimits) -> tuple[str, HtmlReport]:
    msg = record_message(data, item, limits)
    try:
        part = msg.get_body(preferencelist=("html",))
    except (LookupError, ValueError):
        part = None
    if part is None:
        raise PointerError("no_html_body", "This record has no HTML body.")
    try:
        content = part.get_content()
    except (LookupError, ValueError):
        raise PointerError("html_undecodable", "The HTML body can't be decoded.") from None
    if not isinstance(content, str):
        raise PointerError("html_undecodable", "The HTML body can't be decoded.")
    by_cid: dict[str, Message] = {}
    for node, *_ in _iter_parts(msg, None):
        cid = _str(node.get("Content-ID"), 200)
        if cid:
            by_cid.setdefault(cid.strip("<>"), node)

    def resolve(cid: str) -> bytes | None:
        node = by_cid.get(cid)
        return None if node is None else _decoded(node)

    return sanitize_html(
        content,
        resolve_cid=resolve,
        charset=part.get_content_charset(),
        max_chars=limits.max_html_bytes,
        max_image=limits.max_inline_image_bytes,
    )
