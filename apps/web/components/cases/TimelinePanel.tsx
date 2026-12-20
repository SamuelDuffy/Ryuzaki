"use client";

// The Timeline module: observed records per local bucket in the shared scope (histogram with a
// brush), the time-status counts, the weekday x hour heatmap, the records behind any bar, run of
// bars, cell, window or the undated list, then event comparison and turn latency. Counts are of
// parsed records under the active time policy; nothing here is a rate or an exposure unless
// coverage is declared. Records open in the Evidence tab (the audited message view).
// RP11: when the case holds more than messages (or an evidence-type filter is set) the same
// histogram reads the combined timeline: every type whose time can be placed (explicit EXIF
// offset; device-local times assumed, counted only under the policy), type lanes, a by-type
// table, the experimental lane of BT01-reconciled intervals, artifact rows behind a count, and
// the item selected here or in Evidence (`x` / `m`), marked on its bucket. The heatmap, event
// comparison and turn latency stay message-only and say so.
// Phase 08: the conversation reconstruction sits last, separate from these observed counts.
import { useCallback, useMemo, useState } from "react";
import { api } from "@/lib/api/client";
import type {
  CaseHeatmapResponse,
  CaseTimelineResponse,
  EvidenceSourceStatus,
  HeatmapCell,
  TimelineSelection,
} from "@/lib/api/types";
import { timelineMixedApi, type CaseMixedTimelineResponse } from "@/lib/api/timelineMixed";
import { excludesMessages, fmtDateTime, isoZ, localDay, zoneName } from "@/lib/caseScope";
import e from "./evidence.module.css";
import m from "./modules.module.css";
import t2 from "./timelineMixed.module.css";
import { ClocksPanel } from "./ClocksPanel";
import { ReconstructionPanel } from "./ReconstructionPanel";
import { EventCompare } from "./EventCompare";
import { Heatmap, WEEKDAYS } from "./Heatmap";
import { Histogram, type Span } from "./Histogram";
import { LatencyTable } from "./LatencyTable";
import { LoadNote, ModuleHead, PartialNote, PolicyTag, RecordsTable, type RecordsPage } from "./ModuleParts";
import {
  ByKindTable,
  KindLanes,
  MixedRecords,
  type ClockLane,
  ReconciledStrip,
  ReconciledTable,
  SelectedItem,
  bucketAt,
  reconciledIntervals,
  rowItem,
  rowParams,
  selectedItem,
  useLocate,
} from "./TimelineMixed";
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
  const others = (w.manifest?.exhibits ?? []).some((x) => x.artifact_kind !== "message");
  const hasExhibits = caseData.files.length > 0 || others;
  // RP11: the combined timeline when there is more than messages to place, or a type filter.
  const mixed = others || scope.kinds.length > 0;
  const noMessages = excludesMessages(scope);
  const ready = hasExhibits && !badDates;
  const base = JSON.stringify([caseData.case_id, scopeSansCoverage(scope)]);

  const [tlOld, retryOld] = useLoad<CaseTimelineResponse>(
    ready && !mixed ? `${base}|${g}` : null,
    () =>
      api.timeline(caseData.case_id, {
        ...moduleQuery(scope, w.pin),
        granularity: g,
      }),
    "The timeline could not be read.",
  );
  const [tlMixed, retryMixed] = useLoad<CaseMixedTimelineResponse>(
    ready && mixed ? `${base}|${g}|mixed` : null,
    () =>
      timelineMixedApi.timeline(caseData.case_id, {
        ...moduleQuery(scope, w.pin),
        granularity: g,
        kinds: scope.kinds,
      }),
    "The timeline could not be read.",
  );
  const [hm, retryHm] = useLoad<CaseHeatmapResponse>(
    ready && !noMessages ? JSON.stringify([base, sentCoverage(scope)]) : null,
    () => api.heatmap(caseData.case_id, moduleQuery(scope, w.pin)),
    "The heatmap could not be read.",
    { coverage: true },
  );
  const oldData = mixed ? null : shown(tlOld);
  const mixedData = mixed ? shown(tlMixed) : null;
  const data = mixedData ?? oldData;
  const heat = shown(hm);
  const mp = mixedData?.result.payload;
  const p = mixed ? mp?.timeline : oldData?.result.payload;

  // The item selected here or in Evidence, and where it sits under this scope.
  const item = selectedItem(loc.params);
  const snapshot0 = data?.snapshot.snapshot_id ?? null;
  const located = useLocate(mixed ? item : null, mixed && snapshot0 ? JSON.stringify([base, snapshot0, w.epoch]) : null);
  const markedAt = useMemo(() => {
    const utc = located?.row?.timestamp?.utc;
    if (!p || !utc || (located.placement !== "counted" && located.placement !== "assumed_not_counted")) return -1;
    return bucketAt(p.buckets, Date.parse(utc));
  }, [located, p]);

  // BT01: what the Clocks panel's lane policy gives (this visit's fit, or saved declarations
  // only when the examiner picks them), for the same snapshot.
  const [clocks, setClocks] = useState<ClockLane | null>(null);
  const reconciled = useMemo(() => {
    if (!clocks || clocks.snapshotId !== snapshot0) return null;
    if (scope.kinds.length && !scope.kinds.includes("record")) return null;
    const all = reconciledIntervals(clocks);
    return all && (scope.fileIds.length ? all.filter((x) => scope.fileIds.includes(x.fileId)) : all);
  }, [clocks, snapshot0, scope.kinds, scope.fileIds]);
  const counterReference =
    !!clocks && clocks.snapshotId === snapshot0 && clocks.fits.length > 0 && clocks.fits.every((f) => f.referenceFormat === "seconds");
  const pickItem = (it: string) =>
    go({
      merge: it === item ? { x: undefined, m: undefined } : { x: it, m: undefined },
    });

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
    if (loc.params.ud)
      return {
        sel: p.undated_selection,
        label: "Undated records (outside every date range)",
      };
    if (cell)
      return {
        sel: cell.selection,
        label: `${WEEKDAYS[cell.weekday]}s ${String(cell.hour).padStart(2, "0")}:00–${String(cell.hour).padStart(2, "0")}:59 (${zoneName(tz)})`,
      };
    if (b0 && b1)
      return {
        sel: {
          kind: "dated",
          start_utc: b0,
          end_utc: b1,
          include_assumed: scope.assumed,
          local_cell: null,
        },
        label: `${fmtDateTime(b0, tz)} – ${fmtDateTime(b1, tz)} (${zoneName(tz)})`,
      };
    if (p.range_selection)
      return {
        sel: p.range_selection,
        label: "All dated records in the range",
      };
    return null;
  }, [p, loc.params.ud, cell, b0, b1, scope.assumed, tz]);

  const select = (merge: { b?: string; cell?: string; ud?: string }) =>
    go({
      params: {
        ...loc.params,
        b: undefined,
        cell: undefined,
        ud: undefined,
        ...merge,
      },
    });
  const selectBucket = (i: number) => {
    const z = p?.buckets[i];
    if (z) select({ b: `${isoZ(t(z.start_utc))}~${isoZ(t(z.end_utc))}` });
  };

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
      return {
        rows: r.records.map((ev) => ({ ev })),
        total: r.n_records,
        next: r.next_cursor ?? null,
      };
    },
    [selection, snapshot, caseData.case_id, scope.fileIds, scope.accountRefs, w.pin],
  );

  // The combined records behind the current selection (a heatmap cell stays message-only).
  const mixedSel = useMemo(() => {
    if (!mixed || !p || cell) return null;
    if (loc.params.ud) return { kind: "undated" as const, includeAssumed: false };
    if (b0 && b1)
      return {
        kind: "dated" as const,
        start: b0,
        end: b1,
        includeAssumed: scope.assumed,
      };
    const r = p.range_selection;
    if (r?.start_utc && r.end_utc)
      return {
        kind: "dated" as const,
        start: r.start_utc,
        end: r.end_utc,
        includeAssumed: r.include_assumed,
      };
    return null;
  }, [mixed, p, cell, loc.params.ud, b0, b1, scope.assumed]);
  const mixedKey = mixedSel && snapshot ? JSON.stringify([base, mixedSel, w.epoch]) : null;

  const sc = p?.status_counts;
  const omitted = oldData?.result.coverage.find((c) => c.name === "source_rows_not_imported")?.count ?? 0;
  const msc = mp?.status_counts;
  let undated = sc ? sc.n_undated_missing + sc.n_undated_invalid : 0;
  if (msc) undated += msc.n_native_only + msc.n_not_read;
  const selCount = span && p ? p.buckets.slice(span.i0, span.i1 + 1).reduce((n, x) => n + x.count, 0) : null;

  if (!hasExhibits)
    return (
      <>
        <section className={m.card}>
          <p className={e.state} data-state="empty">
            No exhibits yet. Add one to see its timeline.
          </p>
        </section>
        <ClocksPanel onResult={setClocks} />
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
              <button
                key={k}
                type="button"
                className={m.seg}
                aria-pressed={g === k}
                onClick={() =>
                  go({
                    merge: { g: k === "day" ? undefined : k, b: undefined },
                  })
                }
              >
                {name}
              </button>
            ))}
          </span>
        </ModuleHead>
        {badDates && <p className={m.muted}>The start date is after the end date.</p>}
        {mixed ? <LoadNote state={tlMixed} what="timeline" onRetry={retryMixed} /> : <LoadNote state={tlOld} what="timeline" onRetry={retryOld} />}
        {data && p && sc && (
          <>
            <PartialNote
              sources={data.sources.map((x) => ({
                file_id: x.file_id,
                status: x.status === "unavailable" ? ("unavailable" as const) : ("available" as const),
                reason: x.status === "unavailable" ? (x.reason as EvidenceSourceStatus["reason"]) : null,
              }))}
            />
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
                <span>
                  Assumed time
                  {p.time_policy.include_assumed ? ", counted" : ", not counted"}
                </span>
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
                    Undated ({sc.n_undated_missing} no time, {sc.n_undated_invalid} unreadable
                    {msc && msc.n_native_only > 0 ? `, ${msc.n_native_only} device time only` : ""}
                    {msc && msc.n_not_read > 0 ? `, ${msc.n_not_read} time not read` : ""})
                  </span>
                </button>
              </li>
            </ol>
            {p.buckets.length ? (
              <Histogram buckets={p.buckets} granularity={p.granularity} tz={p.timezone} selected={span} onSelect={onSpan} marked={markedAt}>
                {mp && mp.lanes.length > 1 && <KindLanes lanes={mp.lanes} selected={span} includeAssumed={p.time_policy.include_assumed} />}
                {reconciled && reconciled.length > 0 && <ReconciledStrip items={reconciled} buckets={p.buckets} current={item} onPick={pickItem} />}
              </Histogram>
            ) : (
              <p className={e.state} data-state="empty">
                No dated records in this scope
                {undated ? ": the undated ones are listed apart." : "."}
              </p>
            )}
            <div className={m.selBar}>
              <span className={m.muted}>
                {span && selCount !== null
                  ? `${span.i1 - span.i0 + 1} bucket${span.i1 === span.i0 ? "" : "s"} selected · ${selCount} records`
                  : "Drag across bars, or use Shift+Arrow, to select a range. Click a bar for one bucket."}
                {omitted > 0 && ` · ${omitted} source rows could not be read and are not counted`}
                {mp &&
                  !p.time_policy.include_assumed &&
                  mp.status_counts.n_assumed_in_range > 0 &&
                  " · hatched in the lanes: assumed times, not counted"}
              </span>
              {span && (
                <>
                  <button
                    type="button"
                    className={m.link}
                    onClick={() =>
                      b0 &&
                      b1 &&
                      go({
                        scope: {
                          from: localDay(t(b0), tz),
                          to: localDay(t(b1) - 1, tz),
                        },
                      })
                    }
                  >
                    Use as date range
                  </button>
                  <button type="button" className={m.link} onClick={() => select({})}>
                    Clear selection
                  </button>
                </>
              )}
            </div>
            {mp && (
              <SelectedItem
                located={item ? located : null}
                buckets={p.buckets}
                granularity={p.granularity}
                tz={p.timezone}
                onBucket={selectBucket}
                onUndated={() => select({ ud: "1" })}
                onCountAssumed={() => go({ scope: { assumed: true } })}
                onClearFilters={() =>
                  go({
                    scope: {
                      fileIds: [],
                      accountRefs: [],
                      from: "",
                      to: "",
                      kinds: [],
                    },
                    merge: { x: loc.params.x, m: loc.params.m },
                  })
                }
                onClear={() => go({ merge: { x: undefined, m: undefined } })}
              />
            )}
            {mp && (
              <details className={m.fold}>
                <summary>Counts by evidence type</summary>
                <ByKindTable lanes={mp.lanes} total={mp.status_counts} includeAssumed={p.time_policy.include_assumed} />
              </details>
            )}
          </>
        )}
      </section>

      {p && (reconciled?.length || counterReference) ? (
        <section className={m.card} aria-labelledby="rc-h" data-testid="reconciled">
          <ModuleHead id="rc-h" title="Reconciled device times" meta={<span className={t2.exp}>Experimental</span>} />
          <p className={m.muted}>
            {clocks?.policy === "latest_saved"
              ? "From the saved clock declarations (latest version of each device), as chosen in Clocks below."
              : "From the clock reconciliation below, this visit only."}{" "}
            Each record is an interval on the reference clock; its written wall time is read as
            UTC, as a device-local time is (assumed). Intervals are never counted in the buckets.
          </p>
          {counterReference ? (
            <p className={m.muted}>The reference clock is a counter, so its intervals have no calendar basis and are not drawn.</p>
          ) : (
            reconciled && <ReconciledTable items={reconciled} buckets={p.buckets} tz={p.timezone} current={item} onPick={pickItem} />
          )}
        </section>
      ) : null}

      <section className={m.card} aria-labelledby="rec-h">
        <ModuleHead id="rec-h" title="Records" meta={p && <PolicyTag label={p.time_policy.label} />}>
          {(loc.params.ud || cell || b0) && (
            <button type="button" className={m.link} onClick={() => select({})}>
              Show all
            </button>
          )}
        </ModuleHead>
        {mixedSel && (
          <MixedRecords
            stateKey={mixedKey}
            selection={mixedSel}
            caption={selection?.label ?? "Undated records (outside every date range)"}
            current={item}
            onPick={(r) =>
              go({
                merge: rowItem(r) === item ? { x: undefined, m: undefined } : rowParams(r),
              })
            }
          />
        )}
        {!mixedSel && selection && (
          <RecordsTable
            label="Records in the selection"
            stateKey={recordsKey}
            load={loadRecords}
            caption={<span data-testid="selection-label">{selection.label}</span>}
          />
        )}
        {!mixedSel && !selection && p && <p className={m.muted}>No dated records in this scope.</p>}
      </section>

      {noMessages ? (
        <section className={m.card} data-testid="messages-only-note">
          <p className={m.muted}>Weekday × hour, event comparison and turn latency read messages; the evidence-type filter leaves them out.</p>
        </section>
      ) : (
        <>
          <div className={m.colsHeat}>
            <section className={m.card} aria-labelledby="hm-h" data-testid="heatmap">
              <ModuleHead
                id="hm-h"
                title={mixed ? "Weekday × hour (messages)" : "Weekday × hour"}
                meta={heat && <PolicyTag label={heat.result.payload.time_policy.label} />}
              />
              <LoadNote state={hm} what="heatmap" onRetry={retryHm} />
              {heat && <Heatmap data={heat} selected={cell} onSelect={onCell} />}
            </section>
            <EventCompare onWindow={(a, z) => select({ b: `${a}~${z}` })} />
          </div>

          <LatencyTable />
        </>
      )}
      <ClocksPanel onResult={setClocks} />
      <ReconstructionPanel />
    </>
  );
}
