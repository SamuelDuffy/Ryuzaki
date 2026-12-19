"use client";

// RP11: the parts the Timeline adds when a case holds more than messages. Type lanes under the
// histogram (the same buckets split by evidence type), a by-type count table, the experimental
// lane of BT01-reconciled device times (intervals, never counted), the records behind a count as
// artifact rows, and the selected item shared with the Evidence tab (`x` or `m`). Nothing here
// shows content: rows are metadata, device times are shown as written.
import { useCallback, useEffect, useState } from "react";
import { artifactParam, type ArtifactKind, type ArtifactRow } from "@/lib/api/artifacts";
import { errorText } from "@/lib/api/client";
import type { ClockPlacement, TimelineBucket } from "@/lib/api/types";
import { timelineMixedApi, type MixedStatusCounts, type MixedTimelineLocate, type TimelineKindLane } from "@/lib/api/timelineMixed";
import { fmtDateTime, zoneName, type CaseParams } from "@/lib/caseScope";
import { refParam } from "@/lib/evidenceView";
import v from "./caseView.module.css";
import e from "./evidence.module.css";
import m from "./modules.module.css";
import t from "./timelineMixed.module.css";
import { bucketText } from "./Histogram";
import { moduleQuery, useWorkspace } from "./workspace";

export const KIND_NAME: Record<ArtifactKind, string> = {
  message: "Messages",
  record: "Device records",
  image: "Images",
  document: "Documents",
  video: "Video",
  audio: "Audio",
  unsupported: "Unsupported files",
};
const KIND_ONE: Record<ArtifactKind, string> = {
  message: "message",
  record: "record",
  image: "image",
  document: "document",
  video: "video",
  audio: "audio",
  unsupported: "file",
};

/** The shared selection as one item string (`x` form): a message's `m` key gets its `m` prefix. */
export function selectedItem(params: CaseParams): string | null {
  if (params.m) {
    const [f, r, i] = params.m.split(".");
    return `${f}.${r}.m${i}`;
  }
  return params.x ?? null;
}

/** A row's item string, and the URL keys that select it everywhere. */
export const rowItem = (r: ArtifactRow) => (r.event ? `${r.ref.file_id}.${r.ref.parse_revision}.m${r.event.ref.row_index}` : artifactParam(r.ref));
export const rowParams = (r: ArtifactRow): CaseParams =>
  r.event
    ? {
        m: refParam({
          fileId: r.event.ref.file_id,
          parseRevision: r.event.ref.parse_revision,
          rowIndex: r.event.ref.row_index,
        }),
        x: undefined,
      }
    : { x: artifactParam(r.ref), m: undefined };

export function itemLabel(r: ArtifactRow): string {
  const loc = r.ref.locator;
  if (loc.kind === "message") return `${r.ref.file_id} row ${loc.row_index}`;
  if (loc.kind === "record") return `${r.ref.file_id} record ${loc.record_index}${loc.source_line ? ` (line ${loc.source_line})` : ""}`;
  return `${r.ref.file_id} ${KIND_ONE[r.kind]}`;
}

/** How the row's time is known, in plain words (the evidence for its placement). */
export function timeBasis(r: ArtifactRow): string {
  const written = r.native_time ? `: ${r.native_time}` : "";
  switch (r.time_status) {
    case "explicit":
      if (r.kind === "image") return `explicit (EXIF time with its offset${written})`;
      return r.kind === "record" ? `explicit (time with its offset${written})` : "explicit";
    case "assumed":
      if (r.kind === "record") return `assumed: time without an offset, read as UTC${written}`;
      if (r.kind === "image") return `assumed: EXIF time without an offset, read as UTC${written}`;
      return "assumed: zoneless time read as UTC";
    case "native_only":
      return `device time only, no calendar basis${written}`;
    case "absent":
      return "no time in the source";
    case "unreadable":
      return `time unreadable${written}`;
    case "not_read":
      return "no time read for this type";
  }
}

/** The bucket holding instant `ms`, or -1. */
export const bucketAt = (buckets: TimelineBucket[], ms: number) =>
  buckets.findIndex((b) => Date.parse(b.start_utc) <= ms && ms < Date.parse(b.end_utc));

// ---- lanes ------------------------------------------------------------------------------------

/** One strip per evidence type, aligned with the bars above (drawn inside the plot column).
 *  Solid: explicit times; hatched: assumed times (counted or not, as the header says). */
