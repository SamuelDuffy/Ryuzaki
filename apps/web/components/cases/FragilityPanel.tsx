"use client";

// ER03: the Fragility section of the Overview tab. Each stored run re-ran one supported
// analysis (BT04 plane measurement, experimental; timeline counts) under exclusions and
// parameter changes declared before it started. One labelled table per run: the baseline,
// then each perturbation with its result, its change against the declared tolerance, and the
// exhibit (and input) that drove the change, which opens in the Evidence tab. Descriptive
// derived measurements only: a change beyond tolerance is never a conclusion.
import { expectKeys } from "@/lib/api/shape";
import { useCallback, useEffect, useState } from "react";
import { errorText } from "@/lib/api/client";
import {
  fragilityApi,
  type AnalysisOutcome,
  type FragilityRun,
  type FragilityRunOut,
  type FragilityRunRequest,
  type Perturbation,
  type PerturbationOutcome,
} from "@/lib/api/fragility";
import { zoneName } from "@/lib/caseScope";
import type { Workspace } from "./workspace";
import e from "./evidence.module.css";
import f from "./fragility.module.css";
import m from "./modules.module.css";
import v from "./caseView.module.css";

type Go = Workspace["go"];

const ANALYSIS: Record<string, string> = {
  plane_measurement: "Plane measurement across views",
  timeline_counts: "Timeline counts",
};

const VERDICT: Record<PerturbationOutcome["verdict"], string> = {
  within_tolerance: "Within",
  beyond_tolerance: "Beyond",
  status_changed: "Withheld in one run only",
  not_comparable: "Withheld in both",
};

const REASON: Record<string, string> = {
  no_view_measured: "no view measured the length",
  view_abstained: "a view withheld its length",
  view_excluded: "a view left out",
  no_dated_record: "no dated record",
  source_unavailable: "an exhibit could not be read",
  too_many_buckets: "too many buckets",
  invalid_timezone: "not an IANA zone",
};

function perturbationText(p: Perturbation): string {
  switch (p.kind) {
    case "exclude_exhibit":
      return `Leave out ${p.file_id}`;
    case "exclude_control":
      return `Leave out control ${p.point_id} of ${p.file_id}`;
    case "placement_sigma":
      return `Placement ${p.value_px} px in ${p.file_id ?? "every view"}`;
    case "timezone":
      return `Zone ${zoneName(p.timezone)}`;
    case "include_assumed":
      return p.value ? "Count assumed times" : "Explicit times only";
  }
}

function num(x: number, unit: string): string {
  return unit === "records" ? x.toLocaleString("en-GB") : x.toFixed(2);
}

function signed(x: number, unit: string): string {
  const s = num(Math.abs(x), unit);
  const sign = Number(s) === 0 ? 0 : Math.sign(x);
  return `${{ 1: "+", [-1]: "−", 0: "±" }[sign] ?? ""}${s} ${unit}`;
}

function OutcomeCell({ o }: { o: AnalysisOutcome }) {
  if (o.value == null)
    return <span className={m.small}>Withheld{o.reasons.length ? ` (${o.reasons.map((r) => REASON[r] ?? r).join("; ")})` : ""}</span>;
  return (
    <>
      {num(o.value, o.unit)} {o.unit}
      {o.standard_uncertainty != null && <span className={m.small}> (u {num(o.standard_uncertainty, o.unit)})</span>}
      {o.detail && <span className={m.small}> on {o.detail}</span>}
    </>
  );
}

function eligibleText(o: AnalysisOutcome): string {
  const c = new Map(o.eligible.map((x) => [x.name, x]));
  const views = c.get("views_measured");
  if (views) return `${views.count} of ${views.denominator} views, ${c.get("controls_used")?.count ?? 0} controls`;
  const counted = c.get("records_counted");
  const ex = c.get("exhibits_contributing");
  if (counted) return `${counted.count.toLocaleString("en-GB")} records, ${ex?.count ?? 0} of ${ex?.denominator ?? 0} exhibits`;
  return "—";
}

/** The Evidence tab scoped to one exhibit (an image view opens in its detail pane). */
function pivotTo(run: FragilityRun, fileId: string, go: Go) {
  const view = run.plan.input.analysis === "plane_measurement" ? run.plan.input.views.find((x) => x.image.file_id === fileId) : undefined;
  const params = view ? { x: `${fileId}.${view.image.parse_revision}.i` } : {};
  go({ tab: "evidence", scope: { fileIds: [fileId] }, params }, true);
}

function Driver({ run, p, go }: { run: FragilityRun; p: PerturbationOutcome; go: Go }) {
  const d = p.driver;
  if (!d) return <span className={m.small}>—</span>;
  return (
    <>
      <button type="button" className={m.link} onClick={() => pivotTo(run, d.file_id, go)} aria-label={`Open ${d.file_id} in Evidence`}>
        {d.file_id}
      </button>
      {d.point_id && <span> control {d.point_id}</span>}
      {d.basis === "largest_part_change" && <span className={m.small}> (largest part change)</span>}
      {d.same_source_as.length > 0 && (
        <span className={m.warnNote}> same bytes as {d.same_source_as.join(", ")}</span>
      )}
    </>
  );
}

