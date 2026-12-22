"""Cross-case correlation (lane XCASE; competitor gap: Autopsy Central Repository).

Cross-case access is an explicit permission boundary:
- `GET /v1/cases/{case_id}/correlation-pool`: the case's pool and the other cases in it.
- `PUT /v1/cases/{case_id}/correlation-pool {pool}`: the case opts in to a named pool (one per
  case; joining another pool leaves the first). Audited `correlation_pool_joined`.
- `DELETE /v1/cases/{case_id}/correlation-pool`: the case leaves. Audited
  `correlation_pool_left`.
- `POST /v1/cases/{case_id}/correlations {ref}`: the identifiers of one artifact of this case,
  each with the artifacts of the OTHER members of its pool whose same field holds the identical
  value (`ryuzaki_core.schemas.correlation`). A case outside a pool gets 409
  `correlation_pool_not_joined` and nothing is read; a case outside the querying case's pool
  is never opened. Every query is audited in the querying case (`correlation_queried`) and in
  every member case searched (`correlation_searched`, naming the querying case), paired by
  one `query_id`. If the trail can't be written the results are not returned.

Membership lives in `<case_id>/correlation_pool.json` (deleted with the case, so an expired or
deleted case leaves its pool). Member cases are read as routes read them (`CaseStore.get`): a
member under an ER07 review session exposes only its released exhibits.

Identifiers come from fields readers already parse: the exhibit's intake SHA-256, the sender's
native account id (namespaced by importer, the native-account-keys rule), email sender and
recipient addresses (case-folded), and (xcase-v2, parser `ident-v1`, `identifiers.py`) phone
numbers and device ids from SMS-backup addresses, Telegram shared contact cards and the declared
identifier columns of record exhibits. The same display name with different native ids, or with
no native id, is reported as a collision and never as a match; so are the same digits under a
different normalization context (an E.164 number against a national or country-less one) and
one device id in another written form. Only identifiers and refs are
returned and nothing is logged beyond ids: never message text, file names or display names.
"""

from __future__ import annotations

import json
import re
import threading
from collections import OrderedDict, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from fastapi import Response
from ryuzaki_core.identifiers import parse_phone, phone_collision_keys
from ryuzaki_core.schemas.artifacts import ArtifactRef, MessageLocator, RecordLocator, WholeLocator
from ryuzaki_core.schemas.correlation import (
    CORRELATION_REFS_MAX,
    CorrelationHit,
    CorrelationIdentifier,
    CorrelationPoolRequest,
    CorrelationPoolState,
    CorrelationRequest,
    CorrelationResponse,
    CorrelationStatus,
    HitReason,
    IdentifierCorrelation,
    IdentifierField,
    IdentifierKind,
    KindStatus,
    KindSupport,
    PoolMemberStatus,
    UncorrelatedField,
)
from ryuzaki_core.schemas.evidence import SnapshotSource, digest_id, exhibit_number
from ryuzaki_core.schemas.identifiers import IdentifierSource, ParsedIdentifier

from .audit import sha256_hex
from .case_manifest import resolve_ref
from .cases import (
    CaseIdPath,
    CaseStore,
    Store,
    _audit_failed,
    _get,
    _write_atomic,
    artifact_entries,
    cases_router,
)
from .errors import ApiError, error_responses
from .evidence_events import _load, case_snapshot, snapshot_source
from .identifiers import ExhibitIdentifiers, exhibit_identifiers, ref_identifiers
from .number_links import confirmed_links
from .routes import Services, Svc

_POOL_FILE = "correlation_pool.json"
LIMITS = (
    "A match is the identical value in the same kind of field: the same file bytes, the same "
    "platform account id, or the same email address. It does not show that two cases concern "
    "the same person, device or copy history; a shared address or a forwarded file also "
    "matches. Display names are never identifiers: a same-named account is a collision, not a "
    "match. A phone number matches only as the same E.164 number; a number written without a "
    "country is never matched, and the same digits under another country or normalization are a "
    "collision. A device id matches only as the same typed value (IMEI, IMEISV, serial, "
    "advertising id); another written form of one IMEI, or a serial differing in letter case, "
    "is a collision. Device ids and record phone numbers are read only from columns the "
    "examiner declared; a carrier CDR export's numbers are read under its profile. A number an "
    "examiner-confirmed number-to-alias link attaches to an alias is compared like any other "
    "number and names the link; it is an examiner assertion, not an observed value, and a "
    "proposed, rejected or revoked link is never used. Only cases that joined this pool are "
    "searched."
)


