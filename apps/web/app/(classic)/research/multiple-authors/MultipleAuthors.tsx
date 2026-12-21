"use client";

// Settings > Methods and validation > Multiple authors (Phase 06, EXPERIMENTAL research
// diagnostic). Every number is a value of Codex's phase06_followup/results.json as the API passes
// it through (GET /v1/research/phase06); nothing is derived here except which of two values from
// the file is larger. The HANDOFF Withhold gate is shown beside them. An absent or malformed file
// is "unavailable", with no number. Nothing on this page enters a case.
import { useEffect, useState } from "react";
import { boundariesApi, type Phase06Metric, type Phase06Research, type Phase06Slice } from "@/lib/api/boundaries";
import { AvailabilityState, DataTable, ExperimentalNotice, Facts, Panel, type Column } from "@/components/ui";

const MODEL: Record<string, string> = {
  context: "Contextual classifier",
  logistic: "Adjacent logistic",
  style_only: "Contextual, style features only (shortcut control)",
  all_boundary: "All-boundary control",
  no_boundary: "No-boundary control",
};
const REASON: Record<string, string> = {
  not_found: "The results file is not present on this computer.",
  malformed: "The results file could not be read as the expected results.",
  too_large: "The results file is larger than expected and was not read.",
};
const SLICE: Record<string, string> = { pooled: "Pooled", easy: "Easy", medium: "Medium", hard: "Hard" };

/** A value from the file at 4 places, the full value in the title. */
function V({ x }: { x: number | null | undefined }) {
  if (x == null) return <>–</>;
  return <span title={String(x)}>{Number.isInteger(x) ? x.toLocaleString("en-GB") : x.toFixed(4)}</span>;
}
const metric = (s: Phase06Slice, m: string): Phase06Metric | undefined => s.metrics.find((x) => x.model === m);
const interval = (ci: readonly number[]) => (
  <>
    [<V x={ci[0]} />, <V x={ci[1]} />]
  </>
);

