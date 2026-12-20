"""Cross-case correlation contracts (lane XCASE; competitor gap: Autopsy Central Repository).

A case opts in to one named correlation pool. A query from case A for one of its artifacts
returns, for each identifier that artifact carries, the artifacts of the OTHER pool members
whose same field holds the identical value. Cases outside the pool are never read.

Identifiers (`IdentifierKind`), each from a field a reader already parses:
- `file_sha256`: the exhibit's intake SHA-256 (every exhibit kind);
- `native_account`: the platform's own account id of a message's sender (Telegram `from_id`,
  Discord `author.id`), namespaced by the importer: a Telegram id never equals a Discord id;
- `email_address`: an email sender or To/Cc/Bcc address, compared case-folded;
- `phone_number`, `device_id`: no reader parses them today (`not_parsed`); listed so the gap
  is visible rather than silent.

The native account key rule (native-account-keys fix) holds across cases: an account is
(platform, native id). Two accounts with the same display name and different native ids are
two accounts, so such a pair is a `collision`, never a `match`; and a sender known only by a
display name (`display_name_only`) is not an identifier at all: same-name accounts in other
cases are listed as collisions so the examiner sees them, never as matches.

A match is equality of one identifier value. It does not establish that two cases concern the
same person, device or file history. Only identifiers and refs are returned: never message
text, file names or display names.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field

from .artifacts import ArtifactRef
from .evidence import DIGEST_ID_PATTERN, EVIDENCE_CASE_ID_PATTERN, _Frozen

CORRELATION_SCHEMA_VERSION: Literal["xcase-v1"] = "xcase-v1"
CORRELATION_POOL_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,59}$"
"""A pool name: letters, digits, space, dot, underscore or hyphen; up to 60 characters."""
CORRELATION_REFS_MAX = 20
"""Supporting artifact refs listed per hit (`n_refs` counts them all)."""

IdentifierKind = Literal[
    "file_sha256", "native_account", "email_address", "phone_number", "device_id"
]
IdentifierField = Literal[
    "exhibit_sha256",
    "sender_native_id",
    "sender_address",
    "recipient_address",
    "sender_display_name",
]
"""Where a value sits in an artifact: the exhibit's intake hash, the sender's native account
id, the email sender address, an email To/Cc/Bcc address, or (collisions only, never an
identifier) the sender's display name."""
KindStatus = Literal["extracted", "not_in_artifact", "not_parsed"]
"""`extracted`: the queried artifact has this identifier; `not_in_artifact`: a reader parses it
but this artifact has none; `not_parsed`: no reader parses this identifier kind yet."""
HitRelation = Literal["match", "collision"]
HitReason = Literal[
    "identical_value",
    "same_display_name_different_native_id",
    "same_display_name_no_native_id",
]
"""`identical_value` (a match): the same field holds the identical value. The two collision
reasons are never matches: both accounts have native ids and they differ, or one of the two
is identified by display name only (no native id to compare)."""
CorrelationStatus = Literal["searched", "partial", "no_other_members"]
"""`partial`: some exhibit of a member case could not be read and was not searched;
`no_other_members`: the pool has no other case, so nothing was compared (inconclusive)."""


class CorrelationPoolRequest(_Frozen):
    pool: str = Field(pattern=CORRELATION_POOL_PATTERN)


class CorrelationPoolState(_Frozen):
    """A case's pool membership. `member_case_ids` lists the other cases in the same pool."""

    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    pool: str | None = None
    joined_at: datetime | None = None
    member_case_ids: tuple[str, ...] = ()


class CorrelationRequest(_Frozen):
    ref: ArtifactRef


class CorrelationIdentifier(_Frozen):
    kind: IdentifierKind
    namespace: str = Field(min_length=1, max_length=40)
    """`sha256`, the importer of a native id (`telegram`, `discord`), or `email`."""
    value: str = Field(min_length=1, max_length=320)
    field: IdentifierField


class CorrelationHit(_Frozen):
    """One exhibit of one other pool case where the identifier (or, for a collision, the
    display name only) recurs, with the field there and up to `CORRELATION_REFS_MAX`
    supporting artifacts."""

    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    relation: HitRelation
    reason: HitReason
    field: IdentifierField
    other_namespace: str | None = Field(default=None, max_length=40)
    other_value: str | None = Field(default=None, max_length=320)
    """Collisions: the other account's own native id (None when its export has none)."""
    exhibit: ArtifactRef
    refs: tuple[ArtifactRef, ...] = ()
    n_refs: int = Field(ge=0)


class IdentifierCorrelation(_Frozen):
    identifier: CorrelationIdentifier
    hits: tuple[CorrelationHit, ...]
    n_match_cases: int = Field(ge=0)


class UncorrelatedField(_Frozen):
    """A field of the artifact that is not an identifier (a sender known by display name only).
    `hits` lists same-named accounts in other pool cases: collisions, never matches."""

    field: Literal["sender"] = "sender"
    reason: Literal["display_name_only"] = "display_name_only"
    hits: tuple[CorrelationHit, ...]


class KindSupport(_Frozen):
    kind: IdentifierKind
    status: KindStatus


class PoolMemberStatus(_Frozen):
    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    snapshot_id: str = Field(pattern=DIGEST_ID_PATTERN)
    n_exhibits: int = Field(ge=0)
    n_unreadable: int = Field(ge=0)


class CorrelationResponse(_Frozen):
    schema_version: Literal["xcase-v1"] = CORRELATION_SCHEMA_VERSION
    query_id: str = Field(pattern=DIGEST_ID_PATTERN)
    """Pairs the audit entries this query left in the querying case and in each member."""
    case_id: str = Field(pattern=EVIDENCE_CASE_ID_PATTERN)
    snapshot_id: str = Field(pattern=DIGEST_ID_PATTERN)
    ref: ArtifactRef
    pool: str
    status: CorrelationStatus
    members: tuple[PoolMemberStatus, ...]
    identifiers: tuple[IdentifierCorrelation, ...]
    uncorrelated: tuple[UncorrelatedField, ...] = ()
    kinds: tuple[KindSupport, ...]
    basis: Literal["exact_identifier_equality"] = "exact_identifier_equality"
    limits: str
