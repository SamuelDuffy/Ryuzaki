"use client";

// The Timeline module: observed records per local bucket in the shared scope (histogram with a
// brush), the time-status counts, the weekday x hour heatmap, the records behind any bar, run of
// bars, cell, window or the undated list, then event comparison and turn latency. Counts are of
// parsed records under the active time policy; nothing here is a rate or an exposure unless
// coverage is declared. Records open in the Evidence tab (the audited message view).
import { useCallback, useMemo } from "react";
import { api } from "@/lib/api/client";
import type { CaseHeatmapResponse, CaseTimelineResponse, HeatmapCell, TimelineSelection } from "@/lib/api/types";
import { fmtDateTime, isoZ, localDay, zoneName } from "@/lib/caseScope";
import e from "./evidence.module.css";
import m from "./modules.module.css";
import { ClocksPanel } from "./ClocksPanel";
import { EventCompare } from "./EventCompare";
import { Heatmap, WEEKDAYS } from "./Heatmap";
import { Histogram, type Span } from "./Histogram";
import { LatencyTable } from "./LatencyTable";
import { LoadNote, ModuleHead, PartialNote, PolicyTag, RecordsTable, type RecordsPage } from "./ModuleParts";
import { moduleQuery, scopeSansCoverage, sentCoverage, shown, useLoad, useWorkspace } from "./workspace";

const GRANULARITY: [string, string][] = [
  ["hour", "Hour"],
  ["day", "Day"],
  ["week", "Week"],
  ["month", "Month"],
];
const RANGE: Record<string, string> = {
  requested: "the dates you chose",
  data_extent: "first to last record (export coverage unknown)",
  mixed: "your date and the data's extent (export coverage unknown)",
  none: "no dated records",
};

const t = (x: string) => Date.parse(x);

