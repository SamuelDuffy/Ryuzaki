"use client";

// ER03: one fragility run as a panel: its EXPERIMENTAL notice when it re-ran an experimental
// method (plane measurement), the baseline and each perturbation against the declared tolerance,
// and the baseline by exhibit. Selecting a row opens its driving exhibit in the inspector.
import type { FragilityRun, FragilityRunOut, PerturbationOutcome } from "@/lib/api/fragility";
import { moduleById } from "@/lib/modules/registry";
import { Button, DataTable, ExperimentalNotice, HelpTip, Panel, Timestamp, type Column } from "@/components/ui";
import { Provenance, examClass as x } from "../examine/ExamParts";
import { ANALYSIS, VERDICT, eligibleText, num, outcomeText, perturbationText, signed } from "./fragilityText";
import f from "./fragility.module.css";

export type RunRow = { key: string; label: string; p: PerturbationOutcome | null };
type Part = FragilityRun["baseline"]["parts"][number];

export function RunPanel({
  out,
  tz,
  busy,
  activeKey,
  onActive,
  onOpenExhibit,
  onRerun,
}: {
  out: FragilityRunOut;
  tz: string;
  busy: boolean;
  activeKey: string | null;
  onActive: (row: RunRow | null) => void;
  onOpenExhibit: (fileId: string) => void;
  onRerun: (r: FragilityRun) => void;
}) {
  const run = out.run;
  const unit = run.plan.tolerance.unit;
  const tol = `±${num(run.plan.tolerance.absolute, unit)} ${unit}`;
  const title = ANALYSIS[run.plan.input.analysis] ?? run.plan.input.analysis;
  const base = run.baseline;
  const rows: RunRow[] = [
    { key: `${run.run_id}:base`, label: "Baseline", p: null },
    ...run.perturbations.map((p, i) => ({ key: `${run.run_id}:${i}`, label: perturbationText(p.perturbation), p })),
  ];
  const cols: Column<RunRow>[] = [
    { id: "run", header: "Run", cell: (r) => <b className={f.what}>{r.label}</b>, width: "24%" },
    { id: "res", header: "Result", cell: (r) => outcomeText(r.p ? r.p.outcome : base) },
    { id: "chg", header: "Change", cell: (r) => (r.p?.change != null ? signed(r.p.change, unit) : "–"), align: "end", width: "116px" },
    {
      id: "vs",
      header: `Versus ${tol}`,
      cell: (r) => (r.p ? <span className={r.p.verdict === "within_tolerance" ? undefined : f.moved}>{VERDICT[r.p.verdict]}</span> : "–"),
      width: "150px",
    },
    {
      id: "drv",
      header: "Driving exhibit",
      cell: (r) => {
        const d = r.p?.driver;
        if (!d) return "–";
        return (
          <span className={x.cellControls}>
            <Button small variant="ghost" aria-label={`Open ${d.file_id} in Evidence`} onClick={() => onOpenExhibit(d.file_id)}>
              {d.file_id}
            </Button>
            {d.point_id && <span>control {d.point_id}</span>}
          </span>
        );
      },
      width: "150px",
    },
    { id: "el", header: "Eligible", cell: (r) => eligibleText(r.p ? r.p.outcome : base), width: "20%" },
  ];
  const partCols: Column<Part>[] = [
    {
      id: "ex",
      header: "Exhibit",
      cell: (p) => (
        <Button small variant="ghost" onClick={() => onOpenExhibit(p.file_id)}>
          {p.file_id}
        </Button>
      ),
      width: "90px",
    },
    { id: "st", header: "Status", cell: (p) => `${p.status}${p.reasons.length ? ` (${p.reasons.join(", ").replaceAll("_", " ")})` : ""}` },
    { id: "v", header: "Value", cell: (p) => (p.value != null ? num(p.value, unit) : "–"), align: "end", width: "100px" },
    { id: "w", header: "Weight share", cell: (p) => (p.weight_share != null ? p.weight_share.toFixed(3) : "–"), align: "end", width: "120px" },
    { id: "c", header: "Part of result", cell: (p) => (p.status === "included" ? num(p.contribution, unit) : "–"), align: "end", width: "120px" },
  ];
  const measureGate = moduleById("media")?.status.gate ?? "Measurements on a declared plane; uncalibrated without a declared reference.";

  return (
    <Panel
      title={title}
      titleId={`fr-${run.run_id}`}
      data-run={run.run_id}
      meta={
        <span className={f.meta}>
          <Timestamp value={run.created_at} zone={tz} />
          <span>tolerance {tol}</span>
          <span>
            {run.n_beyond_tolerance} of {run.perturbations.length} beyond
            {run.n_status_changed > 0 ? `, ${run.n_status_changed} withheld in one run only` : ""}
          </span>
        </span>
      }
      actions={
        <Button small icon="reset" disabled={busy} onClick={() => onRerun(run)}>
          Rerun
        </Button>
      }
    >
      <div className={f.body}>
        {run.experimental && <ExperimentalNotice gate={measureGate}>A rerun of an experimental measurement: fragility does not validate it.</ExperimentalNotice>}
        {!out.current && <p className={x.error}>The case changed since this run: its inputs may differ now. Rerun to compare.</p>}
        <div className={f.cells}>
          <DataTable
            caption={`${title}: baseline and perturbations`}
            hideCaption
            columns={cols}
            rows={rows}
            rowKey={(r) => r.key}
            rowLabel={(r) => r.label}
            rowAttrs={(r) => ({ "data-verdict": r.p?.verdict })}
            activeKey={activeKey}
            onActiveChange={(_k, r) => onActive(r)}
          />
        </div>
        <h3 className={f.sub}>
          Baseline by exhibit
          <HelpTip title="Baseline by exhibit">
            Each exhibit&apos;s part of the baseline.
            {run.plan.input.analysis === "plane_measurement" && " Views are combined by inverse-variance weighting and treated as independent (they share a scene and an examiner)."}
          </HelpTip>
        </h3>
        <DataTable caption={`${title}: baseline by exhibit`} hideCaption columns={partCols} rows={base.parts} rowKey={(p) => p.file_id} />
        <Provenance
          items={[
            ["Analysis", <span key="a" className={x.mono}>{run.adapter_revision}</span>],
            ["Plan", <span key="p" className={x.mono}>{run.plan_id.slice(0, 12)}</span>],
            ["Snapshot", <span key="s" className={x.mono}>{run.snapshot_id.slice(0, 12)}</span>],
          ]}
        />
      </div>
    </Panel>
  );
}
