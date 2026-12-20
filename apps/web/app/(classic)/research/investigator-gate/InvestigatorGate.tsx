"use client";

// AI-GATE: the investigator release gate, read from a committed gate run
// (artifacts/runs/investigator_gate-*/report.json, written by
// `scripts/eval_investigator.py gate-run`). Every number is a <Num> whose data-source names the
// file and the JSON path it came from; a missing file or value is "unavailable", never a guess.
import { useEffect, useMemo, useState } from "react";
import { research, runPath, type ResearchRun } from "@/lib/research";
import { Loading } from "../ui";
import { FILE, GateRun, PREFIXES, type Report } from "./sections";

function latestGateRun(runs: ResearchRun[]): string | null {
  const ids = runs
    .filter((r) => PREFIXES.some((p) => r.run_id.startsWith(p)) && r.files.includes(FILE))
    .map((r) => r.run_id)
    // The id carries the UTC creation stamp after the split: sort on it, not on the split.
    .sort((a, b) => a.split("-").slice(2).join("-").localeCompare(b.split("-").slice(2).join("-")));
  return ids.at(-1) ?? null;
}

export function InvestigatorGate() {
  const [runId, setRunId] = useState<string | null | undefined>(undefined);
  const [report, setReport] = useState<Report | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    research
      .listRuns()
      .then((r) => live && setRunId(latestGateRun(r.runs)))
      .catch((e: unknown) => live && setError(e instanceof Error ? e.message : "The runs could not be listed."));
    return () => {
      live = false;
    };
  }, []);

  useEffect(() => {
    if (!runId) return;
    let live = true;
    research
      .runFile<Report>(runId, FILE)
      .then((rep) => live && setReport(rep))
      .catch((e: unknown) => live && setError(e instanceof Error ? e.message : "The run could not be read."));
    return () => {
      live = false;
    };
  }, [runId]);

  const src = useMemo(() => (runId ? runPath(runId, FILE) : ""), [runId]);
  const at = (path: string) => `${src}#${path}`;

  return (
    <>
      <h1>
        Investigator release gate <span className="tag">EXPERIMENTAL</span>
      </h1>
      <p className="hint">
        Agent-drafted leads stay drafts: a model agent is piloted only when a held-out run meets the predeclared gate
        (<code>release_gate.yaml</code>). The decision below is read from the committed run.
      </p>
      {error && (
        <p role="status" data-testid="gate-unavailable">
          Unavailable: {error}
        </p>
      )}
      {!error && runId === undefined && <Loading what="the gate run" />}
      {!error && runId === null && (
        <p role="status" data-testid="gate-unavailable">
          Unavailable: no committed investigator gate run under artifacts/runs.
        </p>
      )}
      {runId && !report && !error && <Loading what="the gate run" />}
      {runId && report && <GateRun report={report} at={at} src={src} />}
    </>
  );
}

