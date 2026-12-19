"""Case-local entity mention contracts (roadmap optional 11, first slice).

A mention is a span of one message's parsed text that looks like an identifier: an email
address or an account handle (found by a deterministic extractor), or any span the examiner
marks (a name, say). It is a string with provenance, never a person or an account: who a
mention refers to is an examiner assertion (`MentionLink`), made one mention at a time.
Shared strings and similar spellings never link anything.

Spans follow Phase 01: zero-based half-open Unicode code-point offsets against the exact
reviewed string, the declared view (`parsed`) and that view's SHA-256, plus the same bounds in
UTF-16 code units for web display. A span whose view no longer matches is unresolved and is
never drawn on other text.

Nothing here holds message text or a mention's value. Values are read from the audited
message view on the case display path only.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from .evidence import DIGEST_ID_PATTERN, SHA256_PATTERN, MessageRef, _Frozen

ENTITIES_SCHEMA_VERSION: Literal["entities-v1"] = "entities-v1"

MentionType = Literal["email", "handle", "name", "other"]
"""`email` and `handle` are extracted; `name` and `other` are marked by the examiner only."""
ExtractedType = Literal["email", "handle"]
MentionSource = Literal["extractor", "examiner"]
MentionStatus = Literal["candidate", "confirmed", "dismissed"]
"""`candidate`: extracted, not reviewed. `confirmed`: the examiner accepted it (or added it).
`dismissed`: the examiner rejected it."""
SpanStatus = Literal["resolved", "unresolved"]
"""`unresolved`: the span's view (or its exhibit revision) no longer matches: never drawn."""
SelectionScope = Literal["message"]
"""What one extraction run reads: one message's parsed text."""
LinkAssertion = Literal["refers_to"]
"""The examiner asserts that the mention refers to the entity. Never computed."""
EntityKind = Literal["person", "account", "organisation", "other"]


class MentionSpan(_Frozen):
    """A half-open span of one message view, in code points and in UTF-16 code units."""

    view: Literal["parsed"] = "parsed"
    view_sha256: str = Field(pattern=SHA256_PATTERN)
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    start_utf16: int = Field(ge=0)
    end_utf16: int = Field(gt=0)

    @model_validator(mode="after")
    def _range(self) -> MentionSpan:
        if self.start >= self.end:
            raise ValueError("start must be before end")
        if self.start_utf16 < self.start or self.end_utf16 < self.end:
            raise ValueError("UTF-16 offsets are never below code-point offsets")
        if self.end_utf16 - self.start_utf16 < self.end - self.start:
            raise ValueError("a span has at least one UTF-16 unit per code point")
        return self


class MentionProvenance(_Frozen):
    """Where a mention came from: the extractor (name and version) or the examiner."""

    source: MentionSource
    extractor: str | None = Field(default=None, max_length=60)
    extractor_version: str | None = Field(default=None, max_length=20)
    selection_scope: SelectionScope = "message"

    @model_validator(mode="after")
    def _check(self) -> MentionProvenance:
        if (self.source == "extractor") != (self.extractor is not None):
            raise ValueError("an extracted mention names its extractor, an examiner's does not")
        if (self.extractor is None) != (self.extractor_version is None):
            raise ValueError("extractor and extractor_version go together")
        return self


class Mention(_Frozen):
    """One mention as found or marked: the message, the span, the type and its provenance.
    `in_quote`: the span is on a quoted line (`>`), so it may be someone else's words.
    `namespace`: where the string is meaningful (`exhibit:E1` for a handle, `email` for an
    address, `exhibit:E1` for an examiner's span)."""

    mention_id: str = Field(pattern=DIGEST_ID_PATTERN)
    ref: MessageRef
    span: MentionSpan
    type: MentionType
    provenance: MentionProvenance
    in_quote: bool
    namespace: str = Field(min_length=1, max_length=80)

    @model_validator(mode="after")
    def _check(self) -> Mention:
        if self.provenance.source == "extractor" and self.type not in ("email", "handle"):
            raise ValueError("the extractor finds email addresses and handles only")
        return self


class MentionLink(_Frozen):
    """An examiner's assertion that one mention refers to one entity."""

    mention_id: str = Field(pattern=DIGEST_ID_PATTERN)
    entity_id: str = Field(pattern=DIGEST_ID_PATTERN)
    assertion: LinkAssertion = "refers_to"
    op_id: str = Field(pattern=DIGEST_ID_PATTERN)
    """The review operation that made the link (its audit entry carries the same op_id)."""