export function KindLanes({
  lanes,
  selected,
  includeAssumed,
}: {
  lanes: TimelineKindLane[];
  selected: { i0: number; i1: number } | null;
  includeAssumed: boolean;
}) {
  return (
    <div className={t.lanes} aria-hidden data-testid="type-lanes">
      {lanes.map((lane) => {
        const explicit = lane.counts.map((n, i) => n - (includeAssumed ? (lane.n_assumed[i] ?? 0) : 0));
        const max = Math.max(1, ...explicit.map((n, i) => n + (lane.n_assumed[i] ?? 0)));
        const assumed = lane.status_counts.n_assumed_in_range;
        return (
          <div key={lane.kind} data-lane={lane.kind}>
            <div className={t.laneHead}>
              <b>{KIND_NAME[lane.kind]}</b>
              <span>
                {lane.status_counts.n_counted} counted
                {assumed > 0 && !includeAssumed ? ` · ${assumed} assumed, not counted` : ""}
              </span>
            </div>
            <div className={t.lane}>
              {explicit.map((n, i) => {
                const a = lane.n_assumed[i] ?? 0;
                const h = ((n + a) / max) * 100;
                return (
                  <span key={i} className={[t.cell, selected && i >= selected.i0 && i <= selected.i1 ? t.cellSel : ""].join(" ")}>
                    {n + a > 0 && (
                      <span className={t.stack} style={{ height: `${Math.max(14, h)}%` }}>
                        {a > 0 && <span className={t.fillAssumed} style={{ flex: a }} />}
                        {n > 0 && <span className={t.fill} style={{ flex: n }} />}
                      </span>
                    )}
                  </span>
                );
              })}
            </div>
          </div>
        );
      })}
    </div>
  );
}

