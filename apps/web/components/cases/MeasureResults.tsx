"use client";

// BT04 (experimental): the plane-measurement result as a labelled table, with each withheld
// length's reason in words. Every number is from the API response.
import type { PlaneMeasurePayload } from "@/lib/api/measure";
import a from "./artifacts.module.css";
import e from "./evidence.module.css";
import s from "./measure.module.css";

/** Fixed reason codes in plain words (fit and length). */
const REASONS: Record<string, string> = {
  too_few_controls: "Fewer than four control points.",
  duplicate_control: "Two control points share a pixel or coordinate.",
  degenerate_controls: "Control points are too close to a line.",
  controls_inconsistent: "Control points disagree with one plane (a point off the plane, a wrong coordinate or distortion).",
  no_plane_fit: "No plane was fitted.",
  off_plane_declared: "Declared off the plane.",
  membership_unknown: "Not declared on the plane.",
  outside_control_region: "Outside the area the control points enclose.",
  beyond_horizon: "Beyond the plane’s horizon.",
  unstable_fit: "The fit is unstable at this point.",
  uncertainty_too_large: "Interval too wide to be useful.",
  check_length_disagreement: "Withheld: a check length disagreed.",
};

const why = (reasons: string[]) => reasons.map((r) => REASONS[r] ?? r).join(" ");

function fmt(v: number): string {
  const x = Math.abs(v);
  if (x >= 100) return v.toFixed(1);
  return x >= 10 ? v.toFixed(2) : v.toFixed(3);
}

type Estimate = PlaneMeasurePayload["measurements"][number]["estimate"];
type Check = PlaneMeasurePayload["checks"][number];

function Cells({ estimate }: { estimate: Estimate }) {
  return (
    <td className={s.value}>
      {estimate ? (
        <>
          <span data-testid="measure-length">{fmt(estimate.length)}</span>
          <span className={s.interval} data-testid="measure-interval">
            {fmt(estimate.interval_low)} – {fmt(estimate.interval_high)}
          </span>
        </>
      ) : (
        "–"
      )}
    </td>
  );
}

function checkOutcome(c: Check): string {
  if (c.status === "abstained") return why(c.reasons);
  return c.status === "agrees" ? "Check agrees" : "Check disagrees";
}

export function MeasureResults({ payload, status, reasons }: { payload: PlaneMeasurePayload; status: string; reasons: string[] }) {
  const fit = payload.fit;
  return (
    <div className={s.results} data-testid="measure-results">
      <dl className={e.meta}>
        <dt>Plane fit</dt>
        <dd data-testid="measure-fit">
          {fit.status === "fitted" ? (
            <>
              {fit.n_controls} controls
              {fit.rms_residual_px != null && <span className={e.sub}>Residual {fit.rms_residual_px.toFixed(2)} px RMS</span>}
              {fit.degrees_of_freedom === 0 && <span className={e.sub}>Four controls: their consistency is untested.</span>}
            </>
          ) : (
            <span className={e.warn}>{why(fit.reasons)}</span>
          )}
        </dd>
        <dt>Distortion</dt>
        <dd>{payload.distortion_declared ? "Bound declared" : "Not declared: not accounted for"}</dd>
        <dt>Result</dt>
        <dd data-testid="measure-status">
          {status}
          {reasons.length > 0 && <span className={e.sub}>{reasons.join(", ").replaceAll("_", " ")}</span>}
        </dd>
      </dl>
      <table className={a.cells} aria-label="Measurement results">
        <thead>
          <tr>
            <th scope="col">Item</th>
            <th scope="col">
              Length ({payload.unit})<span className={s.interval}>95% interval</span>
            </th>
            <th scope="col">Outcome</th>
          </tr>
        </thead>
        <tbody>
          {payload.measurements.map((x) => (
            <tr key={x.measurement_id} data-testid={`measure-row-${x.measurement_id}`}>
              <th scope="row">{x.measurement_id}</th>
              <Cells estimate={x.estimate} />
              <td>{x.status === "measured" ? "Measured" : why(x.reasons)}</td>
            </tr>
          ))}
          {payload.checks.map((c) => (
            <tr key={c.check_id} data-testid={`measure-row-${c.check_id}`}>
              <th scope="row">{c.check_id}</th>
              <Cells estimate={c.estimate} />
              <td>{checkOutcome(c)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className={s.note}>
        Experimental derived measurement. The {Math.round(payload.method.coverage * 100)}% intervals combine point placement, the pixel grid, control coordinates and any
        declared distortion bound. Check lengths are not used in the fit.
      </p>
    </div>
  );
}
