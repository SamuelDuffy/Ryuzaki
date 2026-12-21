"use client";

// Case > Timeline. The chart (records per local bucket in the shared scope, type lanes, and the
// experimental lane of reconciled device times when Clock reconciliation hands one over) sits
// above the dated list; the undated list is its own table below, never mixed into a range. A
// brush over the chart lists its records and can become the case's date range, which Evidence
// and every other module then read. The display zone relabels times and local buckets; it never
// changes an instant. Every record row is the shared selection (m / x): it opens in the
// inspector, and Enter opens it in Evidence (the audited view). Weekday x hour, event comparison
// and turn latency follow, message-only. Counts are of parsed records under the active time
// policy; nothing is a rate unless coverage is declared. Clock reconciliation and Event
// reconstruction are Analysis modules: linked here, not hosted.
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api } from "@/lib/api/client";
import type { CaseHeatmapResponse, CaseTimelineResponse, EvidenceSourceStatus, HeatmapCell, TimelineSelection } from "@/lib/api/types";
import { timelineMixedApi, type CaseMixedTimelineResponse, type MixedStatusCounts, type MixedTimelineLocate, type TimelineKindLane } from "@/lib/api/timelineMixed";
import { caseHash, excludesMessages, isoZ, localDay, zoneName, type CaseParams } from "@/lib/caseScope";
import { bucketAt, reconciledIntervals, useClockLane, type Reconciled } from "@/lib/clockLane";
import { decimal } from "@/lib/videoTiming";
import { moduleQuery, scopeSansCoverage, sentCoverage, shown, useLoad, useWorkspace } from "@/components/cases/workspace";
import { useCaseShell } from "@/components/shell/caseShellContext";
import { SelectionInspector } from "@/components/case/inspector/SelectionInspector";
import {
  AvailabilityState,
  Button,
  ButtonLink,
  DataTable,
  ExperimentalNotice,
  Facts,
  HelpTip,
  InspectorSection,
  Panel,
  Timestamp,
  useShortcuts,
  type Column,
  type Shortcut,
} from "@/components/ui";
import { EventWindows } from "./EventWindows";
import { Heatmap, WEEKDAYS } from "./Heatmap";
import { Histogram, KindLanes, ReconciledStrip, bucketText, type Span } from "./Histogram";
import { PagedFoot, RecordTable, splitText, usePagedRecords, type RecordPage } from "./RecordList";
import { KIND_NAME, fromEvent, fromRow, itemText, selectedItem, type TimelineRecord } from "./records";
import { LoadState, PartialNote, PolicyLabel } from "./states";
import { TurnLatency } from "./TurnLatency";
import s from "./timeline.module.css";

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
const PLACEMENT: Record<MixedTimelineLocate["placement"], string> = {
  counted: "counted in its bucket",
  assumed_not_counted: "assumed time, not counted under “Explicit times only”",
  outside_range: "dated outside the range",
  undated: "on the undated list (no calendar time)",
  outside_scope: "outside the current filters",
  not_found: "not in these exhibits any more",
};
const UNDATED_NOTE =
  "The date range, the display zone and the time policy cannot apply to these records: they have no calendar time. The exhibit, account and evidence-type filters still apply.";

const t = (x: string) => Date.parse(x);

