"""Wire types of the case-local entity routes (roadmap optional 11). The shared contracts
(`Mention`, `MentionSpan`, `MentionLink`) live in ryuzaki_core.schemas.entities; these are
the request and response envelopes.

No response holds message text or a mention's value. The case UI reads values from the
audited message view it already holds (the restricted display path). Only the export, with an
explicit authorized selection, copies values."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, model_validator
from ryuzaki_core.schemas.entities import (
    EntityKind,
    LinkAssertion,
    Mention,
    MentionSpan,
    MentionStatus,
    MentionType,
    SpanStatus,
)
from ryuzaki_core.schemas.evidence import DIGEST_ID_PATTERN, SHA256_PATTERN, MessageRef

from .transport import _In, _Out

ENTITY_LABEL_MAX = 120
ENTITIES_MAX = 500
MENTIONS_LIST_MAX = 5000
MENTION_FILTER_PATTERN = r"^(email|handle|name|other|e\.[0-9a-f]{32}|g\.[0-9a-f]{32})$"
"""The artifact table's mention filter (URL key `mn`): a mention type, an entity (`e.<id>`)
or one string group (`g.<id>`)."""

MentionAction = Literal["add", "confirm", "retype", "adjust", "dismiss", "link", "unlink", "undo"]


class MentionOp(_Out):
    """One examiner operation on a mention, in order. `undoes` names the operation an undo
    reversed."""

    op_id: str
    action: MentionAction
    at: datetime
    type: MentionType | None = None
    span: MentionSpan | None = None
    entity_id: str | None = None
    undoes: str | None = None


class MentionGroup(_Out):
    """Every mention with the same normalized string (and type) in the case. The same string
    is not the same referent: groups are shown, never merged."""

    group_id: str
    n_mentions: int
    n_namespaces: int
    """Exhibits (handles) or `email`: more than one means unrelated namespaces share it."""
    entity_ids: list[str]
    """Entities the group's mentions are linked to (more than one = a collision)."""
    n_unlinked: int
    """Mentions in the group, not dismissed, with no link."""


class MentionOut(_Out):
    """A mention with the examiner's current review of it. `mention` is the extractor's (or
    the examiner's first) record, never changed; `status`, `type`, `span` and `entity_id`
    are the result of the operations in `history`."""

    mention: Mention
    artifact_id: str
    status: MentionStatus
    type: MentionType
    span: MentionSpan
    span_status: SpanStatus
    entity_id: str | None
    rev: int
    """Number of operations; send it back as `expected_rev`."""
    history: list[MentionOp]
    group: MentionGroup | None
    """None when the span is unresolved (its string can't be read)."""


class MessageMentionsRequest(_In):
    ref: MessageRef
    view_sha256: str = Field(pattern=SHA256_PATTERN)
    """The audited view the caller holds; 409 view_changed when it is not the current one."""


class MessageMentions(_Out):
    ref: MessageRef
    view_sha256: str
    mentions: list[MentionOut]
    """In span order. Dismissed mentions are listed (with their history)."""


class SpanIn(_In):
    """A span of the caller's audited view, in UTF-16 code units (the browser's offsets)."""

    view_sha256: str = Field(pattern=SHA256_PATTERN)
    start_utf16: int = Field(ge=0)
    end_utf16: int = Field(gt=0)


class MentionReviewRequest(_In):
    """One examiner operation. `add` marks a new mention (`ref`, `span`, `type`); every other
    action names `mention_id` and the `expected_rev` it was read at."""

    action: MentionAction
    ref: MessageRef
    mention_id: str | None = Field(default=None, pattern=DIGEST_ID_PATTERN)
    expected_rev: int = Field(default=0, ge=0)
    type: MentionType | None = None
    span: SpanIn | None = None
    entity_id: str | None = Field(default=None, pattern=DIGEST_ID_PATTERN)

    @model_validator(mode="after")
    def _check(self) -> MentionReviewRequest:
        need = {
            "add": ("span", "type"),
            "retype": ("type",),
            "adjust": ("span",),
            "link": ("entity_id",),
        }.get(self.action, ())
        if any(getattr(self, f) is None for f in need):
            raise ValueError(f"{self.action} needs {', '.join(need)}")
        if (self.action == "add") == (self.mention_id is not None):
            raise ValueError("add makes a new mention; every other action names mention_id")
        return self


class EntityCreate(_In):
    label: str = Field(min_length=1, max_length=ENTITY_LABEL_MAX)
    """The examiner's name for the entity (kept in the case; SHA-256 only in the trail)."""
    kind: EntityKind


class EntityLinkOut(_Out):
    """One supporting mention of an entity: the examiner's link and where the mention is."""

    mention_id: str
    ref: MessageRef
    artifact_id: str
    type: MentionType
    assertion: LinkAssertion
    op_id: str
    span_status: SpanStatus


class EntityOut(_Out):
    entity_id: str
    label: str
    kind: EntityKind
    created_at: datetime
    links: list[EntityLinkOut]


class TypeCount(_Out):
    type: MentionType
    n_mentions: int
    n_messages: int


class EntitiesOverview(_Out):
    """The whole case: mention counts by type (dismissed excluded), the examiner's entities with
    every supporting mention, groups that need attention (a string in several namespaces,
    linked to several entities, or partly linked), and every mention as metadata."""

    snapshot_id: str
    extractor: str
    extractor_version: str
    types: list[TypeCount]
    entities: list[EntityOut]
    groups: list[MentionGroup]
    mentions: list[MentionOut]
    truncated: bool


class EntitiesExportRequest(_In):
    """By default the export holds refs, spans, types, provenance and review history only.
    Values are copied only for the listed mentions and only with `include_values` (an explicit
    authorized selection); entity labels only with `include_labels`."""

    include_values: bool = False
    mention_ids: list[Annotated[str, Field(pattern=DIGEST_ID_PATTERN)]] = Field(
        default_factory=list, max_length=MENTIONS_LIST_MAX
    )
    include_labels: bool = False

    @model_validator(mode="after")
    def _check(self) -> EntitiesExportRequest:
        if self.include_values and not self.mention_ids:
            raise ValueError("values are exported only for an explicit selection of mentions")
        return self
