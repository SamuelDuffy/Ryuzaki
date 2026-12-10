"""Review removed text (F7a): what cleaning left out of one file, so the examiner can check it.

Like the account preview (F6), this route returns uploaded message text to the caller's browser
and nowhere else: it is not logged, not stored (the file is read from the request and dropped),
never written to the audit trail or a saved case, and the response says `Cache-Control: no-store`.
When the file belongs to a saved case (`case_id` + `file_id`), the viewing itself is recorded as
`content_viewed` before the text is returned: the exhibit, the upload's hash, the account's hash
(if one was asked for), the reasons whose examples were sent and how many examples were sent.

It reports, per reason that occurred, a count and the first few examples of the removed text:
- whole messages left out by core `classify` (system, bot, quote, forward, empty, media);
- quoted ``>`` lines cut from messages that were kept (`classify`'s partial quotes);
- for email uploads, what the importer cut from each body before `classify` ever saw it: quoted
  earlier emails, forwarded text, ``-- `` signatures and repeated per-sender signatures. The
  same core functions and pattern are re-applied to the raw bodies to recover the cut text;
- items the importer skipped while reading (chat system lines, bot or empty items, emails with
  no plain-text body): a count only, because the importer does not keep them.
"""

from __future__ import annotations

import email
import email.policy
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import parseaddr, parsedate_to_datetime
from typing import Annotated, Literal, TypeVar

from fastapi import APIRouter, File, Form, Response, UploadFile
from textstyle_core.ingest import ParseResult
from textstyle_core.ingest.importers import (
    _QUOTE_START,  # the importer's own cut rule, so the review shows exactly what was cut
    clean_sender_bodies,
    split_mbox,
    strip_email_body,
)
from textstyle_core.normalize import EligibilityConfig, classify, style_view

from .cases import Store
from .errors import ApiError, error_responses
from .routes import Svc, _parse, _read_upload, mapping_form
from .transport import (
    CASE_FILE_ID_PATTERN,
    CASE_ID_PATTERN,
    REMOVED_SAMPLE_MAX,
    REMOVED_SAMPLE_MAX_CHARS,
    RemovedExample,
    RemovedGroup,
    RemovedReason,
    RemovedSampleResponse,
)

removed_sample_router = APIRouter(prefix="/v1", tags=["comparisons"])

# Fixed display order, plain-words label and scope per reason.
_Scope = Literal["message", "part", "item"]
_REASONS: dict[RemovedReason, tuple[str, _Scope]] = {
    "system": ("System notices and deleted-message notices", "message"),
    "bot": ("Bot messages", "message"),
    "quote": ("Messages that only quote someone else", "message"),
    "forward": ("Forwarded messages", "message"),
    "empty": ("Empty messages", "message"),
    "media": ("Media placeholders (photos, files, stickers)", "message"),
    "quoted_lines": ("Quoted lines (starting with >)", "part"),
    "quoted_reply": ("Earlier emails quoted below a reply", "part"),
    "forwarded_part": ("Forwarded text in emails", "part"),
    "signature": ("Signatures", "part"),
    "not_read": (
        "Lines or items skipped while reading the file (notices, bot or empty items, "
        "lines that could not be read)",
        "item",
    ),
}
_NO_TEXT: frozenset[RemovedReason] = frozenset({"empty", "not_read"})


@dataclass
class _Found:
    count: int = 0
    examples: list[RemovedExample] = field(default_factory=list)


_T = TypeVar("_T")


def spread_pick(items: list[_T], n: int) -> list[_T]:
    """`n` items evenly spaced from the first to the last (all of them when there are no more
    than `n`), in their original order."""
    if len(items) <= n:
        return list(items)
    if n == 1:
        return [items[0]]
    step = (len(items) - 1) / (n - 1)
    return [items[round(i * step)] for i in range(n)]


class _Collector:
    def __init__(self, n: int, spread: bool = False) -> None:
        self.n = n
        self.spread = spread
        self.found: dict[RemovedReason, _Found] = {}

    def add(
        self,
        reason: RemovedReason,
        position: int,
        speaker: str,
        ts: datetime | None,
        text: str,
    ) -> None:
        f = self.found.setdefault(reason, _Found())
        f.count += 1
        if reason not in _NO_TEXT:
            f.examples.append(
                RemovedExample(
                    position=position,
                    speaker=speaker,
                    timestamp_utc=ts,
                    text=text[:REMOVED_SAMPLE_MAX_CHARS],
                    truncated=len(text) > REMOVED_SAMPLE_MAX_CHARS,
                )
            )

    def groups(self) -> list[RemovedGroup]:
        out = []
        for reason, (label, scope) in _REASONS.items():
            f = self.found.get(reason)
            if f is None or not f.count:
                continue
            ordered = sorted(f.examples, key=lambda e: e.position)
            examples = spread_pick(ordered, self.n) if self.spread else ordered[: self.n]
            out.append(
                RemovedGroup(
                    reason=reason,
                    label=label,
                    scope=scope,
                    count=f.count,
                    has_examples=reason not in _NO_TEXT,
                    examples=examples,
                )
            )
        return out


def _messages(parsed: ParseResult, speaker: str | None, out: _Collector) -> bool:
    """Whole messages `classify` leaves out and quoted lines it cuts from kept ones."""
    prefix = EligibilityConfig().quote_prefix
    found = False
    for raw in parsed.messages:
        if speaker is not None and raw.speaker != speaker:
            continue
        found = True
        result = classify(raw.text, raw.speaker)
        pos, ts = raw.index + 1, raw.timestamp_utc
        if result.reason is not None:
            out.add(result.reason, pos, raw.speaker, ts, raw.text)
        elif result.partial_quote:
            cut = [ln for ln in raw.text.split("\n") if ln.lstrip().startswith(prefix)]
            out.add("quoted_lines", pos, raw.speaker, ts, "\n".join(cut))
    return found