/** Where the shared selection sits under the scope (late answers for an old scope dropped). */
function useLocate(item: string | null, key: string | null): MixedTimelineLocate | null {
  const { caseData, loc, pin } = useWorkspace();
  const [got, setGot] = useState<{ key: string; data: MixedTimelineLocate } | null>(null);
  const full = item && key ? `${key}|${item}` : null;
  useEffect(() => {
    if (!full || !item || !pin.current) return;
    let live = true;
    timelineMixedApi
      .locate(caseData.case_id, { ...moduleQuery(loc.scope, pin), kinds: loc.scope.kinds, item, snapshotId: pin.current })
      .then((data) => live && setGot({ key: full, data }))
      .catch(() => live && setGot(null));
    return () => {
      live = false;
    };
    // The key holds the scope, the snapshot and the item.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [full]);
  return got && got.key === full ? got.data : null;
}

type ByKindRow = { name: string; c: MixedStatusCounts };

function ByKindTable({ lanes, total, includeAssumed }: { lanes: TimelineKindLane[]; total: MixedStatusCounts; includeAssumed: boolean }) {
  const rows: ByKindRow[] = [...lanes.map((l) => ({ name: KIND_NAME[l.kind], c: l.status_counts })), { name: "All types", c: total }];
  const n = (f: (c: MixedStatusCounts) => number): Pick<Column<ByKindRow>, "cell" | "align"> => ({ cell: (r) => f(r.c), align: "end" });
  const cols: Column<ByKindRow>[] = [
    { id: "type", header: "Type", cell: (r) => r.name },
    { id: "counted", header: "Counted", ...n((c) => c.n_counted) },
    { id: "explicit", header: "Explicit time", ...n((c) => c.n_explicit_in_range) },
    { id: "assumed", header: `Assumed time${includeAssumed ? ", counted" : ", not counted"}`, ...n((c) => c.n_assumed_in_range) },
    { id: "outside", header: "Outside the range", ...n((c) => c.n_dated_outside_range) },
    { id: "none", header: "No time or unreadable", ...n((c) => c.n_undated_missing + c.n_undated_invalid) },
    { id: "native", header: "Device time only", ...n((c) => c.n_native_only) },
    { id: "notread", header: "Time not read", ...n((c) => c.n_not_read) },
  ];
  return <DataTable caption="Counts by evidence type" hideCaption columns={cols} rows={rows} rowKey={(r) => r.name} />;
}

function ReconciledTable({ items, tz, current, onPick, inRange }: { items: Reconciled[]; tz: string; current: string | null; onPick: (item: string) => void; inRange: (x: Reconciled) => boolean }) {
  const cols: Column<Reconciled>[] = [
    { id: "rec", header: "Record", cell: (x) => <span className={s.mono}>{`${x.fileId} row ${x.sourceRow}`}</span>, nowrap: true, width: "120px" },
    { id: "src", header: "From", cell: (x) => x.source },
    { id: "ref", header: "Earliest – latest on the reference clock", cell: (x) => <span className={s.mono}>{`${x.loText} – ${x.hiText}`}</span> },
    {
      id: "utc",
      header: `Read as UTC, shown in ${zoneName(tz)}`,
      cell: (x) => (
        <>
          <Timestamp value={x.lo} zone={tz} style="seconds" assumed /> – <Timestamp value={x.hi} zone={tz} style="seconds" assumed />
        </>
      ),
    },
    { id: "in", header: "In the range", cell: (x) => (inRange(x) ? "yes" : "outside the buckets"), width: "130px" },
  ];
  return (
    <DataTable
      caption="Reconciled device times (experimental)"
      hideCaption
      columns={cols}
      rows={items}
      rowKey={(x) => x.key}
      activeKey={items.find((x) => x.item === current)?.key ?? null}
      onActiveChange={(_k, x) => x && x.item !== current && onPick(x.item)}
    />
  );
}

export default function TimelineView() {
  const w = useWorkspace();
  const { base } = useCaseShell();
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
  const baseKey = JSON.stringify([caseData.case_id, scopeSansCoverage(scope)]);
  const [heatList, setHeatList] = useState(false);
  const [conv, setConv] = useState<string | null>(null);
  const chartRef = useRef<HTMLDivElement>(null);

  const [tlOld, retryOld] = useLoad<CaseTimelineResponse>(
    ready && !mixed ? `${baseKey}|${g}` : null,
    () => api.timeline(caseData.case_id, { ...moduleQuery(scope, w.pin), granularity: g }),
    "The timeline could not be read.",
  );
  const [tlMixed, retryMixed] = useLoad<CaseMixedTimelineResponse>(
    ready && mixed ? `${baseKey}|${g}|mixed` : null,
    () => timelineMixedApi.timeline(caseData.case_id, { ...moduleQuery(scope, w.pin), granularity: g, kinds: scope.kinds }),
    "The timeline could not be read.",
  );
  const [hm, retryHm] = useLoad<CaseHeatmapResponse>(
    ready && !noMessages ? JSON.stringify([baseKey, sentCoverage(scope)]) : null,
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
  const snapshot = data?.snapshot.snapshot_id ?? heat?.snapshot.snapshot_id ?? null;

  // The shared selection, and where it sits under this scope (combined timeline only).
  const item = selectedItem(loc.params);
  // A frame handed over by Multimedia examination (video structure): media time only, never a
  // clock time, so it is named here and not placed in a bucket.
  const videoFrame = useMemo(() => {
    const [st, pts, den] = (loc.params.vf ?? "").split(".");
    if (!st || !pts || !den || !item?.includes(".w")) return null;
    return `stream ${st}, PTS ${pts} at 1/${den} (${decimal(`${pts}/${den}`)} s of media time, not a clock time)`;
  }, [loc.params.vf, item]);
  const located = useLocate(mixed ? item : null, mixed && data ? JSON.stringify([baseKey, data.snapshot.snapshot_id, w.epoch]) : null);
  const markedAt = useMemo(() => {
    const utc = located?.row?.timestamp?.utc;
    if (!p || !utc || (located.placement !== "counted" && located.placement !== "assumed_not_counted")) return -1;
    return bucketAt(p.buckets, Date.parse(utc));
  }, [located, p]);

  // BT01: the lane handed over by Analysis > Clock reconciliation, for this snapshot only.
  const lane = useClockLane(caseData.case_id);
  const here = lane && data && lane.snapshotId === data.snapshot.snapshot_id ? lane : null;
  const reconciled = useMemo(() => {
    if (!here) return null;
    if (scope.kinds.length && !scope.kinds.includes("record")) return null;
    const all = reconciledIntervals(here);
    return all && (scope.fileIds.length ? all.filter((x) => scope.fileIds.includes(x.fileId)) : all);
  }, [here, scope.kinds, scope.fileIds]);
  const counterReference = !!here && here.fits.length > 0 && here.fits.every((f) => f.referenceFormat === "seconds");

  // The dated selection: a heatmap cell, a run of buckets, or the whole range.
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

  const dated = useMemo((): { route: "old" | "mixed"; sel: TimelineSelection; label: string } | null => {
    if (!p) return null;
    if (cell)
      return {
        route: "old",
        sel: cell.selection,
        label: `${WEEKDAYS[cell.weekday]}s ${String(cell.hour).padStart(2, "0")}:00–${String(cell.hour).padStart(2, "0")}:59 (${zoneName(tz)}), messages`,
      };
    if (b0 && b1)
      return {
        route: mixed ? "mixed" : "old",
        sel: { kind: "dated", start_utc: b0, end_utc: b1, include_assumed: scope.assumed, local_cell: null },
        label: "",
      };
    if (p.range_selection) return { route: mixed ? "mixed" : "old", sel: p.range_selection, label: "All dated records in the range" };
    return null;
  }, [p, cell, b0, b1, mixed, scope.assumed, tz]);

  const loadPage = useCallback(
    async (route: "old" | "mixed", sel: TimelineSelection, cursor: string | null): Promise<RecordPage> => {
      if (route === "old") {
        const r = await api.timelineRecords(caseData.case_id, {
          fileIds: scope.fileIds,
          accountRefs: scope.accountRefs,
          snapshotId: w.pin.current ?? snapshot ?? undefined,
          selection: sel,
          limit: 50,
          cursor: cursor ?? undefined,
        });
        return { rows: r.records.map(fromEvent), total: r.n_records, next: r.next_cursor ?? null };
      }
      const q = moduleQuery(scope, w.pin);
      const r = await timelineMixedApi.records(caseData.case_id, {
        fileIds: q.fileIds,
        accountRefs: q.accountRefs,
        kinds: scope.kinds,
        snapshotId: w.pin.current ?? undefined,
        selection: sel.kind,
        start: sel.start_utc ?? undefined,
        end: sel.end_utc ?? undefined,
        includeAssumed: sel.include_assumed,
        limit: 50,
        cursor: cursor ?? undefined,
      });
      return { rows: r.rows.map(fromRow), total: r.n_records, byKind: r.n_by_kind, next: r.next_cursor ?? null };
    },
    [caseData.case_id, scope, snapshot, w.pin],
  );

  const datedKey = dated && snapshot ? JSON.stringify([baseKey, dated.route, dated.sel, w.epoch]) : null;
  const datedLoad = useCallback((c: string | null) => (dated ? loadPage(dated.route, dated.sel, c) : Promise.resolve({ rows: [], total: 0, next: null })), [dated, loadPage]);
  const datedPages = usePagedRecords(datedKey, datedLoad);

  const undatedSel = p?.undated_selection ?? null;
  const undatedKey = undatedSel && snapshot ? JSON.stringify([baseKey, mixed, "undated", w.epoch]) : null;
  const undatedLoad = useCallback(
    (c: string | null) => (undatedSel ? loadPage(mixed ? "mixed" : "old", undatedSel, c) : Promise.resolve({ rows: [], total: 0, next: null })),
    [undatedSel, mixed, loadPage],
  );
  const undatedPages = usePagedRecords(undatedKey, undatedLoad);

  const sc = p?.status_counts;
  const msc = mp?.status_counts;
  let undated = sc ? sc.n_undated_missing + sc.n_undated_invalid : 0;
  if (msc) undated += msc.n_native_only + msc.n_not_read;
  const omitted = oldData?.result.coverage.find((c) => c.name === "source_rows_not_imported")?.count ?? 0;
  const selCount = span && p ? p.buckets.slice(span.i0, span.i1 + 1).reduce((n, x) => n + x.count, 0) : null;

  const select = (merge: CaseParams) => go({ params: { ...loc.params, b: undefined, cell: undefined, ud: undefined, ...merge } });
  const onSpan = (x: Span | null) => {
    if (!x || !p) return select({});
    const a = p.buckets[x.i0];
    const z = p.buckets[x.i1];
    if (a && z) select({ b: `${isoZ(t(a.start_utc))}~${isoZ(t(z.end_utc))}` });
  };
  const selectBucket = (i: number) => onSpan({ i0: i, i1: i });
  const onCell = (c: HeatmapCell | null) => select(c ? { cell: `${c.weekday}.${c.hour}` } : {});
  const applyRange = useCallback(() => {
    if (b0 && b1) go({ scope: { from: localDay(t(b0), tz), to: localDay(t(b1) - 1, tz) } });
  }, [b0, b1, tz, go]);
  const showUndated = useCallback(() => {
    const el = document.getElementById("tl-undated");
    if (!el) return;
    el.scrollIntoView({ block: "start" });
    (el.querySelector("tbody tr[tabindex='0']") as HTMLElement | null)?.focus({ preventScroll: true });
  }, []);
  // An old bookmark's "ud=1" (the undated list) brings the undated list into view.
  const udOnce = useRef(false);
  useEffect(() => {
    if (loc.params.ud && !udOnce.current && undatedPages.data) {
      udOnce.current = true;
      showUndated();
    }
  }, [loc.params.ud, undatedPages.data, showUndated]);

  const pick = (r: TimelineRecord) => {
    setConv(null);
    if (r.item !== item) go({ merge: r.params });
  };
  const pickItem = (it: string) => {
    setConv(null);
    go({ merge: it === item ? { x: undefined, m: undefined } : { x: it, m: undefined } });
  };
  const openInEvidence = (params: CaseParams) => go({ tab: "evidence", merge: params }, true);
  const moduleHref = (tab: "clocks" | "reconstruction") => `${base}${caseHash({ tab, scope, params: {} })}`;

  const shortcuts = useMemo<Shortcut[]>(
    () => [
      { keys: "c", label: "Focus the timeline chart", group: "Timeline", run: () => (chartRef.current?.querySelector("[data-bucket][tabindex='0']") as HTMLElement | null)?.focus() },
      { keys: "u", label: "Go to the undated records", group: "Timeline", run: showUndated },
      { keys: "r", label: "Use the selected buckets as the case date range", group: "Timeline", run: applyRange },
    ],
    [showUndated, applyRange],
  );
  useShortcuts(shortcuts);

  if (!hasExhibits)
    return (
      <div className={s.view}>
        <AvailabilityState kind="empty" title="No exhibits yet" data-state="empty">
          Add one to see its timeline.
        </AvailabilityState>
      </div>
    );

  // The selected record (from a loaded page, or where the combined timeline locates it).
  const rec =
    (item && (datedPages.data?.rows.find((r) => r.item === item) ?? undatedPages.data?.rows.find((r) => r.item === item))) ||
    (located?.row ? fromRow(located.row) : null);
  const locBucket = (() => {
    const utc = rec?.utc ? Date.parse(rec.utc) : null;
    if (!p || utc === null) return -1;
    return bucketAt(p.buckets, utc);
  })();
  const spanA = span && p ? p.buckets[span.i0] : undefined;
  const spanZ = span && p ? p.buckets[span.i1] : undefined;
  const datedLabel =
    dated?.label || (p && spanA && spanZ ? `${bucketText(spanA, p.granularity, p.timezone)} – ${bucketText(spanZ, p.granularity, p.timezone)} (${zoneName(tz)})` : "");
  const locB = p && locBucket >= 0 && located?.placement !== "outside_scope" ? p.buckets[locBucket] : undefined;
  const locText = p && locB ? ` · ${bucketText(locB, p.granularity, p.timezone)}` : "";
  const inBuckets = (x: Reconciled) => !!p && (bucketAt(p.buckets, x.lo) >= 0 || bucketAt(p.buckets, x.hi) >= 0);

  return (
    <div className={s.view}>
      <Panel
        title="Timeline"
        titleId="tl-h"
        data-testid="timeline"
        flush
        help={
          <HelpTip title="Timeline">
            Counts of parsed records per bucket in the display zone, under the time policy shown. Undated and assumed-clock records are kept apart and named.
            Nothing here is a rate or an exposure unless export coverage is declared in the scope. Changing the display zone relabels times and local
            buckets; it never changes an instant.
          </HelpTip>
        }
        actions={
          <>
            <span className={s.seg} role="group" aria-label="Bucket size">
              {GRANULARITY.map(([k, name]) => (
                <button key={k} type="button" aria-pressed={g === k} onClick={() => go({ merge: { g: k === "day" ? undefined : k, b: undefined } })}>
                  {name}
                </button>
              ))}
            </span>
          </>
        }
      >
        {badDates && (
          <AvailabilityState kind="insufficient" title="The start date is after the end date." inline>
            Correct the date range in the scope.
          </AvailabilityState>
        )}
        {mixed ? <LoadState state={tlMixed} what="timeline" onRetry={retryMixed} /> : <LoadState state={tlOld} what="timeline" onRetry={retryOld} />}
        {data && p && sc && (
          <>
            <PartialNote
              sources={data.sources.map((x) => ({
                file_id: x.file_id,
                status: x.status === "unavailable" ? ("unavailable" as const) : ("available" as const),
                reason: x.status === "unavailable" ? (x.reason as EvidenceSourceStatus["reason"]) : null,
              }))}
            />
            <div className={s.toolbar}>
              <span>
                Shown in {zoneName(p.timezone)} · range: {RANGE[p.range_source]}
              </span>
              <PolicyLabel label={p.time_policy.label} />
            </div>
            <ol className={s.status} aria-label="Time status in this scope">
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
                <span>Assumed clock{p.time_policy.include_assumed ? ", counted" : ", not counted"}</span>
              </li>
              <li>
                <b>{sc.n_dated_outside_range}</b>
                <span>Outside the range</span>
              </li>
              <li>
                <button type="button" className={s.statusBtn} onClick={showUndated} disabled={!undated} aria-label={`${undated} undated records: list them`}>
                  <b>{undated}</b>
                  <span>
                    Undated ({sc.n_undated_missing} no time, {sc.n_undated_invalid} unreadable
                    {msc && msc.n_native_only > 0 ? `, ${msc.n_native_only} device time only` : ""}
                    {msc && msc.n_not_read > 0 ? `, ${msc.n_not_read} time not read` : ""})
                  </span>
                </button>
              </li>
            </ol>
            <div className={s.chart} ref={chartRef}>
              {p.buckets.length ? (
                <Histogram buckets={p.buckets} granularity={p.granularity} tz={p.timezone} selected={span} onSelect={onSpan} marked={markedAt}>
                  {mp && mp.lanes.length > 1 && <KindLanes lanes={mp.lanes} selected={span} includeAssumed={p.time_policy.include_assumed} />}
                  {reconciled && reconciled.length > 0 && <ReconciledStrip items={reconciled} buckets={p.buckets} current={item} onPick={pickItem} />}
                </Histogram>
              ) : (
                <AvailabilityState kind="empty" title="No dated records in this scope" inline data-state="empty">
                  {undated ? "The undated ones are listed apart, below." : "Widen the scope to see records."}
                </AvailabilityState>
              )}
              <div className={s.brush}>
                {span && selCount !== null ? (
                  <>
                    <span>
                      {span.i1 - span.i0 + 1} bucket{span.i1 === span.i0 ? "" : "s"} selected · {selCount} records
                    </span>
                    <Button small variant="primary" icon="filter" onClick={applyRange} title="Set the case date range to these days (R)">
                      Use as date range
                    </Button>
                    <Button small variant="ghost" onClick={() => select({})}>
                      Clear selection
                    </Button>
                  </>
                ) : (
                  <span className={s.hint}>Drag across bars, or Shift+Arrow, to select a range; click a bar for one bucket.</span>
                )}
                {omitted > 0 && <span className={s.hint}>{omitted} source rows could not be read and are not counted.</span>}
                {mp && !p.time_policy.include_assumed && mp.status_counts.n_assumed_in_range > 0 && <span className={s.hint}>Hatched in the lanes: assumed times, not counted.</span>}
                <span className={s.spacer} />
                <ButtonLink small variant="ghost" icon="history" href={moduleHref("clocks")}>
                  Clock reconciliation
                </ButtonLink>
                <ButtonLink small variant="ghost" icon="timeline" href={moduleHref("reconstruction")}>
                  Event reconstruction
                </ButtonLink>
              </div>
            </div>
            {mp && (
              <details className={s.fold}>
                <summary>Counts by evidence type</summary>
                <ByKindTable lanes={mp.lanes} total={mp.status_counts} includeAssumed={p.time_policy.include_assumed} />
              </details>
            )}
          </>
        )}
      </Panel>

      {p && (
        <Panel
          title="Dated records"
          titleId="dated-h"
          data-testid="records"
          flush
          meta={
            datedPages.data && (
              <>
                <span data-testid="records-count">
                  {datedPages.data.total} record{datedPages.data.total === 1 ? "" : "s"}
                </span>
                {splitText(datedPages.data.byKind) && <span data-testid="records-split"> · {splitText(datedPages.data.byKind)}</span>}
              </>
            )
          }
          actions={
            (cell || b0) && (
              <Button small variant="ghost" icon="reset" onClick={() => select({})}>
                Show all
              </Button>
            )
          }
          help={
            <HelpTip title="Dated records">
              The records behind the selected bar, run of bars, heatmap cell or event window, or the whole range. Select a row to inspect it; Enter opens it in
              Evidence, where its content can be viewed (the view is recorded).
            </HelpTip>
          }
        >
          <p className={s.note}>
            <span data-testid="selection-label">{datedLabel || "No dated records in this scope."}</span>
          </p>
          {datedKey && (
            <>
              {datedPages.data && (
                <RecordTable
                  caption="Records in the selection"
                  rows={datedPages.data.rows}
                  tz={tz}
                  mixed={mixed}
                  active={item}
                  onPick={pick}
                  onOpen={(r) => openInEvidence(r.params)}
                  empty="No records in this selection."
                />
              )}
              <PagedFoot state={datedPages.state} data={datedPages.data} more={datedPages.more} retry={datedPages.retry} />
            </>
          )}
        </Panel>
      )}

      {p && (
        <Panel
          id="tl-undated"
          title="Undated records"
          titleId="undated-h"
          data-testid="undated-records"
          flush
          meta={
            undatedPages.data ? (
              <>
                <span data-testid="undated-count">
                  {undatedPages.data.total} record{undatedPages.data.total === 1 ? "" : "s"}
                </span>
                {splitText(undatedPages.data.byKind) && <span data-testid="undated-split"> · {splitText(undatedPages.data.byKind)}</span>}
              </>
            ) : (
              `${undated}`
            )
          }
          help={<HelpTip title="Undated records">{UNDATED_NOTE}</HelpTip>}
        >
          <p className={s.note}>{UNDATED_NOTE}</p>
          {undatedKey && (
            <>
              {undatedPages.data && (
                <RecordTable
                  caption="Undated records (outside every date range)"
                  rows={undatedPages.data.rows}
                  tz={tz}
                  mixed={mixed}
                  active={item}
                  onPick={pick}
                  onOpen={(r) => openInEvidence(r.params)}
                  empty="No undated records in this scope."
                />
              )}
              <PagedFoot state={undatedPages.state} data={undatedPages.data} more={undatedPages.more} retry={undatedPages.retry} />
            </>
          )}
        </Panel>
      )}

      {p && (reconciled?.length || counterReference) ? (
        <Panel title="Reconciled device times" titleId="rc-h" data-testid="reconciled" flush>
          <div className={s.pad}>
            <ExperimentalNotice gate="Offset or bounded-drift models from declared anchors only; intervals, never counted.">
              {lane?.policy === "latest_saved"
                ? "From the saved clock declarations (latest version of each device), as chosen in Clock reconciliation."
                : "From the clock reconciliation run in Analysis, this visit only."}{" "}
              Each record is an interval on the reference clock; its written wall time is read as UTC, as a device-local time is (assumed). Intervals are
              never counted in the buckets.
            </ExperimentalNotice>
          </div>
          {counterReference ? (
            <p className={s.note}>The reference clock is a counter, so its intervals have no calendar basis and are not drawn.</p>
          ) : (
            reconciled && <ReconciledTable items={reconciled} tz={p.timezone} current={item} onPick={pickItem} inRange={inBuckets} />
          )}
        </Panel>
      ) : null}

      {noMessages ? (
        <AvailabilityState kind="insufficient" title="Weekday × hour, event comparison and turn latency read messages." data-testid="messages-only-note">
          The evidence-type filter leaves messages out.
        </AvailabilityState>
      ) : (
        <>
          <div className={s.cols}>
            <Panel
              title={mixed ? "Weekday × hour (messages)" : "Weekday × hour"}
              titleId="hm-h"
              data-testid="heatmap"
              flush
              meta={heat && <PolicyLabel label={heat.result.payload.time_policy.label} />}
              help={
                <HelpTip title="Weekday × hour">
                  Counted messages by local weekday and hour in the display zone. Select a cell to list its records above. Covered hours are given only when every
                  selected exhibit declares the same coverage; nothing is inferred.
                </HelpTip>
              }
              actions={
                <span className={s.seg} role="group" aria-label="Heatmap view">
                  <button type="button" aria-pressed={!heatList} onClick={() => setHeatList(false)}>
                    Grid
                  </button>
                  <button type="button" aria-pressed={heatList} onClick={() => setHeatList(true)}>
                    List
                  </button>
                </span>
              }
            >
              <LoadState state={hm} what="heatmap" onRetry={retryHm} />
              {heat && <Heatmap data={heat} asList={heatList} selected={cell} onSelect={onCell} />}
            </Panel>
            <EventWindows onWindow={(a, z) => select({ b: `${a}~${z}` })} />
          </div>
          <TurnLatency open={conv} onOpen={setConv} />
        </>
      )}

      {/* The selected record in the shared ItemInspector (the same identity, audited open, review
          and sections as in Evidence), with the Timeline's own placement facts first. */}
      {item && !conv && (
        <SelectionInspector
          own
          extra={
            <InspectorSection
              id="placement"
              title="In the timeline"
              help={
                <HelpTip title="In the timeline" align="end">
                  Where this record sits under the current scope and time policy: counted in a bucket, assumed and not counted, outside the range, or on the undated
                  list. The display zone relabels the time; it never changes the instant.
                </HelpTip>
              }
            >
              <div data-testid="timeline-selected" data-placement={located?.placement}>
                <Facts
                  items={[
                    ["Record", rec?.label ?? itemText(item)],
                    [`Time (${zoneName(tz)})`, <Timestamp key="t" value={rec?.utc} zone={tz} style="seconds" assumed={rec?.status === "assumed"} />],
                    ...(tz !== "UTC" && rec?.utc ? ([["UTC", <Timestamp key="u" value={rec.utc} style="seconds" assumed={rec.status === "assumed"} />]] as [string, ReactNode][]) : []),
                    ["How it is known", rec?.basis ?? "Not loaded in this view"],
                    ...(located ? ([["Placement", <span key="p" data-testid="timeline-selected-placement">{PLACEMENT[located.placement]}{locText}</span>]] as [string, ReactNode][]) : []),
                    ...(rec?.notes.length ? ([["Notes", rec.notes.join(" · ")]] as [string, string][]) : []),
                    ...(videoFrame ? ([["Video frame", <span key="vf" data-testid="timeline-video-frame">{videoFrame}</span>]] as [string, ReactNode][]) : []),
                  ]}
                />
                <div className={s.actions}>
                  {locBucket >= 0 && located?.placement !== "outside_scope" && (
                    <Button small onClick={() => selectBucket(locBucket)}>
                      Show its bucket
                    </Button>
                  )}
                  {located?.placement === "assumed_not_counted" && (
                    <Button small onClick={() => go({ scope: { assumed: true } })}>
                      Count assumed times
                    </Button>
                  )}
                  {located?.placement === "undated" && (
                    <Button small onClick={showUndated}>
                      List undated
                    </Button>
                  )}
                  {located?.placement === "outside_scope" && (
                    <Button small onClick={() => go({ scope: { fileIds: [], accountRefs: [], from: "", to: "", kinds: [] }, merge: { x: loc.params.x, m: loc.params.m } })}>
                      Clear filters
                    </Button>
                  )}
                  <Button small variant="ghost" icon="external" onClick={() => openInEvidence(rec?.params ?? { m: loc.params.m, x: loc.params.x })}>
                    Open in Evidence
                  </Button>
                </div>
              </div>
            </InspectorSection>
          }
        />
      )}
    </div>
  );
}
