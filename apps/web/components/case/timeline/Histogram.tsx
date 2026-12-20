"use client";

// The timeline chart: one bar per local bucket, height = observed records counted under the
// active policy (a zero-height bar is zero observed records, drawn as a baseline tick; assumed
// times counted under the policy are hatched). Drag across bars (the brush) or Shift+Arrow to
// select a run of buckets; click, Enter or Space selects one; Escape clears. The selection lists
// its records below and can become the case's date range. Under the axis, in the same columns:
// one strip per evidence type (RP11) and the experimental lane of reconciled device intervals.
import { useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode } from "react";
import type { TimelineBucket } from "@/lib/api/types";
import type { TimelineKindLane } from "@/lib/api/timelineMixed";
import { bucketAt, type Reconciled } from "@/lib/clockLane";
import { fmtDay, fmtShort, zoneName } from "@/lib/caseScope";
import { KIND_NAME } from "./records";
import s from "./timeline.module.css";

export type Span = { i0: number; i1: number };

export function bucketText(b: TimelineBucket, granularity: string, tz: string): string {
  if (granularity === "hour") return `${fmtShort(b.start_utc, tz)} ${b.zone_abbrev_start}`;
  if (granularity === "month")
    return new Intl.DateTimeFormat("en-GB", { month: "short", year: "numeric", timeZone: tz }).format(new Date(b.start_utc));
  if (granularity === "week") return `week of ${fmtDay(b.start_utc, tz)}`;
  return fmtDay(b.start_utc, tz);
}

export function Histogram({
  buckets,
  granularity,
  tz,
  selected,
  onSelect,
  marked = -1,
  children,
}: {
  buckets: TimelineBucket[];
  granularity: string;
  tz: string;
  selected: Span | null;
  onSelect: (span: Span | null) => void;
  /** The bucket holding the item selected here or in another view (a marker under its bar). */
  marked?: number;
  /** Strips drawn under the axis in the same columns (type lanes, intervals). */
  children?: ReactNode;
}) {
  const [focus, setFocus] = useState(0);
  const [drag, setDrag] = useState<{ a: number; b: number; moved: boolean } | null>(null);
  const anchor = useRef<number | null>(null);
  const bars = useRef<(HTMLButtonElement | null)[]>([]);
  const plot = useRef<HTMLDivElement>(null);
  const max = Math.max(1, ...buckets.map((b) => b.count));
  const n = buckets.length;
  const show = drag ? { i0: Math.min(drag.a, drag.b), i1: Math.max(drag.a, drag.b) } : selected;
  const inSel = (i: number) => !!show && i >= show.i0 && i <= show.i1;
  const tab = Math.min(focus, n - 1);

  const indexAt = (x: number) => {
    const r = plot.current?.getBoundingClientRect();
    if (!r || !n) return 0;
    return Math.max(0, Math.min(n - 1, Math.floor(((x - r.left) / r.width) * n)));
  };
  const down = (ev: PointerEvent<HTMLDivElement>) => {
    if (ev.button !== 0) return;
    const i = indexAt(ev.clientX);
    ev.currentTarget.setPointerCapture(ev.pointerId);
    setDrag({ a: i, b: i, moved: false });
  };
  const move = (ev: PointerEvent<HTMLDivElement>) => {
    if (!drag) return;
    const i = indexAt(ev.clientX);
    if (i !== drag.b) setDrag({ ...drag, b: i, moved: true });
  };
  const up = () => {
    if (!drag) return;
    const span = { i0: Math.min(drag.a, drag.b), i1: Math.max(drag.a, drag.b) };
    setDrag(null);
    setFocus(drag.b);
    anchor.current = drag.a;
    // A click on the only selected bar clears it.
    if (!drag.moved && selected && selected.i0 === span.i0 && selected.i1 === span.i1) onSelect(null);
    else onSelect(span);
  };

  const key = (ev: KeyboardEvent<HTMLButtonElement>, i: number) => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[ev.key];
    let to: number | undefined;
    if (step !== undefined) to = i + step;
    else if (ev.key === "Home") to = 0;
    else if (ev.key === "End") to = n - 1;
    if (to !== undefined) {
      ev.preventDefault();
      to = Math.max(0, Math.min(n - 1, to));
      setFocus(to);
      bars.current[to]?.focus();
      if (ev.shiftKey) {
        const a = anchor.current ?? i;
        anchor.current = a;
        onSelect({ i0: Math.min(a, to), i1: Math.max(a, to) });
      }
      return;
    }
    if (ev.key === "Enter" || ev.key === " ") {
      ev.preventDefault();
      anchor.current = i;
      if (selected && selected.i0 === i && selected.i1 === i) onSelect(null);
      else onSelect({ i0: i, i1: i });
    } else if (ev.key === "Escape") {
      ev.preventDefault();
      onSelect(null);
    }
  };

  const ticks = n <= 1 ? [0] : [...new Set([0, Math.round((n - 1) / 4), Math.round((n - 1) / 2), Math.round((3 * (n - 1)) / 4), n - 1])];

  return (
    <div className={s.hist}>
      <div className={s.histY} aria-hidden>
        <span>{max}</span>
        <span>0</span>
      </div>
      <div>
        <div
          ref={plot}
          className={s.plot}
          role="group"
          data-testid="timeline-chart"
          aria-label={`Records per ${granularity} (${zoneName(tz)}). Arrow keys move, Enter selects a bar, Shift+Arrow extends the selection, Escape clears.`}
          onPointerDown={down}
          onPointerMove={move}
          onPointerUp={up}
          onPointerCancel={() => setDrag(null)}
        >
          {buckets.map((b, i) => {
            const assumedCounted = b.count - b.n_explicit;
            return (
              <button
                key={b.index}
                ref={(el) => {
                  bars.current[i] = el;
                }}
                type="button"
                className={[s.bar, inSel(i) ? s.barSel : "", show && !inSel(i) ? s.barDim : ""].join(" ")}
                tabIndex={i === tab ? 0 : -1}
                aria-pressed={inSel(i)}
                aria-label={`${bucketText(b, granularity, tz)}: ${b.count} record${b.count === 1 ? "" : "s"}${
                  b.n_assumed ? `, ${b.n_assumed} with assumed time${assumedCounted ? " counted" : " not counted"}` : ""
                }${b.clipped ? ", bucket cut by the range" : ""}${i === marked ? ", holds the selected item" : ""}`}
                title={`${bucketText(b, granularity, tz)} · ${b.count}${b.clipped ? " · cut by the range" : ""}`}
                data-bucket={i}
                data-count={b.count}
                data-marked={i === marked || undefined}
                onKeyDown={(ev) => key(ev, i)}
                onFocus={() => setFocus(i)}
                // Pointer selection is handled by the plot (the brush).
                onClick={(ev) => ev.preventDefault()}
              >
                <span className={s.barFill} style={{ height: `${(b.count / max) * 100}%` }}>
                  {assumedCounted > 0 && <span className={s.barAssumed} style={{ height: `${(assumedCounted / b.count) * 100}%` }} />}
                </span>
                {b.count === 0 && <span className={s.barZero} />}
                {i === marked && <span className={s.mark} />}
              </button>
            );
          })}
        </div>
        <div className={s.histX} aria-hidden>
          {ticks.map((i) => {
            const b = buckets[i];
            return b ? (
              <span key={i} style={{ left: `${((i + 0.5) / n) * 100}%` }}>
                {bucketText(b, granularity, tz)}
              </span>
            ) : null;
          })}
        </div>
        {children}
      </div>
    </div>
  );
}