# -- pool membership --------------------------------------------------------------------------


def read_pool(store: CaseStore, case_id: str) -> dict[str, Any] | None:
    try:
        raw = (store._case_dir(case_id) / _POOL_FILE).read_bytes()
    except FileNotFoundError:
        return None
    entry: dict[str, Any] = json.loads(raw)
    return entry


def _members(store: CaseStore, pool: str, exclude: str) -> list[str]:
    """The other live cases whose membership names exactly this pool, by case id."""
    out = []
    for cid in sorted(store._ids()):
        if cid == exclude:
            continue
        entry = read_pool(store, cid)
        if entry is not None and entry["pool"] == pool and store.get(cid) is not None:
            out.append(cid)
    return out


def _state(store: CaseStore, case_id: str) -> CorrelationPoolState:
    entry = read_pool(store, case_id)
    if entry is None:
        return CorrelationPoolState(case_id=case_id)
    return CorrelationPoolState(
        case_id=case_id,
        pool=entry["pool"],
        joined_at=entry["joined_at"],
        member_case_ids=tuple(_members(store, entry["pool"], case_id)),
    )


def _pool_sha(pool: str) -> str:
    return sha256_hex(pool)


# -- identifiers of one exhibit ---------------------------------------------------------------

_ID_SUFFIX = re.compile(r"(?P<name>.*) \(id …?(?P<tail>[^()\s]+)\)")
"""The suffix the importers add to tell same-named native accounts apart (`account_labels`)."""


def _display_name(speaker: str, native_id: str | None) -> str:
    """The display name as written: the importer's `Name (id …1234)` label without its suffix."""
    m = _ID_SUFFIX.fullmatch(speaker)
    if native_id is not None and m is not None and native_id.endswith(m["tail"]):
        return m["name"]
    return speaker


@dataclass(frozen=True)
class _Row:
    """One message's identifiers. `name` is the case-folded display name (None for email)."""

    native: tuple[str, str] | None
    speaker: str
    name: str | None
    sender_address: str | None
    recipients: tuple[str, ...]


@dataclass(frozen=True)
class _ExhibitIds:
    source: SnapshotSource
    readable: bool
    rows: tuple[_Row, ...] = ()


_CACHE_MAX = 256
_cache: OrderedDict[tuple[str, ...], _ExhibitIds] = OrderedDict()
_cache_lock = threading.Lock()


def _message_ids(svc: Services, store: CaseStore, case_id: str, f: dict[str, Any]) -> _ExhibitIds:
    """A message exhibit's per-row identifiers, kept by exact revision (bytes, reader)."""
    src = snapshot_source(f)
    key = (case_id, src.file_id, src.file_sha256, src.parse_revision)
    with _cache_lock:
        hit = _cache.get(key)
        if hit is not None:
            _cache.move_to_end(key)
            return hit
    loaded = _load(svc, store, case_id, f)
    if loaded.problem is not None or loaded.parsed is None:
        return _ExhibitIds(src, False)
    importer = src.importer
    rows = []
    for m in loaded.parsed.messages:
        sid = m.speaker_id
        is_email = importer == "email"
        rows.append(
            _Row(
                native=None if sid is None else (importer, sid),
                speaker=m.speaker,
                name=None if is_email else _display_name(m.speaker, sid).casefold(),
                sender_address=m.speaker.casefold() if is_email and sid is None else None,
                recipients=tuple(sorted({r.address.casefold() for r in m.recipients.recipients}))
                if m.recipients is not None
                else (),
            )
        )
    out = _ExhibitIds(src, True, tuple(rows))
    with _cache_lock:
        _cache[key] = out
        while len(_cache) > _CACHE_MAX:
            _cache.popitem(last=False)
    return out


# -- a member case's index --------------------------------------------------------------------

_Rows = dict[str, list[int]]  # file id -> row indexes