export function TimelinePanel() {
  const w = useWorkspace();
  const { loc, go, caseData } = w;
  const scope = loc.scope;
  const tz = scope.tz;
  const g = loc.params.g ?? "day";
  const badDates = !!(scope.from && scope.to && scope.from > scope.to);
  const ready = caseData.files.length > 0 && !badDates;
  const base = JSON.stringify([caseData.case_id, scopeSansCoverage(scope)]);

  const [tl, retryTl] = useLoad<CaseTimelineResponse>(
    ready ? `${base}|${g}` : null,
    () => api.timeline(caseData.case_id, { ...moduleQuery(scope, w.pin), granularity: g }),
    "The timeline could not be read.",
  );
  const [hm, retryHm] = useLoad<CaseHeatmapResponse>(
    ready ? JSON.stringify([base, sentCoverage(scope)]) : null,
    () => api.heatmap(caseData.case_id, moduleQuery(scope, w.pin)),
    "The heatmap could not be read.",
    { coverage: true },
  );
  const data = shown(tl);
  const heat = shown(hm);
  const p = data?.result.payload;

  // The active selection: undated list, a heatmap cell, a range of time, or the whole range.
  const [b0, b1] = (loc.params.b ?? "").split("~");
  const cellKey = loc.params.cell;
  const cell = useMemo(() => {
    if (!cellKey || !heat) return null;
    const [wd, h] = cellKey.split(".").map(Number);
    return heat.result.payload.cells.find((c) => c.weekday === wd && c.hour === h) ?? null;
  }, [cellKey, heat]);

  const span = useMemo<Span | null>(() => {
    if (!p || !b0 || !b1) return null;
    const i0 = p.buckets.findIndex((x) => t(x.start_utc) === t(b0));
    const i1 = p.buckets.findIndex((x) => t(x.end_utc) === t(b1));
    return i0 >= 0 && i1 >= i0 ? { i0, i1 } : null;
  }, [p, b0, b1]);

  const selection: { sel: TimelineSelection; label: string } | null = useMemo(() => {
    if (!p) return null;
    if (loc.params.ud) return { sel: p.undated_selection, label: "Undated records (outside every date range)" };
    if (cell) return { sel: cell.selection, label: `${WEEKDAYS[cell.weekday]}s ${String(cell.hour).padStart(2, "0")}:00–${String(cell.hour).padStart(2, "0")}:59 (${zoneName(tz)})` };
    if (b0 && b1)
      return {
        sel: { kind: "dated", start_utc: b0, end_utc: b1, include_assumed: scope.assumed, local_cell: null },
        label: `${fmtDateTime(b0, tz)} – ${fmtDateTime(b1, tz)} (${zoneName(tz)})`,
      };
    if (p.range_selection) return { sel: p.range_selection, label: "All dated records in the range" };
    return null;
  }, [p, loc.params.ud, cell, b0, b1, scope.assumed, tz]);

  const select = (merge: { b?: string; cell?: string; ud?: string }) =>
    go({ params: { ...loc.params, b: undefined, cell: undefined, ud: undefined, ...merge } });

  const onSpan = (s: Span | null) => {
    if (!s || !p) return select({});
    const a = p.buckets[s.i0];
    const z = p.buckets[s.i1];
    if (a && z) select({ b: `${isoZ(t(a.start_utc))}~${isoZ(t(z.end_utc))}` });
  };
  const onCell = (c: HeatmapCell | null) => select(c ? { cell: `${c.weekday}.${c.hour}` } : {});

  const snapshot = data?.snapshot.snapshot_id ?? heat?.snapshot.snapshot_id;
  const recordsKey = selection && snapshot ? JSON.stringify([base, selection.sel, w.epoch]) : null;
  const loadRecords = useCallback(
    async (cursor: string | null): Promise<RecordsPage> => {
      if (!selection || !snapshot) return { rows: [], total: 0, next: null };
      const r = await api.timelineRecords(caseData.case_id, {
        fileIds: scope.fileIds,
        accountRefs: scope.accountRefs,
        snapshotId: w.pin.current ?? snapshot,
        selection: selection.sel,
        limit: 50,
        cursor: cursor ?? undefined,
      });
      return { rows: r.records.map((ev) => ({ ev })), total: r.n_records, next: r.next_cursor ?? null };
    },
    [selection, snapshot, caseData.case_id, scope.fileIds, scope.accountRefs, w.pin],
  );

  const sc = p?.status_counts;
  const omitted = data?.result.coverage.find((c) => c.name === "source_rows_not_imported")?.count ?? 0;
  const undated = sc ? sc.n_undated_missing + sc.n_undated_invalid : 0;
  const selCount = span && p ? p.buckets.slice(span.i0, span.i1 + 1).reduce((n, x) => n + x.count, 0) : null;

  if (!caseData.files.length)
    return (
      <>
        <section className={m.card}>
          <p className={e.state} data-state="empty">
            No exhibits yet. Add one to see its timeline.
          </p>
        </section>
        <ClocksPanel />
      </>
    );

  return (
    <>
      <section className={m.card} aria-labelledby="tl-h" data-testid="timeline">
        <ModuleHead
          id="tl-h"
          title="Timeline"
          meta={
            p && (
              <>
                {zoneName(p.timezone)} · range: {RANGE[p.range_source]} <PolicyTag label={p.time_policy.label} />
              </>
            )
          }
        >
          <span className={m.segGroup} role="group" aria-label="Bucket size">
            {GRANULARITY.map(([k, name]) => (
              <button key={k} type="button" className={m.seg} aria-pressed={g === k} onClick={() => go({ merge: { g: k === "day" ? undefined : k, b: undefined } })}>
                {name}
              </button>
            ))}
          </span>
        </ModuleHead>
        {badDates && <p className={m.muted}>The start date is after the end date.</p>}
        <LoadNote state={tl} what="timeline" onRetry={retryTl} />
        {data && p && sc && (
          <>
            <PartialNote sources={data.sources} />
            <ol className={`${e.tiles} ${m.tiles5}`} aria-label="Time status in this scope">
              <li>
                <b>{sc.n_counted}</b>
                <span>Counted</span>
              </li>
              <li>
                <b>{sc.n_explicit_in_range}</b>
                <span>Explicit time</span>
              </li>
              <li>
                <b>{sc.n_assumed_in_range}</b>
                <span>Assumed time{p.time_policy.include_assumed ? ", counted" : ", not counted"}</span>
              </li>
              <li>
                <b>{sc.n_dated_outside_range}</b>
                <span>Outside the range</span>
              </li>
              <li>
                <button
                  type="button"
                  className={m.tileBtn}
                  aria-pressed={!!loc.params.ud}
                  onClick={() => select(loc.params.ud ? {} : { ud: "1" })}
                  disabled={!undated}
                  aria-label={`${undated} undated records: list them`}
                >
                  <b>{undated}</b>
                  <span>
                    Undated ({sc.n_undated_missing} no time, {sc.n_undated_invalid} unreadable)
                  </span>
                </button>
              </li>
            </ol>
            {p.buckets.length ? (
              <Histogram buckets={p.buckets} granularity={p.granularity} tz={p.timezone} selected={span} onSelect={onSpan} />
            ) : (
              <p className={e.state} data-state="empty">
                No dated records in this scope{undated ? ": the undated ones are listed apart." : "."}
              </p>
            )}
            <div className={m.selBar}>
              <span className={m.muted}>
                {span && selCount !== null
                  ? `${span.i1 - span.i0 + 1} bucket${span.i1 === span.i0 ? "" : "s"} selected · ${selCount} records`
                  : "Drag across bars, or use Shift+Arrow, to select a range. Click a bar for one bucket."}
                {omitted > 0 && ` · ${omitted} source rows could not be read and are not counted`}
              </span>
              {span && (
                <>
                  <button
                    type="button"
                    className={m.link}
                    onClick={() => b0 && b1 && go({ scope: { from: localDay(t(b0), tz), to: localDay(t(b1) - 1, tz) } })}
                  >
                    Use as date range
                  </button>
                  <button type="button" className={m.link} onClick={() => select({})}>
                    Clear selection
                  </button>
                </>
              )}
            </div>
          </>
        )}
      </section>

        <section className={m.card} aria-labelledby="rec-h">
          <ModuleHead id="rec-h" title="Records" meta={p && <PolicyTag label={p.time_policy.label} />}>
            {(loc.params.ud || cell || b0) && (
              <button type="button" className={m.link} onClick={() => select({})}>
                Show all
              </button>
            )}
          </ModuleHead>
          {selection ? (
            <RecordsTable
              label="Records in the selection"
              stateKey={recordsKey}
              load={loadRecords}
              caption={<span data-testid="selection-label">{selection.label}</span>}
            />
          ) : (
            p && <p className={m.muted}>No dated records in this scope.</p>
          )}
        </section>

      <div className={m.colsHeat}>
        <section className={m.card} aria-labelledby="hm-h" data-testid="heatmap">
          <ModuleHead id="hm-h" title="Weekday × hour" meta={heat && <PolicyTag label={heat.result.payload.time_policy.label} />} />
          <LoadNote state={hm} what="heatmap" onRetry={retryHm} />
          {heat && <Heatmap data={heat} selected={cell} onSelect={onCell} />}
        </section>
        <EventCompare onWindow={(a, z) => select({ b: `${a}~${z}` })} />
      </div>

      <LatencyTable />
      <ClocksPanel />
    </>
  );
}