/** The same counts as a labelled table: every type, every time status. */
export function ByKindTable({ lanes, total, includeAssumed }: { lanes: TimelineKindLane[]; total: MixedStatusCounts; includeAssumed: boolean }) {
  const rows: [string, MixedStatusCounts][] = [
    ...lanes.map((l) => [KIND_NAME[l.kind], l.status_counts] as [string, MixedStatusCounts]),
    ["All types", total],
  ];
  return (
    <table className={t.byKind} aria-label="Counts by evidence type">
      <thead>
        <tr>
          <th scope="col">Type</th>
          <th scope="col">Counted</th>
          <th scope="col">Explicit time</th>
          <th scope="col">{`Assumed time${includeAssumed ? ", counted" : ", not counted"}`}</th>
          <th scope="col">Outside the range</th>
          <th scope="col">No time or unreadable</th>
          <th scope="col">Device time only</th>
          <th scope="col">Time not read</th>
        </tr>
      </thead>
      <tbody>
        {rows.map(([name, c]) => (
          <tr key={name}>
            <td>{name}</td>
            <td>{c.n_counted}</td>
            <td>{c.n_explicit_in_range}</td>
            <td>{c.n_assumed_in_range}</td>
            <td>{c.n_dated_outside_range}</td>
            <td>{c.n_undated_missing + c.n_undated_invalid}</td>
            <td>{c.n_native_only}</td>
            <td>{c.n_not_read}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

// ---- BT01 reconciled intervals (experimental) ---------------------------------------------------

const NATIVE_EPOCH_MS = Date.UTC(2000, 0, 1);
/** What the Timeline draws in its experimental reconciled lane: the fits of one snapshot, from
 *  this visit's fit (`visit`) or from saved declarations (`latest_saved`, the explicit policy).
 *  `source` names where each fit came from (shown in the table). */
export type ClockLane = {
  snapshotId: string;
  policy: "visit" | "latest_saved";
  fits: { source: string; referenceFormat: string; placements: ClockPlacement[] }[];
};
export type Reconciled = {
  key: string;
  source: string;
  item: string;
  fileId: string;
  sourceRow: number;
  lo: number;
  hi: number;
  loText: string;
  hiText: string;
};

/** The placed records of the lane's fits as UTC-axis intervals: each reference clock's written
 *  wall time read as UTC (assumed), exactly as a device-local time is. A counter reference clock
 *  has no calendar basis: its fit is left out (null when every fit has one). */
export function reconciledIntervals(lane: ClockLane | null): Reconciled[] | null {
  if (!lane) return null;
  const fits = lane.fits.filter((f) => f.referenceFormat !== "seconds");
  if (lane.fits.length && !fits.length) return null;
  return fits.flatMap((f) => f.placements.flatMap((x) => {
    const iv = x.interval;
    if (!iv) return [];
    return [
      {
        key: `${f.source}.${x.ref.file_id}.${x.ref.source_row}.${x.role}`,
        source: f.source,
        item: `${x.ref.file_id}.${x.ref.parse_revision}.r${x.ref.record_index}`,
        fileId: x.ref.file_id,
        sourceRow: x.ref.source_row,
        lo: NATIVE_EPOCH_MS + iv.lower_s * 1000,
        hi: NATIVE_EPOCH_MS + iv.upper_s * 1000,
        loText: iv.lower_text,
        hiText: iv.upper_text,
      },
    ];
  }));
}

/** Fractional bucket position (0..n) of an instant, clamped to the plot. */
function pos(buckets: TimelineBucket[], ms: number): number {
  const n = buckets.length;
  const first = buckets[0];
  const last = buckets[n - 1];
  if (!first || !last || ms <= Date.parse(first.start_utc)) return 0;
  if (ms >= Date.parse(last.end_utc)) return n;
  const i = bucketAt(buckets, ms);
  const b = buckets[i];
  if (!b) return 0;
  const a = Date.parse(b.start_utc);
  return i + (ms - a) / (Date.parse(b.end_utc) - a);
}

export function ReconciledStrip({
  items,
  buckets,
  current,
  onPick,
}: {
  items: Reconciled[];
  buckets: TimelineBucket[];
  current: string | null;
  onPick: (item: string) => void;
}) {
  const n = buckets.length;
  if (!n || !items.length) return null;
  return (
    <div>
      <div className={t.laneHead}>
        <b>
          Reconciled device times <span className={t.exp}>Experimental</span>
        </b>
        <span>intervals, not counted</span>
      </div>
      <div className={t.intervals} data-testid="reconciled-lane">
        {items.map((x) => {
          const a = pos(buckets, x.lo);
          const z = pos(buckets, x.hi);
          return (
            <button
              key={x.key}
              type="button"
              className={t.interval}
              style={{
                left: `${(a / n) * 100}%`,
                width: `${((z - a) / n) * 100}%`,
              }}
              aria-pressed={current === x.item}
              aria-label={`${x.fileId} row ${x.sourceRow}: reconciled between ${x.loText} and ${x.hiText} on the reference clock (experimental)`}
              title={`${x.fileId} row ${x.sourceRow} · ${x.loText} – ${x.hiText}`}
              onPointerDown={(ev) => ev.stopPropagation()}
              onClick={() => onPick(x.item)}
            />
          );
        })}
      </div>
    </div>
  );
}

export function ReconciledTable({
  items,
  buckets,
  tz,
  current,
  onPick,
}: {
  items: Reconciled[];
  buckets: TimelineBucket[];
  tz: string;
  current: string | null;
  onPick: (item: string) => void;
}) {
  return (
    <table className={m.table} aria-label="Reconciled device times (experimental)">
      <thead>
        <tr>
          <th scope="col">Record</th>
          <th scope="col">From</th>
          <th scope="col">Earliest – latest on the reference clock</th>
          <th scope="col">Read as UTC, shown in {zoneName(tz)}</th>
          <th scope="col">In the range</th>
        </tr>
      </thead>
      <tbody>
        {items.map((x) => {
          const inRange = bucketAt(buckets, x.lo) >= 0 || bucketAt(buckets, x.hi) >= 0;
          return (
            <tr key={x.key} className={current === x.item ? m.rowSel : undefined}>
              <td>
                <button type="button" className={t.pick} onClick={() => onPick(x.item)} aria-pressed={current === x.item}>
                  {x.fileId} row {x.sourceRow}
                </button>
              </td>
              <td>{x.source}</td>
              <td>
                {x.loText} – {x.hiText}
              </td>
              <td>
                {fmtDateTime(x.lo, tz)} – {fmtDateTime(x.hi, tz)}
              </td>
              <td>{inRange ? "yes" : "outside the buckets"}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

// ---- records behind a count ---------------------------------------------------------------------

type Page = {
  rows: ArtifactRow[];
  total: number;
  byKind: Record<string, number>;
  next: string | null;
};

export function MixedRecords({
  stateKey,
  selection,
  caption,
  current,
  onPick,
}: {
  stateKey: string | null;
  selection: {
    kind: "dated" | "undated";
    start?: string;
    end?: string;
    includeAssumed: boolean;
  } | null;
  caption: string;
  current: string | null;
  onPick: (r: ArtifactRow) => void;
}) {
  const w = useWorkspace();
  const { caseData, loc, go, pin } = w;
  const tz = loc.scope.tz;
  const [page, setPage] = useState<{ key: string; data: Page } | null>(null);
  const [state, setState] = useState<{
    key: string;
    kind: "loading" | "error";
    message?: string;
  } | null>(null);
  const [again, setAgain] = useState(0);

  const load = useCallback(
    async (cursor: string | null): Promise<Page> => {
      if (!selection) return { rows: [], total: 0, byKind: {}, next: null };
      const q = moduleQuery(loc.scope, pin);
      const r = await timelineMixedApi.records(caseData.case_id, {
        fileIds: q.fileIds,
        accountRefs: q.accountRefs,
        kinds: loc.scope.kinds,
        snapshotId: pin.current ?? undefined,
        selection: selection.kind,
        start: selection.start,
        end: selection.end,
        includeAssumed: selection.includeAssumed,
        limit: 50,
        cursor: cursor ?? undefined,
      });
      return {
        rows: r.rows,
        total: r.n_records,
        byKind: r.n_by_kind,
        next: r.next_cursor ?? null,
      };
    },
    [selection, loc.scope, pin, caseData.case_id],
  );

  useEffect(() => {
    if (!stateKey) return;
    let live = true;
    setState({ key: stateKey, kind: "loading" });
    load(null)
      .then((data) => {
        if (!live) return;
        setPage({ key: stateKey, data });
        setState(null);
      })
      .catch((err: unknown) => {
        if (live)
          setState({
            key: stateKey,
            kind: "error",
            message: errorText(err, "The records could not be read."),
          });
      });
    return () => {
      live = false;
    };
    // `load` follows the key; a new key is a new selection.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stateKey, again]);

  const more = async () => {
    if (!page?.data.next) return;
    const key = page.key;
    try {
      const p = await load(page.data.next);
      setPage((cur) => (cur && cur.key === key ? { key, data: { ...p, rows: [...cur.data.rows, ...p.rows] } } : cur));
    } catch (err) {
      setState({
        key,
        kind: "error",
        message: errorText(err, "The records could not be read."),
      });
    }
  };

  if (!stateKey) return null;
  const data = page && page.key === stateKey ? page.data : null;
  const st = state && state.key === stateKey ? state : null;
  const split = data
    ? Object.entries(data.byKind)
        .map(([k, n]) => `${n} ${n === 1 ? KIND_ONE[k as ArtifactKind] : KIND_NAME[k as ArtifactKind].toLowerCase()}`)
        .join(", ")
    : "";
  return (
    <div className={m.records} data-testid="records">
      <div className={m.recCaption}>
        <span data-testid="selection-label">{caption}</span>
      </div>
      {st?.kind === "error" && (
        <div className={e.state} data-state="error" role="alert">
          <b>The records could not be read.</b>
          <span>{st.message}</span>
          <button type="button" className={e.action} onClick={() => setAgain((n) => n + 1)}>
            Try again
          </button>
        </div>
      )}
      {!data && st?.kind === "loading" && <p className={m.muted}>Reading the records…</p>}
      {data && (
        <>
          <p className={m.muted} aria-live="polite">
            <span data-testid="records-count">
              {data.total} record{data.total === 1 ? "" : "s"}
            </span>
            {split && <span data-testid="records-split"> · {split}</span>}
            {st?.kind === "loading" ? " · updating…" : ""}
          </p>
          {data.rows.length ? (
            <div className={`${m.evScroll} ${m.recScroll}`}>
              <table className={m.evTable} aria-label="Records in the selection">
                <thead>
                  <tr>
                    <th scope="col">Time ({zoneName(tz)})</th>
                    <th scope="col">Type</th>
                    <th scope="col">Exhibit · item</th>
                    <th scope="col">How the time is known</th>
                    <th scope="col">Account</th>
                    <th scope="col">
                      <span className={m.srOnly}>Open</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {data.rows.map((r) => {
                    const item = rowItem(r);
                    const label = itemLabel(r);
                    return (
                      <tr key={item} data-item={item} data-kind={r.kind} aria-selected={current === item}>
                        <td className={m.cTime}>{r.timestamp?.utc ? fmtDateTime(r.timestamp.utc, tz) : "–"}</td>
                        <td>{KIND_ONE[r.kind].charAt(0).toUpperCase() + KIND_ONE[r.kind].slice(1)}</td>
                        <td>
                          <button
                            type="button"
                            className={t.pick}
                            aria-pressed={current === item}
                            aria-label={`Select ${label}`}
                            onClick={() => onPick(r)}
                          >
                            <span className={v.ex}>{r.ref.file_id}</span> {label.slice(r.ref.file_id.length + 1)}
                          </button>
                        </td>
                        <td className={t.basis}>{timeBasis(r)}</td>
                        <td className={m.cWho}>{r.account_label ?? "–"}</td>
                        <td className={m.right}>
                          <button
                            type="button"
                            className={m.link}
                            aria-label={`Open ${label} in Evidence`}
                            onClick={() => go({ tab: "evidence", merge: rowParams(r) }, true)}
                          >
                            Open
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : (
            <p className={m.muted}>No records in this selection.</p>
          )}
          {data.next && (
            <button type="button" className={e.more} onClick={() => void more()}>
              Show more ({data.total - data.rows.length} left)
            </button>
          )}
        </>
      )}
    </div>
  );
}

// ---- the selected item ----------------------------------------------------------------------------

const PLACEMENT: Record<MixedTimelineLocate["placement"], string> = {
  counted: "counted in its bucket",
  assumed_not_counted: "assumed time, not counted under “Explicit times only”",
  outside_range: "dated outside the range",
  undated: "on the undated list (no calendar time)",
  outside_scope: "outside the current filters",
  not_found: "not in these exhibits any more",
};

export function SelectedItem({
  located,
  buckets,
  granularity,
  tz,
  onBucket,
  onUndated,
  onCountAssumed,
  onClearFilters,
  onClear,
}: {
  located: MixedTimelineLocate | null;
  buckets: TimelineBucket[];
  granularity: string;
  tz: string;
  onBucket: (i: number) => void;
  onUndated: () => void;
  onCountAssumed: () => void;
  onClearFilters: () => void;
  onClear: () => void;
}) {
  const { go } = useWorkspace();
  if (!located) return null;
  const r = located.row;
  const utc = r?.timestamp?.utc ? Date.parse(r.timestamp.utc) : null;
  const i = utc === null ? -1 : bucketAt(buckets, utc);
  const b = i >= 0 ? buckets[i] : undefined;
  return (
    <div className={t.selected} data-testid="timeline-selected" data-placement={located.placement}>
      <span>
        Selected: <b>{r ? itemLabel(r) : located.item.split(".")[0]}</b>
        {r && ` · ${timeBasis(r)}`}
      </span>
      <span data-testid="timeline-selected-placement">
        {PLACEMENT[located.placement]}
        {b && located.placement !== "outside_scope" ? ` · ${bucketText(b, granularity, tz)}` : ""}
      </span>
      {b && located.placement !== "outside_scope" && (
        <button type="button" className={m.link} onClick={() => onBucket(i)}>
          Show its bucket
        </button>
      )}
      {located.placement === "assumed_not_counted" && (
        <button type="button" className={m.link} onClick={onCountAssumed}>
          Count assumed times
        </button>
      )}
      {located.placement === "undated" && (
        <button type="button" className={m.link} onClick={onUndated}>
          List undated
        </button>
      )}
      {located.placement === "outside_scope" && (
        <button type="button" className={m.link} onClick={onClearFilters}>
          Clear filters
        </button>
      )}
      {r && (
        <button type="button" className={m.link} onClick={() => go({ tab: "evidence", merge: rowParams(r) }, true)}>
          Open in Evidence
        </button>
      )}
      <button type="button" className={m.link} onClick={onClear}>
        Clear selection
      </button>
    </div>
  );
}

/** Where the shared selection sits under the scope (late answers for an old scope dropped). */
export function useLocate(item: string | null, key: string | null): MixedTimelineLocate | null {
  const { caseData, loc, pin } = useWorkspace();
  const [got, setGot] = useState<{
    key: string;
    data: MixedTimelineLocate;
  } | null>(null);
  const full = item && key ? `${key}|${item}` : null;
  useEffect(() => {
    if (!full || !item || !pin.current) return;
    let live = true;
    const q = moduleQuery(loc.scope, pin);
    timelineMixedApi
      .locate(caseData.case_id, {
        ...q,
        kinds: loc.scope.kinds,
        item,
        snapshotId: pin.current,
      })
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
