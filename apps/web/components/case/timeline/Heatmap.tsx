"use client";

// Weekday x local hour in the display zone, as a real table (weekday rows, hour columns), every
// cell a button: arrows move, Enter selects the cell and the dated list shows exactly its records.
// "List" shows the same cells as a labelled table with elapsed and covered time (covered only
// when every selected exhibit declares the same coverage; never inferred). Messages only.
import { useRef, useState, type KeyboardEvent } from "react";
import type { CaseHeatmapResponse, HeatmapCell } from "@/lib/api/types";
import { durText, zoneName } from "@/lib/caseScope";
import { DataTable, type Column } from "@/components/ui";
import s from "./timeline.module.css";

export const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const hours = (x: number) => `${(x / 3600).toFixed(x % 3600 ? 2 : 0)} h`;
const hh = (h: number) => `${String(h).padStart(2, "0")}:00`;

const HEAT_COVERAGE: Record<string, [string, string]> = {
  not_declared: ["not declared", "covered hours unknown"],
  declared_common: ["declared, common to every selected exhibit", "covered hours per cell given"],
  differs_across_sources: ["differs across sources", "covered hours not pooled across exhibits"],
};

export function Heatmap({
  data,
  asList,
  selected,
  onSelect,
}: {
  data: CaseHeatmapResponse;
  asList: boolean;
  selected: { weekday: number; hour: number } | null;
  onSelect: (cell: HeatmapCell | null) => void;
}) {
  const p = data.result.payload;
  const [focus, setFocus] = useState<[number, number]>([selected?.weekday ?? 0, selected?.hour ?? 0]);
  const refs = useRef(new Map<string, HTMLButtonElement>());
  const grid = new Map(p.cells.map((c) => [`${c.weekday}.${c.hour}`, c]));
  const max = Math.max(1, ...p.cells.map((c) => c.count));
  const isSel = (c: HeatmapCell) => !!selected && selected.weekday === c.weekday && selected.hour === c.hour;
  const pick = (c: HeatmapCell) => onSelect(isSel(c) ? null : c);
  const elapsed = p.cells.reduce((n, c) => n + c.elapsed_seconds, 0);
  const uncovered = p.coverage_status === "differs_across_sources" ? "not pooled" : "not declared";
  const covered = p.coverage_status === "declared_common" ? p.cells.reduce((n, c) => n + (c.covered_seconds ?? 0), 0) : null;

  const key = (ev: KeyboardEvent<HTMLButtonElement>, w: number, h: number) => {
    const d = { ArrowRight: [0, 1], ArrowLeft: [0, -1], ArrowDown: [1, 0], ArrowUp: [-1, 0] }[ev.key];
    if (d) {
      ev.preventDefault();
      const nw = Math.max(0, Math.min(6, w + (d[0] as number)));
      const nh = Math.max(0, Math.min(23, h + (d[1] as number)));
      setFocus([nw, nh]);
      refs.current.get(`${nw}.${nh}`)?.focus();
    } else if (ev.key === "Escape") onSelect(null);
  };

  const cols: Column<HeatmapCell>[] = [
    { id: "wd", header: "Weekday", cell: (c) => WEEKDAYS[c.weekday], sortValue: (c) => c.weekday * 24 + c.hour },
    { id: "h", header: "Hour", cell: (c) => hh(c.hour), sortValue: (c) => c.hour, width: "70px" },
    { id: "n", header: "Records", cell: (c) => c.count, sortValue: (c) => c.count, align: "end", width: "80px" },
    { id: "el", header: "Elapsed in range", cell: (c) => durText(c.elapsed_seconds), sortValue: (c) => c.elapsed_seconds, align: "end" },
    { id: "cov", header: "Covered", cell: (c) => (c.covered_seconds == null ? uncovered : durText(c.covered_seconds)), align: "end" },
  ];

  return (
    <>
      {asList ? (
        <DataTable
          caption="Activity by weekday and hour"
          hideCaption
          columns={cols}
          rows={p.cells.filter((c) => c.count > 0)}
          rowKey={(c) => `${c.weekday}.${c.hour}`}
          activeKey={selected ? `${selected.weekday}.${selected.hour}` : null}
          onActiveChange={(_k, c) => c && onSelect(c)}
          onOpen={(c) => onSelect(c)}
          rowLabel={(c) => `${WEEKDAYS[c.weekday]} ${hh(c.hour)}`}
          empty="No counted records in this scope."
        />
      ) : (
        <div className={s.heatWrap}>
          <table className={s.heat} aria-label={`Records by weekday and hour (${zoneName(p.timezone)}). Arrow keys move, Enter selects.`}>
            <thead>
              <tr>
                <td />
                {Array.from({ length: 24 }, (_, h) => (
                  <th key={h} scope="col" aria-label={hh(h)}>
                    {h % 3 === 0 ? String(h).padStart(2, "0") : ""}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {WEEKDAYS.map((wd, w) => (
                <tr key={wd}>
                  <th scope="row">{wd.slice(0, 3)}</th>
                  {Array.from({ length: 24 }, (_, h) => {
                    const c = grid.get(`${w}.${h}`);
                    if (!c) return <td key={h} />;
                    const level = c.count ? Math.ceil((c.count / max) * 4) : 0;
                    return (
                      <td key={h}>
                        <button
                          ref={(el) => {
                            if (el) refs.current.set(`${w}.${h}`, el);
                          }}
                          type="button"
                          className={[s.cell, level ? s[`lv${level}`] : "", isSel(c) ? s.cellSel : ""].join(" ")}
                          tabIndex={focus[0] === w && focus[1] === h ? 0 : -1}
                          aria-pressed={isSel(c)}
                          aria-label={`${wd} ${hh(h)}: ${c.count} record${c.count === 1 ? "" : "s"}${c.elapsed_seconds === 0 ? ", hour not on the clock in this range" : ""}`}
                          title={`${wd} ${hh(h)} · ${c.count}`}
                          data-cell={`${w}.${h}`}
                          onClick={() => pick(c)}
                          onKeyDown={(ev) => key(ev, w, h)}
                          onFocus={() => setFocus([w, h])}
                        >
                          {c.count > 0 ? c.count : ""}
                        </button>
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className={s.heatFoot} data-testid="heatmap-coverage">
        <p>
          {zoneName(p.timezone)} · {p.status_counts.n_counted} counted. Coverage: <b>{HEAT_COVERAGE[p.coverage_status]?.[0] ?? p.coverage_status}</b> (
          {HEAT_COVERAGE[p.coverage_status]?.[1]}).
        </p>
        {covered !== null && (
          <p>
            Covered <b>{hours(covered)}</b> ({covered.toLocaleString("en-GB")} s) of {hours(elapsed)} elapsed in the range.
          </p>
        )}
        {p.coverage_basis === "request_declared" && <p>Coverage is your declaration in the scope, not something the export establishes.</p>}
      </div>
    </>
  );
}
