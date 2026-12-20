"""The pinned case snapshot a draft's citations must resolve in (agent-visible metadata only).

`snapshot_from_api` reads it from a running Ryuzaki API (the case manifest and the evidence
events), so a citation is checked against exactly what the product serves: the same exhibit
bytes, reader revision and locators, and the same check order as `POST .../artifacts/resolve`.
Per artifact it keeps the metadata fields an agent can observe there (account label, native
id, UTC time; for a record also its native time as written and source line, read from the
artifact table `/artifacts`); never message text or a record cell.
"""

from __future__ import annotations

from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field
from ryuzaki_core.schemas.artifacts import ArtifactRef, RecordLocator

ResolveOutcome = Literal[
    "ok",
    "ref_other_case",
    "source_deleted",
    "revision_incompatible",
    "source_unavailable",
    "locator_unsupported",
    "locator_out_of_range",
]


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SnapshotExhibit(_Model):
    file_id: str
    file_sha256: str
    parse_revision: str
    state: str
    locator_kinds: tuple[str, ...]


class SnapshotArtifact(_Model):
    file_id: str
    locator_key: str
    fields: dict[str, str] = Field(default_factory=dict)


class SnapshotIndex(_Model):
    case_id: str
    snapshot_id: str
    exhibits: tuple[SnapshotExhibit, ...]
    artifacts: tuple[SnapshotArtifact, ...]

    def artifact_key(self, file_id: str, locator_key: str) -> str:
        return f"{file_id}/{locator_key}"

    def fields_of(self, key: str) -> dict[str, str]:
        for a in self.artifacts:
            if self.artifact_key(a.file_id, a.locator_key) == key:
                return a.fields
        return {}

    def resolve(self, ref: ArtifactRef) -> ResolveOutcome:
        """The API's check order (case, exhibit present, revision, readable, locator kind,
        locator in range). A derivative ref never resolves: no derivative store exists yet."""
        if ref.case_id != self.case_id:
            return "ref_other_case"
        ex = next((x for x in self.exhibits if x.file_id == ref.file_id), None)
        if ex is None:
            return "source_deleted"
        if (ref.file_sha256, ref.parse_revision) != (ex.file_sha256, ex.parse_revision):
            return "revision_incompatible"
        if ex.state not in ("readable", "unsupported"):
            return "source_unavailable"
        if ref.locator.kind not in ex.locator_kinds:
            return "locator_unsupported"
        if ref.derivative is not None:
            return "locator_out_of_range"
        if ref.locator.kind == "whole":
            return "ok"
        if ref.locator.kind == "image" and ref.locator_key() == "i":
            # a region is checked against the pixel grid by the API; the index keeps none
            return "ok" if getattr(ref.locator, "region", None) is None else "locator_out_of_range"
        found = next(
            (
                a
                for a in self.artifacts
                if a.file_id == ref.file_id and a.locator_key == ref.locator_key()
            ),
            None,
        )
        if found is None or not _record_facts_match(ref, found):
            return "locator_out_of_range"
        return "ok"


def _record_facts_match(ref: ArtifactRef, found: SnapshotArtifact) -> bool:
    """The source facts a record locator states must match the record (the API's rule)."""
    loc = ref.locator
    if not isinstance(loc, RecordLocator):
        return True
    given = {
        "source_line": loc.source_line,
        "native_id": loc.native_record_id,
        "native_time": loc.native_time,
    }
    return all(v is None or str(v) == found.fields.get(f) for f, v in given.items())


class ApiClient(Protocol):
    """The subset of an HTTP client (FastAPI TestClient, httpx.Client) this module uses."""

    def get(self, url: str, *, params: dict[str, Any] | None = ...) -> Any: ...


def _json(resp: Any) -> Any:
    if resp.status_code != 200:
        raise RuntimeError(f"snapshot read failed with HTTP {resp.status_code}")
    return resp.json()


def _record_artifacts(client: ApiClient, case_id: str) -> list[SnapshotArtifact]:
    """Record rows of the artifact table (RP03): native id, the time cell as written, its
    source line, and the UTC time the table places (never a cell value)."""
    out: list[SnapshotArtifact] = []
    cursor: str | None = None
    while True:
        params: dict[str, Any] = {"limit": 200, "kind": "record"}
        if cursor:
            params["cursor"] = cursor
        page = _json(client.get(f"/v1/cases/{case_id}/artifacts", params=params))
        for row in page["rows"]:
            loc = row["ref"]["locator"]
            fields = {"source_line": str(loc["source_line"]), "native_time": row["native_time"]}
            if row.get("native_id") is not None:
                fields["native_id"] = row["native_id"]
            if (row.get("timestamp") or {}).get("utc") is not None:
                fields["time_utc"] = row["timestamp"]["utc"]
            out.append(
                SnapshotArtifact(
                    file_id=row["ref"]["file_id"],
                    locator_key=f"r{loc['record_index']}",
                    fields=fields,
                )
            )
        cursor = page["next_cursor"]
        if cursor is None:
            return out


def snapshot_from_api(client: ApiClient, case_id: str) -> SnapshotIndex:
    manifest = _json(client.get(f"/v1/cases/{case_id}/manifest"))
    exhibits = tuple(
        SnapshotExhibit(
            file_id=x["source"]["file_id"],
            file_sha256=x["source"]["file_sha256"],
            parse_revision=x["source"]["parse_revision"],
            state=x["state"],
            locator_kinds=tuple(x["capabilities"]["locator_kinds"]),
        )
        for x in manifest["exhibits"]
    )
    artifacts: list[SnapshotArtifact] = []
    cursor: str | None = None
    while True:
        params: dict[str, Any] = {"limit": 200} | ({"cursor": cursor} if cursor else {})
        page = _json(client.get(f"/v1/cases/{case_id}/evidence/events", params=params))
        for ev in page["events"]:
            fields = {"account": ev["account_label"]}
            if ev.get("native_message_id") is not None:
                fields["native_id"] = ev["native_message_id"]
            if ev["timestamp"].get("utc") is not None:
                fields["time_utc"] = ev["timestamp"]["utc"]
            artifacts.append(
                SnapshotArtifact(
                    file_id=ev["ref"]["file_id"],
                    locator_key=f"m{ev['ref']['row_index']}",
                    fields=fields,
                )
            )
        cursor = page["next_cursor"]
        if cursor is None:
            break
    if any("record" in x.locator_kinds for x in exhibits):
        artifacts += _record_artifacts(client, case_id)
    for x in exhibits:
        if "image" in x.locator_kinds and x.state == "readable":
            artifacts.append(SnapshotArtifact(file_id=x.file_id, locator_key="i"))
        if "whole" in x.locator_kinds:
            artifacts.append(SnapshotArtifact(file_id=x.file_id, locator_key="w"))
    return SnapshotIndex(
        case_id=case_id,
        snapshot_id=manifest["snapshot"]["snapshot_id"],
        exhibits=exhibits,
        artifacts=tuple(artifacts),
    )
