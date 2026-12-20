"use client";

// The one table of the app: labelled (caption), sortable headers, one item per row, keyboard row
// navigation (Up/Down, Home/End, PageUp/PageDown), Enter to open, Space or Ctrl/Cmd-click to
// toggle selection, Shift-click or Shift+Up/Down to extend a range. The focused ("active") row
// is a roving tab stop, so Tab enters the table once and leaves it once. Sort and selection can
// be controlled (URL-backed state in the shell) or left to the table.
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type MouseEvent, type ReactNode } from "react";
import { Icon } from "./Icon";
import t from "./table.module.css";

export type Column<T> = {
  id: string;
  header: ReactNode;
  /** Plain header text for aria and the sort button label when `header` is not a string. */
  headerText?: string;
  cell: (row: T) => ReactNode;
  /** Present = sortable. Return a string or number. */
  sortValue?: (row: T) => string | number | null;
  align?: "start" | "end";
  /** CSS width (e.g. "120px", "30%"). */
  width?: string;
  /** Keep on one line and truncate. */
  nowrap?: boolean;
  mono?: boolean;
};

export type SortState = { column: string; dir: "asc" | "desc" } | null;

export type DataTableProps<T> = {
  /** What the list is. Shown as the caption (visually hidden with `hideCaption`). */
  caption: string;
  hideCaption?: boolean;
  columns: Column<T>[];
  rows: T[];
  rowKey: (row: T) => string;
  /** Selection (checkbox column). Omit for a table without selection. */
  selection?: ReadonlySet<string>;
  onSelectionChange?: (next: Set<string>) => void;
  /** The focused/open row (drives the inspector). */
  activeKey?: string | null;
  onActiveChange?: (key: string | null, row: T | null) => void;
  /** Enter or double click. */
  onOpen?: (row: T) => void;
  sort?: SortState;
  onSortChange?: (s: SortState) => void;
  defaultSort?: SortState;
  empty?: ReactNode;
  /** Fixed max height with a sticky header; otherwise the page scrolls. */
  maxHeight?: string;
  rowLabel?: (row: T) => string;
  /** Extra data-* attributes per row (test hooks, state for styling); never text content. */
  rowAttrs?: (row: T) => Record<`data-${string}`, string | undefined>;
  "data-testid"?: string;
};

const SORT_ICON = { asc: "arrow-up", desc: "arrow-down" } as const;
function ariaSort(dir: "asc" | "desc" | null, sortable: boolean) {
  if (dir) return dir === "asc" ? "ascending" : "descending";
  return sortable ? "none" : undefined;
}
/** Header click: ascending, then descending, then back to the default order. */
function nextSort(column: string, dir: "asc" | "desc" | null, fallback: SortState): SortState {
  if (dir === "asc") return { column, dir: "desc" };
  if (dir === "desc") return fallback;
  return { column, dir: "asc" };
}
const NO_SELECTION: ReadonlySet<string> = new Set();
const ignore = () => undefined;

function compare(a: string | number | null, b: string | number | null) {
  if (a === b) return 0;
  if (a === null) return 1;
  if (b === null) return -1;
  if (typeof a === "number" && typeof b === "number") return a - b;
  return String(a).localeCompare(String(b), "en-GB", { numeric: true, sensitivity: "base" });
}

