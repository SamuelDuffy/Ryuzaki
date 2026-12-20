"use client";

// The case's one artifact table (RP03), drawn in the design system's table style: rows of any
// kind (message, record, image, file), one item per row, labelled columns given by the caller,
// optional group rows (days in the display zone, Dated / Undated), roving tabindex and
// `aria-selected` for the open row. Message rows keep `data-ref="E1:3"` (older specs and links);
// other rows carry `data-artifact="E8:r3"`. Sortable headers when the caller passes `sort`
// (only for complete lists: a paged list stays in the server's time order). Review lanes add
// their columns from their own files.
import type { KeyboardEvent, MouseEvent, ReactNode } from "react";
import { locatorKey, type ArtifactRow } from "@/lib/api/artifacts";
import { Icon } from "@/components/ui";
import t from "@/components/case/evidence/evidence.module.css";

export type ArtifactColumn = {
  key: string;
  head: ReactNode;
  cell: (row: ArtifactRow) => ReactNode;
  className?: string;
  /** The header cell's class (e.g. to hide a column at some widths with its cells). */
  headClassName?: string;
  title?: (row: ArtifactRow) => string | undefined;
  /** Present = sortable when the table is given `sort`. */
  sortValue?: (row: ArtifactRow) => string | number | null;
  align?: "start" | "end";
};

export type RowGroup = { label?: string; ariaLabel?: string; items: { row: ArtifactRow; i: number }[] };
export type ArtifactSort = { column: string; dir: "asc" | "desc" } | null;

/** A row's stable key: exhibit, parse revision and locator key (the `x` URL form). */
export const rowKey = (r: ArtifactRow) => `${r.ref.file_id}.${r.ref.parse_revision}.${locatorKey(r.ref)}`;

const ARIA = { asc: "ascending", desc: "descending" } as const;
const SORT_ICON = { asc: "arrow-up", desc: "arrow-down" } as const;
function ariaSort(dir: "asc" | "desc" | null, sortable: boolean) {
  if (dir) return ARIA[dir];
  return sortable ? "none" : undefined;
}

export function compareValues(a: string | number | null, b: string | number | null): number {
  if (a === b) return 0;
  if (a === null) return 1;
  if (b === null) return -1;
  if (typeof a === "number" && typeof b === "number") return a - b;
  return String(a).localeCompare(String(b), "en-GB", { numeric: true, sensitivity: "base" });
}

export function ArtifactTable({
  labelledBy,
  label,
  columns,
  groups,
  isCurrent,
  tabIndexAt,
  rowRef,
  onPick,
  onKey,
  onOpen,
  isTicked,
  sort,
  onSort,
  testId,
}: {
  labelledBy?: string;
  label?: string;
  columns: ArtifactColumn[];
  groups: RowGroup[];
  isCurrent: (row: ArtifactRow) => boolean;
  /** The one row index that takes Tab (roving tabindex). */
  tabIndexAt: number;
  rowRef: (row: ArtifactRow, el: HTMLTableRowElement | null) => void;
  onPick: (row: ArtifactRow, ev: MouseEvent) => void;
  onKey: (k: KeyboardEvent<HTMLTableRowElement>, i: number) => void;
  /** Double click: open the row's audited view in the inspector. */
  onOpen?: (row: ArtifactRow) => void;
  /** Ticked for a bulk action (styling only; the checkbox column says it). */
  isTicked?: (row: ArtifactRow) => boolean;
  sort?: ArtifactSort;
  onSort?: (s: ArtifactSort) => void;
  testId?: string;
}) {
  const width = columns.length;
  const next = (c: ArtifactColumn): ArtifactSort => {
    const dir = sort?.column === c.key ? sort.dir : null;
    if (dir === "asc") return { column: c.key, dir: "desc" };
    if (dir === "desc") return null;
    return { column: c.key, dir: "asc" };
  };
  return (
    <table className={t.table} aria-labelledby={labelledBy} aria-label={labelledBy ? undefined : label} aria-multiselectable="true" data-testid={testId}>
      <thead>
        <tr>
          {columns.map((c) => {
            const dir = sort?.column === c.key ? sort.dir : null;
            const sortable = !!onSort && !!c.sortValue;
            return (
              <th
                key={c.key}
                scope="col"
                className={[c.className, c.headClassName, c.align === "end" && t.end].filter(Boolean).join(" ") || undefined}
                aria-sort={onSort ? ariaSort(dir, sortable) : undefined}
              >
                {sortable ? (
                  <button type="button" className={t.sortBtn} onClick={() => onSort(next(c))}>
                    {c.head}
                    <span className={dir ? t.sortOn : t.sortOff}>
                      <Icon name={dir ? SORT_ICON[dir] : "chevrons-up-down"} size={12} />
                    </span>
                  </button>
                ) : (
                  c.head
                )}
              </th>
            );
          })}
        </tr>
      </thead>
      {groups.map((g, gi) => (
        <tbody key={g.label ?? `g${gi}`} aria-label={g.ariaLabel ?? g.label}>
          {g.label && (
            <tr className={t.groupRow}>
              <th colSpan={width} scope="rowgroup">
                {g.label}
              </th>
            </tr>
          )}
          {g.items.map(({ row, i }) => {
            const msg = row.event?.ref;
            const current = isCurrent(row);
            return (
              <tr
                key={rowKey(row)}
                ref={(el) => rowRef(row, el)}
                className={t.row}
                aria-selected={current}
                data-active={current || undefined}
                data-selected={isTicked?.(row) || undefined}
                tabIndex={i === tabIndexAt ? 0 : -1}
                onClick={(ev) => onPick(row, ev)}
                onDoubleClick={() => onOpen?.(row)}
                onKeyDown={(k) => onKey(k, i)}
                data-ref={msg ? `${msg.file_id}:${msg.row_index}` : undefined}
                data-artifact={msg ? undefined : `${row.ref.file_id}:${locatorKey(row.ref)}`}
              >
                {columns.map((c) => (
                  <td key={c.key} className={[c.className, c.align === "end" && t.end].filter(Boolean).join(" ") || undefined} title={c.title?.(row)}>
                    {c.cell(row)}
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      ))}
    </table>
  );
}