@dataclass
class _Index:
    case_id: str
    sources: dict[str, SnapshotSource]
    sha: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    native: dict[tuple[str, str], _Rows] = field(default_factory=dict)
    address: dict[tuple[str, IdentifierField], _Rows] = field(default_factory=dict)
    names: dict[str, dict[tuple[str, str | None, str | None], list[int]]] = field(
        default_factory=dict
    )
    exact: dict[tuple[str, str, str], list[_IdEntry]] = field(default_factory=dict)
    loose: dict[tuple[str, str, str], list[_IdEntry]] = field(default_factory=dict)
    n_unreadable: int = 0


# -- phone numbers and device ids (xcase-v2) --------------------------------------------------

_SOURCE_FIELD: dict[IdentifierSource, IdentifierField] = {
    "sms_backup_address": "sms_address",
    "telegram_shared_contact": "shared_contact_phone",
    "record_column": "record_column",
}


@dataclass(frozen=True)
class _IdEntry:
    """One parsed phone number or device id where a member case holds it."""

    kind: IdentifierKind
    namespace: str
    value: str
    file_id: str
    field: IdentifierField
    item: int
    link: _LinkInfo | None = None


@dataclass(frozen=True)
class _LinkInfo:
    """A confirmed number-to-alias link (gap 11) that gives an `_IdEntry`."""

    link_id: str
    valid_from: datetime | None
    valid_to: datetime | None


def _typed(p: ParsedIdentifier) -> tuple[IdentifierKind, str, str] | None:
    """The compared (kind, namespace, value) of a parsed value; None when it is not an
    identifier (a short code, a sender name, an invalid value)."""
    if p.phone is not None:
        if p.phone.status == "e164" and p.phone.e164 is not None:
            return "phone_number", "e164", p.phone.e164
        if p.phone.status == "ambiguous" and p.phone.digits is not None:
            return "phone_number", "no_country", p.phone.digits
        return None
    d = p.device
    if d is None or d.value is None:
        return None
    return "device_id", d.kind, d.value


def _loose_keys(kind: str, namespace: str, value: str) -> set[tuple[str, str, str]]:
    """Keys under which another written form of the same value is a collision, never a match."""
    if kind == "phone_number":
        return {("phone", "digits", k) for k in phone_collision_keys(parse_phone(value))}
    if namespace in ("imei", "imeisv"):
        return {("device", "imei_body", value[:14])}
    if namespace == "serial":
        return {("device", "serial", value.casefold())}
    return set()


def _loose_reason(ident: CorrelationIdentifier, e: _IdEntry) -> HitReason:
    if ident.kind == "phone_number":
        both = ident.namespace == e.namespace == "no_country"
        return "same_digits_no_country" if both else "same_digits_different_normalization"
    if ident.namespace == "serial":
        return "same_serial_different_case"
    return "same_imei_body_different_form"


def _add_ids(x: _Index, ex: ExhibitIdentifiers) -> None:
    for p in ex.identifiers:
        t = _typed(p)
        if t is None:
            continue
        e = _IdEntry(t[0], t[1], t[2], ex.source.file_id, _SOURCE_FIELD[p.source], p.item)
        x.exact.setdefault(t, []).append(e)
        for k in _loose_keys(*t):
            x.loose.setdefault(k, []).append(e)


def _id_hits(ident: CorrelationIdentifier, x: _Index) -> list[CorrelationHit]:
    """Matches (the same typed value, never a country-less number) and collisions (the same
    value under another normalization context or written form)."""
    own = (ident.kind, ident.namespace, ident.value)
    matchable = ident.namespace != "no_country"
    groups: dict[tuple[str, IdentifierField, HitReason, str, str, str], list[int]] = {}
    links: dict[str, _LinkInfo] = {}
    seen: set[_IdEntry] = set()

    def lid(e: _IdEntry) -> str:
        if e.link is None:
            return ""
        links[e.link.link_id] = e.link
        return e.link.link_id

    if matchable:
        for e in x.exact.get(own, []):
            seen.add(e)
            gk: tuple[str, IdentifierField, HitReason, str, str, str] = (
                e.file_id,
                e.field,
                "identical_value",
                "",
                "",
                lid(e),
            )
            groups.setdefault(gk, []).append(e.item)
    for k in sorted(_loose_keys(*own)):
        for e in x.loose.get(k, []):
            if e in seen:
                continue
            seen.add(e)
            gk = (e.file_id, e.field, _loose_reason(ident, e), e.namespace, e.value, lid(e))
            groups.setdefault(gk, []).append(e.item)
    out = []
    for (fid, f_, reason, ns, val, link_id), items in sorted(
        groups.items(), key=lambda kv: (exhibit_number(kv[0][0]), kv[0][1:])
    ):
        other = (ns, val) if ns else (None, None)
        out.append(_hit(x, fid, sorted(set(items)), f_, reason, other, links.get(link_id)))
    return out


