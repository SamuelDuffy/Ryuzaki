// ER03: plain words for fragility runs (perturbations, verdicts, reasons, eligibility).
import type { AnalysisOutcome, Perturbation, PerturbationOutcome } from "@/lib/api/fragility";
import { zoneName } from "@/lib/caseScope";

export const ANALYSIS: Record<string, string> = {
  plane_measurement: "Plane measurement across views",
  timeline_counts: "Timeline counts",
};

export const VERDICT: Record<PerturbationOutcome["verdict"], string> = {
  within_tolerance: "Within",
  beyond_tolerance: "Beyond",
  status_changed: "Withheld in one run only",
  not_comparable: "Withheld in both",
};

export const REASON: Record<string, string> = {
  no_view_measured: "no view measured the length",
  view_abstained: "a view withheld its length",
  view_excluded: "a view left out",
  no_dated_record: "no dated record",
  source_unavailable: "an exhibit could not be read",
  too_many_buckets: "too many buckets",
  invalid_timezone: "not an IANA zone",
};

export function perturbationText(p: Perturbation): string {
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

export const num = (v: number, unit: string) => (unit === "records" ? v.toLocaleString("en-GB") : v.toFixed(2));

export function signed(v: number, unit: string): string {
  const s = num(Math.abs(v), unit);
  const sign = Number(s) === 0 ? 0 : Math.sign(v);
  return `${{ 1: "+", [-1]: "−", 0: "±" }[sign] ?? ""}${s} ${unit}`;
}

export function outcomeText(o: AnalysisOutcome): string {
  if (o.value == null) return `Withheld${o.reasons.length ? ` (${o.reasons.map((r) => REASON[r] ?? r).join("; ")})` : ""}`;
  let s = `${num(o.value, o.unit)} ${o.unit}`;
  if (o.standard_uncertainty != null) s += ` (u ${num(o.standard_uncertainty, o.unit)})`;
  if (o.detail) s += ` on ${o.detail}`;
  return s;
}

export function eligibleText(o: AnalysisOutcome): string {
  const c = new Map(o.eligible.map((e) => [e.name, e]));
  const views = c.get("views_measured");
  if (views) return `${views.count} of ${views.denominator} views, ${c.get("controls_used")?.count ?? 0} controls`;
  const counted = c.get("records_counted");
  const ex = c.get("exhibits_contributing");
  if (counted) return `${counted.count.toLocaleString("en-GB")} records, ${ex?.count ?? 0} of ${ex?.denominator ?? 0} exhibits`;
  return "–";
}
