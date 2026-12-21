"""Evidence-first review of case notes: the frozen evidence pass, purpose-authorized notes and
the reconciliation, on the Harbour Dispatch demo case. Synthetic only.

The search term is read from the fixture at test time (as in test_investigations.py). The note
and finding texts here are synthetic examiner text; a canary word marks them so the tests can
check that no note text reaches a response of these routes, the audit trail or the logs.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api import investigations as investigations_mod
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.cases import CaseStore
from ryuzaki_api.investigation_agents import AgentOutput, AgentUnavailable, BaselineAgent
from ryuzaki_api.investigation_notes_tools import NotesTools, query_terms
from ryuzaki_api.investigation_reconcile import (
    LocalModelReconciler,
    ReconcileOutput,
    _compare,
    run_reconciliation,
)
from ryuzaki_api.investigation_tools import InvestigationTools
from ryuzaki_api.settings import Settings
from ryuzaki_core.schemas.artifacts import ArtifactRef, MessageLocator
from ryuzaki_core.schemas.investigation import InvestigationJob, LeadDraft
from ryuzaki_core.schemas.investigation_notes import (
    EvidencePassFreeze,
    NotesAuthorization,
    PriorRecordRef,
    freeze_digest_of,
)
from ryuzaki_core.schemas.investigation_v2 import LeadDraftV2, load_lead_draft

from .conftest import FakeClock
from .test_investigations import TEXTS, _create, _load, _run, _term

CANARY = "zqxcanarywordvv"
NOTE_TEXT = f"Examiner note (synthetic): follow up on {CANARY} before the interview."
FINDING_TEXT = f"Synthetic finding statement {CANARY} for the reconciliation test."
ALL_SOURCES = ["case_notes", "artifact_notes", "findings", "hypotheses"]


@pytest.fixture
def cc(
    make_client: Callable[..., TestClient],
    tmp_path: Path,
    clock: FakeClock,
    caplog: pytest.LogCaptureFixture,
) -> Iterator[TestClient]:
    c = make_client(
        settings=Settings(cases_dir=tmp_path / "store"),
        audit=AuditLog(clock, tmp_path / "audit.jsonl"),
    )
    seen: list[tuple[str, str]] = []
    request = c.request

    def recording(method: str, url: Any, *args: Any, **kwargs: Any) -> Any:
        r = request(method, url, *args, **kwargs)
        seen.append((str(url), r.text))
        return r

    c.request = recording  # type: ignore[method-assign]
    caplog.set_level(logging.DEBUG)
    yield c
    audit = (tmp_path / "audit.jsonl").read_text(encoding="utf-8")
    ours = "\n".join(
        t for u, t in seen if u.endswith(("/notes-review", "/notes-authorization", "/reconcile"))
    )
    blob = "\n".join(t for _, t in seen) + audit
    assert not [t for t in TEXTS if t in blob], "message text in a payload or the audit trail"
    assert not [t for t in TEXTS if t in caplog.text], "message text in the logs"
    # Note and finding text: only the examiner's own record routes return it, never ours.
    for secret in (CANARY, _term()):
        assert secret not in audit, "note text or a query in the audit trail"
        assert secret not in caplog.text, "note text or a query in the logs"
        assert secret not in ours, "note text or a query in an investigation response"


@pytest.fixture
def case_id(cc: TestClient) -> str:
    return str(_load("seed_demo_case").seed_case(cc))


def _base(case_id: str, job_id: str) -> str:
    return f"/v1/cases/{case_id}/investigations/{job_id}"


def _job(cc: TestClient, case_id: str, **body: Any) -> str:
    job_id = str(_create(cc, case_id, queries=[_term()], **body)["job"]["job_id"])
    _run(cc, case_id, job_id)
    return job_id


def _review(cc: TestClient, case_id: str, job_id: str) -> dict[str, Any]:
    r = cc.get(f"{_base(case_id, job_id)}/notes-review")
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    out: dict[str, Any] = r.json()
    return out


def _authorize(
    cc: TestClient, case_id: str, job_id: str, sources: list[str] | None = None, **extra: Any
) -> Any:
    return cc.put(
        f"{_base(case_id, job_id)}/notes-authorization",
        json={
            "purpose": "reconcile_with_notes",
            "sources": ALL_SOURCES if sources is None else sources,
            **extra,
        },
    )


def _reconcile(cc: TestClient, case_id: str, job_id: str) -> dict[str, Any]:
    r = cc.post(f"{_base(case_id, job_id)}/reconcile")
    assert r.status_code == 200, r.text
    out: dict[str, Any] = r.json()["reconciliation"]
    return out


def _stored(store: CaseStore, case_id: str) -> list[dict[str, Any]]:
    path = store._case_dir(case_id) / "investigations.json"
    jobs: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))["jobs"]
    return jobs


def _drafts(store: CaseStore, case_id: str, job_id: str) -> list[LeadDraft]:
    rec = next(r for r in _stored(store, case_id) if r["job"]["job_id"] == job_id)
    return [load_lead_draft(x) for x in rec["leads"]]


def _app(cc: TestClient) -> tuple[Any, CaseStore]:
    return cc.app.state.services, cc.app.state.cases  # type: ignore[attr-defined]


def _record_reader(store: CaseStore, case_id: str, job_id: str) -> Callable[[], Any]:
    def stored() -> Any:
        return next((r for r in _stored(store, case_id) if r["job"]["job_id"] == job_id), None)

    return stored


def _note(cc: TestClient, case_id: str, ref: dict[str, Any]) -> str:
    r = cc.post(
        f"/v1/cases/{case_id}/review/notes", json={"anchor": {"ref": ref}, "body": NOTE_TEXT}
    )
    assert r.status_code in (200, 201), r.text
    return str(r.json()["note_id"])


def _finding(cc: TestClient, case_id: str, refs: list[dict[str, Any]]) -> str:
    r = cc.post(
        f"/v1/cases/{case_id}/findings",
        json={
            "statement": FINDING_TEXT,
            "rationale": "Synthetic rationale.",
            "uncertainty": "Synthetic uncertainty.",
            "refs": refs,
        },
    )
    assert r.status_code in (200, 201), r.text
    return str(r.json()["finding"]["finding_id"])


def _observation(cc: TestClient, case_id: str, refs: list[dict[str, Any]]) -> str:
    r = cc.post(
        f"/v1/cases/{case_id}/hypotheses",
        json={
            "question": "Synthetic question?",
            "hypotheses": [{"hypothesis_id": "H1", "statement": "Synthetic hypothesis."}],
            "observations": [
                {
                    "observation_id": "O1",
                    "statement": "Synthetic observation.",
                    "status": "observed",
                    "role": "unassigned",
                    "sources": refs,
                }
            ],
        },
    )
    assert r.status_code in (200, 201), r.text
    return f"{r.json()['matrix']['matrix_id']}:O1"


def _case_notes(cc: TestClient, case_id: str, text: str) -> None:
    r = cc.patch(f"/v1/cases/{case_id}", json={"notes": text})
    assert r.status_code == 200, r.text


def _dump(ref: ArtifactRef) -> dict[str, Any]:
    return ref.model_dump(mode="json")


# -- the freeze ---------------------------------------------------------------------------------


def test_the_evidence_pass_is_frozen_with_a_stable_digest(
    cc: TestClient, case_id: str, tmp_path: Path
) -> None:
    _svc, store = _app(cc)
    a = _job(cc, case_id)
    first = _review(cc, case_id, a)
    freeze = first["freeze"]
    assert freeze and first["freeze_intact"] is True
    assert first["authorization"] is None and first["reconciliation"] is None
    # The digest is the content's (not the time's), and every read returns the same freeze.
    assert freeze["freeze_digest"] == freeze_digest_of(freeze)
    assert (
        freeze_digest_of({**freeze, "frozen_at": "2030-01-01T00:00:00+00:00"})
        == (freeze["freeze_digest"])
    )
    assert _review(cc, case_id, a)["freeze"] == freeze
    # It names the search scope by hash, the snapshot and each lead's digest and citations.
    drafts = _drafts(store, case_id, a)
    assert [x["draft_digest"] for x in freeze["leads"]] == [d.draft_digest() for d in drafts]
    assert len(freeze["queries_sha256"]) == 1 and _term() not in json.dumps(freeze)
    snap = cc.get(f"/v1/cases/{case_id}/manifest").json()["snapshot"]["snapshot_id"]
    assert freeze["snapshot_id"] == snap
    trail = [
        json.loads(x) for x in (tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    run_events = [e for e in trail if e["event"] == "investigation_job_run"]
    assert run_events[-1]["freeze_digest"] == freeze["freeze_digest"]

    # A second job on the same case is frozen with the same content apart from its job id
    # (each draft names its job, so the draft digests differ too).
    b = _job(cc, case_id)
    other = _review(cc, case_id, b)["freeze"]

    def strip(f: dict[str, Any]) -> dict[str, Any]:
        out = {k: v for k, v in f.items() if k not in ("job_id", "frozen_at", "freeze_digest")}
        out["leads"] = [{k: v for k, v in x.items() if k != "draft_digest"} for x in f["leads"]]
        return out

    assert strip(other) == strip(freeze)

    # Reconciling does not touch the freeze.
    assert _authorize(cc, case_id, a).status_code == 200
    rec = _reconcile(cc, case_id, a)
    assert rec["freeze_digest"] == freeze["freeze_digest"]
    assert _review(cc, case_id, a)["freeze"] == freeze

    # A stored draft edited after the freeze: the pass no longer matches and is not reconciled.
    jobs = _stored(store, case_id)
    i = next(k for k, r in enumerate(jobs) if r["job"]["job_id"] == b)
    jobs[i]["leads"][0]["uncertainty"] = "Edited after the freeze."
    (store._case_dir(case_id) / "investigations.json").write_text(json.dumps({"jobs": jobs}))
    assert _review(cc, case_id, b)["freeze_intact"] is False
    assert _authorize(cc, case_id, b).status_code == 200
    r = cc.post(f"{_base(case_id, b)}/reconcile")
    assert r.status_code == 409 and r.json()["code"] == "evidence_pass_changed"
    # A freeze whose digest does not match its content does not load at all.
    bad = {**freeze, "snapshot_id": "0" * 32}
    with pytest.raises(ValueError):
        EvidencePassFreeze.model_validate(bad)


# -- notes are unreachable in the first pass ----------------------------------------------------


def test_notes_are_unreachable_during_the_evidence_pass(
    cc: TestClient, case_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _svc, store = _app(cc)
    # Plant the canary in every kind of note and record before any pass runs.
    _case_notes(cc, case_id, NOTE_TEXT)
    e1 = ArtifactRef(
        case_id=case_id,
        file_id="E1",
        file_sha256=cc.get(f"/v1/cases/{case_id}/manifest").json()["snapshot"]["sources"][0][
            "file_sha256"
        ],
        parse_revision=cc.get(f"/v1/cases/{case_id}/manifest").json()["snapshot"]["sources"][0][
            "parse_revision"
        ],
        locator=MessageLocator(row_index=0),
    )
    _note(cc, case_id, _dump(e1))
    _finding(cc, case_id, [_dump(e1)])

    # The evidence tools have no notes method at all.
    assert not any(hasattr(InvestigationTools, n) for n in ("prior_records", "notes_search"))

    # The evidence index holds no note: searching the canary finds nothing in the first pass.
    canary_job = _create(cc, case_id, queries=[CANARY])["job"]["job_id"]
    run = _run(cc, case_id, canary_job)["run"]
    assert run["status"] == "inconclusive" and run["inconclusive_reason"] == "no_hits"
    assert all(c["n_records_returned"] == 0 for c in run["tool_calls"])

    # An agent that reaches for the notes tools during the first pass, even with an
    # authorization recorded and a tools object in hand, reads nothing: no freeze is stored yet.
    job_id = _create(cc, case_id, queries=[_term()])["job"]["job_id"]
    assert _authorize(cc, case_id, job_id).status_code == 200
    auth = NotesAuthorization.model_validate(_review(cc, case_id, job_id)["authorization"])
    seen: list[str] = []

    class Grabbing:
        spec = BaselineAgent.spec

        def run(self, job: InvestigationJob, tools: InvestigationTools) -> AgentOutput:
            for digest in ("0" * 32, "f" * 32):
                notes = NotesTools(store, job, digest, auth, _record_reader(store, case_id, job_id))
                seen.append(notes.prior_records().outcome)
                seen.append(notes.notes_search(CANARY).outcome)
                assert all(c.n_records_returned == 0 for c in notes.calls)
            return BaselineAgent().run(job, tools)

    monkeypatch.setattr(investigations_mod, "_agent", lambda settings, job, manifest: Grabbing())
    r = cc.post(f"{_base(case_id, job_id)}/run")
    assert r.status_code == 200, r.text
    assert seen == ["refused_phase"] * 4
    # Before the run there was no freeze, so the reconcile route refused too (checked on a
    # fresh job), and after it the pass is frozen.
    fresh = _create(cc, case_id, queries=[_term()])["job"]["job_id"]
    assert _authorize(cc, case_id, fresh).status_code == 200
    r = cc.post(f"{_base(case_id, fresh)}/reconcile")
    assert r.status_code == 409 and r.json()["code"] == "evidence_pass_not_frozen"
    assert _review(cc, case_id, job_id)["freeze"] is not None


# -- purpose authorization ----------------------------------------------------------------------


def test_purpose_authorization_is_required_and_cannot_be_widened(
    cc: TestClient, case_id: str
) -> None:
    svc, store = _app(cc)
    job_id = _job(cc, case_id, exhibits=["E1", "E2"])
    url = _base(case_id, job_id)

    r = cc.post(f"{url}/reconcile")
    assert r.status_code == 409 and r.json()["code"] == "notes_not_authorized"
    # The purpose must be stated, and it must be this one.
    assert cc.put(f"{url}/notes-authorization", json={"sources": ["findings"]}).status_code == 400
    r = cc.put(
        f"{url}/notes-authorization", json={"purpose": "anything_else", "sources": ["findings"]}
    )
    assert r.status_code == 400
    assert _authorize(cc, case_id, job_id, sources=[]).status_code == 400
    r = _authorize(cc, case_id, job_id, exhibits=["E1", "E3"])
    assert r.status_code == 422 and r.json()["code"] == "notes_scope_too_wide"

    r = _authorize(cc, case_id, job_id, sources=["findings"], exhibits=["E1"])
    assert r.status_code == 200, r.text
    auth = NotesAuthorization.model_validate(r.json()["authorization"])
    assert (auth.purpose, auth.role, auth.sources, auth.exhibits) == (
        "reconcile_with_notes",
        "case_examiner",
        ("findings",),
        ("E1",),
    )

    # The agent cannot widen what it was given: another source, a forged authorization or a
    # record outside the authorized exhibits is refused or left out.
    drafts = _drafts(store, case_id, job_id)
    freeze = EvidencePassFreeze.model_validate(_review(cc, case_id, job_id)["freeze"])
    job = InvestigationJob.model_validate(cc.get(url).json()["job"])
    e2 = next(r for d in drafts for r in d.supporting_refs if r.file_id == "E2")
    e1 = next(r for d in drafts for r in d.supporting_refs if r.file_id == "E1")
    _finding(cc, case_id, [_dump(e2)])
    _case_notes(cc, case_id, NOTE_TEXT)
    reader = _record_reader(store, case_id, job_id)
    notes = NotesTools(store, job, freeze.freeze_digest, auth, reader)
    assert notes.notes_search(CANARY, ["case_notes"]).outcome == "refused_out_of_scope"
    assert notes.prior_records(["artifact_notes"]).outcome == "refused_out_of_scope"
    got = notes.prior_records()
    assert got.ok and got.data == ()  # the only finding cites E2, outside the authorization
    wider = auth.model_copy(update={"sources": ("case_notes", "findings")})
    forged = NotesTools(store, job, freeze.freeze_digest, wider, reader)
    assert forged.notes_search(CANARY).outcome == "refused_purpose"
    other_purpose = auth.model_copy(update={"purpose": "something_else"})
    assert (
        NotesTools(store, job, freeze.freeze_digest, other_purpose, reader).prior_records().outcome
        == "refused_purpose"
    )

    class Widening:
        spec = BaselineAgent.spec

        def reconcile(
            self,
            job: InvestigationJob,
            freeze: EvidencePassFreeze,
            leads: list[LeadDraft],
            tools: InvestigationTools,
            notes: NotesTools,
        ) -> ReconcileOutput:
            assert notes.notes_search(CANARY, ["case_notes"]).outcome == "refused_out_of_scope"
            assert tools.search(_term(), ["E4"]).outcome == "refused_out_of_scope"
            return ReconcileOutput()

    out = run_reconciliation(svc, store, job, freeze, drafts, auth, reader, agent=Widening())
    assert [c.outcome for c in out.notes_tool_calls] == ["refused_out_of_scope"]
    assert [c.outcome for c in out.evidence_tool_calls] == ["refused_out_of_scope"]

    # Reconciled through the route: the authorization is then fixed, and it runs once.
    _finding(cc, case_id, [_dump(e1)])
    rec = _reconcile(cc, case_id, job_id)
    assert rec["status"] == "completed" and rec["authorization_id"] == auth.authorization_id
    assert all(r["prior"] is None or r["prior"]["kind"] == "finding" for r in rec["rows"])
    assert all(ref["file_id"] == "E1" for r in rec["rows"] for ref in r["prior_refs"])
    r = _authorize(cc, case_id, job_id)
    assert r.status_code == 409 and r.json()["code"] == "reconciliation_already_run"
    r = cc.post(f"{url}/reconcile")
    assert r.status_code == 409 and r.json()["code"] == "reconciliation_already_run"


# -- each state ---------------------------------------------------------------------------------


def _states(rec: dict[str, Any]) -> list[tuple[str, str, str | None, str | None]]:
    return [
        (
            r["state"],
            r["basis"],
            r["lead_id"],
            r["prior"]["kind"] if r["prior"] else None,
        )
        for r in rec["rows"]
    ]


def test_each_reconciliation_state(cc: TestClient, case_id: str) -> None:
    svc, store = _app(cc)
    # No prior record yet: the lead is not addressed by the notes.
    first = _job(cc, case_id)
    assert _authorize(cc, case_id, first).status_code == 200
    rec = _reconcile(cc, case_id, first)
    assert rec["status"] == "completed" and rec["n_prior_records"] == 0
    assert _states(rec) == [("not_addressed", "no_prior_record", "L1", None)]
    assert rec["rows"][0]["evidence_refs"] and rec["rows"][0]["prior_refs"] == []

    drafts = _drafts(store, case_id, first)
    lead = drafts[0]
    s0, s1 = lead.supporting_refs[0], lead.supporting_refs[1]
    c0, c1 = lead.contrary_refs[0], lead.contrary_refs[1]
    cited = {r.artifact_id() for r in (*lead.observed_facts, *lead.supporting_refs)}
    job = InvestigationJob.model_validate(cc.get(_base(case_id, first)).json()["job"])
    found = InvestigationTools(svc, store, job).search(_term())
    assert found.ok and found.data is not None
    uncited = next(h.ref for h in found.data.hits if h.artifact_id not in cited)

    f_same = _finding(cc, case_id, [_dump(s0)])
    f_against = _finding(cc, case_id, [_dump(s1), _dump(c0)])
    o_other = _observation(cc, case_id, [_dump(uncited)])
    n_unrelated = _note(cc, case_id, _dump(c1))
    _case_notes(cc, case_id, f"Synthetic notes. {_term().upper()} was seen. {CANARY}")

    second = _job(cc, case_id)
    assert _authorize(cc, case_id, second).status_code == 200
    rec = _reconcile(cc, case_id, second)
    assert rec["status"] == "completed"
    by_id = {r["prior"]["record_id"]: r for r in rec["rows"] if r["prior"]}
    assert by_id[f_same]["state"] == "already_recorded"
    assert by_id[f_same]["basis"] == "shared_citation"
    assert [x["locator"] for x in by_id[f_same]["evidence_refs"]] == [_dump(s0)["locator"]]
    assert by_id[f_against]["state"] == "contradicted"
    assert by_id[f_against]["basis"] == "cites_contrary_record"
    assert by_id[f_against]["prior_refs"] == [_dump(c0)]
    assert by_id[o_other]["state"] == "independently_supported"
    assert by_id[o_other]["basis"] == "other_matching_record"
    assert by_id[o_other]["prior_refs"] == [_dump(uncited)]
    assert by_id[n_unrelated]["state"] == "not_addressed"
    assert by_id[n_unrelated]["basis"] == "no_evidence_finding"
    assert by_id[n_unrelated]["lead_id"] is None and by_id[n_unrelated]["prior_refs"]
    notes_row = by_id["notes"]
    assert (notes_row["state"], notes_row["basis"]) == ("already_recorded", "note_mentions_query")
    assert notes_row["prior"]["span_start"] is not None and notes_row["evidence_refs"]
    # Both sides are named on every comparison; each row's refs are of this case.
    for r in rec["rows"]:
        if r["state"] != "not_addressed":
            assert r["lead_id"] and r["prior"] and r["evidence_refs"]
        assert all(x["case_id"] == case_id for x in (*r["evidence_refs"], *r["prior_refs"]))
    assert rec["n_prior_records"] == 5 and rec["prior_records_digest"]
    assert [c["outcome"] for c in rec["notes_tool_calls"]] == ["ok", "ok"]

    # Copies counted as independent support: two cited artifacts the pass found to be one text.
    v2 = drafts[0]
    assert isinstance(v2, LeadDraftV2)
    texts = [o for o in v2.observations if o.field == "text" and o.span]
    a, b = texts[0], texts[1]
    assert a.span is not None and b.span is not None
    same = b.model_copy(
        update={"span": b.span.model_copy(update={"view_sha256": a.span.view_sha256})}
    )
    copied = v2.model_copy(
        update={"observations": tuple(same if o is b else o for o in v2.observations)}
    )
    by_aid = {r.artifact_id(): r for r in v2.observed_facts}
    prior = PriorRecordRef(
        kind="finding",
        record_id="a" * 32,
        revision=1,
        refs=(by_aid[a.artifact_id], by_aid[b.artifact_id]),
        content_sha256="0" * 64,
    )
    got = _compare(copied, prior, set())
    assert got is not None and got[:2] == ("contradicted", "copies_counted_independent")
    assert _compare(v2, prior, set()) is not None
    assert _compare(v2, prior, set())[:2] == ("already_recorded", "shared_citation")  # type: ignore[index]


def test_a_changed_case_or_a_missing_model_stops_the_reconciliation(
    cc: TestClient, case_id: str
) -> None:
    svc, store = _app(cc)
    job_id = _job(cc, case_id)
    assert _authorize(cc, case_id, job_id).status_code == 200
    job = InvestigationJob.model_validate(cc.get(_base(case_id, job_id)).json()["job"])
    freeze = EvidencePassFreeze.model_validate(_review(cc, case_id, job_id)["freeze"])
    auth = NotesAuthorization.model_validate(_review(cc, case_id, job_id)["authorization"])
    drafts = _drafts(store, case_id, job_id)
    reader = _record_reader(store, case_id, job_id)

    # A local model with no bound runtime fails explicitly: no fallback.
    unbound = LocalModelReconciler("http://127.0.0.1:9", "rev")
    with pytest.raises(AgentUnavailable):
        unbound.reconcile(
            job,
            freeze,
            drafts,
            InvestigationTools(svc, store, job),
            NotesTools(store, job, freeze.freeze_digest, auth, reader),
        )
    with pytest.raises(ValueError):
        LocalModelReconciler("http://example.org:9", "rev")
    out = run_reconciliation(svc, store, job, freeze, drafts, auth, reader, agent=unbound)
    assert (out.status, out.reason, out.rows) == ("failed", "agent_unavailable", ())

    # The case changed after the freeze: the second pass reads nothing past the pin.
    assert cc.delete(f"/v1/cases/{case_id}/files/E6").status_code in (200, 204)
    rec = _reconcile(cc, case_id, job_id)
    assert (rec["status"], rec["reason"], rec["rows"]) == ("inconclusive", "snapshot_changed", [])
    assert rec["notes_tool_calls"][0]["outcome"] == "refused_snapshot_changed"


def test_query_terms_drop_operators() -> None:
    assert query_terms('alpha AND "beta gamma" OR not delta') == ["alpha", "beta", "gamma", "delta"]
    assert query_terms("((( )))") == []
