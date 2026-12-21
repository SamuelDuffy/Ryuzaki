"""The notes tools of an investigation job's second pass (evidence-first review of case notes).

`NotesTools` is the only way an agent reads the case's prior records. It exists only in the
reconciliation pass; the evidence pass gets AI-1's `InvestigationTools`, which has no notes
method and reads only exhibits (search, lookup, timeline and relationships run over the
snapshot's parsed evidence, which never holds a note).

- `prior_records(sources)`: the authorized structured records, as `PriorRecordRef`s (kind, id,
  revision, refs inside the authorized exhibits, content SHA-256): artifact notes, findings and
  hypothesis observations. A record with no reference in the authorized exhibits is left out.
- `notes_search(query, sources)`: the case notes document and the artifact notes that contain
  every term of the query (casefolded, whole words), each with the first match's character
  range. Never a snippet or the text.

Every call, before any read, checks in this order:

1. the budget (the job's frozen tool-call, record and byte limits, counted for this pass);
2. the phase: the job's stored record must hold a frozen evidence pass with the digest this
   pass was opened on. Before the freeze (while the first pass runs, or if it never ran) every
   call is refused (`refused_phase`). This is read from the stored job on every call, so a
   tools object made early cannot read anything;
3. the purpose: the stored authorization must exist and be the one this pass was opened with,
   for this case and job, with the reconciliation purpose and role (`refused_purpose`);
4. the scope: every source asked for must be authorized (`refused_out_of_scope`); records are
   cut to the authorized exhibits;
5. the snapshot: the case must still have the job's pinned snapshot (`SnapshotChanged`).

Each call is logged as a `NotesToolCall` (the query only as a SHA-256). No write, and no file,
database or network handle reaches the agent.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

from pydantic import ValidationError
from ryuzaki_core.schemas.artifacts import ArtifactRef
from ryuzaki_core.schemas.evidence import digest_id
from ryuzaki_core.schemas.hypotheses import HypothesisMatrix
from ryuzaki_core.schemas.investigation import REFS_MAX, InvestigationJob
from ryuzaki_core.schemas.investigation_notes import (
    NOTES_PURPOSE,
    NOTES_ROLE,
    NotesAuthorization,
    NoteSource,
    NotesToolCall,
    NotesToolName,
    NotesToolOutcome,
    PriorRecordRef,
)

from .audit import canonical, sha256_hex
from .cases import CaseStore
from .evidence_events import case_snapshot
from .findings import stored_findings
from .hypotheses import stored_matrices
from .investigation_tools import BudgetExhausted, SnapshotChanged
from .review_store import open_db

QUERY_MAX_CHARS = 500
TERMS_MAX = 8
_TERM = re.compile(r"[^\W_]+")
_OPERATORS = frozenset({"and", "or", "not"})

T = TypeVar("T")


@dataclass(frozen=True)
class NotesResult(Generic[T]):
    outcome: NotesToolOutcome
    data: T | None = None

    @property
    def ok(self) -> bool:
        return self.outcome == "ok" and self.data is not None


def query_terms(query: str) -> list[str]:
    """The query's distinct words (casefolded, search operators dropped), at most TERMS_MAX."""
    words = (w.casefold() for w in _TERM.findall(query))
    return list(dict.fromkeys(w for w in words if w not in _OPERATORS))[:TERMS_MAX]


def _first_match(text: str, terms: Sequence[str]) -> tuple[int, int] | None:
    """The first match's character range when every term occurs as a whole word, else None."""
    first: tuple[int, int] | None = None
    for t in terms:
        m = re.search(rf"(?<![^\W_]){re.escape(t)}(?![^\W_])", text, re.IGNORECASE)
        if m is None:
            return None
        if first is None or m.start() < first[0]:
            first = (m.start(), m.end())
    return first