def _add(d: dict[Any, _Rows], key: Any, file_id: str, row: int) -> None:
    d.setdefault(key, {}).setdefault(file_id, []).append(row)


def _index(svc: Services, store: CaseStore, case: dict[str, Any]) -> tuple[_Index, str]:
    case_id = case["case_id"]
    snapshot = case_snapshot(case)
    x = _Index(case_id, {s.file_id: s for s in snapshot.sources})
    for s in snapshot.sources:
        x.sha[s.file_sha256].append(s.file_id)
    for f in case["files"]:
        ex = exhibit_identifiers(store, case_id, f, message=True)
        _add_ids(x, ex)
        ids = _message_ids(svc, store, case_id, f)
        fid = ids.source.file_id
        if not ids.readable or ex.status == "unavailable":
            x.n_unreadable += 1
        if not ids.readable:
            continue
        for i, r in enumerate(ids.rows):
            if r.native is not None:
                _add(x.native, r.native, fid, i)
            if r.sender_address is not None:
                _add(x.address, (r.sender_address, "sender_address"), fid, i)
            for a in r.recipients:
                _add(x.address, (a, "recipient_address"), fid, i)
            if r.name is not None:
                ns, nid = r.native if r.native is not None else (None, None)
                x.names.setdefault(r.name, {}).setdefault((fid, ns, nid), []).append(i)
    for art in artifact_entries(case):
        ex = exhibit_identifiers(store, case_id, art, message=False)
        x.n_unreadable += ex.status == "unavailable"
        _add_ids(x, ex)
    _add_links(svc, store, case, x)
    return x, snapshot.snapshot_id


def _link_typed(k: dict[str, Any]) -> tuple[IdentifierKind, str, str] | None:
    """A confirmed link's number as a compared phone identifier (short codes and other
    non-numbers are not identifiers)."""
    status, value = k["number"]["status"], k["number"]["compared"]
    if status == "e164":
        return "phone_number", "e164", value
    if status == "ambiguous":
        return "phone_number", "no_country", value
    return None


def _link_info(k: dict[str, Any]) -> _LinkInfo:
    sc = k["scope"]
    return _LinkInfo(
        k["link_id"],
        datetime.fromisoformat(sc["valid_from"]) if sc.get("valid_from") else None,
        datetime.fromisoformat(sc["valid_to"]) if sc.get("valid_to") else None,
    )


def _add_links(svc: Services, store: CaseStore, case: dict[str, Any], x: _Index) -> None:
    """A member case's confirmed number-to-alias links (gap 11): the number, held by the alias's
    messages. Proposals, rejected and revoked links are never read."""
    files = {f["file_id"]: f for f in case["files"]}
    for k in confirmed_links(store, case):
        t = _link_typed(k)
        f = files.get(k["alias"]["file_id"])
        if t is None or f is None:
            continue
        ids = _message_ids(svc, store, case["case_id"], f)
        if not ids.readable:
            continue
        info = _link_info(k)
        for i, r in enumerate(ids.rows):
            if r.speaker != k["alias"]["account"]:
                continue
            e = _IdEntry(t[0], t[1], t[2], f["file_id"], "confirmed_number_link", i, info)
            x.exact.setdefault(t, []).append(e)
            for lk in _loose_keys(*t):
                x.loose.setdefault(lk, []).append(e)


def _whole(x: _Index, file_id: str) -> ArtifactRef:
    s = x.sources[file_id]
    return ArtifactRef(
        case_id=x.case_id,
        file_id=file_id,
        file_sha256=s.file_sha256,
        parse_revision=s.parse_revision,
        locator=WholeLocator(),
    )


