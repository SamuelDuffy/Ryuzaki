"""Case-backed import projection (roadmap Phase 01): one parsed exhibit -> metadata-only
EvidenceEvents, before any scoring filter discards context.

Every parsed message becomes an event, eligible for scoring or not, so time, reply and
exclusion coverage describe the whole import. Replies resolve only inside the same exhibit
(the one namespace the importer confirms) and only to a unique native id. No event holds text.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence

from textstyle_core.normalize import classify
from textstyle_core.schemas.account_identity import IdentityBasis
from textstyle_core.schemas.evidence import (
    AccountRef,
    ConversationRef,
    CoverageCount,
    EvidenceEvent,
    EvidenceKind,
    MessageRef,
    ReplyLink,
    TextEligibility,
    Timestamp,
    digest_id,
)

from .parsers import ParseResult, RawMessage
from .version import PARSER_VERSION

PROJECTION_REVISION = "2"
"""Bump when event fields derived from a parse change (refs, time status, reply rules)."""

_EVIDENCE_KIND: dict[str, EvidenceKind] = {"email": "email_message", "mapped": "mapped_record"}


def parse_revision(importer: str, mapping_sha256: str | None) -> str:
    """What makes `row_index` meaningful for given bytes: parser, projection, importer and the
    approved mapping. Any change gives another revision, so old refs stop resolving."""
    return digest_id(
        {
            "parser_version": PARSER_VERSION,
            "projection_revision": PROJECTION_REVISION,
            "importer": importer,
            "mapping_sha256": mapping_sha256,
        }
    )


def account_ref(
    case_id: str, file_id: str, file_sha256: str, label: str, native_id: str | None = None
) -> AccountRef:
    """Exhibit-scoped: no importer establishes a platform namespace for account ids, so the
    same label in another exhibit (or another case) is a different ref. With a native account
    id (Telegram, Discord) the key is (native id, label), so two people sharing a display name
    are two refs; without one the key is the label alone, exactly as before (revision 2)."""
    key: dict[str, str] = {
        "case": case_id,
        "kind": "account",
        "file": file_id,
        "sha": file_sha256,
        "key": label,
    }
    if native_id is not None:
        key["native_id"] = native_id
    return AccountRef(
        account_ref=digest_id(key), namespace_kind="exhibit", namespace=f"exhibit:{file_id}"
    )


def event_identity_basis(event: EvidenceEvent) -> IdentityBasis:
    """The identity basis of an event's account, read from the event alone: its ref differs
    from the label-only ref exactly when `account_ref` was given a native id."""
    r = event.ref
    plain = account_ref(r.case_id, r.file_id, r.file_sha256, event.account_label)
    if plain.account_ref != event.account.account_ref:
        return "native_id"
    return "email_address" if event.importer == "email" else "display_name_only"


def conversation_ref(
    case_id: str, file_id: str, file_sha256: str, native_id: str
) -> ConversationRef:
    key = {"case": case_id, "kind": "conv", "file": file_id, "sha": file_sha256, "key": native_id}
    return ConversationRef(
        conversation_ref=digest_id(key), namespace_kind="exhibit", namespace=f"exhibit:{file_id}"
    )


def timestamp_of(raw: RawMessage) -> Timestamp:
    """The importer's time basis as an explicit/assumed/unknown time."""
    ts, basis = raw.timestamp_utc, raw.time_basis
    if ts is None:
        return Timestamp(utc=None, status="unknown", reason="unreadable" if basis else "absent")
    if basis in ("offset", "epoch"):
        return Timestamp(utc=ts, status="explicit")
    if basis == "zoneless":
        return Timestamp(utc=ts, status="assumed", reason="zoneless_read_as_utc")
    return Timestamp(utc=ts, status="assumed", reason="basis_not_recorded")


def project_events(
    parsed: ParseResult,
    *,
    case_id: str,
    file_id: str,
    file_sha256: str,
    importer: str,
    revision: str,
) -> tuple[EvidenceEvent, ...]:
    """Every parsed message of one exhibit as an event, in source order."""

    def ref(index: int) -> MessageRef:
        return MessageRef(
            case_id=case_id,
            file_id=file_id,
            file_sha256=file_sha256,
            parse_revision=revision,
            row_index=index,
        )

    by_native: dict[str, list[int]] = {}
    for m in parsed.messages:
        if m.source_message_id is not None:
            by_native.setdefault(m.source_message_id, []).append(m.index)
    kind = _EVIDENCE_KIND.get(importer, "chat_message")
    accounts: dict[tuple[str, str | None], AccountRef] = {}
    conversations: dict[str, ConversationRef] = {}
    events: list[EvidenceEvent] = []
    for m in parsed.messages:
        reply = None
        if m.reply_to is not None:
            found = by_native.get(m.reply_to, [])
            reply = ReplyLink(
                status="resolved"
                if len(found) == 1
                else "ambiguous"
                if found
                else "target_missing",
                native_target_id=m.reply_to,
                target=ref(found[0]) if len(found) == 1 else None,
                n_candidates=len(found),
            )
        reason = classify(m.text, m.speaker).reason
        events.append(
            EvidenceEvent(
                ref=ref(m.index),
                importer=importer,
                evidence_kind=kind,
                account=accounts.get((m.speaker, m.speaker_id))
                or accounts.setdefault(
                    (m.speaker, m.speaker_id),
                    account_ref(case_id, file_id, file_sha256, m.speaker, m.speaker_id),
                ),
                account_label=m.speaker,
                conversation=None
                if m.conversation_id is None
                else conversations.get(m.conversation_id)
                or conversations.setdefault(
                    m.conversation_id,
                    conversation_ref(case_id, file_id, file_sha256, m.conversation_id),
                ),
                native_conversation_id=m.conversation_id,
                native_message_id=m.source_message_id,
                timestamp=timestamp_of(m),
                reply=reply,
                text=TextEligibility(eligible=reason is None, exclusion_reason=reason),
            )
        )
    return tuple(events)


def coverage_counts(
    events: Sequence[EvidenceEvent], rows_not_imported: Iterable[int] = ()
) -> tuple[CoverageCount, ...]:
    """Counts over the given events, each with its unit and denominator. `rows_not_imported`
    are the per-file counts of source rows the importer could not read or skipped (headers it
    could not parse, service or empty records); they are not filtered by account or time."""
    n = len(events)
    times = Counter(e.timestamp.status for e in events)
    replies = Counter(e.reply.status for e in events if e.reply is not None)
    n_replies = sum(replies.values())

    def share(name: str, count: int, of: int = n, of_name: str = "events") -> CoverageCount:
        return CoverageCount(
            name=name, count=count, unit="messages", denominator=of, denominator_name=of_name
        )

    return (
        CoverageCount(name="events", count=n, unit="messages"),
        CoverageCount(
            name="accounts", count=len({e.account.account_ref for e in events}), unit="accounts"
        ),
        share("timestamp_explicit", times["explicit"]),
        share("timestamp_assumed", times["assumed"]),
        share("timestamp_unknown", times["unknown"]),
        share("text_eligible", sum(e.text.eligible for e in events)),
        share("text_excluded", sum(not e.text.eligible for e in events)),
        share("native_message_id_present", sum(e.native_message_id is not None for e in events)),
        share("replies_recorded", n_replies),
        share("reply_resolved", replies["resolved"], n_replies, "replies_recorded"),
        share("reply_ambiguous", replies["ambiguous"], n_replies, "replies_recorded"),
        share("reply_target_missing", replies["target_missing"], n_replies, "replies_recorded"),
        CoverageCount(name="source_rows_not_imported", count=sum(rows_not_imported), unit="rows"),
    )
