"use client";

// RP05: the artifact table's multi-selection. Two forms:
// - listed items (click a checkbox, Space): artifact ids with their refs;
// - a Shift-range (Shift-click, Shift+Arrow) from an anchor row to a focus row, held by their
//   positions in the table's whole order (dated rows, then undated rows, in the pinned snapshot).
//   The range may cover rows not yet loaded ("Show more"): the server resolves it by the same
//   order when an action is applied, so its count is exact without reading every page.
// A plain row click moves the anchor without selecting. The selection never holds row content.
// A view whose list is complete (Conversations) passes `listed`: a range there is resolved at
// once into listed items, since the server's order is not the view's. `memo` keeps the selection
// in memory across sections and Back (ids and refs only; never storage).
import { useCallback, useMemo, useRef, useState } from "react";
import type { KeyboardEvent } from "react";
import type { ArtifactRef, ArtifactRow } from "@/lib/api/artifacts";

export type Selection =
  | { mode: "none"; anchor: string | null; anchorPos: number | null }
  | { mode: "items"; items: Map<string, ArtifactRef>; anchor: string | null; anchorPos: number | null }
  | { mode: "range"; anchor: string; anchorPos: number; focus: string; focusPos: number };

const NONE: Selection = { mode: "none", anchor: null, anchorPos: null };
/** Selections kept while the examiner visits another section (memory only, per view and query). */
const kept = new Map<string, Selection>();

export type RangeSelection = {
  sel: Selection;
  count: number;
  isSelected: (row: ArtifactRow) => boolean;
  /** Add or remove one row (checkbox, Space). */
  toggle: (row: ArtifactRow) => void;
  /** A range from the anchor to this row (Shift-click, Shift+Arrow). */
  extend: (row: ArtifactRow) => void;
  /** Move the anchor (a plain row click), keeping the selection. */
  setAnchor: (row: ArtifactRow) => void;
  clear: () => void;
  /** Replace the selection by listed items (a reopened operation). */
  setItems: (items: { artifact_id: string; ref: ArtifactRef }[]) => void;
  /** Space and Shift+Arrow on a row; whether the key was handled. */
  onRowKey: (k: KeyboardEvent<HTMLTableRowElement>, i: number, rows: ArtifactRow[], move: (row: ArtifactRow) => void) => boolean;
};

/** `posOf`: a loaded row's position in the table's whole order (null when it is not listed). */
export function useRangeSelection(
  posOf: (row: ArtifactRow) => number | null,
  onChange?: () => void,
  { memo, listed }: { memo?: string; listed?: ArtifactRow[] | null } = {},
): RangeSelection {
  const [sel, setSelState] = useState<Selection>(() => (memo && kept.get(memo)) || NONE);
  // The latest selection, read by the handlers: a Shift-click that lands before React has
  // rendered the previous click (the anchor) must still see that anchor.
  const latest = useRef(sel);
  latest.current = sel;
  const setSel = useCallback(
    (next: Selection) => {
      latest.current = next;
      setSelState(next);
      if (memo) kept.set(memo, next);
    },
    [memo],
  );

  const change = useCallback(
    (next: Selection) => {
      setSel(next);
      onChange?.();
    },
    [onChange, setSel],
  );

  const isSelected = useCallback(
    (row: ArtifactRow) => {
      if (sel.mode === "items") return sel.items.has(row.artifact_id);
      if (sel.mode !== "range") return false;
      const p = posOf(row);
      const [lo, hi] = sel.anchorPos <= sel.focusPos ? [sel.anchorPos, sel.focusPos] : [sel.focusPos, sel.anchorPos];
      return p !== null && p >= lo && p <= hi;
    },
    [sel, posOf],
  );

  let count = 0;
  if (sel.mode === "items") count = sel.items.size;
  else if (sel.mode === "range") count = Math.abs(sel.focusPos - sel.anchorPos) + 1;

  /** The first Shift+Arrow's selection: a range, or two listed items in a complete list. */
  const start = (here: ArtifactRow, to: ArtifactRow, p: number, q: number): Selection =>
    listed
      ? { mode: "items", items: new Map([[here.artifact_id, here.ref], [to.artifact_id, to.ref]]), anchor: here.artifact_id, anchorPos: p }
      : { mode: "range", anchor: here.artifact_id, anchorPos: p, focus: to.artifact_id, focusPos: q };

  return useMemo<RangeSelection>(() => {
    const toggle = (row: ArtifactRow) => {
      const sel = latest.current;
      const items = new Map(sel.mode === "items" ? sel.items : []);
      if (sel.mode === "range") {
        // A checkbox or Space inside a range starts a new list from that row.
        return change({ mode: "items", items: new Map([[row.artifact_id, row.ref]]), anchor: row.artifact_id, anchorPos: posOf(row) });
      }
      if (items.has(row.artifact_id)) items.delete(row.artifact_id);
      else items.set(row.artifact_id, row.ref);
      change(items.size ? { mode: "items", items, anchor: row.artifact_id, anchorPos: posOf(row) } : { mode: "none", anchor: row.artifact_id, anchorPos: posOf(row) });
    };
    const extend = (row: ArtifactRow) => {
      const sel = latest.current;
      const { anchor, anchorPos } = sel;
      const p = posOf(row);
      if (!anchor || anchorPos === null || p === null) return toggle(row);
      if (listed) {
        // A complete list: the range becomes the listed rows between anchor and row.
        const a = listed.findIndex((r) => r.artifact_id === anchor);
        const b = listed.findIndex((r) => r.artifact_id === row.artifact_id);
        if (a < 0 || b < 0) return toggle(row);
        const items = new Map<string, ArtifactRef>();
        for (const r of listed.slice(Math.min(a, b), Math.max(a, b) + 1)) items.set(r.artifact_id, r.ref);
        return change({ mode: "items", items, anchor, anchorPos });
      }
      change({ mode: "range", anchor, anchorPos, focus: row.artifact_id, focusPos: p });
    };
    const setAnchor = (row: ArtifactRow) => {
      const sel = latest.current;
      if (sel.mode === "range") return;
      setSel({ ...sel, anchor: row.artifact_id, anchorPos: posOf(row) });
    };
    return {
      sel,
      count,
      isSelected,
      toggle,
      extend,
      setAnchor,
      clear: () => change(NONE),
      setItems: (list) =>
        setSel(list.length ? { mode: "items", items: new Map(list.map((x) => [x.artifact_id, x.ref])), anchor: null, anchorPos: null } : NONE),
      onRowKey: (k, i, rows, move) => {
        const sel = latest.current;
        const here = rows[i];
        if (!here) return false;
        if (k.key === " " && !k.shiftKey) {
          k.preventDefault();
          toggle(here);
          return true;
        }
        if (k.shiftKey && (k.key === "ArrowDown" || k.key === "ArrowUp")) {
          k.preventDefault();
          const to = rows[Math.max(0, Math.min(rows.length - 1, i + (k.key === "ArrowDown" ? 1 : -1)))];
          if (!to) return true;
          if (sel.mode === "none" || sel.anchor === null) {
            // The first Shift+Arrow starts the range at the row it leaves.
            const p = posOf(here);
            const q = posOf(to);
            if (p !== null && q !== null) change(start(here, to, p, q));
          } else extend(to);
          move(to);
          return true;
        }
        return false;
      },
    };
  }, [sel, count, isSelected, change, posOf, listed, setSel]);
}