def _hit(
    x: _Index,
    file_id: str,
    rows: list[int],
    field_: IdentifierField,
    reason: HitReason,
    other: tuple[str | None, str | None] = (None, None),
    link: _LinkInfo | None = None,
) -> CorrelationHit:
    whole = _whole(x, file_id)
    refs: tuple[ArtifactRef, ...]
    if field_ == "record_column":
        refs = tuple(
            whole.model_copy(update={"locator": RecordLocator(record_index=r)})
            for r in rows[:CORRELATION_REFS_MAX]
        )
    elif field_ in ("sms_address", "shared_contact_phone"):
        refs = ()  # rows of a whole exhibit: the exhibit is the ref and `n_refs` counts them
    else:
        refs = tuple(
            whole.model_copy(update={"locator": MessageLocator(row_index=r)})
            for r in rows[:CORRELATION_REFS_MAX]
        )
    return CorrelationHit(
        case_id=x.case_id,
        relation="match" if reason == "identical_value" else "collision",
        reason=reason,
        field=field_,
        other_namespace=other[0],
        other_value=other[1],
        exhibit=whole,
        refs=refs,
        n_refs=len(rows),
        link_id=None if link is None else link.link_id,
        link_valid_from=None if link is None else link.valid_from,
        link_valid_to=None if link is None else link.valid_to,
    )


def _by_exhibit(d: _Rows) -> list[tuple[str, list[int]]]:
    return sorted(d.items(), key=lambda kv: exhibit_number(kv[0]))


def _collisions(x: _Index, name: str, own: tuple[str, str] | None) -> list[CorrelationHit]:
    """Same-named accounts in `x` that are not `own`: never matches (native-account-keys)."""
    out = []
    accounts = x.names.get(name, {})
    for (fid, ns, nid), rows in sorted(accounts.items(), key=lambda kv: exhibit_number(kv[0][0])):
        if own is not None and (ns, nid) == own:
            continue
        reason: HitReason = (
            "same_display_name_different_native_id"
            if own is not None and nid is not None
            else "same_display_name_no_native_id"
        )
        out.append(_hit(x, fid, rows, "sender_display_name", reason, (ns, nid)))
    return out


_ADDRESS_FIELDS: tuple[IdentifierField, ...] = ("sender_address", "recipient_address")


def _hits(ident: CorrelationIdentifier, name: str | None, x: _Index) -> list[CorrelationHit]:
    if ident.kind in ("phone_number", "device_id"):
        return _id_hits(ident, x)
    if ident.kind == "file_sha256":
        return [
            _hit(x, fid, [], "exhibit_sha256", "identical_value")
            for fid in sorted(x.sha.get(ident.value, []), key=exhibit_number)
        ]
    if ident.kind == "native_account":
        key = (ident.namespace, ident.value)
        out = [
            _hit(x, fid, rows, "sender_native_id", "identical_value")
            for fid, rows in _by_exhibit(x.native.get(key, {}))
        ]
        return out + (_collisions(x, name, key) if name is not None else [])
    out = []
    for f in _ADDRESS_FIELDS:
        rows_by = x.address.get((ident.value, f), {})
        out += [_hit(x, fid, rows, f, "identical_value") for fid, rows in _by_exhibit(rows_by)]
    return out


# -- the queried artifact ---------------------------------------------------------------------


@dataclass
class _Query:
    identifiers: list[tuple[CorrelationIdentifier, str | None]]
    """Each identifier with the sender's display name (native accounts, for collisions)."""
    display_only: str | None = None
    """A sender known by display name only (case-folded): not an identifier."""
    kinds: dict[IdentifierKind, KindStatus] = field(default_factory=dict)


