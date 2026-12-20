"use client";

// BT01 (experimental): one reconciliation result as labelled tables. Intervals are on the
// reference clock as written (not UTC); an order is stated only when every feasible clock agrees;
// drift is withheld, with the reason, when the anchors are insufficient. "Source row" opens the
// placed record in the inspector.
import type { CaseClockFitResponse, DeviceRecordRef } from "@/lib/api/types";
import { Button, DataTable, HelpTip, Panel, type Column } from "@/components/ui";
import { Provenance, examClass as x } from "../examine/ExamParts";
import c from "./clocks.module.css";

type Payload = CaseClockFitResponse["result"]["payload"];
type Placement = Payload["placements"][number];
type Order = Payload["order"][number];
type Held = Payload["held_out_checks"][number];
type Segment = Payload["segments"][number];
type Drift = Payload["drift"][number];

export const keyOf = (r: Pick<DeviceRecordRef, "file_id" | "source_row">) => `${r.file_id}:${r.source_row}`;

const STATUS: Record<string, string> = {
  reference: "reference clock",
  bounded: "placed",
  insufficient_anchors: "insufficient anchors",
  inconsistent_anchors: "anchors contradict each other",
  ambiguous_anchors: "ambiguous anchors",
  solver_unavailable: "could not be computed",
  time_unreadable: "time unreadable",
};
const RELATION: Record<string, string> = { before: "before", after: "after", ambiguous: "ambiguous order", unavailable: "not placed" };
const HELD: Record<string, string> = { consistent: "consistent", inconsistent: "inconsistent", unavailable: "not placed" };
const DRIFT_REASON: Record<string, string> = {
  too_few_anchors: "fewer than two fit anchors",
  anchor_span_too_short: "anchors closer than the minimum span",
  inconsistent_anchors: "anchors contradict each other",
  ambiguous_anchors: "ambiguous anchors",
  rate_unconstrained: "anchors leave the rate unconstrained",
  solver_unavailable: "could not be computed",
};

const ppm = (v: number) => `${v >= 0 ? "+" : ""}${v.toFixed(1)}`;
/** A range end to 0.1 ppm, rounded outward so the shown range holds the computed one. */
const ppmOut = (v: number, up: boolean) => ppm((up ? Math.ceil(v * 10 - 1e-9) : Math.floor(v * 10 + 1e-9)) / 10);