export function MultipleAuthors() {
  const [data, setData] = useState<Phase06Research | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    boundariesApi
      .research()
      .then((r) => live && setData(r))
      .catch((e: unknown) => live && setError(e instanceof Error ? e.message : "Could not load."));
    return () => {
      live = false;
    };
  }, []);

  const f1Cols: Column<Phase06Slice>[] = [
    { id: "s", header: "Slice", cell: (s) => SLICE[s.name] ?? s.name },
    { id: "d", header: "Documents", cell: (s) => <V x={s.documents} />, align: "end" },
    { id: "c", header: "Source components", cell: (s) => <V x={s.components} />, align: "end" },
    { id: "cf", header: "Contextual F1", cell: (s) => <V x={metric(s, "context")?.f1} />, align: "end" },
    { id: "lf", header: "Logistic F1", cell: (s) => <V x={metric(s, "logistic")?.f1} />, align: "end" },
    { id: "of", header: "Style-only F1", cell: (s) => <V x={metric(s, "style_only")?.f1} />, align: "end" },
    { id: "af", header: "All-boundary F1", cell: (s) => <V x={metric(s, "all_boundary")?.f1} />, align: "end" },
    { id: "ci", header: "Contextual − logistic, paired 95% interval", cell: (s) => interval(s.context_minus_logistic_ci95), nowrap: true },
    { id: "ca", header: "Contextual − all-boundary, paired 95% interval", cell: (s) => interval(s.context_minus_all_boundary_ci95), nowrap: true },
    {
      id: "n",
      header: "Against the all-boundary control",
      cell: (s) => {
        const c = metric(s, "context")?.f1;
        const a = metric(s, "all_boundary")?.f1;
        if (c == null || a == null) return "–";
        return c < a ? "Contextual F1 below the control" : "Contextual F1 above the control";
      },
    },
  ];
  type Row = Phase06Metric & { slice: string };
  const rows: Row[] = (data?.slices ?? []).flatMap((s) => s.metrics.map((m) => ({ ...m, slice: s.name })));
  const countCols: Column<Row>[] = [
    { id: "s", header: "Slice", cell: (r) => SLICE[r.slice] ?? r.slice },
    { id: "m", header: "Rule", cell: (r) => MODEL[r.model] ?? r.model },
    { id: "t", header: "Transitions", cell: (r) => <V x={r.transitions} />, align: "end" },
    { id: "tp", header: "True boundaries", cell: (r) => <V x={r.truth_positive} />, align: "end" },
    { id: "pp", header: "Predicted", cell: (r) => <V x={r.predicted_positive} />, align: "end" },
    { id: "h", header: "Correct", cell: (r) => <V x={r.true_positive} />, align: "end" },
    { id: "f", header: "F1", cell: (r) => <V x={r.f1} />, align: "end" },
    { id: "a", header: "Accuracy", cell: (r) => <V x={r.accuracy} />, align: "end" },
  ];
  const parts = (d: Record<string, number> | undefined) =>
    Object.entries(d ?? {})
      .map(([k, n]) => `${k} ${n.toLocaleString("en-GB")}`)
      .join(", ") || "–";

  return (
    <div data-testid="multiple-authors" style={{ display: "grid", gap: "var(--sp-4)" }}>
      <h1>Multiple authors</h1>
      <p className="hint">Codex’s Phase 06 boundary research, read-only. It never enters a case: the case module records only your own boundary marks.</p>
      <ExperimentalNotice gate="A sentence-level benchmark result that has not met the release gate below: no boundary prediction or multi-author conclusion is enabled in a case." />

      <Panel title="Release gate" titleId="p06-gate-h">
        {data?.gate.status === "available" ? (
          <Facts
            items={[
              ["Withhold", <span key="w" data-testid="withhold">{data.gate.withhold}</span>],
              ["Build now", data.gate.build_now ?? "–"],
              ["Source", data.gate.source],
            ]}
          />
        ) : (
          <AvailabilityState kind="unavailable" inline title="The research handoff is unavailable." data-testid="gate-unavailable">
            The release gate could not be read from the handoff file, so nothing here may be relied on.
          </AvailabilityState>
        )}
      </Panel>

      {error && (
        <AvailabilityState kind="error" title="The research results could not be read." role="alert">
          {error}
        </AvailabilityState>
      )}
      {!data && !error && <AvailabilityState kind="loading" title="Reading the results file…" />}
      {data?.status === "unavailable" && (
        <AvailabilityState kind="unavailable" title="Phase 06 results: unavailable" data-testid="results-unavailable" data-state="unavailable">
          {REASON[data.reason ?? ""] ?? "The results file could not be read."} Expected at {data.source} in the forensic research folder.
        </AvailabilityState>
      )}

      {data?.status === "available" && (
        <>
          <Panel title="Boundary F1 by slice" titleId="p06-f1-h" meta={`from ${data.source}`} flush>
            <DataTable caption="Contextual and logistic boundary F1 with paired intervals and controls" hideCaption columns={f1Cols} rows={data.slices ?? []} rowKey={(s) => s.name} rowAttrs={(s) => ({ "data-slice": s.name })} />
          </Panel>
          <Panel title="Counts and controls" titleId="p06-counts-h" meta="every rule, every slice" flush>
            <DataTable caption="Transitions, boundaries and accuracy per rule, including the no-boundary and all-boundary controls" hideCaption columns={countCols} rows={rows} rowKey={(r) => `${r.slice}.${r.model}`} maxHeight="480px" />
          </Panel>
          <Panel title="Sample and exclusions" titleId="p06-sample-h">
            <Facts
              items={[
                ["Documents by partition", parts(data.split_counts)],
                ["Excluded as cross-partition duplicates", parts(data.duplicate_exclusions)],
                ["Cross-partition duplicate components", <V key="c" x={data.cross_partition_components} />],
                ["Excluded from the archive", parts(data.archive_exclusions)],
                ["Protocol SHA-256", <code key="p">{data.protocol_sha256}</code>],
                ["Archive SHA-256", <code key="a">{data.archive_sha256}</code>],
                ["Results file SHA-256", <code key="f">{data.file_sha256}</code>],
              ]}
            />
            <p className="hint">
              Sample sizes are documents and duplicate-connected source components; writer and source independence is not verified by this benchmark.
            </p>
          </Panel>
        </>
      )}
    </div>
  );
}
