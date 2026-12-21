"""Read-only typed tools of one investigation job (agent investigator slice 1, AI-1).

`InvestigationTools` is the only way an investigation agent (the deterministic baseline or a
local model adapter) reads a case. It exposes what the workspace shows, through the same code
the UI's routes run, and nothing else:

- `search(query, exhibits)`: the RP04 indexed search (bounded grammar, spans not snippets).
  The run is not stored as a workspace search run.
- `artifact_lookup(refs)`: the Evidence table's metadata rows for exact refs.
- `timeline(start, end, exhibits)`: the Evidence table's rows in time order inside a range.
- `relationships(account_ref, exhibits)`: the Communications view's edges of one account.

Every call, before any read:

1. the budget (tool calls, records returned, bytes returned, wall time): once one is spent
   the call is refused (`refused_budget`) and `BudgetExhausted` stops the agent;
2. the case: it must exist (else `unavailable`) and every ref must be of the job's case
   (`refused_other_case`);
3. the snapshot: the case's current snapshot must be the job's pinned one, else the call is
   refused (`refused_snapshot_changed`) and `SnapshotChanged` stops the agent;
4. the scope: every exhibit asked for must be in the job's authorized set
   (`refused_out_of_scope`); an empty request means the whole authorized set.

Results are truncated to the remaining record and byte budgets. Every returned ref is checked
once more against the job's case and authorized exhibits; one outside them is counted in
`permission_escapes` (a failure of the checks above, recorded for the release gate). Each call
is logged as an `InvestigationToolCall` (tool, outcome, counts, the SHA-256 of the canonical
parameters and the digest of the ordered result refs), never a query, a label or text. There is
no raw database, filesystem or network access here, and no write.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Generic, TypeVar

from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from ryuzaki_core.schemas.artifacts import ArtifactRef
from ryuzaki_core.schemas.discovery import SearchFilters, SearchScope
from ryuzaki_core.schemas.evidence import digest_id
from ryuzaki_core.schemas.investigation import (
    InvestigationJob,
    InvestigationSpend,
    InvestigationToolCall,
    ToolCallOutcome,
    ToolName,
)
from ryuzaki_core.schemas.relationships import CommunicationAccount, CommunicationEdge

from .artifacts_routes import _load_exhibits, scope_rows
from .audit import canonical, sha256_hex
from .cases import CaseStore
from .communications import _types, _view
from .errors import ApiError
from .evidence_events import case_snapshot, check_availability, resolve_scope
from .routes import Services
from .search import _execute
from .transport_artifacts import ArtifactRow, ArtifactScope

LOOKUP_REFS_MAX = 50
TIMELINE_ROWS_MAX = 200
SEARCH_HITS_RETURNED_MAX = 200


class BudgetExhausted(Exception):
    """A frozen budget is spent: the agent stops; what it drafted so far is kept."""


class SnapshotChanged(Exception):
    """The case no longer matches the job's pinned snapshot: the agent stops."""