function RunTable({ out, go, onRerun, busy }: { out: FragilityRunOut; go: Go; onRerun: (r: FragilityRun) => void; busy: boolean }) {
  const run = out.run;
  const unit = run.plan.tolerance.unit;
  const tol = `±${num(run.plan.tolerance.absolute, unit)} ${unit}`;
  const title = ANALYSIS[run.plan.input.analysis] ?? run.plan.input.analysis;
  const when = new Date(run.created_at).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short", timeZone: "UTC" });
  const base = run.baseline;
  return (
    <section className={f.run} aria-labelledby={`fr-${run.run_id}`} data-run={run.run_id}>
      <div className={m.head}>
        <h3 id={`fr-${run.run_id}`} className={f.title}>
          {title}
        </h3>
        <span className={m.headMeta}>
          {run.experimental && <span className={m.experimental}>Experimental</span>}
          <span>{when} UTC</span>
          <span>tolerance {tol}</span>
          <span>
            {run.n_beyond_tolerance} of {run.perturbations.length} beyond
            {run.n_status_changed > 0 ? `, ${run.n_status_changed} withheld in one run only` : ""}
          </span>
        </span>
        <span className={m.headTools}>
          <button type="button" className={e.clear} disabled={busy} onClick={() => onRerun(run)}>
            Rerun
          </button>
        </span>
      </div>
      {!out.current && <p className={e.warn}>The case changed since this run: its inputs may differ now. Rerun to compare.</p>}
      <div className={m.tableWrap}>
        <table className={m.table} aria-label={`${title}: baseline and perturbations`}>
          <thead>
            <tr>
              <th scope="col">Run</th>
              <th scope="col">Result</th>
              <th scope="col" className={m.num}>Change</th>
              <th scope="col">Versus {tol}</th>
              <th scope="col">Driving exhibit</th>
              <th scope="col">Eligible</th>
            </tr>
          </thead>
          <tbody>
            <tr className={f.base}>
              <th scope="row">Baseline</th>
              <td><OutcomeCell o={base} /></td>
              <td className={m.num}>—</td>
              <td>—</td>
              <td>—</td>
              <td className={m.small}>{eligibleText(base)}</td>
            </tr>
            {run.perturbations.map((p, i) => (
              <tr key={i} data-verdict={p.verdict}>
                <th scope="row" className={f.what}>{perturbationText(p.perturbation)}</th>
                <td><OutcomeCell o={p.outcome} /></td>
                <td className={m.num}>{p.change != null ? signed(p.change, unit) : "—"}</td>
                <td className={p.verdict === "within_tolerance" ? undefined : f.moved}>{VERDICT[p.verdict]}</td>
                <td><Driver run={run} p={p} go={go} /></td>
                <td className={m.small}>{eligibleText(p.outcome)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <details className={m.fold}>
        <summary>Baseline by exhibit and versions</summary>
        <div className={m.tableWrap}>
          <table className={m.table} aria-label={`${title}: baseline by exhibit`}>
            <thead>
              <tr>
                <th scope="col">Exhibit</th>
                <th scope="col">Status</th>
                <th scope="col" className={m.num}>Value</th>
                <th scope="col" className={m.num}>Weight share</th>
                <th scope="col" className={m.num}>Part of result</th>
              </tr>
            </thead>
            <tbody>
              {base.parts.map((x) => (
                <tr key={x.file_id}>
                  <th scope="row">
                    <button type="button" className={m.link} onClick={() => pivotTo(run, x.file_id, go)}>
                      {x.file_id}
                    </button>
                  </th>
                  <td>{x.status}{x.reasons.length ? <span className={m.small}> ({x.reasons.join(", ").replaceAll("_", " ")})</span> : null}</td>
                  <td className={m.num}>{x.value != null ? num(x.value, unit) : "—"}</td>
                  <td className={m.num}>{x.weight_share != null ? x.weight_share.toFixed(3) : "—"}</td>
                  <td className={m.num}>{x.status === "included" ? num(x.contribution, unit) : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className={m.foot}>
          Analysis <span className={m.mono}>{run.adapter_revision}</span> · plan <span className={m.mono}>{run.plan_id.slice(0, 12)}</span> ·
          snapshot <span className={m.mono}>{run.snapshot_id.slice(0, 12)}</span>
          {run.plan.input.analysis === "plane_measurement" &&
            " · views combined by inverse-variance weighting, treated as independent (they share a scene and an examiner)"}
        </p>
      </details>
    </section>
  );
}

const QUANTITY = { peak_bucket_count: "Largest bucket count", counted_records: "Counted records" } as const;

function TimelineForm({ messageFiles, busy, onRun }: { messageFiles: string[]; busy: boolean; onRun: (b: FragilityRunRequest) => void }) {
  const [quantity, setQuantity] = useState<keyof typeof QUANTITY>("peak_bucket_count");
  const [granularity, setGranularity] = useState<"hour" | "day" | "week" | "month">("day");
  const [tolerance, setTolerance] = useState("1");
  const [zone, setZone] = useState("");
  const tol = Number(tolerance);
  const perturbations: Perturbation[] = [
    ...messageFiles.map((file_id) => ({ kind: "exclude_exhibit" as const, file_id })),
    { kind: "include_assumed", value: true },
    ...(zone.trim() ? [{ kind: "timezone" as const, timezone: zone.trim() }] : []),
  ];
  const ok = messageFiles.length > 0 && Number.isFinite(tol) && tol >= 0 && tolerance.trim() !== "";
  return (
    <form
      className={m.form}
      aria-label="New timeline fragility run"
      onSubmit={(ev) => {
        ev.preventDefault();
        if (ok)
          onRun({
            input: { analysis: "timeline_counts", quantity, granularity, timezone: "UTC", include_assumed: false, file_ids: [], account_refs: [] },
            tolerance: { absolute: tol, unit: "records" },
            perturbations,
          } as FragilityRunRequest);
      }}
    >
      <label className={m.field}>
        Quantity
        <select value={quantity} onChange={(x) => setQuantity(x.target.value as keyof typeof QUANTITY)}>
          {Object.entries(QUANTITY).map(([k, t]) => (
            <option key={k} value={k}>{t}</option>
          ))}
        </select>
      </label>
      <label className={m.field}>
        Bucket
        <select value={granularity} onChange={(x) => setGranularity(x.target.value as typeof granularity)}>
          {(["hour", "day", "week", "month"] as const).map((g) => (
            <option key={g} value={g}>{g}</option>
          ))}
        </select>
      </label>
      <label className={m.field}>
        Tolerance (records)
        <input className={m.short} inputMode="decimal" value={tolerance} onChange={(x) => setTolerance(x.target.value)} />
      </label>
      <label className={m.field}>
        Also try zone (optional)
        <input className={m.search} placeholder="e.g. Europe/London" maxLength={64} value={zone} onChange={(x) => setZone(x.target.value)} />
      </label>
      <p className={m.small}>
        Declared before the run: {perturbations.length} perturbations (leave out each of {messageFiles.length} message exhibits, count
        assumed times{zone.trim() ? ", the extra zone" : ""}).
      </p>
      <button type="submit" className={e.action} disabled={!ok || busy}>
        Run
      </button>
    </form>
  );
}

export function FragilityPanel({ caseId, messageFiles, go }: { caseId: string; messageFiles: string[]; go: Go }) {
  const [runs, setRuns] = useState<FragilityRunOut[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [adding, setAdding] = useState(false);

  const load = useCallback(
    () =>
      fragilityApi
        .list(caseId)
        .then((r) => setRuns(expectKeys(r, "runs").runs))
        .catch((x: unknown) => setError(errorText(x, "The fragility runs could not be read."))),
    [caseId],
  );
  useEffect(() => {
    void load();
  }, [load]);

  const run = async (body: FragilityRunRequest) => {
    setBusy(true);
    setError(null);
    try {
      await fragilityApi.run(caseId, body);
      setAdding(false);
      await load();
    } catch (x) {
      setError(errorText(x, "The fragility run failed."));
    } finally {
      setBusy(false);
    }
  };
  const rerun = (r: FragilityRun) =>
    void run({ input: r.plan.input, tolerance: r.plan.tolerance, perturbations: r.plan.perturbations } as FragilityRunRequest);

  const shown = [...(runs ?? [])].reverse();
  return (
    <section className={v.panel} aria-labelledby="fragility-h" data-testid="fragility">
      <div className={v.panelHead}>
        <h2 id="fragility-h">Fragility</h2>
        <button type="button" className={e.clear} onClick={() => setAdding((x) => !x)} aria-expanded={adding}>
          {adding ? "Cancel" : "New timeline run"}
        </button>
      </div>
      <p className={v.panelNote}>
        Reruns of a supported analysis under exclusions and parameter changes declared before the run. Results are derived
        measurements, descriptive only: a change beyond the declared tolerance shows what the result depends on, not which
        account of events is true.
      </p>
      {adding && <TimelineForm messageFiles={messageFiles} busy={busy} onRun={(b) => void run(b)} />}
      {error && (
        <p className={e.warn} role="alert">
          {error}
        </p>
      )}
      {runs && !runs.length && <p className={v.none}>No fragility runs yet.</p>}
      {shown.map((r) => (
        <RunTable key={r.run.run_id} out={r} go={go} busy={busy} onRerun={rerun} />
      ))}
    </section>
  );
}