/** One strip per evidence type, aligned with the bars (solid: explicit; hatched: assumed). The
 *  same counts are in the "Counts by evidence type" table, which is the accessible form. */
export function KindLanes({ lanes, selected, includeAssumed }: { lanes: TimelineKindLane[]; selected: Span | null; includeAssumed: boolean }) {
  return (
    <div className={s.lanes} aria-hidden data-testid="type-lanes">
      {lanes.map((lane) => {
        const explicit = lane.counts.map((n, i) => n - (includeAssumed ? (lane.n_assumed[i] ?? 0) : 0));
        const max = Math.max(1, ...explicit.map((n, i) => n + (lane.n_assumed[i] ?? 0)));
        const assumed = lane.status_counts.n_assumed_in_range;
        return (
          <div key={lane.kind} data-lane={lane.kind}>
            <div className={s.laneHead}>
              <b>{KIND_NAME[lane.kind]}</b>
              <span>
                {lane.status_counts.n_counted} counted
                {assumed > 0 && !includeAssumed ? ` · ${assumed} assumed, not counted` : ""}
              </span>
            </div>
            <div className={s.lane}>
              {explicit.map((n, i) => {
                const a = lane.n_assumed[i] ?? 0;
                const h = ((n + a) / max) * 100;
                return (
                  <span key={i} className={[s.laneCell, selected && i >= selected.i0 && i <= selected.i1 ? s.laneSel : ""].join(" ")}>
                    {n + a > 0 && (
                      <span className={s.laneStack} style={{ height: `${Math.max(14, h)}%` }}>
                        {a > 0 && <span className={s.laneAssumed} style={{ flex: a }} />}
                        {n > 0 && <span className={s.laneFill} style={{ flex: n }} />}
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

/** The experimental lane: each reconciled record an interval on the reference clock (read as
 *  UTC, as a device-local time is). Never counted in the bars. */
export function ReconciledStrip({ items, buckets, current, onPick }: { items: Reconciled[]; buckets: TimelineBucket[]; current: string | null; onPick: (item: string) => void }) {
  const n = buckets.length;
  if (!n || !items.length) return null;
  return (
    <div className={s.lanes}>
      <div className={s.laneHead}>
        <b>
          Reconciled device times <span className={s.expTag}>Experimental</span>
        </b>
        <span>intervals, not counted</span>
      </div>
      <div className={s.intervals} data-testid="reconciled-lane">
        {items.map((x) => {
          const a = pos(buckets, x.lo);
          const z = pos(buckets, x.hi);
          return (
            <button
              key={x.key}
              type="button"
              className={s.interval}
              style={{ left: `${(a / n) * 100}%`, width: `${((z - a) / n) * 100}%` }}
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
