"""Case-local entity mentions (roadmap optional 11, first slice).

The deterministic extractor (`ryuzaki_core.entities`) finds email addresses and handles in
each message's parsed text, inside the case and offline. The examiner reviews them one at a
time: confirm, retype, adjust the span, dismiss, link to an entity, unlink, undo; or marks a
new span (a name, say). Shared strings and similar spellings never link anything: a link is an
examiner assertion (`refers_to`), with its operation in the audit trail.

- `POST /v1/cases/{id}/entities/mentions {ref, view_sha256}`: one message's mentions.
- `POST /entities/mentions/review`: one operation (409 `mention_conflict` when stale).
- `GET /entities`: the whole case (types, entities with every supporting mention, string
  groups that need attention, every mention).
- `POST /entities` makes an entity (the examiner's label and kind).
- `POST /entities/export`: refs, spans, types, provenance and history; values only for an
  explicit selection with `include_values`, labels only with `include_labels`.
- `GET /artifacts?mention=` filters the artifact table (artifacts_routes.py).

Storage, inside the case directory:
- `derivatives/entities/<file_id>/mentions.json`: per exhibit, the review records (the
  mention as first found or marked, then the operations). Deleting the exhibit deletes the
  directory (cases.delete_file removes `derivatives/*/<file_id>`); deleting or expiring the case
  deletes everything. Extractor results are recomputed, never stored.
- `entities/entities.json`: the examiner's entities (label, kind, time).

No response, record, audit entry or log line holds message text or a mention's value; labels
reach the trail as SHA-256 and length only.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import Response
from ryuzaki_core.entities import (
    EXTRACTOR,
    EXTRACTOR_VERSION,
    MentionState,
    SpanRefused,
    code_point_span,
    extract,
    fold,
    normalized,
    undo_target,
    utf16_span,
)
from ryuzaki_core.schemas.artifacts import ArtifactRef
from ryuzaki_core.schemas.entities import (
    ENTITIES_SCHEMA_VERSION,
    Mention,
    MentionProvenance,
    MentionSpan,
)
from ryuzaki_core.schemas.evidence import MessageRef, digest_id

from .audit import canonical, sha256_hex
from .cases import CaseIdPath, CaseStore, Store, _audit_failed, _get, _write_atomic, cases_router
from .errors import ApiError, error_responses, not_found
from .evidence_events import _load, case_snapshot, snapshot_source
from .routes import Services, Svc
from .transport_entities import (
    ENTITIES_MAX,
    MENTIONS_LIST_MAX,
    EntitiesExportRequest,
    EntitiesOverview,
    EntityCreate,
    EntityLinkOut,
    EntityOut,
    MentionGroup,
    MentionOp,
    MentionOut,
    MentionReviewRequest,
    MessageMentions,
    MessageMentionsRequest,
    SpanIn,
    TypeCount,
)

_TYPES = ("email", "handle", "name", "other")


@dataclass(frozen=True)
class _Msg:
    ref: MessageRef
    text: str
    view_sha256: str


@dataclass(frozen=True)
class _Item:
    """One mention, its operations and what is known about it now."""

    mention: Mention
    ops: list[dict[str, Any]]
    state: MentionState
    resolved: bool
    key: str | None
    """The normalized string (in memory only, never returned), when resolved."""


# -- storage ------------------------------------------------------------------------------------


def _records_path(store: CaseStore, case_id: str, file_id: str) -> Path:
    return store._case_dir(case_id) / "derivatives" / "entities" / file_id / "mentions.json"


def _entities_path(store: CaseStore, case_id: str) -> Path:
    return store._case_dir(case_id) / "entities" / "entities.json"


def _read(path: Path) -> dict[str, Any]:
    try:
        out: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    return out


def _write(path: Path, obj: dict[str, Any]) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _write_atomic(path, canonical(obj).encode())


def _save_then_audit(
    store: CaseStore, case_id: str, path: Path, obj: dict[str, Any], event: str, **fields: Any
) -> None:
    """Write the records, then the audit entry; if the trail can't be written, the earlier
    records are put back and the answer is 500."""
    before = path.read_bytes() if path.exists() else None
    _write(path, obj)
    try:
        store.record(case_id, event, **fields)
    except OSError:
        if before is None:
            path.unlink(missing_ok=True)
        else:
            _write_atomic(path, before)
        raise _audit_failed() from None


# -- messages -----------------------------------------------------------------------------------


def _file_messages(
    svc: Services, store: CaseStore, case: dict[str, Any], f: dict[str, Any]
) -> dict[int, _Msg]:
    loaded = _load(svc, store, case["case_id"], f)
    if loaded.problem is not None or loaded.parsed is None:
        return {}
    refs = {e.ref.row_index: e.ref for e in loaded.events}
    return {
        m.index: _Msg(refs[m.index], m.text, sha256_hex(m.text))
        for m in loaded.parsed.messages
        if m.index in refs
    }


def _case_messages(
    svc: Services, store: CaseStore, case: dict[str, Any]
) -> dict[str, dict[int, _Msg]]:
    return {f["file_id"]: _file_messages(svc, store, case, f) for f in case["files"]}


def _one_message(svc: Services, store: CaseStore, case: dict[str, Any], ref: MessageRef) -> _Msg:
    """The message a ref names, in this case and this exact revision (RP01's order of checks)."""
    if ref.case_id != case["case_id"]:
        raise ApiError(422, "ref_other_case", "The reference belongs to another case.")
    f = next((x for x in case["files"] if x["file_id"] == ref.file_id), None)
    if f is None:
        raise ApiError(409, "source_deleted", "The referenced exhibit is no longer in the case.")
    src = snapshot_source(f)
    if (ref.file_sha256, ref.parse_revision) != (src.file_sha256, src.parse_revision):
        raise ApiError(
            409,
            "revision_incompatible",
            "The reference names another revision of this exhibit (its bytes or parse differ).",
        )
    msg = _file_messages(svc, store, case, f).get(ref.row_index)
    if msg is None:
        raise ApiError(404, "ref_not_found", "No message has that reference.")
    return msg


# -- mentions -----------------------------------------------------------------------------------


def _span(text: str, view: str, start: int, end: int) -> MentionSpan:
    u0, u1 = utf16_span(text, start, end)
    return MentionSpan(view_sha256=view, start=start, end=end, start_utf16=u0, end_utf16=u1)


def _namespace(type_: str, ref: MessageRef) -> str:
    return "email" if type_ == "email" else f"exhibit:{ref.file_id}"


def _extracted(msg: _Msg) -> list[Mention]:
    out = []
    for f in extract(msg.text):
        span = _span(msg.text, msg.view_sha256, f.start, f.end)
        prov = MentionProvenance(
            source="extractor", extractor=EXTRACTOR, extractor_version=EXTRACTOR_VERSION
        )
        mid = digest_id(
            {
                "ref": msg.ref.model_dump(mode="json"),
                "span": span.model_dump(mode="json"),
                "type": f.type,
                "provenance": prov.model_dump(mode="json"),
            }
        )
        out.append(
            Mention(
                mention_id=mid,
                ref=msg.ref,
                span=span,
                type=f.type,
                provenance=prov,
                in_quote=f.in_quote,
                namespace=_namespace(f.type, msg.ref),
            )
        )
    return out


def _item(mention: Mention, ops: list[dict[str, Any]], msg: _Msg | None) -> _Item:
    initial = MentionState("candidate", mention.type, mention.span.model_dump(mode="json"), None)
    state = fold(initial, ops)
    span = MentionSpan.model_validate(state.span)
    resolved = msg is not None and msg.ref == mention.ref and span.view_sha256 == msg.view_sha256
    key = normalized(state.type, msg.text[span.start : span.end]) if resolved and msg else None
    return _Item(mention, ops, state, resolved, key)


def _items(
    store: CaseStore, case: dict[str, Any], messages: dict[str, dict[int, _Msg]]
) -> list[_Item]:
    """Every mention of the case: what the extractor finds now, plus every reviewed or marked
    mention (a reviewed one the extractor no longer finds keeps its first record)."""
    out: list[_Item] = []
    for file_id, msgs in sorted(messages.items()):
        recs = _read(_records_path(store, case["case_id"], file_id))
        seen: set[str] = set()
        for msg in msgs.values():
            for m in _extracted(msg):
                seen.add(m.mention_id)
                out.append(_item(m, recs.get(m.mention_id, {}).get("ops", []), msg))
        for mid, rec in recs.items():
            if mid in seen:
                continue
            m = Mention.model_validate(rec["mention"])
            out.append(_item(m, rec["ops"], msgs.get(m.ref.row_index)))
    out.sort(
        key=lambda i: (
            int(i.mention.ref.file_id[1:]),
            i.mention.ref.row_index,
            i.mention.span.start,
        )
    )
    return out


def _group_id(case_id: str, key: str) -> str:
    return digest_id({"case_id": case_id, "mention_string": key})


def _groups(case_id: str, items: list[_Item]) -> dict[str, MentionGroup]:
    by: dict[str, list[_Item]] = {}
    for it in items:
        if it.key is not None and it.state.status != "dismissed":
            by.setdefault(_group_id(case_id, it.key), []).append(it)
    return {
        gid: MentionGroup(
            group_id=gid,
            n_mentions=len(xs),
            n_namespaces=len({x.mention.namespace for x in xs}),
            entity_ids=sorted({x.state.entity_id for x in xs if x.state.entity_id}),
            n_unlinked=sum(1 for x in xs if not x.state.entity_id),
        )
        for gid, xs in by.items()
    }


def _out(case_id: str, it: _Item, groups: dict[str, MentionGroup]) -> MentionOut:
    gid = _group_id(case_id, it.key) if it.key is not None else None
    return MentionOut(
        mention=it.mention,
        artifact_id=ArtifactRef.from_message_ref(it.mention.ref).artifact_id(),
        status=it.state.status,
        type=it.state.type,
        span=MentionSpan.model_validate(it.state.span),
        span_status="resolved" if it.resolved else "unresolved",
        entity_id=it.state.entity_id,
        rev=len(it.ops),
        history=[MentionOp.model_validate(o) for o in it.ops],
        group=groups.get(gid) if gid else None,
    )


def mention_rows(svc: Services, store: CaseStore, case: dict[str, Any], mention: str) -> set[str]:
    """The artifact ids of the message rows a mention filter admits: a type (`email`), an
    entity (`e.<id>`) or a string group (`g.<id>`). Dismissed mentions never count."""
    items = [
        i
        for i in _items(store, case, _case_messages(svc, store, case))
        if i.state.status != "dismissed"
    ]
    if mention.startswith("e."):
        keep = [i for i in items if i.state.entity_id == mention[2:]]
    elif mention.startswith("g."):
        keep = [
            i
            for i in items
            if i.key is not None and _group_id(case["case_id"], i.key) == mention[2:]
        ]
    else:
        keep = [i for i in items if i.state.type == mention]
    return {ArtifactRef.from_message_ref(i.mention.ref).artifact_id() for i in keep}


# -- routes -------------------------------------------------------------------------------------


@cases_router.post(
    "/{case_id}/entities/mentions",
    response_model=MessageMentions,
    responses=error_responses(400, 404, 409, 422),
    summary="One message's mentions and their review (spans and ids only, never values)",
)
def message_mentions(
    case_id: CaseIdPath, body: MessageMentionsRequest, response: Response, svc: Svc, store: Store
) -> MessageMentions:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    msg = _one_message(svc, store, case, body.ref)
    if body.view_sha256 != msg.view_sha256:
        raise ApiError(409, "view_changed", "The message view changed: open the message again.")
    messages = _case_messages(svc, store, case)
    items = _items(store, case, messages)
    groups = _groups(case_id, items)
    return MessageMentions(
        ref=msg.ref,
        view_sha256=msg.view_sha256,
        mentions=[_out(case_id, i, groups) for i in items if i.mention.ref == msg.ref],
    )


def _entities(store: CaseStore, case_id: str) -> dict[str, Any]:
    return _read(_entities_path(store, case_id))


def _span_in(msg: _Msg, span: SpanIn) -> MentionSpan:
    if span.view_sha256 != msg.view_sha256:
        raise ApiError(409, "view_changed", "The message view changed: open the message again.")
    try:
        a, b = code_point_span(msg.text, span.start_utf16, span.end_utf16)
    except SpanRefused as e:
        words = {
            "span_out_of_range": "The span is outside the message or inside a character.",
            "span_splits_character": "The span splits a character from its accent or mark.",
            "span_empty": "The span holds only spaces.",
        }
        raise ApiError(422, e.code, words[e.code]) from None
    return _span(msg.text, msg.view_sha256, a, b)


def _conflict() -> ApiError:
    return ApiError(
        409,
        "mention_conflict",
        "This mention was changed in another tab or window since you read it: read it again.",
    )


@cases_router.post(
    "/{case_id}/entities/mentions/review",
    response_model=MentionOut,
    responses=error_responses(400, 404, 409, 422, 500),
    summary="Confirm, retype, adjust, dismiss, link, unlink or undo a mention, or mark a new one",
)
def review_mention(
    case_id: CaseIdPath, body: MentionReviewRequest, svc: Svc, store: Store
) -> MentionOut:
    case = _get(store, case_id)
    msg = _one_message(svc, store, case, body.ref)
    span = _span_in(msg, body.span) if body.span is not None else None
    op: dict[str, Any] = {
        "op_id": uuid.uuid4().hex,
        "action": body.action,
        "at": store.now().isoformat(),
    }
    with store._lock:
        if store.get(case_id) is None:
            raise not_found()
        if body.entity_id is not None and body.entity_id not in _entities(store, case_id):
            raise ApiError(404, "entity_not_found", "No entity has that id in this case.")
        path = _records_path(store, case_id, body.ref.file_id)
        recs = _read(path)
        if body.action == "add":
            assert span is not None
            mid, rec = _marked(msg, span, body, recs)
            op |= {"type": body.type, "span": span.model_dump(mode="json")}
        else:
            mid, rec = _reviewed(msg, body, recs)
            op |= _op_fields(body, span, rec)
        rec["ops"] = [*rec["ops"], op]
        recs[mid] = rec
        fields = {
            "file_id": msg.ref.file_id,
            "artifact_id": ArtifactRef.from_message_ref(msg.ref).artifact_id(),
            "mention_id": mid,
            "op_id": op["op_id"],
            "action": body.action,
        }
        if "entity_id" in op:
            fields["entity_id"] = op["entity_id"]
        _save_then_audit(store, case_id, path, recs, "entity_mention_reviewed", **fields)
    items = _items(store, case, _case_messages(svc, store, case))
    it = next(i for i in items if i.mention.mention_id == mid)
    return _out(case_id, it, _groups(case_id, items))


def _marked(
    msg: _Msg, span: MentionSpan, body: MentionReviewRequest, recs: dict[str, Any]
) -> tuple[str, dict[str, Any]]:
    """A new examiner mention's id and record (409 when that span and type are marked)."""
    assert body.type is not None
    prov = MentionProvenance(source="examiner")
    mid = digest_id(
        {
            "ref": msg.ref.model_dump(mode="json"),
            "span": span.model_dump(mode="json"),
            "type": body.type,
            "provenance": prov.model_dump(mode="json"),
        }
    )
    if mid in recs:
        raise ApiError(409, "mention_exists", "That span is already marked.")
    mention = Mention(
        mention_id=mid,
        ref=msg.ref,
        span=span,
        type=body.type,
        provenance=prov,
        in_quote=False,
        namespace=f"exhibit:{msg.ref.file_id}",
    )
    return mid, {"mention": mention.model_dump(mode="json"), "ops": []}


def _reviewed(
    msg: _Msg, body: MentionReviewRequest, recs: dict[str, Any]
) -> tuple[str, dict[str, Any]]:
    """An existing mention's id and record: stored, or as the extractor finds it now."""
    mid = body.mention_id or ""
    rec = recs.get(mid)
    if rec is None:
        found = next((m for m in _extracted(msg) if m.mention_id == mid), None)
        if found is not None:
            rec = {"mention": found.model_dump(mode="json"), "ops": []}
    if rec is None or Mention.model_validate(rec["mention"]).ref != msg.ref:
        raise ApiError(404, "mention_not_found", "No mention has that id here.")
    if len(rec["ops"]) != body.expected_rev:
        raise _conflict()
    return mid, rec


def _op_fields(
    body: MentionReviewRequest, span: MentionSpan | None, rec: dict[str, Any]
) -> dict[str, Any]:
    """What one operation records besides its id, action and time."""
    if body.action == "retype":
        return {"type": body.type}
    if body.action == "adjust":
        assert span is not None
        return {"span": span.model_dump(mode="json")}
    if body.action == "link":
        return {"entity_id": body.entity_id}
    if body.action == "unlink":
        mention = Mention.model_validate(rec["mention"])
        initial = MentionState("candidate", mention.type, mention.span.model_dump(), None)
        linked = fold(initial, rec["ops"]).entity_id
        if linked is None:
            raise ApiError(409, "not_linked", "The mention is not linked.")
        return {"entity_id": linked}
    if body.action == "undo":
        target = undo_target(rec["ops"])
        if target is None:
            raise ApiError(409, "nothing_to_undo", "Nothing to undo on this mention.")
        return {"undoes": target["op_id"]}
    return {}


@cases_router.post(
    "/{case_id}/entities",
    response_model=EntityOut,
    status_code=201,
    responses=error_responses(400, 404, 422, 500),
    summary="Make an entity: the examiner's label and kind (links are made per mention)",
)
def create_entity(case_id: CaseIdPath, body: EntityCreate, store: Store) -> EntityOut:
    label = " ".join(body.label.split())
    if not label or any(
        ord(c) < 32 or 0x202A <= ord(c) <= 0x202E or 0x2066 <= ord(c) <= 0x2069 for c in label
    ):
        raise ApiError(422, "invalid_label", "The label is empty or holds control characters.")
    entity_id = uuid.uuid4().hex
    with store._lock:
        if store.get(case_id) is None:
            raise not_found()
        path = _entities_path(store, case_id)
        ents = _read(path)
        if len(ents) >= ENTITIES_MAX:
            raise ApiError(
                422, "too_many_entities", f"A case holds at most {ENTITIES_MAX} entities."
            )
        now = store.now().isoformat()
        ents[entity_id] = {"label": label, "kind": body.kind, "created_at": now}
        _save_then_audit(
            store,
            case_id,
            path,
            ents,
            "entity_saved",
            entity_id=entity_id,
            entity_kind=body.kind,
            label_sha256=sha256_hex(label),
            label_length=len(label),
        )
    return EntityOut(
        entity_id=entity_id,
        label=label,
        kind=body.kind,
        created_at=now,
        links=[],
    )


def _entity_outs(store: CaseStore, case_id: str, items: list[_Item]) -> list[EntityOut]:
    out = []
    for eid, e in sorted(_entities(store, case_id).items(), key=lambda kv: kv[1]["created_at"]):
        links = []
        for it in items:
            if it.state.entity_id != eid:
                continue
            link_op = next(
                o for o in reversed(it.ops) if o["action"] == "link" and o["entity_id"] == eid
            )
            links.append(
                EntityLinkOut(
                    mention_id=it.mention.mention_id,
                    ref=it.mention.ref,
                    artifact_id=ArtifactRef.from_message_ref(it.mention.ref).artifact_id(),
                    type=it.state.type,
                    assertion="refers_to",
                    op_id=link_op["op_id"],
                    span_status="resolved" if it.resolved else "unresolved",
                )
            )
        out.append(
            EntityOut(
                entity_id=eid,
                label=e["label"],
                kind=e["kind"],
                created_at=e["created_at"],
                links=links,
            )
        )
    return out


@cases_router.get(
    "/{case_id}/entities",
    response_model=EntitiesOverview,
    responses=error_responses(400, 404),
    summary="The case's mentions, entities and string groups (ids and spans, never values)",
)
def entities_overview(
    case_id: CaseIdPath, response: Response, svc: Svc, store: Store
) -> EntitiesOverview:
    response.headers["Cache-Control"] = "no-store"
    case = _get(store, case_id)
    items = _items(store, case, _case_messages(svc, store, case))
    groups = _groups(case_id, items)
    live = [i for i in items if i.state.status != "dismissed"]
    types = [
        TypeCount(
            type=t,
            n_mentions=sum(1 for i in live if i.state.type == t),
            n_messages=len({i.mention.ref for i in live if i.state.type == t}),
        )
        for t in _TYPES
    ]
    attention = [
        g
        for g in groups.values()
        if g.n_namespaces > 1 or len(g.entity_ids) > 1 or (g.entity_ids and g.n_unlinked)
    ]
    attention.sort(key=lambda g: (-g.n_mentions, g.group_id))
    return EntitiesOverview(
        snapshot_id=case_snapshot(case).snapshot_id,
        extractor=EXTRACTOR,
        extractor_version=EXTRACTOR_VERSION,
        types=types,
        entities=_entity_outs(store, case_id, items),
        groups=attention,
        mentions=[_out(case_id, i, groups) for i in items[:MENTIONS_LIST_MAX]],
        truncated=len(items) > MENTIONS_LIST_MAX,
    )


@cases_router.post(
    "/{case_id}/entities/export",
    responses=error_responses(400, 404, 422, 500),
    summary="Export mentions with refs and method provenance; values only when selected",
)
def export_entities(
    case_id: CaseIdPath, body: EntitiesExportRequest, svc: Svc, store: Store
) -> dict[str, Any]:
    case = _get(store, case_id)
    messages = _case_messages(svc, store, case)
    items = _items(store, case, messages)
    groups = _groups(case_id, items)
    known = {i.mention.mention_id for i in items}
    picked = set(body.mention_ids)
    if not picked <= known:
        raise ApiError(404, "mention_not_found", "A selected mention is not in this case.")
    chosen = [i for i in items if not picked or i.mention.mention_id in picked]
    rows = []
    for it in chosen:
        row = _out(case_id, it, groups).model_dump(mode="json", exclude={"group"})
        if body.include_values:
            msg = messages.get(it.mention.ref.file_id, {}).get(it.mention.ref.row_index)
            span = MentionSpan.model_validate(it.state.span)
            row["value"] = msg.text[span.start : span.end] if it.resolved and msg else None
        rows.append(row)
    ents = _entity_outs(store, case_id, items)
    entities = [
        e.model_dump(mode="json", exclude=None if body.include_labels else {"label"}) for e in ents
    ]
    includes = [
        name
        for name, on in (
            ("mention_values", body.include_values),
            ("entity_labels", body.include_labels),
        )
        if on
    ]
    doc = {
        "schema_version": ENTITIES_SCHEMA_VERSION,
        "case_id": case_id,
        "snapshot_id": case_snapshot(case).snapshot_id,
        "method": {
            "extractor": EXTRACTOR,
            "extractor_version": EXTRACTOR_VERSION,
            "selection_scope": "message",
            "links": "examiner assertions only (refers_to); no link is computed",
        },
        "includes": includes,
        "mentions": rows,
        "entities": entities,
    }
    try:
        store.record(
            case_id,
            "case_exported",
            export_sha256=sha256_hex(canonical(doc)),
            n_items=len(rows),
            package_includes=includes,
            contains_message_text=body.include_values,
            export_kind="entities",
        )
    except OSError:
        raise _audit_failed() from None
    return doc