export function ClockResults({
  result,
  recName,
  onSource,
}: {
  result: CaseClockFitResponse;
  recName: (r: Pick<DeviceRecordRef, "file_id" | "source_row">) => string;
  onSource: (key: string) => void;
}) {
  const payload = result.result.payload;
  const drift = payload.model === "drift";

  const placed: Column<Placement>[] = [
    { id: "rec", header: "Record", cell: (p) => recName(p.ref), width: "24%" },
    { id: "native", header: "Native time as written", cell: (p) => p.ref.native_time, mono: true, nowrap: true, width: "180px" },
    { id: "use", header: "Use", cell: (p) => (p.role === "held_out" ? "held-out check" : "to place"), width: "112px" },
    { id: "status", header: "Status", cell: (p) => STATUS[p.status] ?? p.status, width: "16%" },
    { id: "lo", header: "Earliest on reference", cell: (p) => p.interval?.lower_text ?? "–", mono: true, nowrap: true, width: "188px" },
    { id: "hi", header: "Latest on reference", cell: (p) => p.interval?.upper_text ?? "–", mono: true, nowrap: true, width: "188px" },
    {
      id: "anchors",
      header: "Anchors used",
      cell: (p) => `${p.anchor_ids.join(", ") || "–"}${p.excluded_anchor_ids.length ? ` (left out: ${p.excluded_anchor_ids.join(", ")})` : ""}`,
      width: "16%",
    },
    {
      id: "src",
      header: "Source",
      cell: (p) => (
        <Button small variant="ghost" onClick={() => onSource(keyOf(p.ref))}>
          Source row
        </Button>
      ),
      width: "108px",
    },
  ];
  const order: Column<Order>[] = [
    { id: "l", header: "Record", cell: (o) => recName(o.left) },
    { id: "rel", header: "Order", cell: (o) => <span data-relation={o.relation}>{RELATION[o.relation] ?? o.relation}</span>, width: "160px" },
    { id: "r", header: "Record", cell: (o) => recName(o.right) },
  ];
  const held: Column<Held>[] = [
    { id: "a", header: "Anchor", cell: (h) => h.anchor_id, mono: true, width: "90px" },
    { id: "p", header: "Placed record", cell: (h) => recName(h.placed) },
    { id: "iv", header: "Allowed by its reference record", cell: (h) => `${h.reference_interval.lower_text} – ${h.reference_interval.upper_text}`, mono: true },
    { id: "s", header: "Check", cell: (h) => HELD[h.status] ?? h.status, width: "120px" },
  ];
  const segs: Column<Segment>[] = [
    { id: "ex", header: "Exhibit", cell: (s) => s.file_id, mono: true, width: "76px" },
    { id: "seg", header: "Segment", cell: (s) => s.segment, align: "end", width: "84px" },
    { id: "rows", header: "Rows", cell: (s) => `${s.first_source_row}–${s.last_source_row}`, nowrap: true, width: "90px" },
    { id: "st", header: "Status", cell: (s) => STATUS[s.status] ?? s.status },
    { id: "a", header: "Anchors", cell: (s) => s.anchor_ids.join(", ") || "–" },
    {
      id: "off",
      header: drift ? "Offset at first anchor (s)" : "Offset to reference (s)",
      cell: (s) => (s.offset_s ? `${s.offset_s[0].toFixed(3)} to ${s.offset_s[1].toFixed(3)}` : "–"),
      mono: true,
      nowrap: true,
      width: "210px",
    },
  ];
  const drifts: Column<Drift>[] = [
    { id: "ex", header: "Exhibit", cell: (d) => d.file_id, mono: true, width: "76px" },
    { id: "seg", header: "Segment", cell: (d) => d.segment, align: "end", width: "84px" },
    { id: "a", header: "Anchors", cell: (d) => d.anchor_ids.join(", ") || "–" },
    { id: "span", header: "Anchor span (s)", cell: (d) => (d.anchor_span_s != null ? d.anchor_span_s.toFixed(1) : "–"), align: "end", width: "128px" },
    {
      id: "est",
      header: "Estimate (ppm)",
      cell: (d) => (d.status === "estimated" && d.rate_ppm != null ? ppm(d.rate_ppm) : `Withheld: ${DRIFT_REASON[d.reason ?? ""] ?? d.reason}`),
      width: "26%",
    },
    {
      id: "range",
      header: "Range the anchors allow (ppm)",
      cell: (d) => (d.status === "estimated" && d.rate_ppm_range ? `${ppmOut(d.rate_ppm_range[0], false)} to ${ppmOut(d.rate_ppm_range[1], true)}` : "–"),
      mono: true,
      width: "220px",
    },
  ];

  return (
    <Panel
      title="Reconciliation result"
      titleId="clk-result-h"
      help={
        <HelpTip title="Reconciliation result">
          Intervals are on the reference clock as written, not on UTC. Each placement lists the anchors it used; an order is stated only when it holds for
          every clock the anchors allow. Held-out anchors are checks, not fit inputs.
        </HelpTip>
      }
    >
      <div className={c.results}>
        <div data-testid="clocks-status">
          <Provenance
            items={[
              ["Result:", result.result.status],
              ["Reference:", `${payload.reference.file_id} as written`],
              ["Model:", drift ? `offset and linear drift within ${payload.drift_ppm_max} ppm` : "offset only"],
              ["Id", <span key="id" className={x.mono} title={result.result.result_id}>{result.result.result_id.slice(0, 12)}</span>],
            ]}
          />
        </div>
        <DataTable caption="Reconciled records" columns={placed} rows={payload.placements} rowKey={(p) => `${p.role}-${keyOf(p.ref)}`} />
        {payload.order.length > 0 && (
          <DataTable
            caption="Order of placed records"
            columns={order}
            rows={payload.order}
            rowKey={(o) => `${keyOf(o.left)}~${keyOf(o.right)}`}
          />
        )}
        {payload.order.length > 0 && <p className={c.caption}>An order is stated only when it holds for every clock the anchors allow.</p>}
        {payload.held_out_checks.length > 0 && (
          <DataTable caption="Held-out checks" columns={held} rows={payload.held_out_checks} rowKey={(h) => `${h.anchor_id}-${keyOf(h.placed)}`} />
        )}
        <DataTable caption="Clock segments" columns={segs} rows={payload.segments} rowKey={(s) => `${s.file_id}:${s.segment}`} />
        {payload.drift.length > 0 && (
          <>
            <DataTable
              caption="Clock drift"
              columns={drifts}
              rows={payload.drift}
              rowKey={(d) => `${d.file_id}:${d.segment}`}
              rowAttrs={(d) => ({ "data-testid": `drift-${d.file_id}-${d.segment}` })}
            />
            <p className={c.caption}>
              Rate of each clock against the reference, in ppm (positive: the device clock runs slow). The estimate is a least-squares line through the fit
              anchors; the range holds every rate the anchors and their uncertainty allow. Withheld when the anchors are insufficient.
            </p>
          </>
        )}
      </div>
    </Panel>
  );
}
