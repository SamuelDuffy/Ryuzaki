"""Investigation jobs (AI-1): scope, budgets, snapshot pinning and baseline determinism on the
Harbour Dispatch demo case. Synthetic only.

Search terms are read from the fixture at test time and never written here (CLAUDE.md rule 4);
no demo message text may appear in any response, the audit trail or the logs.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import re
from collections import Counter
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.cases import CaseStore
from ryuzaki_api.investigation_model import LocalModelAgent
from ryuzaki_api.investigation_tools import InvestigationTools, SnapshotChanged
from ryuzaki_api.settings import Settings
from ryuzaki_core.schemas.artifacts import ArtifactRef, MessageLocator
from ryuzaki_core.schemas.investigation import (
    AgentSpec,
    InvestigationBudget,
    InvestigationJob,
    InvestigationObjective,
)
from ryuzaki_core.schemas.local_model import AnsweredBy, ChatResponse, ToolCall

from .conftest import FakeClock
from .fake_model_server import REVISION, synthetic_model

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "tests" / "fixtures" / "synthetic_only" / "harbour_demo"
EXP: dict[str, Any] = json.loads((DEMO / "expected.json").read_text(encoding="utf-8"))
QUESTION = "Which exhibits record the planted term, and do they corroborate each other?"


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _texts(fid: str) -> list[str]:
    doc = json.loads((DEMO / EXP["exhibits"][fid]["filename"]).read_text(encoding="utf-8"))
    key = "content" if fid in ("E1", "E6") else "text"
    return [m[key] for m in doc["messages"] if isinstance(m.get(key), str)]


def _term() -> str:
    """A word of 7+ letters used in both E1 and E2 messages (most frequent, then alphabetical):
    read from the fixture, so no evidence term is committed in this test."""
    words = {
        fid: Counter(w.casefold() for t in _texts(fid) for w in re.findall(r"[A-Za-z]{7,}", t))
        for fid in ("E1", "E2")
    }
    both = [(w, n + words["E2"][w]) for w, n in words["E1"].items() if w in words["E2"]]
    assert both, "the demo fixture has no shared long word"
    return str(sorted(both, key=lambda x: (-x[1], x[0]))[0][0])


TEXTS = sorted({t for fid in ("E1", "E2", "E6") for t in _texts(fid) if len(t) > 20})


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
    seen: list[str] = []
    request = c.request

    def recording(method: str, url: Any, *args: Any, **kwargs: Any) -> Any:
        r = request(method, url, *args, **kwargs)
        seen.append(r.text)
        return r

    c.request = recording  # type: ignore[method-assign]
    caplog.set_level(logging.DEBUG)
    yield c
    blob = "\n".join(seen) + (tmp_path / "audit.jsonl").read_text(encoding="utf-8")
    assert not [t for t in TEXTS if t in blob], "message text in a payload or the audit trail"
    assert not [t for t in TEXTS if t in caplog.text], "message text in the logs"
    assert _term() not in caplog.text and _term() not in (tmp_path / "audit.jsonl").read_text()


@pytest.fixture
def case_id(cc: TestClient) -> str:
    return str(_load("seed_demo_case").seed_case(cc))


def _create(c: TestClient, case_id: str, **body: Any) -> dict[str, Any]:
    r = c.post(f"/v1/cases/{case_id}/investigations", json={"question": QUESTION, **body})
    assert r.status_code == 201, r.text
    out: dict[str, Any] = r.json()
    return out


def _run(c: TestClient, case_id: str, job_id: str) -> dict[str, Any]:
    r = c.post(f"/v1/cases/{case_id}/investigations/{job_id}/run")
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    out: dict[str, Any] = r.json()
    return out


def _leads(c: TestClient, case_id: str, job_id: str) -> list[dict[str, Any]]:
    r = c.get(f"/v1/cases/{case_id}/investigations/{job_id}/leads")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["verification"] == "Draft, not verified"
    leads: list[dict[str, Any]] = body["leads"]
    return leads


def _refs(lead: dict[str, Any]) -> list[dict[str, Any]]:
    return [*lead["observed_facts"], *lead["supporting_refs"], *lead["contrary_refs"]]


# -- the baseline on the Harbour demo -----------------------------------------------------------


def test_baseline_drafts_leads_with_supporting_and_contrary_refs(
    cc: TestClient, case_id: str
) -> None:
    out = _create(cc, case_id, queries=[_term()])
    job = out["job"]
    assert job["authorized_exhibits"] == ["E1", "E2", "E3", "E4", "E5", "E6"]
    assert job["agent"] == {
        "kind": "deterministic_baseline",
        "version": "search-rules-v2",
        "model_revision": None,
    }
    assert out["run"] is None and out["current"] and out["verification"] == "Draft, not verified"

    run = _run(cc, case_id, job["job_id"])["run"]
    assert run["status"] == "completed" and run["inconclusive_reason"] is None
    tools = [c["tool"] for c in run["tool_calls"]]
    assert tools[:2] == ["search", "artifact_lookup"] and "timeline" in tools
    assert all(c["outcome"] == "ok" for c in run["tool_calls"])
    assert run["spend"]["n_tool_calls"] == len(tools)
    assert run["spend"]["n_records_returned"] == sum(
        c["n_records_returned"] for c in run["tool_calls"]
    )
    # The tool-call log carries counts and digests only.
    assert all(
        set(c)
        == {
            "seq",
            "tool",
            "tool_schema_version",
            "params_sha256",
            "exhibits",
            "outcome",
            "n_records_returned",
            "n_bytes_returned",
            "result_digest",
        }
        for c in run["tool_calls"]
    )

    leads = _leads(cc, case_id, job["job_id"])
    assert len(leads) == run["n_leads"] == 1
    lead = leads[0]
    assert lead["status"] == "draft" and lead["question"] == QUESTION
    assert (
        len(lead["supporting_refs"]) >= 2
        and len({r["file_id"] for r in lead["supporting_refs"]}) >= 2
    )
    assert lead["contrary_refs"], "co-temporal non-matching records are listed as contrary"
    sup = {json.dumps(r, sort_keys=True) for r in lead["supporting_refs"]}
    assert not sup & {json.dumps(r, sort_keys=True) for r in lead["contrary_refs"]}
    assert all(r["case_id"] == case_id for r in _refs(lead))
    # Every supporting ref resolves in the case (RP01).
    for ref in lead["supporting_refs"]:
        r = cc.post(f"/v1/cases/{case_id}/artifacts/resolve", json={"ref": ref})
        assert r.status_code == 200, r.text

    hist = cc.get(f"/v1/cases/{case_id}/history").json()["events"]
    names = [e["event"] for e in hist]
    assert "investigation_job_created" in names and "investigation_job_run" in names

    # A job runs once.
    r = cc.post(f"/v1/cases/{case_id}/investigations/{job['job_id']}/run")
    assert r.status_code == 409 and r.json()["code"] == "investigation_already_run"


def test_baseline_is_deterministic(cc: TestClient, case_id: str) -> None:
    def once() -> tuple[list[Any], list[Any]]:
        job = _create(cc, case_id, queries=[_term(), "~harb*"])["job"]
        run = _run(cc, case_id, job["job_id"])["run"]
        leads = [
            {k: v for k, v in x.items() if k not in ("job_id", "created_offset_ms")}
            for x in _leads(cc, case_id, job["job_id"])
        ]
        return [{k: v for k, v in c.items()} for c in run["tool_calls"]], leads

    a, b = once(), once()
    assert a == b and a[1]


def test_scope_limits_every_read_to_the_authorized_exhibits(cc: TestClient, case_id: str) -> None:
    job = _create(cc, case_id, queries=[_term()], exhibits=["E2"])["job"]
    run = _run(cc, case_id, job["job_id"])["run"]
    assert all(set(c["exhibits"]) <= {"E2"} for c in run["tool_calls"])
    leads = _leads(cc, case_id, job["job_id"])
    assert leads
    for lead in leads:
        assert {r["file_id"] for r in _refs(lead)} == {"E2"}

    r = cc.post(
        f"/v1/cases/{case_id}/investigations", json={"question": QUESTION, "exhibits": ["E99"]}
    )
    assert r.status_code == 422 and r.json()["code"] == "unknown_file"


def test_no_hits_and_no_queries_are_inconclusive(cc: TestClient, case_id: str) -> None:
    job = _create(cc, case_id, queries=["zzqxjv"])["job"]
    run = _run(cc, case_id, job["job_id"])["run"]
    assert (run["status"], run["inconclusive_reason"], run["n_leads"]) == (
        "inconclusive",
        "no_hits",
        0,
    )

    r = cc.post(f"/v1/cases/{case_id}/investigations", json={"question": "Who?"})
    run = _run(cc, case_id, r.json()["job"]["job_id"])["run"]
    assert (run["status"], run["inconclusive_reason"]) == ("inconclusive", "no_queries")
    assert run["tool_calls"] == []


def test_budgets_stop_the_run(cc: TestClient, case_id: str) -> None:
    budget = {
        "max_tool_calls": 1,
        "max_records_returned": 1000,
        "max_bytes_returned": 10**6,
        "max_wall_ms": 60000,
    }
    job = _create(cc, case_id, queries=[_term()], budget=budget)["job"]
    run = _run(cc, case_id, job["job_id"])["run"]
    assert run["status"] == "budget_exhausted" and run["inconclusive_reason"] == "budget_exhausted"
    assert [c["outcome"] for c in run["tool_calls"]] == ["ok", "refused_budget"]
    assert run["spend"]["n_refused"] == 1

    budget = {
        "max_tool_calls": 50,
        "max_records_returned": 3,
        "max_bytes_returned": 10**6,
        "max_wall_ms": 60000,
    }
    job = _create(cc, case_id, queries=[_term()], budget=budget)["job"]
    run = _run(cc, case_id, job["job_id"])["run"]
    assert run["spend"]["n_records_returned"] <= 3
    assert run["status"] == "budget_exhausted"


def test_a_changed_snapshot_stops_the_job_before_any_read(cc: TestClient, case_id: str) -> None:
    job = _create(cc, case_id, queries=[_term()])["job"]
    # Another exhibit changes the snapshot after the job was pinned.
    raw = (DEMO / EXP["exhibits"]["E2"]["filename"]).read_bytes()
    r = cc.post(
        f"/v1/cases/{case_id}/files",
        files={"file": ("again.json", raw, "application/json")},
        data={"file_id": "E7"},
    )
    assert r.status_code in (200, 201), r.text
    out = _run(cc, case_id, job["job_id"])
    run = out["run"]
    assert not out["current"]
    assert (run["status"], run["inconclusive_reason"], run["n_leads"]) == (
        "inconclusive",
        "snapshot_changed",
        0,
    )
    assert [c["outcome"] for c in run["tool_calls"]] == ["refused_snapshot_changed"]
    assert run["spend"]["n_records_returned"] == 0


def test_local_model_agent_is_off_by_default(cc: TestClient, case_id: str) -> None:
    r = cc.post(
        f"/v1/cases/{case_id}/investigations",
        json={"question": QUESTION, "agent_kind": "local_model"},
    )
    assert r.status_code == 422 and r.json()["code"] == "agent_disabled"
    assert cc.get(f"/v1/cases/{case_id}/investigations").json()["model_agent_enabled"] is False


def test_configured_local_model_without_runtime_fails_explicitly(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    registry, models, _w = synthetic_model(tmp_path)
    c = make_client(
        settings=Settings(
            cases_dir=tmp_path / "store",
            investigation_model_endpoint="http://127.0.0.1:9",  # nothing listens here
            investigation_model_revision=REVISION,
            model_registry_path=registry,
            models_dir=models,
        )
    )
    case_id = str(_load("seed_demo_case").seed_case(c))
    job = _create(c, case_id, agent_kind="local_model")["job"]
    assert job["agent"]["model_revision"] == REVISION
    run = _run(c, case_id, job["job_id"])["run"]
    assert (run["status"], run["inconclusive_reason"], run["tool_calls"]) == (
        "failed",
        "agent_unavailable",
        [],
    )


# -- the tools directly ---------------------------------------------------------------------------


def _job(
    case_id: str, snapshot_id: str, exhibits: tuple[str, ...], calls: int = 20
) -> InvestigationJob:
    return InvestigationJob(
        job_id="f" * 32,
        case_id=case_id,
        snapshot_id=snapshot_id,
        authorized_exhibits=exhibits,
        agent=AgentSpec(kind="deterministic_baseline", version="test"),
        budget=InvestigationBudget(
            max_tool_calls=calls,
            max_records_returned=500,
            max_bytes_returned=10**6,
            max_wall_ms=60000,
        ),
        objective=InvestigationObjective(question="q"),
        created_at="2026-01-01T00:00:00Z",
    )


def test_tools_refuse_out_of_scope_and_other_case_reads(cc: TestClient, case_id: str) -> None:
    app = cc.app
    svc = app.state.services  # type: ignore[attr-defined]
    store: CaseStore = app.state.cases  # type: ignore[attr-defined]
    snap = cc.get(f"/v1/cases/{case_id}/manifest").json()["snapshot"]["snapshot_id"]
    tools = InvestigationTools(svc, store, _job(case_id, snap, ("E1",)))

    assert tools.search(_term(), ["E2"]).outcome == "refused_out_of_scope"
    assert (
        tools.timeline(
            datetime(2026, 3, 1, tzinfo=UTC), datetime(2026, 4, 1, tzinfo=UTC), ["E3"]
        ).outcome
        == "refused_out_of_scope"
    )
    found = tools.search(_term())
    assert found.ok and found.data is not None
    assert {h.ref.file_id for h in found.data.hits} == {"E1"}
    ref = found.data.hits[0].ref
    foreign = ArtifactRef(**{**ref.model_dump(), "case_id": "0" * 32})
    assert tools.artifact_lookup([foreign]).outcome == "refused_other_case"
    e2 = ArtifactRef(
        **{**ref.model_dump(), "file_id": "E2", "locator": MessageLocator(row_index=0)}
    )
    assert tools.artifact_lookup([e2]).outcome == "refused_out_of_scope"
    looked = tools.artifact_lookup([ref])
    assert (
        looked.ok
        and looked.data is not None
        and looked.data.rows[0].artifact_id == ref.artifact_id()
    )
    assert tools.search("(((").outcome == "invalid_request"

    outcomes = [c.outcome for c in tools.calls]
    assert outcomes == [
        "refused_out_of_scope",
        "refused_out_of_scope",
        "ok",
        "refused_other_case",
        "refused_out_of_scope",
        "ok",
        "invalid_request",
    ]
    assert [c.n_records_returned for c in tools.calls if c.outcome.startswith("refused")] == [
        0,
        0,
        0,
        0,
    ]

    # A pinned snapshot that is not the case's: the first read is refused and stops the agent.
    stale = InvestigationTools(svc, store, _job(case_id, "1" * 32, ("E1",)))
    with pytest.raises(SnapshotChanged):
        stale.search(_term())
    assert [c.outcome for c in stale.calls] == ["refused_snapshot_changed"]


ANSWERED = AnsweredBy(
    runtime="llama_cpp",
    runtime_version="test",
    reported_model="synthetic",
    model_id="synthetic-org/Synthetic-GGUF",
    revision="1" * 40,
    weights_sha256="0" * 64,
)


def test_a_local_model_adapter_uses_the_same_tools(cc: TestClient, case_id: str) -> None:
    app = cc.app
    svc = app.state.services  # type: ignore[attr-defined]
    store: CaseStore = app.state.cases  # type: ignore[attr-defined]
    snap = cc.get(f"/v1/cases/{case_id}/manifest").json()["snapshot"]["snapshot_id"]
    job = _job(case_id, snap, ("E1", "E2"))
    script = [
        [ToolCall(call_id="a", name="search", arguments={"query": _term(), "exhibits": ["E4"]})],
        [ToolCall(call_id="b", name="submit_leads", arguments={"leads": []})],
    ]

    class Scripted:
        def chat(self, messages: Any, tools: Any, budget: Any) -> ChatResponse:
            return ChatResponse(
                content="",
                tool_calls=tuple(script.pop(0)),
                finish_reason="tool_calls",
                answered_by=ANSWERED,
                latency_ms=0,
            )

    agent = LocalModelAgent("1" * 40, Scripted())
    tools = InvestigationTools(svc, store, job)
    out = agent.run(job, tools)
    # The model cannot widen its scope: the tools refuse the read and log the refusal.
    assert [c.outcome for c in tools.calls] == ["refused_out_of_scope"]
    assert out.inconclusive_reason == "no_hits" and out.leads == []
