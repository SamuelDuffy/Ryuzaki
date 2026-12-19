"use client";

// Weekday x local hour in the display zone, as a real table (weekday rows, hour columns), every
// cell a button: arrows move, Enter selects the cell and the records table lists exactly its
// records. "List" shows the same cells as rows with elapsed and covered time (covered only
// when every selected exhibit declares the same coverage; never inferred).
import { useRef, useState, type KeyboardEvent } from "react";
import type { CaseHeatmapResponse, HeatmapCell } from "@/lib/api/types";
import { durText, zoneName } from "@/lib/caseScope";
import m from "./modules.module.css";

export const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const hours = (s: number) => `${(s / 3600).toFixed(s % 3600 ? 2 : 0)} h`;
const hh = (h: number) => `${String(h).padStart(2, "0")}:00`;

/** The payload's coverage status in words, and what follows from it. */
export const HEAT_COVERAGE: Record<string, [string, string]> = {
  not_declared: ["not declared", "covered hours unknown"],
  declared_common: ["declared, common to every selected exhibit", "covered hours per cell given"],
  differs_across_sources: ["differs across sources", "covered hours not pooled across exhibits"],
};

export function Heatmap({
  data,
  selected,
  onSelect,
}: {
  data: CaseHeatmapResponse;
  selected: { weekday: number; hour: number } | null;
  onSelect: (cell: HeatmapCell | null) => void;
}) {
  const p = data.result.payload;
  const [asList, setAsList] = useState(false);
  const [focus, setFocus] = useState<[number, number]>([selected?.weekday ?? 0, selected?.hour ?? 0]);
  const refs = useRef(new Map<string, HTMLButtonElement>());
  const grid = new Map(p.cells.map((c) => [`${c.weekday}.${c.hour}`, c]));
  const max = Math.max(1, ...p.cells.map((c) => c.count));
  const isSel = (c: HeatmapCell) => !!selected && selected.weekday === c.weekday && selected.hour === c.hour;
  const pick = (c: HeatmapCell) => onSelect(isSel(c) ? null : c);
  // Totals over the 168 cells: elapsed always, covered only under a common declaration.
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

  return (
    <div className={m.heat}>
      <div className={m.heatTools}>
        <span className={m.muted}>
          {zoneName(p.timezone)} · {p.status_counts.n_counted} counted
        </span>
        <span className={m.segGroup} role="group" aria-label="Heatmap view">
          <button type="button" className={m.seg} aria-pressed={!asList} onClick={() => setAsList(false)}>
            Grid
          </button>
          <button type="button" className={m.seg} aria-pressed={asList} onClick={() => setAsList(true)}>
            List
          </button>
        </span>
      </div>
      {asList ? (
        <div className={m.tableWrap}>
          <table className={m.table} aria-label="Activity by weekday and hour">
            <thead>
              <tr>
                <th scope="col">Weekday</th>
                <th scope="col">Hour</th>
                <th scope="col" className={m.right}>
                  Records
                </th>
                <th scope="col" className={m.right}>
                  Elapsed in range
                </th>
                <th scope="col" className={m.right}>
                  Covered
                </th>
                <th scope="col">
                  <span className={m.srOnly}>Select</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {p.cells
                .filter((c) => c.count > 0)
                .map((c) => (
                  <tr key={`${c.weekday}.${c.hour}`} aria-selected={isSel(c)} className={isSel(c) ? m.rowSel : undefined}>
                    <td>{WEEKDAYS[c.weekday]}</td>
                    <td>{hh(c.hour)}</td>
                    <td className={m.num}>{c.count}</td>
                    <td className={m.num}>{durText(c.elapsed_seconds)}</td>
                    <td className={m.num}>
                      {c.covered_seconds == null ? uncovered : durText(c.covered_seconds)}
                    </td>
                    <td className={m.right}>
                      <button type="button" className={m.link} onClick={() => pick(c)} aria-pressed={isSel(c)}>
                        {isSel(c) ? "Selected" : "Records"}
                      </button>
                    </td>
                  </tr>
                ))}
            </tbody>
          </table>
          {!p.cells.some((c) => c.count > 0) && <p className={m.muted}>No counted records in this scope.</p>}
        </div>
      ) : (
        <div className={m.heatScroll}>
          <table className={m.heatGrid} aria-label={`Records by weekday and hour (${zoneName(p.timezone)}). Arrow keys move, Enter selects.`}>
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
                          className={`${m.cell} ${m[`lv${level}`]} ${isSel(c) ? m.cellSel : ""}`}
                          tabIndex={focus[0] === w && focus[1] === h ? 0 : -1}
                          aria-pressed={isSel(c)}
                          aria-label={`${wd} ${hh(h)}: ${c.count} record${c.count === 1 ? "" : "s"}${
                            c.elapsed_seconds === 0 ? ", hour not on the clock in this range" : ""
                          }`}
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
      <div className={m.heatFoot} data-testid="heatmap-coverage">
        <p>
          Coverage: <b>{HEAT_COVERAGE[p.coverage_status]?.[0] ?? p.coverage_status}</b> ({HEAT_COVERAGE[p.coverage_status]?.[1]}).
        </p>
        {covered !== null && (
          <p>
            Covered <b>{hours(covered)}</b> ({covered.toLocaleString("en-GB")} s) of {hours(elapsed)} elapsed in the range.
          </p>
        )}
        {p.coverage_basis === "request_declared" && <p>Coverage is your declaration in the scope, not something the export establishes.</p>}
      </div>
    </div>
  );
}