def _plain_body(msg: EmailMessage) -> str | None:
    # Same body choice as the core email importer.
    part = msg.get_body(preferencelist=("plain",))
    if part is None:
        return None
    try:
        content = part.get_content()
    except (LookupError, ValueError):
        return None
    return content if isinstance(content, str) else None


def _email_time(msg: EmailMessage) -> datetime | None:
    try:
        ts = parsedate_to_datetime(str(msg.get("Date")))
    except (TypeError, ValueError, IndexError):
        return None
    return (ts if ts.tzinfo else ts.replace(tzinfo=UTC)).astimezone(UTC)


def _cut_reason(marker: str) -> RemovedReason:
    if marker == "--":
        return "signature"
    return "forwarded_part" if "forward" in marker.casefold() else "quoted_reply"


def _email_parts(data: bytes, speaker: str | None, out: _Collector) -> bool:
    """What the email importer cut from each body (quotes, forwards, signatures)."""
    is_mbox = data.lstrip().startswith(b"From ")
    # (position, sender, time, text after the importer's per-message cut)
    rows: list[tuple[int, str, datetime | None, str]] = []
    for i, raw in enumerate(split_mbox(data) if is_mbox else [data]):
        msg = email.message_from_bytes(raw, policy=email.policy.default)
        if not isinstance(msg, EmailMessage):
            continue
        sender = parseaddr(str(msg.get("From") or ""))[1].lower()
        body = _plain_body(msg)
        if not sender or not body or (speaker is not None and sender != speaker):
            continue
        ts = _email_time(msg)
        text = style_view(body).replace("\r\n", "\n").replace("\r", "\n")
        m = _QUOTE_START.search(text)
        head = text[: m.start()] if m else text
        quoted = [ln for ln in head.split("\n") if ln.lstrip().startswith(">")]
        if quoted:
            out.add("quoted_lines", i + 1, sender, ts, "\n".join(quoted))
        tail = text[m.start() :].strip("\n") if m else ""
        if m and tail.strip():
            out.add(_cut_reason(m.group(0).strip()), i + 1, sender, ts, tail)
        rows.append((i + 1, sender, ts, strip_email_body(style_view(body))))
    _repeated_signatures(rows, out)
    return bool(rows)


def _repeated_signatures(
    rows: list[tuple[int, str, datetime | None, str]], out: _Collector
) -> None:
    """Repeated per-sender signatures, removed by the importer over all of one sender's emails."""
    by_sender: dict[str, list[int]] = {}
    for k, row in enumerate(rows):
        by_sender.setdefault(row[1], []).append(k)
    for idxs in by_sender.values():
        before = [rows[k][3] for k in idxs]
        for k, old, new in zip(idxs, before, clean_sender_bodies(before), strict=True):
            if new != old and old.startswith(new):
                pos, sender, ts, _ = rows[k]
                out.add("signature", pos, sender, ts, old[len(new) :].strip())


@removed_sample_router.post(
    "/removed-sample",
    response_model=RemovedSampleResponse,
    responses=error_responses(400, 404, 413, 415, 422, 500),
    summary="What cleaning left out of one file, for the examiner's eyes only (never kept)",
)
async def removed_sample(
    response: Response,
    svc: Svc,
    store: Store,
    file: Annotated[UploadFile, File()],
    speaker: Annotated[str | None, Form(min_length=1, max_length=200)] = None,
    n: Annotated[int, Form(ge=1, le=REMOVED_SAMPLE_MAX)] = 3,
    spread: Annotated[
        bool,
        Form(
            description="True: the examples of each reason are spread evenly across the file "
            "(first to last) instead of the first `n`."
        ),
    ] = False,
    mapping: Annotated[
        str | None, Form(max_length=2000, description="Field mapping (see /v1/parse-preview).")
    ] = None,
    case_id: Annotated[
        str | None,
        Form(
            pattern=CASE_ID_PATTERN,
            description="Saved case the file belongs to: the viewing is then recorded in the "
            "case history (file, hashed account, how many shown; never the text).",
        ),
    ] = None,
    file_id: Annotated[
        str | None,
        Form(pattern=CASE_FILE_ID_PATTERN, description="The file's exhibit id in that case."),
    ] = None,
) -> RemovedSampleResponse:
    response.headers["Cache-Control"] = "no-store"
    store.check_view(case_id, file_id)
    fm = mapping_form(mapping, "mapping")
    data, fmt = await _read_upload(file, "file", svc, fm)
    parsed = _parse(svc, data, fmt, "file", fm)
    out = _Collector(n, spread)
    found = _messages(parsed, speaker, out)
    if fmt == "email":
        found = _email_parts(data, speaker, out) or found
    if speaker is not None and not found:
        # Exact name match only. Do not echo the requested name back.
        raise ApiError(422, "speaker_not_found", "speaker has no messages in this file.")
    if speaker is None and parsed.n_unparsed_lines:
        # Skipped items can't be tied to an account, so they are only counted for the whole file.
        f = out.found.setdefault("not_read", _Found())
        f.count += parsed.n_unparsed_lines
    groups = out.groups()
    if case_id is not None and file_id is not None:
        # Recorded before the text is returned: no unrecorded viewing of a case file. Every
        # example sent counts as shown (the page reveals them per reason on request).
        store.record_view(
            case_id,
            file_id,
            data,
            "removed_text",
            sum(len(g.examples) for g in groups),
            account=speaker,
            reasons=[g.reason for g in groups if g.examples],
        )
    return RemovedSampleResponse(groups=groups)