def _query(svc: Services, store: CaseStore, case: dict[str, Any], ref: ArtifactRef) -> _Query:
    q = _Query(
        [
            (
                CorrelationIdentifier(
                    kind="file_sha256",
                    namespace="sha256",
                    value=ref.file_sha256,
                    field="exhibit_sha256",
                ),
                None,
            )
        ]
    )
    q.kinds = {
        "file_sha256": "extracted",
        "native_account": "not_in_artifact",
        "email_address": "not_in_artifact",
        "phone_number": "not_parsed",
        "device_id": "not_parsed",
    }
    _query_ids(q, store, case, ref)
    if ref.locator.kind != "message" or ref.derivative is not None:
        return q
    f = next(x for x in case["files"] if x["file_id"] == ref.file_id)
    ids = _message_ids(svc, store, case["case_id"], f)
    if not ids.readable or ref.locator.row_index >= len(ids.rows):
        return q
    row = ids.rows[ref.locator.row_index]
    if row.native is not None:
        ns, nid = row.native
        q.identifiers.append(
            (
                CorrelationIdentifier(
                    kind="native_account", namespace=ns, value=nid, field="sender_native_id"
                ),
                row.name,
            )
        )
        q.kinds["native_account"] = "extracted"
    elif row.name is not None:
        q.display_only = row.name
    addresses: list[tuple[str, IdentifierField]] = []
    if row.sender_address is not None:
        addresses.append((row.sender_address, "sender_address"))
    addresses += [(a, "recipient_address") for a in row.recipients]
    for value, f_ in addresses:
        q.identifiers.append(
            (
                CorrelationIdentifier(
                    kind="email_address", namespace="email", value=value, field=f_
                ),
                None,
            )
        )
    if addresses:
        q.kinds["email_address"] = "extracted"
    for k in confirmed_links(store, case):
        t = _link_typed(k)
        alias = k["alias"]
        if t is None or alias["file_id"] != ref.file_id or alias["account"] != row.speaker:
            continue
        q.identifiers.append(
            (
                CorrelationIdentifier(
                    kind=t[0],
                    namespace=t[1],
                    value=t[2],
                    field="confirmed_number_link",
                    link_id=k["link_id"],
                ),
                None,
            )
        )
        q.kinds["phone_number"] = "extracted"
    return q


def _query_ids(q: _Query, store: CaseStore, case: dict[str, Any], ref: ArtifactRef) -> None:
    """The queried artifact's phone numbers and device ids (`ident-v1`), and their kind status."""
    ex, found = ref_identifiers(store, case, ref)
    seen: set[tuple[IdentifierKind, str, str, IdentifierField]] = set()
    for p in found:
        t = _typed(p)
        f_ = _SOURCE_FIELD[p.source]
        if t is None or (*t, f_) in seen:
            continue
        seen.add((*t, f_))
        q.identifiers.append(
            (CorrelationIdentifier(kind=t[0], namespace=t[1], value=t[2], field=f_), None)
        )
    has = {s[0] for s in seen}
    kind: IdentifierKind
    for kind in ("phone_number", "device_id"):
        status: KindStatus
        if kind in has:
            status = "extracted"
        elif ex.status == "not_declared":
            status = "not_declared"
        elif ex.status == "not_parsed" or (kind == "device_id" and ex.kind != "record"):
            status = "not_parsed"
        else:
            status = "not_in_artifact"
        q.kinds[kind] = status


# -- routes -----------------------------------------------------------------------------------


@cases_router.get(
    "/{case_id}/correlation-pool",
    response_model=CorrelationPoolState,
    responses=error_responses(400, 404),
    summary="The case's correlation pool and the other cases in it (ids only)",
)
def get_correlation_pool(
    case_id: CaseIdPath, response: Response, store: Store
) -> CorrelationPoolState:
    response.headers["Cache-Control"] = "no-store"
    _get(store, case_id)
    return _state(store, case_id)


@cases_router.put(
    "/{case_id}/correlation-pool",
    response_model=CorrelationPoolState,
    responses=error_responses(400, 404, 500),
    summary="Opt the case in to a named correlation pool (audited)",
)
def join_correlation_pool(
    case_id: CaseIdPath, body: CorrelationPoolRequest, store: Store
) -> CorrelationPoolState:
    _get(store, case_id)
    with store._lock:
        current = read_pool(store, case_id)
        if current is not None and current["pool"] == body.pool:
            return _state(store, case_id)
        try:
            if current is not None:
                store.record(
                    case_id, "correlation_pool_left", pool_sha256=_pool_sha(current["pool"])
                )
            store.record(case_id, "correlation_pool_joined", pool_sha256=_pool_sha(body.pool))
        except OSError:
            raise _audit_failed() from None
        entry = {"pool": body.pool, "joined_at": store.now().isoformat()}
        _write_atomic(store._case_dir(case_id) / _POOL_FILE, json.dumps(entry).encode())
        return _state(store, case_id)