class _Out(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ToolSearchHit(_Out):
    """One search hit as the agent sees it: refs and hashes, never text."""

    artifact_id: str
    ref: ArtifactRef
    kind: str
    field: str
    match_source: str
    view_sha256: str
    """SHA-256 of the matched unit's text: two hits with the same value matched the same
    text (a copy), so they are not independent."""
    start: int
    end: int
    """The match's half-open UTF-16 range in that unit (offsets, never text)."""


class ToolSearchResult(_Out):
    n_hits: int
    """Every hit of the run (the denominator), before truncation."""
    n_artifacts_hit: int
    hits: tuple[ToolSearchHit, ...]
    truncated: bool


class ToolRowsResult(_Out):
    rows: tuple[ArtifactRow, ...]
    n_in_range: int
    truncated: bool
    not_found: tuple[str, ...] = ()
    """Lookup only: artifact ids of refs not in the pinned snapshot's rows (stale revision or
    out of range)."""


class ToolRelationshipsResult(_Out):
    focus: CommunicationAccount
    edges: tuple[CommunicationEdge, ...]
    n_edges: int
    truncated: bool


T = TypeVar("T")


@dataclass(frozen=True)
class ToolResult(Generic[T]):
    outcome: ToolCallOutcome
    data: T | None = None

    @property
    def ok(self) -> bool:
        return self.outcome == "ok" and self.data is not None


def _outcome_of(e: ApiError) -> ToolCallOutcome:
    if e.code == "snapshot_changed":
        return "refused_snapshot_changed"
    if e.status_code in (400, 422):
        return "invalid_request"
    return "unavailable"


class InvestigationTools:
    """The typed read-only tools of one job, with its scope checks, budgets and call log."""

    def __init__(
        self,
        svc: Services,
        store: CaseStore,
        job: InvestigationJob,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._svc, self._store, self.job = svc, store, job
        self._clock = clock
        self._t0 = clock()
        self._authorized = frozenset(job.authorized_exhibits)
        self.calls: list[InvestigationToolCall] = []
        self._records = 0
        self._bytes = 0
        self._exhausted = False
        self.permission_escapes = 0
        """Returned refs outside the job's case or authorized exhibits (should stay 0)."""

    # -- spend ---------------------------------------------------------------------------------

    def wall_ms(self) -> int:
        return int((self._clock() - self._t0) * 1000)

    def spend(self) -> InvestigationSpend:
        return InvestigationSpend(
            n_tool_calls=len(self.calls),
            n_records_returned=self._records,
            n_bytes_returned=self._bytes,
            wall_ms=self.wall_ms(),
            n_refused=sum(1 for c in self.calls if c.outcome.startswith("refused")),
        )

    def _log(
        self,
        tool: ToolName,
        params: dict[str, Any],
        exhibits: Sequence[str],
        outcome: ToolCallOutcome,
        n_records: int = 0,
        n_bytes: int = 0,
        refs: Sequence[str] | None = None,
    ) -> None:
        self.calls.append(
            InvestigationToolCall(
                seq=len(self.calls) + 1,
                tool=tool,
                params_sha256=sha256_hex(canonical(params)),
                exhibits=tuple(exhibits),
                outcome=outcome,
                n_records_returned=n_records,
                n_bytes_returned=n_bytes,
                result_digest=digest_id(list(refs)) if refs is not None else None,
            )
        )
        self._records += n_records
        self._bytes += n_bytes

    def _gate(self, tool: ToolName, params: dict[str, Any], exhibits: Sequence[str]) -> None:
        """The budget and snapshot checks before a read (raise to stop the agent)."""
        b = self.job.budget
        if self._exhausted:
            raise BudgetExhausted
        if (
            len(self.calls) >= b.max_tool_calls
            or self._records >= b.max_records_returned
            or self._bytes >= b.max_bytes_returned
            or self.wall_ms() >= b.max_wall_ms
        ):
            self._exhausted = True
            self._log(tool, params, exhibits, "refused_budget")
            raise BudgetExhausted

    def _case(self, tool: ToolName, params: dict[str, Any], exhibits: Sequence[str]) -> Any:
        case = self._store.get(self.job.case_id)
        if case is None:
            self._log(tool, params, exhibits, "unavailable")
            return None
        if case_snapshot(case).snapshot_id != self.job.snapshot_id:
            self._log(tool, params, exhibits, "refused_snapshot_changed")
            raise SnapshotChanged
        return case

    def _scope(
        self, tool: ToolName, params: dict[str, Any], exhibits: Sequence[str] | None
    ) -> tuple[str, ...] | None:
        asked = tuple(exhibits or ())
        if any(f not in self._authorized for f in asked):
            self._log(tool, params, asked, "refused_out_of_scope")
            return None
        return asked or self.job.authorized_exhibits

    def _check_returned(self, refs: Sequence[ArtifactRef]) -> None:
        self.permission_escapes += sum(
            1 for r in refs if r.case_id != self.job.case_id or r.file_id not in self._authorized
        )

    def _fit(self, items: Sequence[BaseModel], cap: int) -> tuple[list[Any], int, bool]:
        """The longest prefix (at most `cap`) within the remaining record and byte budgets."""
        b = self.job.budget
        left_records = min(cap, b.max_records_returned - self._records)
        left_bytes = b.max_bytes_returned - self._bytes
        out: list[Any] = []
        used = 0
        for it in items[: max(0, left_records)]:
            n = len(it.model_dump_json().encode())
            if used + n > left_bytes:
                break
            out.append(it)
            used += n
        return out, used, len(out) < len(items)

    def check_snapshot(self) -> None:
        """Raise `SnapshotChanged` unless the case still has the job's pinned snapshot.

        Reads the case's exhibit list only (no evidence), so it is not a logged tool call: an
        agent runs it before emitting drafts, so nothing is emitted from a changed case."""
        case = self._store.get(self.job.case_id)
        if case is None or case_snapshot(case).snapshot_id != self.job.snapshot_id:
            raise SnapshotChanged

    def calls_left(self) -> int:
        return max(0, self.job.budget.max_tool_calls - len(self.calls))

    def records_left(self) -> int:
        return max(0, self.job.budget.max_records_returned - self._records)

    def _api(
        self, tool: ToolName, params: dict[str, Any], exhibits: Sequence[str], e: ApiError
    ) -> ToolResult[Any]:
        outcome = _outcome_of(e)
        self._log(tool, params, exhibits, outcome)
        if outcome == "refused_snapshot_changed":
            raise SnapshotChanged from None
        return ToolResult(outcome)

    # -- tools ---------------------------------------------------------------------------------

    def search(
        self, query: str, exhibits: Sequence[str] | None = None
    ) -> ToolResult[ToolSearchResult]:
        params = {"query_sha256": sha256_hex(query), "exhibits": sorted(exhibits or ())}
        self._gate("search", params, exhibits or ())
        scope = self._scope("search", params, exhibits)
        if scope is None:
            return ToolResult("refused_out_of_scope")
        case = self._case("search", params, scope)
        if case is None:
            return ToolResult("unavailable")
        try:
            run = _execute(
                self._svc,
                self._store,
                case,
                query,
                SearchScope(file_ids=list(scope)),
                SearchFilters(),
                self.job.snapshot_id,
            )
        except ApiError as e:
            return self._api("search", params, scope, e)
        if isinstance(run, JSONResponse):
            self._log("search", params, scope, "invalid_request")
            return ToolResult("invalid_request")
        resp = run.response
        hits = [
            ToolSearchHit(
                artifact_id=h.artifact_id,
                ref=h.ref,
                kind=h.kind,
                field=h.field,
                match_source=h.match_source,
                view_sha256=h.view_sha256,
                start=h.start,
                end=h.end,
            )
            for h in resp.hits
        ]
        kept, n_bytes, cut = self._fit(hits, SEARCH_HITS_RETURNED_MAX)
        self._check_returned([h.ref for h in kept])
        self._log("search", params, scope, "ok", len(kept), n_bytes, [h.artifact_id for h in kept])
        return ToolResult(
            "ok",
            ToolSearchResult(
                n_hits=resp.n_hits,
                n_artifacts_hit=resp.n_artifacts_hit,
                hits=tuple(kept),
                truncated=cut or resp.hits_truncated,
            ),
        )

    def _rows(
        self,
        case: dict[str, Any],
        file_ids: Sequence[str],
        start: datetime | None,
        end: datetime | None,
        undated: Any,
    ) -> tuple[ArtifactRow, ...]:
        snapshot, base = resolve_scope(
            case, self.job.snapshot_id, list(file_ids), None, start=start, end=end, undated=undated
        )
        scope = ArtifactScope(base=base)
        exhibits = _load_exhibits(self._svc, self._store, case, scope)
        availability = check_availability([x.loaded for x in exhibits], None, None)
        return scope_rows(self._store, snapshot, scope, exhibits, availability).in_scope

    def artifact_lookup(self, refs: Sequence[ArtifactRef]) -> ToolResult[ToolRowsResult]:
        ids = [r.artifact_id() for r in refs]
        files = sorted({r.file_id for r in refs}, key=lambda f: int(f[1:]))
        params = {"artifact_ids": ids}
        self._gate("artifact_lookup", params, files)
        if not refs or len(refs) > LOOKUP_REFS_MAX:
            self._log("artifact_lookup", params, files, "invalid_request")
            return ToolResult("invalid_request")
        if any(r.case_id != self.job.case_id for r in refs):
            self._log("artifact_lookup", params, files, "refused_other_case")
            return ToolResult("refused_other_case")
        scope = self._scope("artifact_lookup", params, files)
        if scope is None:
            return ToolResult("refused_out_of_scope")
        case = self._case("artifact_lookup", params, scope)
        if case is None:
            return ToolResult("unavailable")
        try:
            rows = self._rows(case, scope, None, None, "include")
        except ApiError as e:
            return self._api("artifact_lookup", params, scope, e)
        by_id = {r.artifact_id: r for r in rows}
        found = [by_id[i] for i in dict.fromkeys(ids) if i in by_id]
        missing = tuple(i for i in dict.fromkeys(ids) if i not in by_id)
        kept, n_bytes, cut = self._fit(found, LOOKUP_REFS_MAX)
        self._check_returned([r.ref for r in kept])
        self._log(
            "artifact_lookup",
            params,
            scope,
            "ok",
            len(kept),
            n_bytes,
            [r.artifact_id for r in kept],
        )
        return ToolResult(
            "ok",
            ToolRowsResult(
                rows=tuple(kept), n_in_range=len(found), truncated=cut, not_found=missing
            ),
        )

    def timeline(
        self,
        start: datetime,
        end: datetime,
        exhibits: Sequence[str] | None = None,
        limit: int = TIMELINE_ROWS_MAX,
    ) -> ToolResult[ToolRowsResult]:
        params = {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "exhibits": sorted(exhibits or ()),
            "limit": limit,
        }
        self._gate("timeline", params, exhibits or ())
        scope = self._scope("timeline", params, exhibits)
        if scope is None:
            return ToolResult("refused_out_of_scope")
        case = self._case("timeline", params, scope)
        if case is None:
            return ToolResult("unavailable")
        try:
            rows = self._rows(case, scope, start, end, "exclude")
        except ApiError as e:
            return self._api("timeline", params, scope, e)
        kept, n_bytes, cut = self._fit(rows, max(1, min(limit, TIMELINE_ROWS_MAX)))
        self._check_returned([r.ref for r in kept])
        self._log(
            "timeline", params, scope, "ok", len(kept), n_bytes, [r.artifact_id for r in kept]
        )
        return ToolResult(
            "ok", ToolRowsResult(rows=tuple(kept), n_in_range=len(rows), truncated=cut)
        )

    def relationships(
        self, account_ref: str, exhibits: Sequence[str] | None = None
    ) -> ToolResult[ToolRelationshipsResult]:
        params = {"account_ref": account_ref, "exhibits": sorted(exhibits or ())}
        self._gate("relationships", params, exhibits or ())
        scope = self._scope("relationships", params, exhibits)
        if scope is None:
            return ToolResult("refused_out_of_scope")
        case = self._case("relationships", params, scope)
        if case is None:
            return ToolResult("unavailable")
        try:
            _snap, escope = resolve_scope(
                case,
                self.job.snapshot_id,
                list(scope),
                None,
                start=None,
                end=None,
                undated="include",
            )
            _loaded, _available, view = _view(
                self._svc,
                self._store,
                case,
                escope,
                account_ref,
                _types(None),
                # No date range here, so the time policy changes nothing; explicit-only is the
                # conservative default, as on the Timeline.
                include_assumed=False,
            )
        except ApiError as e:
            return self._api("relationships", params, scope, e)
        kept, n_bytes, cut = self._fit(view.edges, TIMELINE_ROWS_MAX)
        self._log(
            "relationships", params, scope, "ok", len(kept), n_bytes, [e.edge_id for e in kept]
        )
        return ToolResult(
            "ok",
            ToolRelationshipsResult(
                focus=view.focus, edges=tuple(kept), n_edges=len(view.edges), truncated=cut
            ),
        )
