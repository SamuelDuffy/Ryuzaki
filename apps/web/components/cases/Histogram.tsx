"use client";

// The timeline histogram: one bar per local bucket, height = observed records counted under the
// active policy (a zero-height bar is zero observed records, drawn as a baseline tick). Drag
// across bars (the brush) or Shift+Arrow to select a run of buckets; click or Enter selects one;
// Escape clears. The selection narrows the records table and can become the shared date range.
import { useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode } from "react";
import type { TimelineBucket } from "@/lib/api/types";
import { fmtDay, fmtShort, zoneName } from "@/lib/caseScope";
import m from "./modules.module.css";
import t from "./timelineMixed.module.css";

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
  /** RP11: the bucket holding the item selected in another view (a marker under its bar). */
  marked?: number;
  /** RP11: strips drawn under the axis in the same columns (type lanes, intervals). */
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
      onSelect(null);
    }
  };

  const ticks = n <= 1 ? [0] : [...new Set([0, Math.round((n - 1) / 4), Math.round((n - 1) / 2), Math.round((3 * (n - 1)) / 4), n - 1])];

  return (
    <div className={m.hist}>
      <div className={m.histY} aria-hidden>
        <span>{max}</span>
        <span>0</span>
      </div>
      <div>
        <div
          ref={plot}
          className={m.histPlot}
          role="group"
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
                className={[m.bar, inSel(i) ? m.barSel : "", show && !inSel(i) ? m.barDim : ""].join(" ")}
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
                <span className={m.barFill} style={{ height: `${(b.count / max) * 100}%` }}>
                  {assumedCounted > 0 && <span className={m.barAssumed} style={{ height: `${(assumedCounted / b.count) * 100}%` }} />}
                </span>
                {b.count === 0 && <span className={m.barZero} />}
                {i === marked && <span className={t.mark} />}
              </button>
            );
          })}
        </div>
        <div className={m.histX} aria-hidden>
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