@cases_router.delete(
    "/{case_id}/correlation-pool",
    status_code=204,
    responses=error_responses(400, 404, 500),
    summary="Take the case out of its correlation pool (audited)",
)
def leave_correlation_pool(case_id: CaseIdPath, store: Store) -> Response:
    _get(store, case_id)
    with store._lock:
        current = read_pool(store, case_id)
        if current is not None:
            try:
                store.record(
                    case_id, "correlation_pool_left", pool_sha256=_pool_sha(current["pool"])
                )
            except OSError:
                raise _audit_failed() from None
            (store._case_dir(case_id) / _POOL_FILE).unlink(missing_ok=True)
    return Response(status_code=204)


@cases_router.post(
    "/{case_id}/correlations",
    response_model=CorrelationResponse,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Where this artifact's identifiers recur in the other cases of its pool (audited)",
)
def correlate_artifact(
    case_id: CaseIdPath, body: CorrelationRequest, response: Response, svc: Svc, store: Store
) -> CorrelationResponse:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    entry = read_pool(store, case_id)
    if entry is None:
        raise ApiError(
            409,
            "correlation_pool_not_joined",
            "This case is not in a correlation pool: join one in the case settings first.",
        )
    resolve_ref(svc, store, case, body.ref)
    pool: str = entry["pool"]
    q = _query(svc, store, case, body.ref)
    member_ids = _members(store, pool, case_id)
    members: list[PoolMemberStatus] = []
    found: list[list[CorrelationHit]] = [[] for _ in q.identifiers]
    loose: list[CorrelationHit] = []
    per_case: dict[str, tuple[int, int]] = {}
    for mid in member_ids:
        other = store.get(mid)
        if other is None:
            continue
        x, snapshot_id = _index(svc, store, other)
        members.append(
            PoolMemberStatus(
                case_id=mid,
                snapshot_id=snapshot_id,
                n_exhibits=len(x.sources),
                n_unreadable=x.n_unreadable,
            )
        )
        here: list[CorrelationHit] = []
        for i, (ident, name) in enumerate(q.identifiers):
            hits = _hits(ident, name, x)
            found[i] += hits
            here += hits
        if q.display_only is not None:
            more = _collisions(x, q.display_only, None)
            loose += more
            here += more
        n_match = sum(h.relation == "match" for h in here)
        per_case[mid] = (n_match, len(here) - n_match)
    status: CorrelationStatus = (
        "no_other_members"
        if not members
        else "partial"
        if any(m.n_unreadable for m in members)
        else "searched"
    )
    now = store.now().isoformat()
    query_id = digest_id(
        {"case": case_id, "ref": body.ref.model_dump(mode="json"), "pool": pool, "at": now}
    )
    pool_sha = _pool_sha(pool)
    n_matches = sum(m for m, _ in per_case.values())
    n_collisions = sum(c for _, c in per_case.values())
    try:
        store.record(
            case_id,
            "correlation_queried",
            file_id=body.ref.file_id,
            artifact_id=body.ref.artifact_id(),
            query_id=query_id,
            pool_sha256=pool_sha,
            n_cases=len(members),
            n_matches=n_matches,
            n_collisions=n_collisions,
        )
        for mid, (m, c) in per_case.items():
            store.record(
                mid,
                "correlation_searched",
                query_id=query_id,
                pool_sha256=pool_sha,
                peer_case_id=case_id,
                n_matches=m,
                n_collisions=c,
            )
    except OSError:
        raise _audit_failed() from None
    return CorrelationResponse(
        query_id=query_id,
        case_id=case_id,
        snapshot_id=case_snapshot(case).snapshot_id,
        ref=body.ref,
        pool=pool,
        status=status,
        members=tuple(members),
        identifiers=tuple(
            IdentifierCorrelation(
                identifier=ident,
                hits=tuple(hits),
                n_match_cases=len({h.case_id for h in hits if h.relation == "match"}),
            )
            for (ident, _), hits in zip(q.identifiers, found, strict=True)
        ),
        uncorrelated=() if q.display_only is None else (UncorrelatedField(hits=tuple(loose)),),
        kinds=tuple(KindSupport(kind=k, status=s) for k, s in q.kinds.items()),
        limits=LIMITS,
    )
