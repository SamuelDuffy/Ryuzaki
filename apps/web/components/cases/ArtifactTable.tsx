"use client";

// The case's one artifact table (RP03): rows of any kind (message, record, image, file), one
// item per row, labelled columns given by the caller (`columns`), optional day groups, roving
// tabindex and `aria-selected`. Message rows keep `data-ref="E1:3"` (older specs and links);
// other rows carry `data-artifact="E8:r3"`. An optional `selection` model adds a checkbox column
// (review lanes add their columns and toolbar from their own files).
import type { KeyboardEvent, MouseEvent, ReactNode } from "react";
import { locatorKey, type ArtifactRow } from "@/lib/api/artifacts";
import a from "./artifacts.module.css";
import mo from "./modules.module.css";

export type ArtifactColumn = {
  key: string;
  head: ReactNode;
  cell: (row: ArtifactRow) => ReactNode;
  className?: string;
  /** The header cell's class (e.g. to hide a column at some widths with its cells). */
  headClassName?: string;
  title?: (row: ArtifactRow) => string | undefined;
};

export type ArtifactSelection = {
  isSelected: (row: ArtifactRow) => boolean;
  /** `shift`: extend a range from the last toggled row (the caller resolves it). */
  toggle: (row: ArtifactRow, index: number, shift: boolean) => void;
};

export type RowGroup = { label?: string; ariaLabel?: string; items: { row: ArtifactRow; i: number }[] };

/** A row's stable key: exhibit, parse revision and locator key (the `x` URL form). */
export const rowKey = (r: ArtifactRow) => `${r.ref.file_id}.${r.ref.parse_revision}.${locatorKey(r.ref)}`;

export function ArtifactTable({
  labelledBy,
  columns,
  groups,
  isCurrent,
  tabIndexAt,
  rowRef,
  onPick,
  onKey,
  selection,
}: {
  labelledBy: string;
  columns: ArtifactColumn[];
  groups: RowGroup[];
  isCurrent: (row: ArtifactRow) => boolean;
  /** The one row index that takes Tab (roving tabindex). */
  tabIndexAt: number;
  rowRef: (row: ArtifactRow, el: HTMLTableRowElement | null) => void;
  onPick: (row: ArtifactRow, ev: MouseEvent) => void;
  onKey: (k: KeyboardEvent<HTMLTableRowElement>, i: number) => void;
  selection?: ArtifactSelection;
}) {
  const width = columns.length + (selection ? 1 : 0);
  return (
    <table className={mo.evTable} aria-labelledby={labelledBy}>
      <thead>
        <tr>
          {selection && (
            <th scope="col">
              <span className={mo.srOnly}>Selected</span>
            </th>
          )}
          {columns.map((c) => (
            <th key={c.key} scope="col" className={c.headClassName}>
              {c.head}
            </th>
          ))}
        </tr>
      </thead>
      {groups.map((g, gi) => (
        <tbody key={g.label ?? `g${gi}`} aria-label={g.ariaLabel ?? g.label}>
          {g.label && (
            <tr className={mo.dayRow}>
              <th colSpan={width} scope="rowgroup">
                {g.label}
              </th>
            </tr>
          )}
          {g.items.map(({ row, i }) => {
            const msg = row.event?.ref;
            return (
              <tr
                key={rowKey(row)}
                ref={(el) => rowRef(row, el)}
                className={msg ? undefined : a.row}
                aria-selected={isCurrent(row)}
                tabIndex={i === tabIndexAt ? 0 : -1}
                onClick={(ev) => onPick(row, ev)}
                onKeyDown={(k) => onKey(k, i)}
                data-ref={msg ? `${msg.file_id}:${msg.row_index}` : undefined}
                data-artifact={msg ? undefined : `${row.ref.file_id}:${locatorKey(row.ref)}`}
              >
                {selection && (
                  <td>
                    <input
                      type="checkbox"
                      checked={selection.isSelected(row)}
                      onClick={(x) => {
                        x.stopPropagation();
                        selection.toggle(row, i, x.shiftKey);
                      }}
                      onChange={() => undefined}
                      aria-label={`Select ${row.ref.file_id} ${locatorKey(row.ref)}`}
                    />
                  </td>
                )}
                {columns.map((c) => (
                  <td key={c.key} className={c.className} title={c.title?.(row)}>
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