class NotesTools:
    """The notes tools of one job's reconciliation pass, with its checks, budget and log."""

    def __init__(
        self,
        store: CaseStore,
        job: InvestigationJob,
        freeze_digest: str,
        authorization: NotesAuthorization,
        stored: Callable[[], dict[str, Any] | None],
    ) -> None:
        """`stored` reads the job's stored record (`{job, run, leads, freeze, notes_*}`) under
        the store's lock; the phase and purpose checks read it on every call."""
        self._store, self.job = store, job
        self._freeze_digest = freeze_digest
        self.authorization = authorization
        self._stored = stored
        self.calls: list[NotesToolCall] = []
        self._records = 0
        self._bytes = 0
        self._exhausted = False

    # -- log and checks ------------------------------------------------------------------------

    def _log(
        self,
        tool: NotesToolName,
        params: dict[str, Any],
        sources: Sequence[NoteSource],
        outcome: NotesToolOutcome,
        n_records: int = 0,
        n_bytes: int = 0,
        keys: Sequence[str] | None = None,
    ) -> None:
        self.calls.append(
            NotesToolCall(
                seq=len(self.calls) + 1,
                tool=tool,
                params_sha256=sha256_hex(canonical(params)),
                sources=tuple(sources),
                outcome=outcome,
                n_records_returned=n_records,
                n_bytes_returned=n_bytes,
                result_digest=digest_id(list(keys)) if keys is not None else None,
            )
        )
        self._records += n_records
        self._bytes += n_bytes

    def _check(
        self, tool: NotesToolName, params: dict[str, Any], sources: Sequence[NoteSource] | None
    ) -> tuple[tuple[NoteSource, ...], dict[str, Any]] | NotesToolOutcome:
        """The checks before a read: the sources to read and the case, or the refusal."""
        b = self.job.budget
        asked: tuple[NoteSource, ...] = tuple(sources or ())
        if self._exhausted:
            raise BudgetExhausted
        if (
            len(self.calls) >= b.max_tool_calls
            or self._records >= b.max_records_returned
            or (self._bytes >= b.max_bytes_returned)
        ):
            self._exhausted = True
            self._log(tool, params, asked, "refused_budget")
            raise BudgetExhausted
        record = self._stored()
        freeze = (record or {}).get("freeze") or {}
        if not record or freeze.get("freeze_digest") != self._freeze_digest:
            self._log(tool, params, asked, "refused_phase")
            return "refused_phase"
        auth = self.authorization
        try:
            kept = NotesAuthorization.model_validate(record.get("notes_authorization"))
        except ValidationError:
            kept = None
        if (
            kept is None
            or kept != auth
            or auth.purpose != NOTES_PURPOSE
            or auth.role != NOTES_ROLE
            or (auth.case_id, auth.job_id) != (self.job.case_id, self.job.job_id)
            or not set(auth.exhibits) <= set(self.job.authorized_exhibits)
        ):
            self._log(tool, params, asked, "refused_purpose")
            return "refused_purpose"
        if any(s not in auth.sources for s in asked):
            self._log(tool, params, asked, "refused_out_of_scope")
            return "refused_out_of_scope"
        case = self._store.get(self.job.case_id)
        if case is None:
            self._log(tool, params, asked, "unavailable")
            return "unavailable"
        if case_snapshot(case).snapshot_id != self.job.snapshot_id:
            self._log(tool, params, asked, "refused_snapshot_changed")
            raise SnapshotChanged
        return (asked or auth.sources), case

    def _fit(self, items: list[PriorRecordRef]) -> tuple[list[PriorRecordRef], int]:
        b = self.job.budget
        left_records = b.max_records_returned - self._records
        left_bytes = b.max_bytes_returned - self._bytes
        out: list[PriorRecordRef] = []
        used = 0
        for it in items[: max(0, left_records)]:
            n = len(it.model_dump_json().encode())
            if used + n > left_bytes:
                break
            out.append(it)
            used += n
        return out, used

    def _in_scope(self, refs: Sequence[ArtifactRef]) -> tuple[ArtifactRef, ...]:
        allowed = set(self.authorization.exhibits)
        seen: dict[str, ArtifactRef] = {}
        for r in refs:
            if r.case_id == self.job.case_id and r.file_id in allowed:
                seen.setdefault(r.artifact_id(), r)
        return tuple(seen.values())[:REFS_MAX]

    # -- sources -------------------------------------------------------------------------------

    def _artifact_notes(self) -> list[tuple[PriorRecordRef, str]]:
        """Each live artifact note in scope with its body (the body stays in this module)."""
        conn = open_db(self._store, self.job.case_id, create=False)
        if conn is None:
            return []
        try:
            rows = conn.execute(
                "SELECT n.note_id, n.body, n.rev, i.ref_json FROM notes n "
                "JOIN items i ON i.artifact_id = n.artifact_id "
                "WHERE n.deleted = 0 ORDER BY n.created, n.note_id"
            ).fetchall()
        finally:
            conn.close()
        out = []
        for r in rows:
            refs = self._in_scope([ArtifactRef.model_validate(json.loads(r["ref_json"]))])
            if not refs:
                continue
            body = str(r["body"])
            out.append(
                (
                    PriorRecordRef(
                        kind="artifact_note",
                        record_id=r["note_id"],
                        revision=int(r["rev"]),
                        refs=refs,
                        content_sha256=sha256_hex(body),
                    ),
                    body,
                )
            )
        return out

    def _findings(self) -> list[PriorRecordRef]:
        out = []
        for rec in stored_findings(self._store, self.job.case_id):
            f = rec["finding"]
            refs = self._in_scope([ArtifactRef.model_validate(x) for x in f.get("refs", [])])
            if refs:
                out.append(
                    PriorRecordRef(
                        kind="finding",
                        record_id=f["finding_id"],
                        revision=int(rec.get("revision", 1)),
                        refs=refs,
                        content_sha256=sha256_hex(canonical(f)),
                    )
                )
        return out

    def _observations(self) -> list[PriorRecordRef]:
        out = []
        for rec in stored_matrices(self._store, self.job.case_id):
            m = HypothesisMatrix.model_validate(rec["matrix"])
            for o in m.observations:
                refs = self._in_scope(o.sources)
                if refs:
                    out.append(
                        PriorRecordRef(
                            kind="hypothesis_observation",
                            record_id=f"{m.matrix_id}:{o.observation_id}",
                            revision=int(rec.get("revision", 1)),
                            refs=refs,
                            content_sha256=sha256_hex(canonical(o.model_dump(mode="json"))),
                        )
                    )
        return out

    # -- tools ---------------------------------------------------------------------------------

    def prior_records(
        self, sources: Sequence[NoteSource] | None = None
    ) -> NotesResult[tuple[PriorRecordRef, ...]]:
        params: dict[str, Any] = {"sources": sorted(sources or ())}
        checked = self._check("prior_records", params, sources)
        if isinstance(checked, str):
            return NotesResult(checked)
        use, _case = checked
        found: list[PriorRecordRef] = []
        if "artifact_notes" in use:
            found += [x for x, _ in self._artifact_notes()]
        if "findings" in use:
            found += self._findings()
        if "hypotheses" in use:
            found += self._observations()
        kept, n_bytes = self._fit(found)
        self._log("prior_records", params, use, "ok", len(kept), n_bytes, [x.key() for x in kept])
        return NotesResult("ok", tuple(kept))

    def notes_search(
        self, query: str, sources: Sequence[NoteSource] | None = None
    ) -> NotesResult[tuple[PriorRecordRef, ...]]:
        params: dict[str, Any] = {
            "query_sha256": sha256_hex(query),
            "sources": sorted(sources or ()),
        }
        checked = self._check("notes_search", params, sources)
        if isinstance(checked, str):
            return NotesResult(checked)
        use, case = checked
        terms = query_terms(query)
        if not terms or len(query) > QUERY_MAX_CHARS:
            self._log("notes_search", params, use, "invalid_request")
            return NotesResult("invalid_request")
        found: list[PriorRecordRef] = []
        notes = str(case.get("notes") or "")
        if "case_notes" in use and notes and (span := _first_match(notes, terms)):
            found.append(
                PriorRecordRef(
                    kind="case_notes",
                    record_id="notes",
                    revision=int(case.get("notes_revision", 0)),
                    content_sha256=sha256_hex(notes),
                    span_start=span[0],
                    span_end=span[1],
                )
            )
        if "artifact_notes" in use:
            for rec, body in self._artifact_notes():
                if span := _first_match(body, terms):
                    found.append(
                        rec.model_copy(update={"span_start": span[0], "span_end": span[1]})
                    )
        kept, n_bytes = self._fit(found)
        self._log("notes_search", params, use, "ok", len(kept), n_bytes, [x.key() for x in kept])
        return NotesResult("ok", tuple(kept))


def records_digest(records: Sequence[PriorRecordRef]) -> str | None:
    """Digest of the prior records read (kind, id, revision, content hash), None for none."""
    keys = sorted({canonical([r.kind, r.record_id, r.revision, r.content_sha256]) for r in records})
    return digest_id(keys) if keys else None