export function DataTable<T>({
  caption,
  hideCaption,
  columns,
  rows,
  rowKey,
  selection,
  onSelectionChange,
  activeKey,
  onActiveChange,
  onOpen,
  sort: sortProp,
  onSortChange,
  defaultSort = null,
  empty,
  maxHeight,
  rowLabel,
  rowAttrs,
  ...rest
}: DataTableProps<T>) {
  const [sortLocal, setSortLocal] = useState<SortState>(defaultSort);
  const sort = sortProp !== undefined ? sortProp : sortLocal;
  const setSort = (s: SortState) => (onSortChange ? onSortChange(s) : setSortLocal(s));
  const [activeLocal, setActiveLocal] = useState<string | null>(null);
  const active = activeKey !== undefined ? activeKey : activeLocal;
  const anchor = useRef<string | null>(null);
  const rowRefs = useRef(new Map<string, HTMLTableRowElement>());
  const selectable = !!selection && !!onSelectionChange;
  const sel = selection ?? NO_SELECTION;
  const setSel: (next: Set<string>) => void = onSelectionChange ?? ignore;

  const sorted = useMemo(() => {
    if (!sort) return rows;
    const col = columns.find((c) => c.id === sort.column);
    if (!col?.sortValue) return rows;
    const sv = col.sortValue;
    const out = [...rows].sort((a, b) => compare(sv(a), sv(b)));
    return sort.dir === "desc" ? out.reverse() : out;
  }, [rows, sort, columns]);
  const keys = useMemo(() => sorted.map(rowKey), [sorted, rowKey]);

  const setActive = useCallback(
    (k: string | null, focus = true) => {
      if (activeKey === undefined) setActiveLocal(k);
      onActiveChange?.(k, k === null ? null : (sorted[keys.indexOf(k)] ?? null));
      if (focus && k) rowRefs.current.get(k)?.focus();
    },
    [activeKey, onActiveChange, sorted, keys],
  );

  // Keep the active row focusable when the rows change under it.
  useEffect(() => {
    if (active && !keys.includes(active) && activeKey === undefined) setActiveLocal(null);
  }, [keys, active, activeKey]);

  const range = (from: string, to: string) => {
    const a = keys.indexOf(from);
    const b = keys.indexOf(to);
    if (a < 0 || b < 0) return [to];
    return keys.slice(Math.min(a, b), Math.max(a, b) + 1);
  };

  const toggle = (k: string) => {
    if (!selectable) return;
    const next = new Set(sel);
    if (next.has(k)) next.delete(k);
    else next.add(k);
    anchor.current = k;
    setSel(next);
  };
  const extend = (k: string, additive = false) => {
    if (!selectable) return;
    const from = anchor.current ?? active ?? k;
    const next = new Set(additive ? sel : []);
    for (const x of range(from, k)) next.add(x);
    setSel(next);
  };

  const onRowClick = (e: MouseEvent, k: string) => {
    if (selectable && e.shiftKey) {
      e.preventDefault();
      extend(k, e.metaKey || e.ctrlKey);
    } else if (selectable && (e.metaKey || e.ctrlKey)) toggle(k);
    else anchor.current = k;
    setActive(k, false);
  };

  const onKey = (e: KeyboardEvent<HTMLTableRowElement>, k: string) => {
    // Keys typed into a control inside a cell (an input, a select) belong to that control.
    if (e.target !== e.currentTarget) return;
    const i = keys.indexOf(k);
    const page = 10;
    const target = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: keys.length - 1, PageDown: i + page, PageUp: i - page }[e.key];
    if (target !== undefined) {
      e.preventDefault();
      const next = keys[Math.max(0, Math.min(keys.length - 1, target))];
      if (!next) return;
      if (e.shiftKey && selectable) {
        if (!anchor.current) anchor.current = k;
        extend(next);
      } else anchor.current = next;
      setActive(next);
      return;
    }
    if (e.key === " " && selectable) {
      e.preventDefault();
      toggle(k);
    } else if (e.key === "Enter" && onOpen) {
      e.preventDefault();
      const row = sorted[i];
      if (row) onOpen(row);
    } else if (e.key === "Escape" && selectable && sel.size) {
      e.preventDefault();
      setSel(new Set());
    } else if (e.key.toLowerCase() === "a" && (e.metaKey || e.ctrlKey) && selectable) {
      e.preventDefault();
      setSel(new Set(keys));
    }
  };

  const allSelected = selectable && keys.length > 0 && keys.every((k) => sel.has(k));
  const someSelected = selectable && keys.some((k) => sel.has(k));
  const tabStop = active && keys.includes(active) ? active : keys[0];

  return (
    <div className={t.wrap} style={maxHeight ? { maxHeight, overflow: "auto" } : undefined} data-testid={rest["data-testid"]}>
      <table className={t.table} aria-multiselectable={selectable || undefined}>
        <caption className={hideCaption ? t.srOnly : t.caption}>{caption}</caption>
        <colgroup>
          {selectable && <col style={{ width: 36 }} />}
          {columns.map((c) => (
            <col key={c.id} style={c.width ? { width: c.width } : undefined} />
          ))}
        </colgroup>
        <thead>
          <tr>
            {selectable && (
              <th scope="col" className={t.check}>
                <input
                  type="checkbox"
                  aria-label={allSelected ? "Clear selection" : "Select all rows"}
                  checked={allSelected}
                  ref={(el) => {
                    if (el) el.indeterminate = !allSelected && someSelected;
                  }}
                  onChange={() => setSel(allSelected ? new Set() : new Set(keys))}
                />
              </th>
            )}
            {columns.map((c) => {
              const dir = sort?.column === c.id ? sort.dir : null;
              return (
                <th
                  key={c.id}
                  scope="col"
                  className={c.align === "end" ? t.end : undefined}
                  aria-sort={ariaSort(dir, !!c.sortValue)}
                >
                  {c.sortValue ? (
                    <button
                      type="button"
                      className={t.sortBtn}
                      onClick={() => setSort(nextSort(c.id, dir, defaultSort))}
                    >
                      {c.header}
                      <span className={dir ? t.sortOn : t.sortOff}>
                        <Icon name={dir ? SORT_ICON[dir] : "chevrons-up-down"} size={12} />
                      </span>
                    </button>
                  ) : (
                    c.header
                  )}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {sorted.map((row, i) => {
            const k = keys[i] as string;
            const picked = selectable && sel.has(k);
            return (
              <tr
                key={k}
                ref={(el) => {
                  if (el) rowRefs.current.set(k, el);
                  else rowRefs.current.delete(k);
                }}
                tabIndex={k === tabStop ? 0 : -1}
                aria-selected={selectable ? picked : undefined}
                aria-current={k === active ? "true" : undefined}
                aria-label={rowLabel?.(row)}
                data-active={k === active || undefined}
                data-selected={picked || undefined}
                className={t.row}
                {...rowAttrs?.(row)}
                onClick={(e) => onRowClick(e, k)}
                onDoubleClick={() => onOpen?.(row)}
                onKeyDown={(e) => onKey(e, k)}
                onFocus={() => {
                  if (active !== k && activeKey === undefined) setActiveLocal(k);
                }}
              >
                {selectable && (
                  <td className={t.check} onClick={(e) => e.stopPropagation()}>
                    <input
                      type="checkbox"
                      tabIndex={-1}
                      aria-label={`Select ${rowLabel?.(row) ?? `row ${i + 1}`}`}
                      checked={picked}
                      onChange={(e) => {
                        const ev = e.nativeEvent as unknown as globalThis.MouseEvent;
                        if (ev.shiftKey) extend(k, true);
                        else toggle(k);
                      }}
                    />
                  </td>
                )}
                {columns.map((c) => (
                  <td key={c.id} className={[c.align === "end" && t.end, c.nowrap && t.nowrap, c.mono && t.mono].filter(Boolean).join(" ") || undefined}>
                    {c.cell(row)}
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
      {!rows.length && empty && <div className={t.empty}>{empty}</div>}
    </div>
  );
}
